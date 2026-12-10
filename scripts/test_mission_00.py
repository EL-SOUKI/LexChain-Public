"""Verificações locais com respostas sintéticas de ambos os provedores."""

from datetime import datetime, timezone
from decimal import Decimal
import unittest

from mission_00 import CASES, HOUR, USDC, ProbeError, correlate, inspect_case, preceding_candle

MINT, POOL = CASES["long-tail"]
SIGNATURE = "2" * 88
TIMESTAMP = 4 * HOUR + 30


def balance(index, mint, raw, decimals=6, owner=POOL):
    return {"accountIndex": index, "mint": mint, "owner": owner,
            "uiTokenAmount": {"amount": str(raw), "decimals": decimals}}


def transaction():
    return {
        "slot": 37, "blockTime": TIMESTAMP,
        "transaction": {"signatures": [SIGNATURE],
                        "message": {"accountKeys": [{"pubkey": key} for key in
                                                   (POOL, "6" * 32, "7" * 32, "8" * 32)]}},
        "meta": {
            "err": None,
            "preTokenBalances": [balance(1, MINT, 200), balance(2, USDC, 7)],
            "postTokenBalances": [balance(1, MINT, 202), balance(2, USDC, 6)],
        },
    }


def trade():
    return {
        "tx_hash": SIGNATURE,
        "block_timestamp": datetime.fromtimestamp(TIMESTAMP, timezone.utc).isoformat(),
        "from_token_address": MINT, "to_token_address": USDC,
        "from_token_amount": "0.000002", "to_token_amount": "0.000001",
    }


class MissionTest(unittest.TestCase):
    def test_ignora_candle_futuro_parcial_sem_volume_e_antigo(self):
        timestamp = 100 * HOUR
        def bar(hour, volume):
            return [hour * HOUR, 1, 1, 1, 1, volume]
        self.assertEqual(preceding_candle([
            bar(102, 1), bar(100, 1), bar(99, 1), bar(98, 0), bar(74, 1), bar(97, 1),
        ], timestamp), bar(97, 1))
        self.assertIsNone(preceding_candle([bar(99, 1), bar(74, 1)], timestamp))

    def test_rejeita_mint_timestamp_e_quantidade_divergentes(self):
        for field, value in {
            "to_token_address": "mint-incorreto",
            "block_timestamp": "1970-01-01T04:00:31Z",
            "from_token_amount": "0.000003",
        }.items():
            with self.subTest(field=field), self.assertRaises(ProbeError):
                correlate(transaction(), {**trade(), field: value}, POOL, MINT, 6)

    def test_quantidades_inteiras_e_com_sinal(self):
        results = correlate(transaction(), trade(), POOL, MINT, 6)
        self.assertEqual([row["delta_bruto"] for row in results], [2, -1])
        self.assertEqual([row["decimals"] for row in results], [6, 6])

    def test_fluxo_com_fontes_simuladas(self):
        def cg(path, **params):
            if path.startswith("/tokens/"):
                return {"data": {"attributes": {"address": MINT, "decimals": 6}}}
            if path.endswith("/trades"):
                return {"data": [{"attributes": trade()}]}
            if "/ohlcv/" in path:
                if path.endswith("/hour"):
                    self.assertEqual(params["before_timestamp"], 4 * HOUR - 1)
                    self.assertEqual(params["token"], MINT)
                return {"data": {"attributes": {"ohlcv_list": [
                    [3 * HOUR, 1, 1, 1, 1, 1], [4 * HOUR, 99, 99, 99, 99, 1],
                ]}}, "meta": {"base": {"address": MINT}, "quote": {"address": USDC}}}
            return {"data": {"attributes": {"address": POOL}, "relationships": {
                "base_token": {"data": {"id": "solana_" + MINT}},
                "quote_token": {"data": {"id": "solana_" + USDC}},
            }}}

        def rpc(method, signature, opts):
            self.assertEqual((method, signature, opts["commitment"]),
                             ("getTransaction", SIGNATURE, "finalized"))
            return transaction()

        report = {}
        inspect_case("long-tail", cg, rpc, report)
        self.assertTrue(report["correlacionado"])
        self.assertEqual(report["assinatura_correlacionada"], SIGNATURE)
        self.assertEqual(report["tentativas"][0]["estimativa_usd"], Decimal("0.000002"))
        self.assertEqual(report["tentativas"][0]["defasagem_s"], 30)


if __name__ == "__main__":
    unittest.main()
