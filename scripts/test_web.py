"""Integração HTTP offline com fixtures sintéticas fora dos casos da sonda."""

from contextlib import redirect_stderr, redirect_stdout
from http.client import HTTPResponse
from io import BytesIO, StringIO
import os
from types import SimpleNamespace
from unittest.mock import patch
import json
import unittest

from mission_00 import MAINNET, ProbeError, ProviderHTTPError, ProviderTimeout
from test_mission_00 import MINT as OTHER, SIGNATURE, TIMESTAMP, USDC, balance, trade, transaction
from test_pool_correlation import PDA, USER_IN, USER_OUT, transfer
from verify_evidence import verify_evidence
from web_mvp import MAX_EVIDENCE, RequestBudget, discover, live_analysis, main, request_handler

POOL, MINT, SECOND = "4" * 32, "5" * 32, "9" * 32


class Fixture:
    def __init__(self):
        self.tx = transaction()
        self.tx["transaction"]["message"]["accountKeys"] = [
            {"pubkey": k, "writable": True} for k in (OTHER, "6" * 32, "7" * 32, POOL)]
        for side in ("preTokenBalances", "postTokenBalances"):
            self.tx["meta"][side][0]["mint"] = MINT
            for row in self.tx["meta"][side]:
                row["owner"] = POOL
        self.counter = USDC
        self.calls = []
        self.rows = [[10800, 1, 2, 1, 2, 12]]
        self.trades = [dict(trade(), from_token_address=MINT)]
        self.pools = {POOL}

    def rpc(self, method, signature, options):
        self.calls.append(method)
        return self.tx

    def cg(self, path, **params):
        self.calls.append(path)
        if path == f"/pools/{OTHER}":
            raise ProviderHTTPError(404, 60)
        if path in {f"/pools/{pool}" for pool in self.pools}:
            return {"data": {"attributes": {"address": path.rsplit("/", 1)[1]}, "relationships": {
                "base_token": {"data": {"id": "solana_" + MINT}},
                "quote_token": {"data": {"id": "solana_" + self.counter}},
            }}}
        if path in (f"/tokens/{MINT}", f"/tokens/{self.counter}"):
            return {"data": {"attributes": {"address": path.rsplit("/", 1)[1], "decimals": 6}}}
        if path.endswith("/trades/range"):
            assert params == {"from": TIMESTAMP - 1, "to": TIMESTAMP + 1}
            return {"data": [{"attributes": item} for item in self.trades]}
        if path.endswith("/ohlcv/hour"):
            return {"data": {"attributes": {"ohlcv_list": self.rows}},
                    "meta": {"base": {"address": MINT}, "quote": {"address": self.counter}}}
        raise AssertionError(path)

    def analyze(self, signature):
        return discover(signature, cg=self.cg, rpc=self.rpc)


class HTTPStreams:
    """Transporta a mensagem HTTP em memória, sem abrir sockets."""

    def __init__(self, request):
        self.request = BytesIO(request)
        self.response = BytesIO()

    def settimeout(self, _timeout):
        pass

    def makefile(self, mode, *_args):
        assert mode == "rb"
        return self.request

    def sendall(self, data):
        self.response.write(data)


