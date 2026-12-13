"""Verificações locais com respostas sintéticas de ambos os provedores."""

from datetime import datetime, timezone
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError
import unittest

import mission_00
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


class ProviderTransportTest(unittest.TestCase):
    def test_private_env_requires_regular_0600_file(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / ".env.local"
            self.assertEqual(mission_00._private_env(path), "")
            path.write_text("COINGECKO_PRO_API_KEY=test-key")
            path.chmod(0o644)
            with self.assertRaises(ProbeError):
                mission_00._private_env(path)
            path.chmod(0o600)
            self.assertIn("test-key", mission_00._private_env(path))
            link = path.with_suffix(".link")
            link.symlink_to(path)
            with self.assertRaises(OSError):
                mission_00._private_env(link)

    def test_credentials_require_the_official_endpoint_and_safe_header(self):
        with patch.object(mission_00.HTTP, "open") as send:
            with self.assertRaises(ProbeError):
                mission_00.request("https://another.invalid/ping", api_key="test-key")
            with self.assertRaises(ProbeError):
                mission_00.request(mission_00.CG + "/ping", api_key="key\r\nInjected: test")
            send.assert_not_called()

    def test_rejects_large_and_incomplete_responses(self):
        class Response(BytesIO):
            def getheader(self, _name):
                return self.length

        for body, header in ((b'{"answer": 1}', "10000"), (b" " * 33, None),
                             (b"{}", "4"), (b"NaN", None)):
            with self.subTest(header=header, body=body):
                response = Response(body)
                response.length = header
                with (patch.object(mission_00.HTTP, "open", return_value=response),
                      patch.object(mission_00, "MAX_RESPONSE_BYTES", 32)):
                    with self.assertRaises(ProbeError):
                        mission_00.request(mission_00.CG + "/ping")

    def test_provider_timeout_and_retry_after_are_sanitized(self):
        url = mission_00.CG + "/ping"
        error = HTTPError(url, 429, "private", {"Retry-After": "23"}, BytesIO(b"private"))
        with patch.object(mission_00.HTTP, "open", side_effect=error):
            with self.assertRaises(mission_00.ProviderHTTPError) as caught:
                mission_00.request(url)
        self.assertEqual(caught.exception.retry_after, 23)
        self.assertNotIn("private", str(caught.exception))
        with patch.object(mission_00.HTTP, "open", side_effect=TimeoutError("private")):
            with self.assertRaises(mission_00.ProviderTimeout) as caught:
                mission_00.request(url)
        self.assertNotIn("private", str(caught.exception))

    def test_expired_deadline_prevents_provider_call(self):
        with (patch.object(mission_00, "monotonic", return_value=11),
              patch.object(mission_00.HTTP, "open") as send):
            with self.assertRaises(mission_00.ProviderTimeout):
                mission_00.request(mission_00.CG + "/ping", deadline=10)
        send.assert_not_called()


if __name__ == "__main__":
    unittest.main()
