"""Correlaciona uma assinatura finalizada da Solana com trades e OHLCV da CoinGecko."""

from datetime import datetime, timezone
from decimal import Decimal, DecimalException, Inexact, InvalidOperation, localcontext
import re

USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
HOUR = 3600
SIGNATURE = re.compile(r"[1-9A-HJ-NP-Za-km-z]{64,88}")
ADDRESS = re.compile(r"[1-9A-HJ-NP-Za-km-z]{32,44}")
TX_CONFIG = {"encoding": "jsonParsed", "commitment": "finalized",
             "maxSupportedTransactionVersion": 1}
MAX_SPL_AMOUNT = 2**64 - 1
FORMAT_ERRORS = (ValueError, TypeError, KeyError, IndexError, AttributeError,
                 DecimalException, OverflowError, OSError)


class ProbeError(Exception):
    """Erro com mensagem sanitizada."""


def token_deltas(meta, mint):
    before, after = meta.get("preTokenBalances"), meta.get("postTokenBalances")
    if before is None or after is None:
        raise ProbeError("RPC sem saldos SPL")
    sides = []
    decimals = set()
    for rows in (before, after):
        amounts = {}
        for row in rows:
            idx = row["accountIndex"]
            if type(idx) is not int or idx < 0 or idx in amounts:
                raise ProbeError("índice SPL inválido ou ambíguo")
            amounts[idx] = (row["mint"], row["uiTokenAmount"])
        sides.append(amounts)
    pre, post = sides
    for idx in pre.keys() & post.keys():
        if pre[idx][0] != post[idx][0] and mint in (pre[idx][0], post[idx][0]):
            raise ProbeError("mint SPL divergente no mesmo índice")
    relevant = []
    for side in sides:
        balances = {}
        for idx, (address, amount) in side.items():
            if address != mint:
                continue
            precision, raw = amount["decimals"], amount["amount"]
            if (type(precision) is not int or not 0 <= precision <= 255
                    or not isinstance(raw, str) or not re.fullmatch(r"[0-9]{1,20}", raw)
                    or int(raw) > MAX_SPL_AMOUNT):
                raise ProbeError("saldo SPL inválido")
            decimals.add(precision)
            balances[idx] = int(raw)
        relevant.append(balances)
    if len(decimals) != 1:
        raise ProbeError("mint ausente nos saldos ou decimals divergentes no RPC")
    pre, post = relevant
    return decimals.pop(), {idx: post.get(idx, 0) - pre.get(idx, 0)
                            for idx in pre.keys() | post.keys()}


def correlate(tx, trade, pool, mint, decimals, quote_mint=USDC, quote_decimals=6):
    signature = trade["tx_hash"]
    event = datetime.fromisoformat(trade["block_timestamp"].replace("Z", "+00:00"))
    meta = tx["meta"]
    message = tx["transaction"]["message"]
    if (meta["err"] is not None or signature != tx["transaction"]["signatures"][0]
            or pool not in {row["pubkey"] for row in message["accountKeys"]}
            or event.tzinfo is None
            or event != datetime.fromtimestamp(tx["blockTime"], timezone.utc)):
        raise ProbeError("assinatura, pool, status ou timestamp divergente")
    pair = {trade["from_token_address"], trade["to_token_address"]}
    if pair != {mint, quote_mint} or trade.get("is_anomalous"):
        raise ProbeError("trade anômalo ou par divergente")
    evidence = []
    for side in ("from", "to"):
        address = trade[f"{side}_token_address"]
        amount = trade[f"{side}_token_amount"]
        if type(amount) not in (Decimal, str, int):
            raise ProbeError("quantidade inválida")
        try:
            units = Decimal(amount)
        except InvalidOperation:
            raise ProbeError("quantidade inválida") from None
        precision, deltas = token_deltas(meta, address)
        if not units.is_finite() or units <= 0 or not -precision <= units.adjusted() <= 19 - precision:
            raise ProbeError("quantidade inválida ou arredondada")
        # Um saldo SPL cabe em 20 dígitos. Qualquer perda de precisão invalida o trade.
        try:
            with localcontext() as ctx:
                ctx.prec = 20
                ctx.traps[Inexact] = True
                raw = units.scaleb(precision).to_integral_exact()
        except Inexact:
            raise ProbeError("quantidade inválida ou arredondada") from None
        if raw > MAX_SPL_AMOUNT:
            raise ProbeError("quantidade excede o limite SPL")
        if precision != (decimals if address == mint else quote_decimals):
            raise ProbeError("decimals divergentes entre RPC e referência")
        # Um delta positivo corresponde ao token que a pool recebe no swap.
        expected = int(raw) if side == "from" else -int(raw)
        matches = sorted(idx for idx, delta in deltas.items() if delta == expected)
        if not matches:
            raise ProbeError(f"delta SPL incompatível ({side})")
        evidence.append({"mint": address, "lado_trade": side, "quantidade": units,
                         "decimals": precision, "delta_bruto": expected,
                         "indices_correspondentes": matches, "conta_ambigua": len(matches) > 1})
    return evidence


