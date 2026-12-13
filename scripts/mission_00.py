#!/usr/bin/env python3
"""Sonda somente leitura para CoinGecko Pro e Solana mainnet."""

import argparse
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
import http.client
import json
import os
from pathlib import Path
import re
import socket
import stat
import sys
from math import ceil
from time import monotonic
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

if __package__:
    from . import signature_analysis as analysis
else:
    import signature_analysis as analysis

# Mantém os auxiliares acessíveis aos consumidores e testes da sonda.
ProbeError = analysis.ProbeError
HOUR, USDC, SIGNATURE = analysis.HOUR, analysis.USDC, analysis.SIGNATURE
correlate, preceding_candle = analysis.correlate, analysis.preceding_candle

MAINNET = "5eykt4UsFv8P8NJdTREpY1vzqKqZKvdpKuc147dw2N9d"
CG = "https://pro-api.coingecko.com/api/v3"
CASES = {
    "conhecido": (
        "So11111111111111111111111111111111111111112",
        "58oQChx4yWmvKdwLLZzBi4ChoCc2fqCUWBkwMihLYQo2",
    ),
    "long-tail": (
        "7xKXtg2CW87d97TXJSDpbD5jBkheTqA83TZRuJosgAsU",
        "9vqYJjDUFecLL2xPUC4Rc7hyCtZ6iJ4mDiVZX7aFXoAe",
    ),
    "iliquido": (
        "AGFEad2et2ZJif9jaGpdMixQqvW5i81aBdvKe7PHNfz3",
        "4C2Mz1bVqe42QDDTyJ4HFCFFGsH5YDzo91Cen5w5NGun",
    ),
}
DAY = 86400


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


HTTP = build_opener(ProxyHandler({}), NoRedirect())
MAX_CONFIG_BYTES = 16 * 1024
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
PROVIDER_TIMEOUT = 5


class ProviderHTTPError(ProbeError):
    def __init__(self, status, retry_after):
        super().__init__(f"HTTP {status}")
        self.status = status
        self.retry_after = retry_after


class ProviderTimeout(ProbeError):
    """O provedor excedeu o tempo disponível."""


