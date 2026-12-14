"""Verifica evidências LexChain v1 e v2 offline usando somente a biblioteca padrão."""

import argparse
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import hmac
import json
from pathlib import Path
import re
import sys

SCHEMA_PATH = Path(__file__).resolve().parents[1] / "schemas" / "evidence-v1.schema.json"
COINGECKO_ATTRIBUTION = {"texto": "Powered by CoinGecko API", "url": "https://www.coingecko.com/en/api"}
JSON_TYPES = {dict: "object", list: "array", str: "string", int: "integer", type(None): "null"}


def canonical_json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("chave JSON duplicada")
        result[key] = value
    return result


def _reject_constant(_value):
    raise ValueError("constante JSON inválida")


def read_json(data, **options):
    return json.loads(data.decode("utf-8"), object_pairs_hook=_unique_object,
                      parse_constant=_reject_constant, **options)


def _decimal(value):
    try:
        return Decimal(value)
    except InvalidOperation:
        raise ValueError("decimal fora do intervalo suportado") from None


def _validate(value, rule, path, legacy_schema):
    """Aplica as regras dos schemas locais, com referências apenas ao v1."""
    if "$ref" in rule:
        name, pointer = rule["$ref"].split("#/", 1)
        if name != SCHEMA_PATH.name:
            raise ValueError("referência de schema local inválida")
        rule = legacy_schema
        for key in pointer.split("/"):
            rule = rule[key]
    if "enum" in rule:
        if not any(type(value) is type(item) and value == item for item in rule["enum"]):
            raise ValueError(f"{path}: valor fora do schema")
        return

    expected = rule["type"]
    types = [expected] if isinstance(expected, str) else expected
    if JSON_TYPES.get(type(value)) not in types:
        raise ValueError(f"{path}: tipo inválido")
    if value is None:
        return
    if isinstance(value, dict):
        properties = rule["properties"]
        for key in rule["required"]:
            if key not in value:
                raise ValueError(f"{path}.{key}: campo obrigatório ausente")
        if value.keys() - properties.keys():
            raise ValueError(f"{path}: campo desconhecido")
        for key, child in value.items():
            _validate(child, properties[key], f"{path}.{key}", legacy_schema)
    elif isinstance(value, list):
        if not rule["minItems"] <= len(value) <= rule.get("maxItems", len(value)):
            raise ValueError(f"{path}: tamanho inválido")
        if "prefixItems" in rule:
            children = rule["prefixItems"]
        else:
            children = (rule["items"] for _ in value)
        for index, (item, child) in enumerate(zip(value, children)):
            _validate(item, child, f"{path}[{index}]", legacy_schema)
    elif isinstance(value, int):
        if not rule["minimum"] <= value <= rule.get("maximum", value):
            raise ValueError(f"{path}: inteiro fora do intervalo")
    elif not re.fullmatch(rule["pattern"], value):
        raise ValueError(f"{path}: formato inválido")


