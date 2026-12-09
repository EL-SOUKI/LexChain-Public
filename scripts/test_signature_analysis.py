"""Exercita o motor com fronteiras de provedores simuladas."""

from datetime import datetime, timezone
from decimal import Decimal
import unittest
from unittest.mock import patch

from mission_00 import ProbeError, rpc_call
from signature_analysis import analyze_signature
from test_mission_00 import HOUR, MINT, POOL, SIGNATURE, TIMESTAMP, USDC, balance, trade, transaction


class SignatureAnalysisTest(unittest.TestCase):
    def setUp(self):
        self.tx = transaction()
        self.trades = [trade()]
        self.rows = [
            [HOUR, 1, 1, 1, 1, 1],
            [3 * HOUR, 1, 1, 1, Decimal("1.2345678901234567890123456789"), 1],
            [4 * HOUR, 99, 99, 99, 99, 1],
        ]
        self.range_queries = []

    def cg(self, path, **params):
        if path.startswith("/tokens/"):
            return {"data": {"attributes": {"address": MINT, "decimals": 6}}}
        if path.endswith("/trades/range"):
            self.range_queries.append(params)
            return {"data": [{"attributes": item} for item in self.trades]}
        if path.endswith("/ohlcv/hour"):
            return {"data": {"attributes": {"ohlcv_list": self.rows}},
                    "meta": {"base": {"address": MINT}, "quote": {"address": USDC}}}
        return {"data": {"attributes": {"address": POOL}, "relationships": {
            "base_token": {"data": {"id": "solana_" + MINT}},
            "quote_token": {"data": {"id": "solana_" + USDC}},
        }}}

    def rpc(self, method, signature, options):
        if (method, signature, options) != ("getTransaction", SIGNATURE, {
            "encoding": "jsonParsed", "commitment": "finalized",
            "maxSupportedTransactionVersion": 1,
        }):
            raise AssertionError("consulta de transação incompatível")
        return self.tx

    def analyze(self):
        return analyze_signature(SIGNATURE, pool=POOL, mint=MINT, cg=self.cg, rpc=self.rpc)

    def test_versoes_aceitas_e_preco_exato(self):
        for version in ("legacy", 0, 1):
            with self.subTest(version=version):
                self.tx["version"] = version
                result = self.analyze()
                self.assertEqual(result["versao_transacao"], version)
                self.assertEqual(result["timestamp_utc"],
                                 datetime.fromtimestamp(TIMESTAMP, timezone.utc).isoformat())
                self.assertEqual(result["estimativa_usd"],
                                 Decimal("0.0000024691357802469135780246913578"))
                self.assertEqual(result["preco_historico_usd"], self.rows[1][4])
                self.assertEqual(result["defasagem_s"], 30)
                self.assertEqual(result["cobertura_horaria"]["intervalos_sem_candle_elegivel"], 22)
                self.assertEqual(result["proveniencia"]["cotacao"]["pool"], POOL)
                self.assertEqual([v["delta_bruto"] for v in result["quantidades"]], [2, -1])
        self.assertTrue(all(q["from"] < TIMESTAMP < q["to"] for q in self.range_queries))

    def test_versao_desconhecida_e_transacao_ausente(self):
        self.tx["version"] = 2
        with self.assertRaisesRegex(ProbeError, "versão"):
            self.analyze()
        self.tx["version"] = False
        with self.assertRaisesRegex(ProbeError, "versão"):
            self.analyze()
        self.tx = None
        with self.assertRaisesRegex(ProbeError, "histórico"):
            self.analyze()

    def test_rpc_sem_timestamp_ou_meta(self):
        for field, expected in (("blockTime", "timestamp"), ("meta", "metadados")):
            with self.subTest(field=field):
                self.tx = {**transaction(), field: None}
                with self.assertRaisesRegex(ProbeError, expected):
                    self.analyze()
        self.assertEqual(self.range_queries, [])

    def test_rejeita_assinatura_secundaria_e_transacao_com_falha(self):
        self.tx["transaction"]["signatures"].insert(0, "3" * 88)
        with self.assertRaisesRegex(ProbeError, "assinatura"):
            self.analyze()
        self.tx = transaction()
        self.tx["meta"]["err"] = {"InstructionError": [0, "InvalidArgument"]}
        with self.assertRaisesRegex(ProbeError, "status"):
            self.analyze()

    def test_multiplas_contas_candidatas_ficam_explicitas(self):
        self.tx["meta"]["postTokenBalances"].append(balance(3, MINT, 2))
        side = self.analyze()["quantidades"][0]
        self.assertTrue(side["conta_ambigua"])
        self.assertEqual(side["indices_correspondentes"], [1, 3])

    def test_trade_ausente_ou_ambiguo(self):
        self.trades = [{**trade(), "tx_hash": "3" * 88}]
        with self.assertRaisesRegex(ProbeError, "sem trade"):
            self.analyze()
        self.trades = [trade(), trade()]
        with self.assertRaisesRegex(ProbeError, "ambíguo"):
            self.analyze()

    def test_quantidade_fracionaria_abaixo_da_unidade_minima_nao_arredonda(self):
        self.trades[0]["from_token_amount"] = "0.000002000000000000000000000000000001"
        with self.assertRaisesRegex(ProbeError, "quantidade"):
            self.analyze()

    def test_indice_com_outro_mint_nao_vira_saldo_zero(self):
        self.tx["meta"]["preTokenBalances"][0] = balance(1, USDC, 200)
        with self.assertRaisesRegex(ProbeError, "mint"):
            self.analyze()

    def test_cotacao_ausente_preserva_quantidades(self):
        self.rows = [self.rows[-1]]
        result = self.analyze()
        self.assertIsNone(result["estimativa_usd"])
        self.assertEqual(result["cotacao_status"], "sem_candle")
        self.assertEqual(result["quantidades"][0]["delta_bruto"], 2)

    def test_erro_do_provedor_de_cotacao_preserva_correlacao(self):
        cg = self.cg

        def unavailable(path, **params):
            if path.endswith("/ohlcv/hour"):
                raise ProbeError("HTTP 429")
            return cg(path, **params)

        self.cg = unavailable
        result = self.analyze()
        self.assertEqual(result["cotacao_status"], "indisponivel")
        self.assertEqual(result["cotacao_erro"], "HTTP 429")
        self.assertIsNone(result["estimativa_usd"])
        self.assertEqual(result["quantidades"][0]["delta_bruto"], 2)

    def test_candle_conflitante_impede_estimativa(self):
        self.rows.append([3 * HOUR, 2, 2, 2, 2, 1])
        result = self.analyze()
        self.assertIsNone(result["estimativa_usd"])
        self.assertEqual(result["cotacao_status"], "ambigua")

    def test_rpc_sanitiza_erros_e_preserva_resultado_nulo(self):
        cases = [
            ({"error": {"code": -32015, "message": "mensagem privada"}}, "-32015"),
            ({"error": {"code": "valor privado"}}, "sem código numérico"),
            ({"error": None}, "sem código numérico"),
            ({}, "sem resultado"),
            ([], "inválida"),
        ]
        for payload, expected in cases:
            with self.subTest(expected=expected), patch("mission_00.request", return_value=payload):
                with self.assertRaisesRegex(ProbeError, expected) as error:
                    rpc_call("https://rpc.example", "getTransaction")
                self.assertNotIn("privad", str(error.exception))
        with patch("mission_00.request", return_value={"result": None}):
            self.assertIsNone(rpc_call("https://rpc.example", "getTransaction"))
