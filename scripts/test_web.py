"""Integração HTTP offline com fixtures sintéticas fora dos casos da sonda."""

from http.client import HTTPResponse
from io import BytesIO
from types import SimpleNamespace
import json
import unittest

from mission_00 import ProbeError
from test_mission_00 import MINT as OTHER, SIGNATURE, TIMESTAMP, USDC, balance, trade, transaction
from test_pool_correlation import PDA, USER_IN, USER_OUT, transfer
from verify_evidence import verify_evidence
from web_mvp import discover, request_handler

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
            raise ProbeError("HTTP 404")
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
        self.handler = request_handler(self.fixture.analyze)

    def call(self, method, path, body=None, headers=None):
        if isinstance(body, str):
            body = body.encode()
        body = body or b""
        headers = {**(headers or {}), "Content-Length": str(len(body))}
        lines = [f"{method} {path} HTTP/1.1", *(f"{k}: {v}" for k, v in headers.items())]
        streams = HTTPStreams("\r\n".join([*lines, "", ""]).encode() + body)
        self.handler(streams, ("127.0.0.1", 0), None)
        response = HTTPResponse(SimpleNamespace(makefile=lambda _: BytesIO(streams.response.getvalue())))
        response.begin()
        self.response_headers = response.headers
        return response.status, response.read()

    def analyze(self, signature=SIGNATURE):
        return self.call("POST", "/api/analyze", json.dumps({"signature": signature}),
                         {"Content-Type": "application/json"})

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