class WebTest(unittest.TestCase):
    def setUp(self):
        self.fixture = Fixture()
        self.handler = request_handler(self.fixture.analyze, public_exports=True)

    def call(self, method, path, body=None, headers=None):
        if isinstance(body, str):
            body = body.encode()
        body = body or b""
        headers = list((headers or {}).items()) if isinstance(headers, dict) else list(headers or ())
        if not any(name.lower() == "content-length" for name, _ in headers):
            headers.append(("Content-Length", str(len(body))))
        lines = [f"{method} {path} HTTP/1.1", *(f"{k}: {v}" for k, v in headers)]
        streams = HTTPStreams("\r\n".join([*lines, "", ""]).encode() + body)
        self.handler(streams, ("127.0.0.1", 0), None)
        response = HTTPResponse(SimpleNamespace(makefile=lambda _: BytesIO(streams.response.getvalue())))
        response.begin()
        self.response_headers = response.headers
        return response.status, response.read()

    def analyze(self, signature=SIGNATURE):
        payload = {"signature": signature, "accept_terms": True, "terms_version": "1"}
        return self.call("POST", "/api/analyze", json.dumps(payload),
                         {"Content-Type": "application/json"})

    def test_render_health_check_uses_no_provider_or_proxy_headers(self):
        with patch.dict(os.environ, {"RENDER": "true"}, clear=True):
            self.handler = request_handler(self.fixture.analyze)
        status, data = self.call("GET", "/healthz", headers={"X-Forwarded-Proto": "http"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data), {"status": "ok"})
        self.assertEqual(self.response_headers["Cache-Control"], "no-store")
        self.assertEqual(self.response_headers["Strict-Transport-Security"], "max-age=31536000")
        self.assertEqual(self.fixture.calls, [])

    def test_render_start_uses_port_rpm_and_only_environment_credentials(self):
        with (patch.dict(os.environ, {"RENDER": "true", "PORT": "11000", "COINGECKO_RPM": "60",
                                     "COINGECKO_PRO_API_KEY": "test-key",
                                     "SOLANA_RPC_URL": "https://rpc.invalid/"}, clear=True),
              patch("sys.argv", ["web_mvp", "--host", "0.0.0.0"]),
              patch("web_mvp.providers.config") as local_config,
              patch("web_mvp.build_server") as server,
              redirect_stdout(StringIO())):
            main()
        server.assert_called_once_with("0.0.0.0", 11000, coingecko_rpm=60, public_exports=False)
        local_config.assert_not_called()

    def test_render_start_rejects_invalid_environment_without_logging_values(self):
        valid = {"RENDER": "true", "PORT": "11000", "COINGECKO_RPM": "60",
                 "COINGECKO_PRO_API_KEY": "test-key", "SOLANA_RPC_URL": "https://rpc.invalid/"}
        for overrides in ({"PORT": "private-value"}, {"COINGECKO_RPM": "private-value"},
                          {"PUBLIC_COINGECKO_EXPORTS": "private-value"},
                          {"COINGECKO_PRO_API_KEY": ""}, {"SOLANA_RPC_URL": "https://[private-value"}):
            with (self.subTest(overrides=overrides),
                  patch.dict(os.environ, valid | overrides, clear=True),
                  patch("sys.argv", ["web_mvp"]),
                  patch("web_mvp.build_server") as server,
                  redirect_stderr(StringIO()) as stderr):
                with self.assertRaises(SystemExit) as failure:
                    main()
                self.assertEqual(failure.exception.code, 2)
                self.assertNotIn("private-value", stderr.getvalue())
                self.assertNotIn("test-key", stderr.getvalue())
                server.assert_not_called()

    def test_report_labels_market_data_and_solana_rpc_separately(self):
        status, page = self.call("GET", "/")
        self.assertEqual(status, 200)
        self.assertRegex(page, rb'<dl id="estimate"></dl>\s*<p[^>]*>\s*'
                               rb'<a href="https://www\.coingecko\.com/en/api">Powered by CoinGecko API</a>')
        self.assertRegex(page, rb'<h3>Corroborated SPL token movements</h3>\s*<p[^>]*>.*Solana RPC')

    def test_exports_disabled_by_default_keep_analysis_and_verification(self):
        original = self.fixture.analyze(SIGNATURE)
        document = json.loads(original)
        self.handler = request_handler(self.fixture.analyze)

        status, data = self.analyze()
        self.assertEqual(status, 200)
        displayed = json.loads(data)
        self.assertEqual(set(displayed), {"evidencia"})
        view = displayed["evidencia"]
        self.assertEqual(set(view), {"fatos_on_chain", "estimativas", "limitacoes", "escopo"})
        self.assertEqual(view["fatos_on_chain"], document["evidencia"]["fatos_on_chain"])
        self.assertEqual(view["estimativas"], {key: value for key, value in
                         document["evidencia"]["estimativas"].items() if key != "candle_ohlcv"})
        self.assertNotIn("cotacao_erro", view["limitacoes"])

        headers = {"Content-Type": "application/json", "X-Expected-SHA256": document["sha256"]}
        before = self.fixture.calls.copy()
        with patch("web_mvp.render_pdf") as render:
            status, data = self.call("POST", "/api/pdf", original, headers)
            self.assertEqual(status, 403)
            self.assertEqual(self.response_headers["Cache-Control"], "no-store")
            self.assertNotIn("Content-Disposition", self.response_headers)
            render.assert_not_called()
        status, data = self.call("POST", "/api/verify", original, headers)
        self.assertEqual((status, json.loads(data)), (200, {"sha256": document["sha256"]}))
        self.assertEqual(self.call("POST", "/api/verify", original,
                                   headers | {"X-Expected-SHA256": "0" * 64})[0], 422)
        self.assertEqual(self.fixture.calls, before)

    def test_exports_disabled_keep_pool_selection_without_downloads(self):
        self.use_disjoint_pool_legs()
        self.handler = request_handler(self.fixture.analyze)
        status, data = self.analyze()
        self.assertEqual(status, 409)
        payload = json.loads(data)
        self.assertEqual(set(payload), {"scope", "message", "pools"})
        self.assertEqual([pool["evidencia"]["fatos_on_chain"]["pool"] for pool in payload["pools"]],
                         [POOL, SECOND])
        for pool in payload["pools"]:
            self.assertEqual(set(pool), {"evidencia"})
            self.assertNotIn("proveniencia", pool["evidencia"])
            self.assertNotIn("candle_ohlcv", pool["evidencia"]["estimativas"])

    def test_start_explicitly_enables_public_exports(self):
        with (patch.dict(os.environ, {"PUBLIC_COINGECKO_EXPORTS": "true"}, clear=True),
              patch("sys.argv", ["web_mvp"]), patch("web_mvp.build_server") as server,
              redirect_stdout(StringIO())):
            main()
        server.assert_called_once_with("127.0.0.1", 8000, coingecko_rpm=120, public_exports=True)

    def test_terms_and_privacy_are_available_without_analysis(self):
        status, page = self.call("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b'href="/terms"', page)
        self.assertIn(b'href="/terms#privacy"', page)
        status, page = self.call("GET", "/terms")
        self.assertEqual(status, 200)
        self.assertIn(b'<h1>Terms of Use</h1>', page)
        self.assertIn(b'id="privacy"', page)
        self.assertIn(b'href="https://www.coingecko.com/en/api_terms"', page)
        self.assertEqual(self.fixture.calls, [])

    def test_analysis_requires_explicit_acceptance_of_current_terms(self):
        cases = ({}, {"terms_version": "1"}, {"accept_terms": True},
                 {"accept_terms": False, "terms_version": "1"},
                 {"accept_terms": 1, "terms_version": "1"},
                 {"accept_terms": True, "terms_version": "0"})
        for acceptance in cases:
            with self.subTest(acceptance=acceptance):
                status, body = self.call("POST", "/api/analyze",
                                         json.dumps({"signature": SIGNATURE, **acceptance}),
                                         {"Content-Type": "application/json"})
                self.assertEqual(status, 403)
                self.assertEqual(json.loads(body)["terms_version"], "1")
        self.assertEqual(self.fixture.calls, [])
        self.assertEqual(self.analyze()[0], 200)
        self.assertIn("getTransaction", self.fixture.calls)

    def test_terms_versions_and_public_privacy_settings_are_rendered(self):
        with patch.dict(os.environ, {"PROJECT_CONTACT_EMAIL": "project@example.invalid",
                                     "SOLANA_RPC_PRIVACY_NOTICE": "Example RPC <public policy>",
                                     "SOLANA_RPC_URL": "https://rpc.invalid/private-test-path"}, clear=True):
            self.handler = request_handler(self.fixture.analyze)
        _, page = self.call("GET", "/")
        self.assertIn(b'id="accept-terms" type="checkbox" value="1" required', page)
        self.assertIn(b'Terms of Use (version 1)', page)
        _, page = self.call("GET", "/terms")
        self.assertIn(b'Version 1', page)
        self.assertIn(b'mailto:project@example.invalid', page)
        self.assertIn(b'Example RPC &lt;public policy&gt;', page)
        self.assertNotIn(b'private-test-path', page)

    def test_missing_or_invalid_project_contact_does_not_create_a_public_link(self):
        with patch.dict(os.environ, {"PROJECT_CONTACT_EMAIL": 'bad@example.invalid?subject=bad'}, clear=True):
            self.handler = request_handler(self.fixture.analyze)
        _, page = self.call("GET", "/terms")
        self.assertIn(b'This instance has not published a project contact.', page)
        self.assertNotIn(b'mailto:', page)
        self.assertNotIn(b'subject=bad', page)

    def test_http_discovery_export_and_verification(self):
        self.assertEqual(self.call("GET", "/")[0], 200)
        self.assertEqual(self.call("GET", "/.env.local")[0], 404)
        status, data = self.analyze()
        self.assertEqual(status, 200)
        report = json.loads(data)
        facts = report["evidencia"]["fatos_on_chain"]
        self.assertEqual((facts["pool"], facts["mint"]), (POOL, MINT))
        self.assertEqual(facts["quantidades"][0]["delta_bruto"], "2")
        self.assertEqual(self.fixture.calls.count("getTransaction"), 1)
        self.assertEqual(self.fixture.calls.count(f"/pools/{POOL}"), 1)
        self.assertEqual(report["evidencia"]["proveniencia"]["trade"]["endpoint"],
                         f"/pools/{POOL}/trades/range")
        verified, result = self.call("POST", "/api/verify", data, {
            "Content-Type": "application/json", "X-Expected-SHA256": report["sha256"]})
        self.assertEqual((verified, json.loads(result)["sha256"]), (200, report["sha256"]))
        self.assertEqual(self.call("POST", "/api/verify", data, {
            "Content-Type": "application/json", "X-Expected-SHA256": "0" * 64})[0], 422)
        self.assertEqual(self.call("POST", "/api/verify", data.replace(b'"slot":37', b'"slot":38'),
                                   {"Content-Type": "application/json"})[0], 422)

    def add_second_pool(self):
        self.fixture.pools.add(SECOND)
        self.fixture.tx["transaction"]["message"]["accountKeys"].append(
            {"pubkey": SECOND, "writable": True})

    def test_discovery_rejects_second_pool_reusing_first_pools_deltas(self):
        self.add_second_pool()
        status, data = self.analyze()
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data)["evidencia"]["fatos_on_chain"]["pool"], POOL)
        self.assertNotIn(f"/pools/{SECOND}/ohlcv/hour", self.fixture.calls)

    def test_router_frame_referencing_two_pools_cannot_attribute_same_cpis(self):
        self.add_second_pool()
        tx = self.fixture.tx
        message = tx["transaction"]["message"]
        vault_in, vault_out = (row["pubkey"] for row in message["accountKeys"][1:3])
        message["accountKeys"].extend(
            {"pubkey": key, "writable": False} for key in (USER_IN, USER_OUT))
        message["instructions"] = [
            {"accounts": [POOL, SECOND, vault_in, vault_out, USER_IN, USER_OUT]}]
        for side in ("preTokenBalances", "postTokenBalances"):
            for row in tx["meta"][side]:
                row["owner"] = PDA
        tx["meta"]["innerInstructions"] = [{"index": 0, "instructions": [
            transfer(USER_IN, vault_in, "2", 2), transfer(vault_out, USER_OUT, "1", 2),
        ]}]
        self.assertEqual(self.analyze()[0], 404)
        self.assertFalse(any(path.endswith("/ohlcv/hour") for path in self.fixture.calls))

    def use_disjoint_pool_legs(self):
        self.add_second_pool()
        tx = self.fixture.tx
        tx["transaction"]["message"]["accountKeys"].extend(
            {"pubkey": key, "writable": True} for key in ("A" * 32, "B" * 32))
        tx["meta"]["preTokenBalances"] += [
            balance(5, MINT, 10, owner=SECOND), balance(6, USDC, 20, owner=SECOND)]
        tx["meta"]["postTokenBalances"] += [
            balance(5, MINT, 12, owner=SECOND), balance(6, USDC, 19, owner=SECOND)]

    def test_disjoint_pool_legs_require_explicit_selection(self):
        self.use_disjoint_pool_legs()
        status, data = self.analyze()
        self.assertEqual(status, 409)
        payload = json.loads(data)
        self.assertEqual(payload["scope"], "pool_leg")
        self.assertNotIn("evidencia", payload)
        legs = payload["pools"]
        self.assertEqual([leg["evidencia"]["fatos_on_chain"]["pool"] for leg in legs],
                         [POOL, SECOND])
        self.assertEqual([[row["indices_correspondentes"] for row in
                           leg["evidencia"]["fatos_on_chain"]["quantidades"]] for leg in legs],
                         [[[1], [2]], [[5], [6]]])
        self.assertEqual(self.fixture.calls.count("getTransaction"), 1)

    def test_downloads_canonical_v2_for_each_selected_leg(self):
        self.use_disjoint_pool_legs()
        status, data = self.analyze()
        self.assertEqual(status, 409)
        payload = json.loads(data)
        self.assertEqual(set(payload["downloads"]), {POOL, SECOND})
        before = self.fixture.calls.copy()
        for report, selected, other in zip(payload["pools"], (POOL, SECOND), (SECOND, POOL)):
            downloaded = payload["downloads"][selected].encode("utf-8")
            self.assertEqual(json.loads(downloaded), report)
            self.assertEqual(report["evidencia"]["versao_schema"], 2)
            self.assertEqual(report["evidencia"]["escopo"], {
                "tipo": "perna_pool", "pool_selecionada": selected,
                "outras_pools_corroboradas": [other], "operacao_completa": False,
            })
            self.assertEqual(verify_evidence(downloaded, report["sha256"]), report["sha256"])
            self.assertEqual(self.call("POST", "/api/verify", downloaded,
                                       {"Content-Type": "application/json"})[0], 200)
        self.assertEqual(self.fixture.calls, before)

    def test_pdf_download_uses_selected_validated_artifact(self):
        self.use_disjoint_pool_legs()
        _, body = self.analyze()
        payload = json.loads(body)
        before = self.fixture.calls.copy()
        for report in payload["pools"]:
            pool = report["evidencia"]["fatos_on_chain"]["pool"]
            data = payload["downloads"][pool]
            headers = {"Content-Type": "application/json",
                       "X-Expected-SHA256": report["sha256"]}
            status, pdf = self.call("POST", "/api/pdf", data, headers)
            self.assertEqual(status, 200)
            self.assertEqual(self.response_headers.get_content_type(), "application/pdf")
            self.assertIn("attachment", self.response_headers["Content-Disposition"])
            self.assertTrue(pdf.startswith(b"%PDF-"))
            self.assertIn(report["sha256"].encode(), pdf)
            self.assertIn(f"({pool}) Tj".encode(), pdf)
            self.assertEqual(self.call("POST", "/api/pdf", data + "\n", headers)[0], 422)
            other = SECOND if pool == POOL else POOL
            self.assertEqual(self.call("POST", "/api/pdf", payload["downloads"][other], headers)[0], 422)
        self.assertEqual(self.fixture.calls, before)

    def test_single_leg_does_not_claim_complete_operation(self):
        self.add_second_pool()  # Metadados existem, mas os deltas desta pool não foram corroborados.
        status, data = self.analyze()
        self.assertEqual(status, 200)
        evidence = json.loads(data)["evidencia"]
        self.assertEqual(evidence["versao_schema"], 2)
        self.assertEqual(evidence["escopo"], {
            "tipo": "perna_pool", "pool_selecionada": POOL,
            "outras_pools_corroboradas": [], "operacao_completa": False,
        })

    def test_discovers_pair_without_usdc(self):
        self.fixture.counter = "8" * 32
        for side in ("preTokenBalances", "postTokenBalances"):
            self.fixture.tx["meta"][side][1]["mint"] = self.fixture.counter
        self.fixture.trades[0]["to_token_address"] = self.fixture.counter
        status, data = self.analyze()
        self.assertEqual(status, 200)
        facts = json.loads(data)["evidencia"]["fatos_on_chain"]
        self.assertEqual(facts["mint_contraparte"], self.fixture.counter)

    def test_missing_quote_preserves_facts(self):
        self.fixture.rows = []
        status, data = self.analyze()
        self.assertEqual(status, 200)
        evidence = json.loads(data)["evidencia"]
        self.assertEqual(evidence["fatos_on_chain"]["pool"], POOL)
        self.assertIsNone(evidence["estimativas"]["estimativa_usd"])
        self.assertEqual(evidence["limitacoes"]["cobertura_horaria"]["intervalos_sem_candle_elegivel"], 24)

    def test_invalid_and_unavailable(self):
        self.assertEqual(self.analyze("invalid")[0], 400)
        self.assertEqual(self.fixture.calls, [])
        self.fixture.trades = []
        self.assertEqual(self.analyze()[0], 404)
        self.fixture.tx = None
        self.assertEqual(self.analyze()[0], 404)

    def test_provider_errors_are_sanitized(self):
        def unavailable(*args, **kwargs):
            raise ProbeError("private provider payload")
        self.fixture.cg = unavailable
        status, data = self.analyze()
        self.assertEqual(status, 502)
        self.assertNotIn(b"private", data)


    def test_analysis_requires_exact_json_shape_and_a_64_byte_signature(self):
        for body in (json.dumps({"signature": "z" * 88}), json.dumps({"signature": "2" * 64}),
                     json.dumps({"signature": SIGNATURE, "other": 1}),
                     '{"signature":"invalid","signature":"'+SIGNATURE+'"}', b'{"signature":"\xff"}'):
            with self.subTest(body=body):
                self.assertEqual(self.call("POST", "/api/analyze", body,
                                           {"Content-Type": "application/json"})[0], 400)
        self.assertEqual(self.fixture.calls, [])

    def test_rejects_ambiguous_and_truncated_bodies(self):
        headers = [("Content-Type", "application/json"), ("Content-Length", "2")]
        for duplicate in ("Content-Length", "Content-Type"):
            self.assertEqual(self.call("POST", "/api/analyze", "{}", headers +
                                       [(duplicate, "2")])[0], 400 if duplicate == "Content-Length" else 415)
        self.assertEqual(self.call("POST", "/api/analyze", "{", headers)[0], 400)
        for name in ("Transfer-Encoding", "Content-Encoding"):
            self.assertEqual(self.call("POST", "/api/analyze", "{}", headers + [(name, "")])[0], 415)
        self.assertEqual(self.fixture.calls, [])

    def test_file_and_analysis_size_limits(self):
        headers = {"Content-Type": "application/json"}
        self.assertEqual(self.call("POST", "/api/analyze", b" " * 513, headers)[0], 413)
        for path in ("/api/verify", "/api/pdf"):
            self.assertEqual(self.call("POST", path, b" " * (MAX_EVIDENCE + 1), headers)[0], 413)
            self.assertEqual(self.call("POST", path, b" " * MAX_EVIDENCE, headers)[0], 422)
            self.assertEqual(self.call("POST", path, b"{}", dict(headers, **{
                "X-Expected-SHA256": "invalid"}))[0], 400)
        self.assertEqual(self.fixture.calls, [])

    def test_body_deadline_rejects_a_late_read(self):
        with patch("web_mvp.monotonic", side_effect=[0, 0, 0, 6]):
            status, _ = self.analyze()
        self.assertEqual(status, 408)
        self.assertEqual(self.fixture.calls, [])

    def test_analysis_quota_recovers_and_leaves_verification_available(self):
        with patch("web_mvp.monotonic", return_value=10) as clock:
            status, report = self.analyze()
            self.assertEqual(status, 200)
            for _ in range(11):
                self.assertEqual(self.analyze("invalid")[0], 400)
            self.assertEqual(self.analyze()[0], 429)
            self.assertEqual(self.response_headers["Retry-After"], "60")
            self.assertEqual(self.fixture.calls.count("getTransaction"), 1)
            self.assertEqual(self.call("POST", "/api/verify", report,
                                       {"Content-Type": "application/json"})[0], 200)
            clock.return_value = 70
            self.assertEqual(self.analyze()[0], 200)

    def test_coingecko_throttle_stops_followup_calls_until_retry_after(self):
        budget = RequestBudget(120)

        def analyze(signature):
            return live_analysis(signature, coingecko_budget=budget)

        self.handler = request_handler(analyze)
        settings = {"COINGECKO_PRO_API_KEY": "test-key", "SOLANA_RPC_URL": "https://rpc.invalid/"}
        with (patch.dict(os.environ, {"RENDER": "false"}),
              patch("web_mvp.monotonic", return_value=10) as clock,
              patch("web_mvp.providers.config", return_value=settings),
              patch("web_mvp.providers.rpc_call", side_effect=[MAINNET, self.fixture.tx] * 3) as rpc,
              patch("web_mvp.providers.request", side_effect=ProviderHTTPError(429, 17)) as cg):
            self.assertEqual(self.analyze()[0], 503)
            self.assertEqual(self.response_headers["Retry-After"], "17")
            self.assertEqual(self.analyze()[0], 503)
            self.assertEqual(cg.call_count, 1)
            self.assertEqual(cg.call_args.kwargs["deadline"], 35)
            self.assertEqual(rpc.call_args.kwargs["deadline"], 35)
            clock.return_value = 27
            self.assertEqual(self.analyze()[0], 503)
            self.assertEqual(cg.call_count, 2)

    def test_provider_timeout_is_distinct_and_sanitized(self):
        with patch.object(self.fixture, "cg", side_effect=ProviderTimeout("private URL")):
            status, data = self.analyze()
        self.assertEqual(status, 504)
        self.assertNotIn(b"private", data)
        self.assertEqual(self.analyze()[0], 200)

    def test_quote_timeout_keeps_corroborated_facts(self):
        cg = self.fixture.cg

        def timeout_on_quote(path, **params):
            if path.endswith("/ohlcv/hour"):
                raise ProviderTimeout("private URL")
            return cg(path, **params)

        with patch.object(self.fixture, "cg", timeout_on_quote):
            status, report = self.analyze()
        self.assertEqual(status, 200)
        self.assertNotIn(b"private", report)
        evidence = json.loads(report)["evidencia"]
        self.assertEqual(evidence["limitacoes"]["cotacao_status"], "indisponivel")
        self.assertEqual(evidence["fatos_on_chain"]["pool"], POOL)

    def test_token_metadata_is_reused_between_pool_legs(self):
        self.use_disjoint_pool_legs()
        self.assertEqual(self.analyze()[0], 409)
        self.assertEqual(self.fixture.calls.count(f"/tokens/{MINT}"), 1)