def _private_env(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return ""
    with os.fdopen(fd, "rb") as source:
        mode = os.fstat(source.fileno()).st_mode
        if not stat.S_ISREG(mode) or stat.S_IMODE(mode) != 0o600:
            raise ProbeError(".env.local precisa ser arquivo regular privado (chmod 600)")
        data = source.read(MAX_CONFIG_BYTES + 1)
    if len(data) > MAX_CONFIG_BYTES:
        raise ProbeError(".env.local excede o tamanho permitido")
    return data.decode("utf-8")


def config():
    allowed = ("COINGECKO_PRO_API_KEY", "COINGECKO_API_KEY", "CG_PRO_API_KEY",
               "COINGECKO_BASE_URL", "SOLANA_RPC_URL")
    path = Path(__file__).resolve().parents[1] / ".env.local"
    values = {}
    try:
        content = _private_env(path)
    except (OSError, UnicodeError):
        raise ProbeError("arquivo de configuração inacessível ou inválido") from None
    for line in content.splitlines():
        match = re.fullmatch(r"\s*(?:export\s+)?(\w+)\s*=\s*(.*?)\s*", line)
        if match and match[1] in allowed:
            values[match[1]] = match[2].strip("'\x22")
    values.update({key: os.environ[key] for key in allowed if key in os.environ})
    return values


def _invalid_constant(_value):
    raise ValueError("constante JSON inválida")


def _retry_delay(value):
    if re.fullmatch(r"[0-9]{1,5}", value):
        return max(1, int(value))
    try:
        until = parsedate_to_datetime(value)
        if until.tzinfo is not None:
            return max(1, ceil((until - datetime.now(timezone.utc)).total_seconds()))
    except (ValueError, OverflowError):
        pass
    return 60


def request(url, *, body=None, api_key=None, deadline=None):
    headers = {"Accept": "application/json", "User-Agent": "LexChain"}
    if api_key is not None:
        if not url.startswith(CG + "/") or not re.fullmatch(r"[!-~]{1,256}", api_key):
            raise ProbeError("configuração CoinGecko inválida")
        headers["x-cg-pro-api-key"] = api_key
    if body is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(body).encode()
    now = monotonic()
    deadline = min(now + PROVIDER_TIMEOUT, deadline) if deadline is not None else now + PROVIDER_TIMEOUT
    if deadline <= now:
        raise ProviderTimeout("tempo limite do provedor excedido")
    try:
        with HTTP.open(Request(url, data=body, headers=headers), timeout=deadline - now) as response:
            length = response.getheader("Content-Length")
            if length is not None and (not re.fullmatch(r"[0-9]{1,10}", length)
                                       or int(length) > MAX_RESPONSE_BYTES):
                raise ProbeError("tamanho da resposta do provedor inválido")
            data = bytearray()
            while monotonic() < deadline:
                chunk = response.read1(min(65536, MAX_RESPONSE_BYTES + 1 - len(data)))
                if monotonic() >= deadline:
                    break
                if not chunk:
                    if length is not None and len(data) != int(length):
                        raise ProbeError("resposta do provedor incompleta")
                    result = json.loads(data, parse_float=Decimal, parse_constant=_invalid_constant)
                    if monotonic() >= deadline:
                        break
                    return result
                data.extend(chunk)
                if len(data) > MAX_RESPONSE_BYTES:
                    raise ProbeError("resposta do provedor excede o tamanho permitido")
            raise ProviderTimeout("tempo limite do provedor excedido")
    except HTTPError as exc:
        retry_after = exc.headers.get("Retry-After", "") if exc.headers else ""
        exc.close()
        raise ProviderHTTPError(exc.code, _retry_delay(retry_after)) from None
    except URLError as exc:
        reason = exc.reason
        if isinstance(reason, socket.gaierror):
            raise ProbeError(f"falha DNS ({reason.errno})") from None
        if isinstance(reason, TimeoutError):
            raise ProviderTimeout("tempo limite do provedor excedido") from None
        raise ProbeError("falha de conexão") from None
    except TimeoutError:
        raise ProviderTimeout("tempo limite do provedor excedido") from None
    except (OSError, http.client.HTTPException):
        raise ProbeError("falha de conexão") from None
    except (ValueError, UnicodeError, RecursionError, InvalidOperation):
        raise ProbeError("resposta sem JSON válido") from None


def rpc_call(url, method, *params, deadline=None):
    data = request(url, body={"jsonrpc": "2.0", "id": 1,
                             "method": method, "params": params}, deadline=deadline)
    if not isinstance(data, dict):
        raise ProbeError("resposta JSON-RPC inválida")
    if "error" in data:
        error = data["error"]
        code = error.get("code") if isinstance(error, dict) else None
        label = str(code) if type(code) is int and -(2**31) <= code < 2**31 else "sem código numérico"
        raise ProbeError(f"erro JSON-RPC: {label}")
    if "result" not in data:
        raise ProbeError("erro JSON-RPC: sem resultado")
    return data["result"]


def inspect_case(name, cg, rpc, report, signature=None):
    mint, pool = CASES[name]
    token_path = f"/tokens/{mint}"
    pool_path = f"/pools/{pool}"
    metadata = analysis.load_market(cg, pool, mint, USDC)
    decimals, _, market = metadata
    reserve = market.get("reserve_in_usd")
    created_at = market.get("pool_created_at")
    report["metadados"] = {"decimals": decimals, "liquidez_usd_atual": None, "pool_criada_em": None}
    if type(reserve) in (str, Decimal, int):
        try:
            liquidity = Decimal(reserve)
            if liquidity.is_finite() and liquidity >= 0:
                report["metadados"]["liquidez_usd_atual"] = liquidity
        except InvalidOperation:
            pass
    if isinstance(created_at, str):
        try:
            event = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
            if event.tzinfo is not None:
                report["metadados"]["pool_criada_em"] = event.astimezone(timezone.utc).isoformat()
        except ValueError:
            pass
    if name == "iliquido":
        report["include_inactive_source"] = {}
        for flag in ("false", "true"):
            try:
                result = cg(f"{token_path}/ohlcv/day", limit=2, include_inactive_source=flag,
                            include_empty_intervals="false")
                report["include_inactive_source"][flag] = analysis.candle_stats(analysis.candles(result))
            except ProbeError as exc:
                report["include_inactive_source"][flag] = {"erro": str(exc)}
    # Âncora separada para observar alcance histórico. Não entra na avaliação da transação.
    cutoff = (int(datetime.now(timezone.utc).timestamp()) // DAY - 180) * DAY - 1
    report["sonda_180_dias"] = {"before_timestamp": cutoff}
    try:
        history = cg(f"{pool_path}/ohlcv/day", token=mint, currency="usd",
                     before_timestamp=cutoff, limit=7, include_empty_intervals="false")
        report["sonda_180_dias"].update(analysis.candle_stats(analysis.candles(history)))
    except ProbeError as exc:
        report["sonda_180_dias"]["erro"] = str(exc)


    if rpc is None:
        raise ProbeError("correlação indisponível sem RPC mainnet validado")

    report["tentativas"] = []
    if signature:
        candidates = (signature,)
        trades = None
    else:
        rows = cg(f"{pool_path}/trades")["data"]
        report["trades_retornados"] = len(rows)
        trades = analysis.group_trades(rows)
        candidates = list(trades)[:4]

    for candidate in candidates:
        attempt = {"assinatura": candidate}
        report["tentativas"].append(attempt)
        try:
            attempt.update(analysis.analyze_signature(
                candidate, pool=pool, mint=mint, cg=cg, rpc=rpc, market=metadata,
                trades=trades[candidate] if trades is not None else None,
            ))
            if attempt["cotacao_status"] == "estimada":
                report["correlacionado"] = True
                report["assinatura_correlacionada"] = candidate
                break
            attempt["erro"] = attempt["cotacao_erro"]
        except ProbeError as exc:
            attempt["erro"] = str(exc)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=CASES)
    parser.add_argument("--signature", help="reconsulta uma assinatura pública com --case")
    args = parser.parse_args()
    if args.signature and (not args.case or not SIGNATURE.fullmatch(args.signature)):
        parser.error("--signature exige --case e uma assinatura Solana válida")

    report = {"executado_utc": datetime.now(timezone.utc).isoformat(),
              "provedores": {}, "casos": {}}
    try:
        settings = config()
    except (OSError, UnicodeError, ProbeError):
        print(json.dumps({"erro": "arquivo de configuração inacessível ou sem modo privado",
                          "decisao": "NO-GO"}, ensure_ascii=False))
        return 2

    key = next((settings[k] for k in ("COINGECKO_PRO_API_KEY", "COINGECKO_API_KEY",
                                      "CG_PRO_API_KEY") if settings.get(k)), None)
    base = settings.get("COINGECKO_BASE_URL", CG).rstrip("/")
    cg = None
    if base != CG:
        report["provedores"]["coingecko_pro"] = "base diferente do endpoint oficial esperado"
    elif not key:
        report["provedores"]["coingecko_pro"] = "chave ausente"
    else:
        try:
            request(CG + "/ping", api_key=key)
            report["provedores"]["coingecko_pro"] = "ping OK"
            def cg(path, **params):
                query = "?" + urlencode(params) if params else ""
                return request(CG + "/onchain/networks/solana" + path + query, api_key=key)
        except ProbeError as exc:
            report["provedores"]["coingecko_pro"] = str(exc)

    rpc = None
    try:
        url = settings.get("SOLANA_RPC_URL", "")
        if urlsplit(url).scheme != "https" or not urlsplit(url).hostname:
            raise ProbeError("endpoint HTTPS ausente ou inválido")
        if rpc_call(url, "getGenesisHash") != MAINNET:
            raise ProbeError("genesis hash diferente de Solana mainnet")
        slot = rpc_call(url, "getSlot", {"commitment": "finalized"})
        if type(slot) is not int or slot <= 0:
            raise ProbeError("slot finalizado inválido")
        report["provedores"]["solana_rpc"] = {"mainnet": True, "slot_finalizado": slot}
        def rpc(method, *params):
            return rpc_call(url, method, *params)
    except ProbeError as exc:
        report["provedores"]["solana_rpc"] = str(exc)
    except (ValueError, TypeError, KeyError):
        report["provedores"]["solana_rpc"] = "configuração ou formato RPC inválido"

    cases = (args.case,) if args.case else CASES
    for name in cases:
        mint, pool = CASES[name]
        result = {"mint": mint, "pool": pool, "correlacionado": False}
        report["casos"][name] = result
        try:
            if cg is None:
                raise ProbeError("CoinGecko Pro indisponível")
            inspect_case(name, cg, rpc, result, args.signature)
        except ProbeError as exc:
            result["erro"] = str(exc)
        except analysis.FORMAT_ERRORS:
            result["erro"] = "formato de resposta inesperado"

    count = len({case["assinatura_correlacionada"] for case in report["casos"].values()
                 if case["correlacionado"]})
    report["correlacoes"] = count
    report["decisao"] = ("GO" if count >= 2 else "NO-GO") if not args.case else "execução parcial"
    print(json.dumps(report, default=str, ensure_ascii=False, indent=2))
    return (0 if count >= (1 if args.case else 2) else 2)


if __name__ == "__main__":
    sys.exit(main())
