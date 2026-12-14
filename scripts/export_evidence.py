"""Exporta offline um resultado do motor ou uma tentativa de um relatório existente."""

import argparse
from decimal import Decimal
import hashlib
import json
import re
import sys

if __package__:
    from .verify_evidence import COINGECKO_ATTRIBUTION, SCHEMA_PATH, canonical_json, read_json, verify_evidence
else:
    from verify_evidence import COINGECKO_ATTRIBUTION, SCHEMA_PATH, canonical_json, read_json, verify_evidence


def _decimal_text(value):
    if type(value) is Decimal and value.is_finite():
        return format(value, "G")
    if type(value) is str:
        return value.replace("e", "E")
    if type(value) is int:
        return str(value)
    raise ValueError("valor decimal inválido")


def _integer_text(value):
    if type(value) is int:
        return str(value)
    raise ValueError("delta em unidades mínimas precisa ser inteiro")


def _quote_error(analysis):
    detail = analysis.get("cotacao_erro")
    if detail is None:
        return None
    schema = read_json(SCHEMA_PATH.read_bytes())
    rules = schema["properties"]["evidencia"]["properties"]["limitacoes"]["properties"]
    if isinstance(detail, str) and re.fullmatch(rules["cotacao_erro"]["pattern"], detail):
        return detail
    return "detalhe da cotação indisponível"


def export_evidence(analysis, *, other_pools=None):
    """Exporta v1 por padrão ou v2 com a lista de outras pools corroboradas."""
    try:
        amounts = analysis["quantidades"]
        facts = {key: analysis[key] for key in (
            "rede", "assinatura", "pool", "mint", "mint_contraparte", "slot", "block_time",
            "timestamp_utc", "versao_transacao",
        )}
        facts["quantidades"] = [
            {"mint": side["mint"], "decimals": side["decimals"],
             "delta_bruto": _integer_text(side["delta_bruto"]),
             "quantidade": _decimal_text(side["quantidade"]),
             "indices_correspondentes": side["indices_correspondentes"]}
            for side in amounts
        ]

        estimates = {key: analysis.get(key) for key in (
            "estimativa_usd", "preco_historico_usd", "candle_ohlcv", "candle_fim", "defasagem_s",
        )}
        for key in ("estimativa_usd", "preco_historico_usd"):
            if estimates[key] is not None:
                estimates[key] = _decimal_text(estimates[key])
        candle = estimates["candle_ohlcv"]
        if candle is not None:
            start, *values = candle
            estimates["candle_ohlcv"] = [start, *map(_decimal_text, values)]

        evidence = {
            "versao_schema": 1,
            "fatos_on_chain": facts,
            "estimativas": estimates,
            "limitacoes": {
                "cotacao_status": analysis["cotacao_status"],
                "cotacao_erro": _quote_error(analysis),
                "cobertura_horaria": analysis.get("cobertura_horaria"),
                "mints_com_contas_ambiguas": sorted(
                    side["mint"] for side in amounts if side["conta_ambigua"]
                ),
            },
            "proveniencia": {
                **analysis["proveniencia"],
                "atribuicao_coingecko": COINGECKO_ATTRIBUTION,
            },
        }
        if other_pools is not None:
            evidence["versao_schema"] = 2
            evidence["escopo"] = {
                "tipo": "perna_pool",
                "pool_selecionada": facts["pool"],
                "outras_pools_corroboradas": sorted(other_pools),
                "operacao_completa": False,
            }
    except KeyError:
        raise ValueError("campo obrigatório ausente na análise") from None
    except (AttributeError, TypeError, IndexError):
        raise ValueError("formato inválido da análise") from None

    digest = hashlib.sha256(canonical_json(evidence)).hexdigest()
    data = canonical_json({"evidencia": evidence, "sha256": digest}) + b"\n"
    verify_evidence(data)
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", help="caso no relatório existente")
    parser.add_argument("--signature", help="assinatura pública da tentativa no caso")
    args = parser.parse_args()
    if bool(args.case) != bool(args.signature):
        parser.error("--case e --signature devem ser usados juntos")
    try:
        source = read_json(sys.stdin.buffer.read(), parse_float=Decimal)
        if args.case:
            attempts = source["casos"][args.case]["tentativas"]
            matches = [attempt for attempt in attempts if attempt["assinatura"] == args.signature]
            if len(matches) != 1:
                raise ValueError("tentativa ausente ou ambígua")
            source = matches[0]
        sys.stdout.buffer.write(export_evidence(source))
    except (KeyError, TypeError, OSError, RecursionError):
        print("Falha na exportação: entrada ou schema local inacessível ou inválido", file=sys.stderr)
        return 1
    except (UnicodeError, ValueError, OverflowError) as exc:
        # Erros de leitura podem conter trechos de entrada. Exiba apenas erros da validação.
        message = "JSON inválido" if isinstance(exc, (UnicodeError, json.JSONDecodeError)) else str(exc)
        print(f"Falha na exportação: {message}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
