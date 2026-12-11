"""Servidor local do MVP LexChain, somente com a biblioteca padrão."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
from threading import BoundedSemaphore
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
    "/style.css": ("style.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
}
MAX_CANDIDATES = 24
MAX_EVIDENCE = 64 * 1024


class Unavailable(Exception):
    """A análise não dispõe de evidência suficiente."""


class PoolSelectionRequired(Exception):
    """Mais de uma perna corroborada, sem sobreposição de cofres."""

    def __init__(self, reports):
        self.reports = reports


class ProviderError(engine.ProbeError):
    """Falha externa distinta de uma correlação sem evidência."""


def live_analysis(signature):
    settings = providers.config()
    key = next((settings[name] for name in ("COINGECKO_PRO_API_KEY", "COINGECKO_API_KEY",
                                           "CG_PRO_API_KEY") if settings.get(name)), None)
    url = settings.get("SOLANA_RPC_URL", "")
    endpoint = urlsplit(url)
    if (not key or settings.get("COINGECKO_BASE_URL", providers.CG).rstrip("/") != providers.CG
            or endpoint.scheme != "https" or not endpoint.hostname):
        raise ProviderError("Invalid provider configuration")

    def cg(path, **params):
        query = "?" + urlencode(params) if params else ""
        return providers.request(providers.CG + "/onchain/networks/solana" + path + query,
                                 api_key=key)

    def rpc(method, *params):
        return providers.rpc_call(url, method, *params)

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

    def lookup(path, **params):
        try:
            return cg(path, **params)
        except engine.ProbeError as exc:
            raise ProviderError(str(exc)) from None

    markets = {}
    for pool in candidates:
        try:
            market = lookup(f"/pools/{pool}")["data"]
        except ProviderError as exc:
            if str(exc) == "HTTP 404":
                continue
            raise
        if market["attributes"]["address"] != pool:
            raise ProviderError("Pool metadata address mismatch")
        markets[pool] = market

    known_pools = set(markets)
    results = []
    used_indices = set()
    for pool, market in markets.items():
        token_ids = [market["relationships"][f"{side}_token"]["data"]["id"]
                     for side in ("base", "quote")]
        if not all(token_id.startswith("solana_") for token_id in token_ids):
            continue
        mint, counter = (token_id.removeprefix("solana_") for token_id in token_ids)
        if (mint == counter or not {mint, counter} <= mints
                or not all(engine.ADDRESS.fullmatch(address) for address in (mint, counter))):
            continue
        if mint == engine.USDC:
            mint, counter = counter, mint
        try:
            metadata = engine.load_market(lookup, pool, mint, counter, market=market)
            match = engine.analyze_signature(signature, pool=pool, mint=mint, quote_mint=counter,
                                             cg=lookup, rpc=fetched_transaction, market=metadata,
                                             known_pools=known_pools)
        except ProviderError:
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
    if len(reports) > 1:
        raise PoolSelectionRequired(reports)
    return reports[0]


def request_handler(analyze):
    analysis_slots = BoundedSemaphore(2)

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(10)
            super().setup()

        def log_message(self, *_args):
            pass

        def send_data(self, status, data, mime="application/json", *, attachment=None):
            self.send_response(status)
            if attachment:
                self.send_header("Content-Disposition", f'attachment; filename="{attachment}"')
            self.send_header("Content-Type", mime if mime == "application/pdf"
                             else mime + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; style-src 'self'; script-src 'self'; "
                             "connect-src 'self'; form-action 'none'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(data)

        def message(self, status, value):
            self.send_data(status, json.dumps(value).encode())

        def do_GET(self):
            asset = ASSETS.get(self.path)
            if asset is None:
                self.message(404, {"message": "Page unavailable."})
                return
            name, mime = asset
            self.send_data(200, (WEB / name).read_bytes(), mime)

        def do_POST(self):
            if self.path not in ("/api/analyze", "/api/verify", "/api/pdf"):
                self.message(404, {"message": "Endpoint unavailable."})
                return
            if (self.headers.get_content_type() != "application/json"
                    or self.headers.get("Transfer-Encoding")):
                self.message(415, {"message": "Expected an application/json request."})
                return
            limit = 512 if self.path == "/api/analyze" else MAX_EVIDENCE
            length = self.headers.get("Content-Length", "")
            if not re.fullmatch(r"[0-9]{1,6}", length) or not 0 < int(length) <= limit:
                self.message(413, {"message": "Request is empty or exceeds the size limit."})
                return
            try:
                data = self.rfile.read(int(length))
            except OSError:
                self.message(408, {"message": "Request timed out."})
                return
            if self.path == "/api/analyze":
                self.analyze_request(data)
            else:
                reference = self.headers.get("X-Expected-SHA256")
                try:
                    if self.path == "/api/pdf":
                        pdf = render_pdf(data, reference)
                    else:
                        digest = verify_evidence(data, reference)
                except (ValueError, ArithmeticError, RecursionError):
                    self.message(422, {"message": "Verification failed. Check the canonical JSON and SHA-256."})
                else:
                    if self.path == "/api/pdf":
                        self.send_data(200, pdf, "application/pdf", attachment="lexchain-evidence.pdf")
                    else:
                        self.message(200, {"sha256": digest})

        def analyze_request(self, data):
            try:
                signature = read_json(data)["signature"]
                if not isinstance(signature, str) or not engine.SIGNATURE.fullmatch(signature):
                    raise ValueError
            except (ValueError, TypeError, KeyError, RecursionError):
                self.message(400, {"message": "Enter a valid base58 Solana transaction signature."})
                return
            if not analysis_slots.acquire(blocking=False):
                self.message(503, {"message": "Analysis is busy. Try again shortly."})
                return
            try:
                report = analyze(signature)
            except PoolSelectionRequired as exc:
                reports = [read_json(report) for report in exc.reports]
                self.message(409, {
                    "scope": "pool_leg",
                    "message": "Multiple pool legs were corroborated. Select a pool to inspect its movements.",
                    "pools": reports,
                    "downloads": {
                        report["evidencia"]["fatos_on_chain"]["pool"]: data.decode("utf-8")
                        for report, data in zip(reports, exc.reports)
                    },
                })
            except Unavailable as exc:
                self.message(404, {"message": str(exc)})
            except (engine.ProbeError, *engine.FORMAT_ERRORS):
                self.message(502, {"message": "A data provider or its server configuration is unavailable."})
            else:
                self.send_data(200, report)
            finally:
                analysis_slots.release()

    return Handler


def build_server(host, port, analyze=live_analysis):
    return ThreadingHTTPServer((host, port), request_handler(analyze))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    with build_server("127.0.0.1", args.port) as server:
        print(f"LexChain · http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
