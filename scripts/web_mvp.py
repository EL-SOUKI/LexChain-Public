"""Servidor HTTP do LexChain, somente com a biblioteca padrão."""

import argparse
from collections import deque
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from math import ceil
import os
from pathlib import Path
import re
from threading import BoundedSemaphore, Lock
from time import monotonic
from urllib.parse import urlencode, urlsplit

if __package__:
    from . import mission_00 as providers, signature_analysis as engine
    from .evidence_pdf import render_pdf
    from .export_evidence import export_evidence
    from .verify_evidence import read_json, verify_evidence
else:
    import mission_00 as providers
    import signature_analysis as engine
    from evidence_pdf import render_pdf
    from export_evidence import export_evidence
    from verify_evidence import read_json, verify_evidence

WEB = Path(__file__).resolve().parents[1] / "web"
ASSETS = {
    "/": ("index.html", "text/html"),
    "/terms": ("terms.html", "text/html"),
    "/style.css": ("style.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
}
MAX_CANDIDATES = 24
MAX_EVIDENCE = 64 * 1024
MAX_ANALYSIS_BODY = 512
ANALYSIS_TIMEOUT = 25
BODY_TIMEOUT = 5
TERMS_VERSION = "1"
BASE58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


class RequestBudget:
    """Cota compartilhada entre threads, em uma janela móvel de 60 segundos."""

    def __init__(self, limit):
        self.limit = limit
        self.events = deque()
        self.paused_until = 0
        self.lock = Lock()

    def take(self):
        with self.lock:
            now = monotonic()
            while self.events and self.events[0] <= now - 60:
                self.events.popleft()
            if self.paused_until > now:
                return ceil(self.paused_until - now)
            if len(self.events) >= self.limit:
                return ceil(self.events[0] + 60 - now)
            self.events.append(now)
            return 0

    def pause(self, seconds):
        with self.lock:
            self.paused_until = max(self.paused_until, monotonic() + seconds)


def valid_signature(value):
    if not isinstance(value, str) or not engine.SIGNATURE.fullmatch(value):
        return False
    number = 0
    for char in value:
        number = number * 58 + BASE58.index(char)
    leading_zeros = len(value) - len(value.lstrip("1"))
    return leading_zeros + (number.bit_length() + 7) // 8 == 64


class Unavailable(Exception):
    """A análise não dispõe de evidência suficiente."""


class PoolSelectionRequired(Exception):
    """Mais de uma perna corroborada, sem sobreposição de cofres."""

    def __init__(self, reports):
        self.reports = reports


class ProviderError(engine.ProbeError):
    """Falha externa distinta de uma correlação sem evidência."""


class ProviderBusy(ProviderError):
    def __init__(self, retry_after):
        super().__init__("CoinGecko temporarily unavailable")
        self.retry_after = retry_after


def provider_settings():
    settings = os.environ if os.environ.get("RENDER") == "true" else providers.config()
    key = next((settings[name] for name in ("COINGECKO_PRO_API_KEY", "COINGECKO_API_KEY",
                                           "CG_PRO_API_KEY") if settings.get(name)), None)
    url = settings.get("SOLANA_RPC_URL", "")
    try:
        endpoint = urlsplit(url)
        valid_rpc = (endpoint.scheme == "https" and endpoint.hostname and not endpoint.fragment
                     and endpoint.username is None and endpoint.password is None
                     and endpoint.port != 0 and "\\" not in url
                     and not any(ord(char) <= 32 or ord(char) == 127 for char in url))
    except ValueError:
        valid_rpc = False
    if (not key or not key.strip() or not valid_rpc
            or settings.get("COINGECKO_BASE_URL", providers.CG).rstrip("/") != providers.CG):
        raise ProviderError("Invalid provider configuration")
    return key, url


def live_analysis(signature, *, coingecko_budget):
    deadline = monotonic() + ANALYSIS_TIMEOUT
    key, url = provider_settings()

    def cg(path, **params):
        if monotonic() >= deadline:
            raise providers.ProviderTimeout("Analysis deadline exceeded")
        retry_after = coingecko_budget.take()
        if retry_after:
            raise ProviderBusy(retry_after)
        query = "?" + urlencode(params) if params else ""
        try:
            return providers.request(providers.CG + "/onchain/networks/solana" + path + query,
                                     api_key=key, deadline=deadline)
        except providers.ProviderHTTPError as exc:
            if exc.status == 429:
                coingecko_budget.pause(exc.retry_after)
                raise ProviderBusy(exc.retry_after) from None
            raise

    def rpc(method, *params):
        return providers.rpc_call(url, method, *params, deadline=deadline)

    if rpc("getGenesisHash") != providers.MAINNET:
        raise ProviderError("Solana mainnet required")
    return discover(signature, cg=cg, rpc=rpc)


def discover(signature, *, cg, rpc):
    """Busca correlações por pool nas contas graváveis da transação."""
    tx = rpc("getTransaction", signature, engine.TX_CONFIG.copy())
    if tx is None:
        raise Unavailable("Finalized transaction data is unavailable for this signature.")

    def fetched_transaction(_method, _signature, _options):
        return tx

    try:
        engine.fetch_transaction(fetched_transaction, signature)
        meta = tx["meta"]
        transaction = tx["transaction"]
        if transaction["signatures"][0] != signature or meta["err"] is not None:
            raise Unavailable("No successful finalized transaction matches this signature.")
        balances = meta["preTokenBalances"] + meta["postTokenBalances"]
    except (engine.ProbeError, *engine.FORMAT_ERRORS) as exc:
        raise Unavailable("Transaction metadata required for swap discovery is unavailable.") from exc

    token_accounts = {row["accountIndex"] for row in balances}
    mints = {row["mint"] for row in balances}
    if len(mints) < 2:
        raise Unavailable("The transaction does not contain two SPL token mints.")
    accounts = transaction["message"]["accountKeys"]
    candidates = dict.fromkeys(row["pubkey"] for index, row in enumerate(accounts)
                               if row["writable"] is True and index not in token_accounts
                               and engine.ADDRESS.fullmatch(row["pubkey"]))
    if len(candidates) > MAX_CANDIDATES:
        raise Unavailable(f"Discovery supports up to {MAX_CANDIDATES} candidate accounts per transaction.")

    tokens = {}

    def lookup(path, **params):
        if path in tokens:
            return tokens[path]
        try:
            payload = cg(path, **params)
        except (ProviderBusy, providers.ProviderTimeout):
            raise
        except providers.ProviderHTTPError as exc:
            if exc.status == 404:
                raise
            raise ProviderError("CoinGecko unavailable") from None
        except engine.ProbeError:
            raise ProviderError("CoinGecko unavailable") from None
        if path.startswith("/tokens/"):
            try:
                attrs = payload["data"]["attributes"]
                address, decimals = attrs["address"], attrs["decimals"]
            except engine.FORMAT_ERRORS:
                raise ProviderError("Invalid CoinGecko token metadata") from None
            if address != path.removeprefix("/tokens/") or type(decimals) is not int or not 0 <= decimals <= 255:
                raise ProviderError("Invalid CoinGecko token metadata")
            tokens[path] = {"data": {"attributes": {"address": address, "decimals": decimals}}}
        return payload

    markets = {}
    for pool in candidates:
        try:
            market = lookup(f"/pools/{pool}")["data"]
        except providers.ProviderHTTPError as exc:
            if exc.status == 404:
                continue
            raise
        if market["attributes"]["address"] != pool:
            raise ProviderError("Pool metadata address mismatch")
        pair = tuple(market["relationships"][f"{side}_token"]["data"]["id"]
                     for side in ("base", "quote"))
        if not all(isinstance(token_id, str) for token_id in pair):
            raise ProviderError("Invalid CoinGecko pool metadata")
        markets[pool] = pair if all(len(token_id) <= 51 for token_id in pair) else ()

    known_pools = set(markets)
    results = []
    used_indices = set()
    for pool, pair in markets.items():
        if not pair or not all(token_id.startswith("solana_") for token_id in pair):
            continue
        mint, counter = (token_id.removeprefix("solana_") for token_id in pair)
        if (mint == counter or not {mint, counter} <= mints
                or not all(engine.ADDRESS.fullmatch(address) for address in (mint, counter))):
            continue
        if mint == engine.USDC:
            mint, counter = counter, mint
        market = {
            "attributes": {"address": pool},
            "relationships": {f"{side}_token": {"data": {"id": token_id}}
                              for side, token_id in zip(("base", "quote"), pair)},
        }
        try:
            metadata = engine.load_market(lookup, pool, mint, counter, market=market)
            match = engine.analyze_signature(signature, pool=pool, mint=mint, quote_mint=counter,
                                             cg=lookup, rpc=fetched_transaction, market=metadata,
                                             known_pools=known_pools)
        except (ProviderError, providers.ProviderHTTPError, providers.ProviderTimeout):
            raise
        except engine.ProbeError:
            continue
        indices = {idx for item in match["quantidades"] for idx in item["indices_correspondentes"]}
        if indices & used_indices:
            raise Unavailable("Pool attribution is ambiguous: matching reports share SPL accounts.")
        used_indices.update(indices)
        results.append(match)
    if not results:
        raise Unavailable("No pool trade could be corroborated with the available provider data.")
    corroborated = {match["pool"] for match in results}
    reports = [export_evidence(match, other_pools=corroborated - {match["pool"]})
               for match in results]
    if any(len(report) > MAX_EVIDENCE for report in reports):
        raise ProviderError("Evidence exceeds the supported size")
    if len(reports) > 1:
        raise PoolSelectionRequired(reports)
    return reports[0]


def analysis_view(report):
    """Seleciona os dados da tela sem expor o artefato canônico nem o OHLCV."""
    evidence = report["evidencia"]
    estimates = evidence["estimativas"]
    limits = evidence["limitacoes"]
    coverage = limits["cobertura_horaria"]
    view = {
        "fatos_on_chain": evidence["fatos_on_chain"],
        "estimativas": {key: estimates[key] for key in (
            "estimativa_usd", "preco_historico_usd", "candle_fim", "defasagem_s",
        )},
        "limitacoes": {
            "cotacao_status": limits["cotacao_status"],
            "mints_com_contas_ambiguas": limits["mints_com_contas_ambiguas"],
            "cobertura_horaria": None if coverage is None else {key: coverage[key] for key in (
                "n", "primeiro_inicio", "ultimo_inicio", "intervalos_sem_candle_elegivel",
            )},
        },
    }
    if "escopo" in evidence:
        view["escopo"] = {"outras_pools_corroboradas": evidence["escopo"]["outras_pools_corroboradas"]}
    return {"evidencia": view}


def request_handler(analyze, *, public_exports=False):
    analysis_slots = BoundedSemaphore(2)
    analysis_budget = RequestBudget(12)
    file_budget = RequestBudget(60)
    behind_render = os.environ.get("RENDER") == "true"
    contact = os.environ.get("PROJECT_CONTACT_EMAIL", "").strip()
    contact_html = "This instance has not published a project contact."
    if len(contact) <= 254 and re.fullmatch(r"[A-Za-z0-9._+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+", contact):
        contact_html = f'<a href="mailto:{contact}">{contact}</a>'
    rpc_privacy = os.environ.get("SOLANA_RPC_PRIVACY_NOTICE", "").strip()
    if not rpc_privacy:
        rpc_privacy = "This instance has not published its Solana RPC provider’s privacy details."

    class Handler(BaseHTTPRequestHandler):
        server_version = "LexChain"
        sys_version = ""

        def send_error(self, code, message=None, explain=None):
            self.message(code, {"message": "HTTP request could not be processed."})

        def setup(self):
            self.request.settimeout(10)
            super().setup()

        def log_message(self, *_args):
            pass

        def send_data(self, status, data, mime="application/json", *, attachment=None,
                      retry_after=None):
            self.send_response(status)
            if retry_after is not None:
                self.send_header("Retry-After", str(retry_after))
            if attachment:
                self.send_header("Content-Disposition", f'attachment; filename="{attachment}"')
            self.send_header("Content-Type", mime if mime == "application/pdf"
                             else mime + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            if behind_render:
                self.send_header("Strict-Transport-Security", "max-age=31536000")
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; style-src 'self'; script-src 'self'; "
                             "connect-src 'self'; form-action 'none'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(data)

        def message(self, status, value, *, retry_after=None):
            self.send_data(status, json.dumps(value).encode(), retry_after=retry_after)

        def read_body(self, length):
            deadline = monotonic() + BODY_TIMEOUT
            body = bytearray()
            while len(body) < length:
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise TimeoutError
                self.request.settimeout(remaining)
                chunk = self.rfile.read1(length - len(body))
                if monotonic() >= deadline:
                    raise TimeoutError
                if not chunk:
                    break
                body.extend(chunk)
            self.request.settimeout(BODY_TIMEOUT)
            return bytes(body)

        def do_GET(self):
            if self.path == "/healthz":
                self.message(200, {"status": "ok"})
                return
            asset = ASSETS.get(self.path)
            if asset is None:
                self.message(404, {"message": "Page unavailable."})
                return
            name, mime = asset
            if mime == "text/html":
                page = (WEB / name).read_text(encoding="utf-8").replace("{{TERMS_VERSION}}", TERMS_VERSION)
                if self.path == "/terms":
                    page = page.replace("{{PROJECT_CONTACT}}", contact_html).replace(
                        "{{RPC_PRIVACY_NOTICE}}", escape(rpc_privacy))
                self.send_data(200, page.encode("utf-8"), mime)
            else:
                self.send_data(200, (WEB / name).read_bytes(), mime)

        def do_POST(self):
            if self.path not in ("/api/analyze", "/api/verify", "/api/pdf"):
                self.message(404, {"message": "Endpoint unavailable."})
                return
            if self.path == "/api/pdf" and not public_exports:
                self.message(403, {"message": "Public report downloads are paused."})
                return
            if (len(self.headers.get_all("Content-Type", [])) != 1
                    or self.headers.get_content_type() != "application/json"
                    or "Transfer-Encoding" in self.headers or "Content-Encoding" in self.headers):
                self.message(415, {"message": "Expected an uncompressed application/json request."})
                return
            is_analysis = self.path == "/api/analyze"
            limit = MAX_ANALYSIS_BODY if is_analysis else MAX_EVIDENCE
            lengths = self.headers.get_all("Content-Length", [])
            if len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,6}", lengths[0]):
                self.message(400, {"message": "Expected a single valid Content-Length."})
                return
            length = int(lengths[0])
            if not 0 < length <= limit:
                self.message(413, {"message": "Request is empty or exceeds the size limit."})
                return
            references = self.headers.get_all("X-Expected-SHA256", [])
            if (len(references) > 1 or references and
                    (is_analysis or not re.fullmatch(r"[0-9a-f]{64}", references[0]))):
                self.message(400, {"message": "Expected one 64-character hexadecimal SHA-256."})
                return
            budget = analysis_budget if is_analysis else file_budget
            retry_after = budget.take()
            if retry_after:
                self.message(429, {"message": "Too many requests. Try again shortly."},
                             retry_after=retry_after)
                return
            try:
                data = self.read_body(length)
            except OSError:
                self.message(408, {"message": "Request timed out."})
                return
            if len(data) != length:
                self.message(400, {"message": "Incomplete request body."})
                return
            if is_analysis:
                self.analyze_request(data)
            else:
                reference = references[0] if references else None
                try:
                    if self.path == "/api/pdf":
                        pdf = render_pdf(data, reference)
                    else:
                        digest = verify_evidence(data, reference)
                except (ValueError, ArithmeticError, RecursionError):
                    self.message(422, {"message": "Verification failed. Check the canonical JSON and SHA-256."})
                except Exception:
                    self.message(500, {"message": "Evidence processing could not be completed."})
                else:
                    if self.path == "/api/pdf":
                        self.send_data(200, pdf, "application/pdf", attachment="lexchain-evidence.pdf")
                    else:
                        self.message(200, {"sha256": digest})

        def analyze_request(self, data):
            try:
                payload = read_json(data)
                if not isinstance(payload, dict) or payload.keys() - {"signature", "accept_terms", "terms_version"}:
                    raise ValueError
                signature = payload["signature"]
                if not valid_signature(signature):
                    raise ValueError
            except (ValueError, TypeError, KeyError, RecursionError):
                self.message(400, {"message": "Enter a valid base58 Solana transaction signature."})
                return
            if payload.get("accept_terms") is not True or payload.get("terms_version") != TERMS_VERSION:
                self.message(403, {
                    "message": "Reload the page and accept the current Terms of Use before analyzing.",
                    "terms_version": TERMS_VERSION,
                })
                return
            if not analysis_slots.acquire(blocking=False):
                self.message(503, {"message": "Analysis is busy. Try again shortly."}, retry_after=1)
                return
            try:
                report = analyze(signature)
            except PoolSelectionRequired as exc:
                reports = [read_json(report) for report in exc.reports]
                response = {
                    "scope": "pool_leg",
                    "message": "Multiple pool legs were corroborated. Select a pool to inspect its movements.",
                }
                if public_exports:
                    response["pools"] = reports
                    response["downloads"] = {
                        report["evidencia"]["fatos_on_chain"]["pool"]: data.decode("utf-8")
                        for report, data in zip(reports, exc.reports)
                    }
                else:
                    response["pools"] = [analysis_view(report) for report in reports]
                self.message(409, response)
            except Unavailable as exc:
                self.message(404, {"message": str(exc)})
            except ProviderBusy as exc:
                self.message(503, {"message": "CoinGecko is busy. Try again shortly."},
                             retry_after=exc.retry_after)
            except providers.ProviderTimeout:
                self.message(504, {"message": "A data provider timed out. Try again."})
            except (engine.ProbeError, RecursionError, *engine.FORMAT_ERRORS):
                self.message(502, {"message": "A data provider or its server configuration is unavailable."})
            except Exception:
                self.message(500, {"message": "Analysis could not be completed."})
            else:
                if public_exports:
                    self.send_data(200, report)
                else:
                    self.message(200, analysis_view(read_json(report)))
            finally:
                analysis_slots.release()

    return Handler


class WebServer(ThreadingHTTPServer):
    def __init__(self, *args):
        self.connection_slots = BoundedSemaphore(16)
        super().__init__(*args)

    def verify_request(self, request, client_address):
        return self.connection_slots.acquire(blocking=False)

    def process_request(self, request, client_address):
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.connection_slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.connection_slots.release()

    def handle_error(self, request, client_address):
        # BaseHTTPRequestHandler já descarta timeouts. A borda monitora os status HTTP.
        # O traceback padrão pode incluir detalhes do provedor ou dados da requisição.
        pass


def build_server(host, port, analyze=None, *, coingecko_rpm=120, public_exports=False):
    if coingecko_rpm < 1:
        raise ValueError("CoinGecko requests per minute must be positive")
    if analyze is None:
        coingecko_budget = RequestBudget(coingecko_rpm)

        def analyze(signature):
            return live_analysis(signature, coingecko_budget=coingecko_budget)
    return WebServer((host, port), request_handler(analyze, public_exports=public_exports))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int)
    parser.add_argument("--coingecko-rpm", type=int)
    args = parser.parse_args()
    try:
        port = args.port if args.port is not None else int(os.environ.get("PORT", "8000"))
    except ValueError:
        parser.error("PORT precisa ser um inteiro")
    try:
        rpm = (args.coingecko_rpm if args.coingecko_rpm is not None
               else int(os.environ.get("COINGECKO_RPM", "120")))
    except ValueError:
        parser.error("COINGECKO_RPM precisa ser um inteiro")
    public_exports = os.environ.get("PUBLIC_COINGECKO_EXPORTS", "false")
    if public_exports not in ("false", "true"):
        parser.error("PUBLIC_COINGECKO_EXPORTS precisa ser true ou false")
    behind_render = os.environ.get("RENDER") == "true"
    if not 0 <= port <= 65535 or (behind_render and port == 0):
        parser.error("porta fora do intervalo permitido")
    if rpm < 1:
        parser.error("COINGECKO_RPM precisa ser positivo")
    if behind_render:
        try:
            provider_settings()
        except ProviderError:
            parser.error("revise COINGECKO_PRO_API_KEY e SOLANA_RPC_URL (HTTPS)")
    with build_server(args.host, port, coingecko_rpm=rpm, public_exports=public_exports == "true") as server:
        print(f"LexChain · http://{args.host}:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