def candles(payload):
    return payload["data"]["attributes"]["ohlcv_list"]


def candle_stats(rows):
    starts = [row[0] for row in rows]
    if any(type(start) is not int or start < 0 for start in starts):
        raise ProbeError("início de candle inválido")
    return {"n": len(starts), "primeiro_inicio": min(starts, default=None),
            "ultimo_inicio": max(starts, default=None)}


def preceding_candle(rows, timestamp):
    # Estrito no limite: encerra antes do segundo do evento.
    eligible = [row for row in rows
                if timestamp - 24 * HOUR <= row[0] + HOUR < timestamp
                and row[4] > 0 and row[5] > 0]
    return max(eligible, key=lambda row: row[0], default=None)


def token_decimals(cg, mint):
    token = cg(f"/tokens/{mint}")["data"]["attributes"]
    decimals = token["decimals"]
    if token["address"] != mint or type(decimals) is not int or not 0 <= decimals <= 255:
        raise ProbeError("metadados do mint divergentes na CoinGecko")
    return decimals


def load_market(cg, pool, mint, quote_mint):
    decimals = token_decimals(cg, mint)
    market = cg(f"/pools/{pool}")["data"]
    pair = {market["relationships"][f"{side}_token"]["data"]["id"]
            for side in ("base", "quote")}
    if market["attributes"]["address"] != pool or pair != {
        f"solana_{mint}", f"solana_{quote_mint}"
    }:
        raise ProbeError("mint ou pool divergente na CoinGecko")
    quote_decimals = 6 if quote_mint == USDC else token_decimals(cg, quote_mint)
    return decimals, quote_decimals, market["attributes"]


def group_trades(rows):
    if not isinstance(rows, list):
        raise ProbeError("lista de trades inválida")
    trades = {}
    for row in rows:
        trade = row["attributes"]
        signature = trade["tx_hash"]
        if isinstance(signature, str) and SIGNATURE.fullmatch(signature):
            trades.setdefault(signature, []).append(trade)
    return trades


def fetch_transaction(rpc, signature):
    tx = rpc("getTransaction", signature, TX_CONFIG.copy())
    if tx is None:
        raise ProbeError("RPC sem histórico para a assinatura")
    version = tx.get("version")
    if "version" in tx and not (version == "legacy" or type(version) is int and version in (0, 1)):
        raise ProbeError("versão de transação RPC não suportada")
    timestamp = tx.get("blockTime")
    if timestamp is None:
        raise ProbeError("RPC sem timestamp para a assinatura")
    if (type(timestamp) is not int or timestamp <= 0
            or type(tx.get("slot")) is not int or tx["slot"] <= 0):
        raise ProbeError("slot ou timestamp inválido no RPC")
    if tx.get("meta") is None:
        raise ProbeError("RPC sem metadados para a assinatura")
    return tx