def _validate_evidence(document):
    evidence = document.get("evidencia") if isinstance(document, dict) else None
    version = evidence.get("versao_schema") if isinstance(evidence, dict) else None
    if type(version) is not int or version not in (1, 2):
        raise ValueError("versão de schema ausente ou incompatível")
    legacy_schema = read_json(SCHEMA_PATH.read_bytes())
    schema = (legacy_schema if version == 1
              else read_json(SCHEMA_PATH.with_name("evidence-v2.schema.json").read_bytes()))
    _validate(document, schema, "documento", legacy_schema)
    facts = evidence["fatos_on_chain"]
    if version == 2:
        scope = evidence["escopo"]
        other_pools = scope["outras_pools_corroboradas"]
        if (scope["pool_selecionada"] != facts["pool"] or facts["pool"] in other_pools
                or other_pools != sorted(set(other_pools))):
            raise ValueError("escopo incompatível com a pool selecionada ou a lista corroborada")
    limits = evidence["limitacoes"]
    sources = evidence["proveniencia"]
    quote = sources["cotacao"]
    pool_path = f"/pools/{facts['pool']}"
    if (quote["pool"] != facts["pool"] or quote["mint"] != facts["mint"]
            or quote["endpoint"] != f"{pool_path}/ohlcv/hour"
            or sources["trade"]["endpoint"] not in (f"{pool_path}/trades",
                                                     f"{pool_path}/trades/range")):
        raise ValueError("proveniência incompatível com a pool ou o mint")

    try:
        timestamp = datetime.fromtimestamp(facts["block_time"], timezone.utc)
    except (OverflowError, OSError, ValueError):
        raise ValueError("block_time fora do intervalo") from None
    if timestamp.isoformat() != facts["timestamp_utc"]:
        raise ValueError("timestamp UTC incompatível com block_time")

    quantities = facts["quantidades"]
    deltas = [int(side["delta_bruto"]) for side in quantities]
    if ({side["mint"] for side in quantities} != {facts["mint"], facts["mint_contraparte"]}
            or facts["mint"] == facts["mint_contraparte"]
            or not 0 < deltas[0] < 2**64 or not -(2**64) < deltas[1] < 0):
        raise ValueError("par de mints ou deltas inválidos")
    ambiguous_mints = []
    for side, delta in zip(quantities, deltas):
        # Construção por texto mantém o valor exato, independente do contexto Decimal.
        quantity = Decimal(f"{abs(delta)}E-{side['decimals']}")
        if _decimal(side["quantidade"]) != quantity:
            raise ValueError("quantidade incompatível com o delta em unidades mínimas")
        indices = side["indices_correspondentes"]
        if indices != sorted(set(indices)):
            raise ValueError("índices de conta repetidos ou fora de ordem")
        if len(indices) > 1:
            ambiguous_mints.append(side["mint"])
    if limits["mints_com_contas_ambiguas"] != sorted(ambiguous_mints):
        raise ValueError("indicador incompatível com os índices de conta")

    estimates = evidence["estimativas"]
    status = limits["cotacao_status"]
    with_estimate = status == "estimada"
    if (any((value is not None) != with_estimate for value in estimates.values())
            or (limits["cotacao_erro"] is None) != with_estimate
            or (limits["cobertura_horaria"] is not None) != (status in ("estimada", "sem_candle"))):
        raise ValueError("campos incompatíveis com o status da cotação")
    if with_estimate:
        start, _, _, _, close, volume = estimates["candle_ohlcv"]
        end = start + quote["intervalo_s"]
        price = _decimal(close)
        if (start % quote["intervalo_s"] or _decimal(volume) <= 0
                or price <= 0 or price != _decimal(estimates["preco_historico_usd"])
                or estimates["candle_fim"] != end
                or estimates["defasagem_s"] != facts["block_time"] - end):
            raise ValueError("candle incompatível com a cotação ou o horário da transação")


def verify_evidence(data, expected_sha256=None):
    """Confere formato, integridade e, se fornecido, o resumo de referência."""
    document = read_json(data)
    _validate_evidence(document)
    if data != canonical_json(document) + b"\n":
        raise ValueError("serialização fora do formato canônico")
    digest = hashlib.sha256(canonical_json(document["evidencia"])).hexdigest()
    if not hmac.compare_digest(digest, document["sha256"]):
        raise ValueError("SHA-256 divergente")
    if expected_sha256 is not None:
        if not re.fullmatch(r"[0-9a-f]{64}", expected_sha256):
            raise ValueError("formato inválido do SHA-256 de referência")
        if not hmac.compare_digest(digest, expected_sha256):
            raise ValueError("SHA-256 divergente da referência")
    return digest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("arquivo", type=Path)
    parser.add_argument("--sha256", help="resumo obtido de uma referência confiável")
    args = parser.parse_args()
    try:
        print(verify_evidence(args.arquivo.read_bytes(), args.sha256))
    except (OSError, ValueError, RecursionError) as exc:
        message = ("arquivo ou schema local inacessível" if isinstance(exc, OSError)
                   else "JSON inválido" if isinstance(exc, (UnicodeError, RecursionError))
                   else str(exc))
        print(f"Falha na verificação: {message}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