def historical_quote(cg, path, pool, mint, quote_mint, timestamp, quantity):
    cutoff = ((timestamp - 1) // HOUR) * HOUR - 1
    result = {
        "preco_historico_usd": None, "estimativa_usd": None,
        "proveniencia": {"provedor": "CoinGecko Pro", "endpoint": path, "pool": pool,
                         "mint": mint, "moeda": "USD", "intervalo_s": HOUR,
                         "before_timestamp": cutoff, "idade_maxima_s": 24 * HOUR},
    }
    try:
        chart = cg(path, token=mint, currency="usd", include_empty_intervals="false",
                   before_timestamp=cutoff, limit=48)
        chart_mints = {chart["meta"][side]["address"] for side in ("base", "quote")}
        if chart_mints != {mint, quote_mint}:
            raise ProbeError("mints do gráfico divergem da pool")
        rows = candles(chart)
        eligible = {}
        for row in rows:
            if (len(row) != 6 or type(row[0]) is not int or row[0] < 0 or row[0] % HOUR
                    or any(type(value) not in (Decimal, int) or not Decimal(value).is_finite()
                           for value in row[1:])):
                raise ProbeError("candle com formato inválido")
            if preceding_candle((row,), timestamp) is not None:
                start = row[0]
                if start in eligible and eligible[start] != row:
                    return dict(result, cotacao_status="ambigua",
                                cotacao_erro="candles conflitantes no mesmo intervalo")
                eligible[start] = row
        result["cobertura_horaria"] = {
            **candle_stats(rows), "intervalos_sem_candle_elegivel": 24 - len(eligible),
        }
        if not eligible:
            return dict(result, cotacao_status="sem_candle",
                        cotacao_erro="sem candle negociado encerrado nas 24 h anteriores")
        selected = eligible[max(eligible)]
        price = Decimal(selected[4])
        with localcontext() as ctx:
            ctx.prec = len(quantity.as_tuple().digits) + len(price.as_tuple().digits)
            estimate = quantity * price
        return dict(result, cotacao_status="estimada", candle_ohlcv=selected,
                    candle_fim=selected[0] + HOUR, defasagem_s=timestamp - selected[0] - HOUR,
                    preco_historico_usd=price, estimativa_usd=estimate)
    except ProbeError as exc:
        return dict(result, cotacao_status="indisponivel", cotacao_erro=str(exc))
    except FORMAT_ERRORS:
        return dict(result, cotacao_status="indisponivel",
                    cotacao_erro="formato de resposta OHLCV inesperado")


def analyze_signature(signature, *, pool, mint, cg, rpc, quote_mint=USDC,
                      market=None, trades=None):
    """Analisa swap da mainnet com clientes CoinGecko Pro e RPC já validados.

    Falhas na correlação geram ProbeError. Falhas de cotação preservam os dados
    correlacionados e retornam cotacao_status e cotacao_erro.
    A sonda pode reaproveitar load_market e trades da mesma pool na descoberta.
    """
    try:
        if not SIGNATURE.fullmatch(signature):
            raise ProbeError("assinatura inválida")
        if mint == quote_mint or not all(ADDRESS.fullmatch(v) for v in (pool, mint, quote_mint)):
            raise ProbeError("pool ou mints inválidos")
        decimals, quote_decimals, _ = (
            load_market(cg, pool, mint, quote_mint) if market is None else market
        )
        tx = fetch_transaction(rpc, signature)
        timestamp = tx["blockTime"]
        pool_path = f"/pools/{pool}"
        trade_path = f"{pool_path}/trades"
        if trades is None:
            trade_path += "/range"
            response = cg(trade_path, **{"from": timestamp - 1, "to": timestamp + 1})
            trades = group_trades(response["data"]).get(signature, [])
        if not trades:
            raise ProbeError("CoinGecko sem trade para a assinatura na pool")
        if len(trades) != 1:
            raise ProbeError("trade ambíguo para a assinatura na pool")
        trade = trades[0]
        if trade["tx_hash"] != signature:
            raise ProbeError("trade retornou assinatura divergente")
        amounts = correlate(tx, trade, pool, mint, decimals, quote_mint, quote_decimals)
        quantity = next(item["quantidade"] for item in amounts if item["mint"] == mint)
        quote = historical_quote(cg, f"{pool_path}/ohlcv/hour", pool,
                                 mint, quote_mint, timestamp, quantity)
        quote_source = quote.pop("proveniencia")
        return dict(quote, rede="solana", assinatura=signature, pool=pool, mint=mint,
                    mint_contraparte=quote_mint, slot=tx["slot"], block_time=timestamp,
                    timestamp_utc=datetime.fromtimestamp(timestamp, timezone.utc).isoformat(),
                    versao_transacao=tx.get("version"), quantidades=amounts,
                    proveniencia={
                        "transacao": {"provedor": "Solana RPC", "metodo": "getTransaction",
                                      "opcoes": TX_CONFIG.copy()},
                        "trade": {"provedor": "CoinGecko Pro", "endpoint": trade_path},
                        "cotacao": quote_source,
                    })
    except FORMAT_ERRORS:
        raise ProbeError("formato de resposta inesperado na correlação") from None


