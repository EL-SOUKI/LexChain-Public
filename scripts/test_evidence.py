"""Verifica a exportação e a integridade com dados locais do motor."""

from decimal import Decimal, localcontext
import hashlib
import json
from pathlib import Path
from shutil import copyfile
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import test_signature_analysis as fixtures

SCRIPTS = Path(__file__).resolve().parent


class EvidenceTest(unittest.TestCase):
    def setUp(self):
        self.engine = fixtures.SignatureAnalysisTest()
        self.engine.setUp()

    def test_determinismo_e_precisao(self):
        from export_evidence import export_evidence
        from verify_evidence import verify_evidence

        self.engine.rows[1][1] = Decimal("1E-10")
        analysis = self.engine.analyze()
        original = export_evidence(analysis)
        reordered = dict(reversed(list(analysis.items())))
        with localcontext() as context:
            context.capitals = 0
            self.assertEqual(original, export_evidence(reordered))
            legacy_json = json.loads(json.dumps(analysis, default=str))
            self.assertEqual(original, export_evidence(legacy_json))
        stored = json.loads(original)
        evidence = stored["evidencia"]
        self.assertEqual(evidence["estimativas"]["estimativa_usd"],
                         "0.0000024691357802469135780246913578")
        self.assertEqual(verify_evidence(original), stored["sha256"])

        raw = 2**64 - 1
        self.engine.tx["meta"]["preTokenBalances"][0] = fixtures.balance(1, fixtures.MINT, 0)
        self.engine.tx["meta"]["postTokenBalances"][0] = fixtures.balance(1, fixtures.MINT, raw)
        self.engine.trades[0]["from_token_amount"] = "18446744073709.551615"
        precise = json.loads(export_evidence(self.engine.analyze()))["evidencia"]
        quantity = precise["fatos_on_chain"]["quantidades"][0]
        self.assertEqual(quantity["delta_bruto"], "18446744073709551615")
        self.assertEqual(quantity["quantidade"], "18446744073709.551615")
        self.assertEqual(Decimal(precise["estimativas"]["preco_historico_usd"]),
                         self.engine.rows[1][4])

    def test_dados_ausentes_e_cobertura(self):
        from export_evidence import export_evidence
        from verify_evidence import verify_evidence

        self.engine.rows = []
        result = self.engine.analyze()
        data = export_evidence(result)
        evidence = json.loads(data)["evidencia"]
        self.assertIsNone(evidence["estimativas"]["estimativa_usd"])
        self.assertIsNone(evidence["estimativas"]["candle_ohlcv"])
        self.assertIsNone(evidence["fatos_on_chain"]["versao_transacao"])
        limits = evidence["limitacoes"]
        self.assertEqual(limits["cotacao_status"], "sem_candle")
        self.assertEqual(limits["cobertura_horaria"]["intervalos_sem_candle_elegivel"], 24)
        self.assertEqual(evidence["proveniencia"]["cotacao"]["pool"], fixtures.POOL)
        verify_evidence(data)
        del result["slot"]
        with self.assertRaises(ValueError):
            export_evidence(result)

    def test_cotacao_indisponivel_preserva_fatos_e_sanitiza_detalhe(self):
        from export_evidence import export_evidence
        from signature_analysis import ProbeError

        cg = self.engine.cg

        def unavailable(path, **params):
            if path.endswith("/ohlcv/hour"):
                raise ProbeError("erro privado de teste https://exemplo.invalid/")
            return cg(path, **params)

        self.engine.cg = unavailable
        data = export_evidence(self.engine.analyze())
        self.assertNotIn(b"exemplo.invalid", data)
        evidence = json.loads(data)["evidencia"]
        self.assertEqual(evidence["limitacoes"]["cotacao_status"], "indisponivel")
        self.assertIsNone(evidence["limitacoes"]["cobertura_horaria"])
        self.assertEqual(evidence["fatos_on_chain"]["quantidades"][0]["delta_bruto"], "2")

    def test_adulteracao_e_digest_de_referencia(self):
        from export_evidence import export_evidence
        from verify_evidence import verify_evidence

        data = export_evidence(self.engine.analyze())
        digest = verify_evidence(data)
        self.assertEqual(verify_evidence(data, digest), digest)
        with self.assertRaises(ValueError):
            verify_evidence(data, "0" * 64)
        with self.assertRaises(ValueError):
            verify_evidence(data.replace(b'"delta_bruto":"2"', b'"delta_bruto":"3"'))
        with self.assertRaisesRegex(ValueError, "SHA-256 divergente"):
            verify_evidence(data.replace(b'"slot":37', b'"slot":38'))
        with self.assertRaisesRegex(ValueError, "formato canônico"):
            verify_evidence(data + b"\n")
        with self.assertRaises(ValueError):
            verify_evidence(data.replace(b'"sha256":', b'"sha256":"x","sha256":'))
        with self.assertRaises(ValueError):
            verify_evidence(data.replace(b'"versao_schema":1', b'"versao_schema":2'))

    def test_atribuicao_coingecko_integra_o_sha_sem_invalidar_v1_e_v2_antigos(self):
        from export_evidence import export_evidence
        from verify_evidence import canonical_json, verify_evidence

        # Digests da fixture exportada antes de incluir a atribuição.
        legacy_digests = (
            "80b4337a32de678d1041139eb3f7d8473f3eb1ec7a365a81f61a77f9bb8e58fe",
            "d4bdb600434265bd7ca184e6a61697ef8671a5b25d8f1a8309d39b34bea473b9",
        )
        analysis = self.engine.analyze()
        for other_pools, old_digest in zip((None, []), legacy_digests):
            with self.subTest(other_pools=other_pools):
                data = export_evidence(analysis, other_pools=other_pools)
                stored = json.loads(data)
                evidence = stored["evidencia"]
                sources = evidence["proveniencia"]
                new_digest = stored["sha256"]
                self.assertEqual(sources.get("atribuicao_coingecko"), {
                    "texto": "Powered by CoinGecko API", "url": "https://www.coingecko.com/en/api",
                })
                self.assertEqual(sources["transacao"]["provedor"], "Solana RPC")
                self.assertEqual(verify_evidence(data, new_digest), new_digest)

                sources["atribuicao_coingecko"]["url"] = "https://example.invalid"
                stored["sha256"] = hashlib.sha256(canonical_json(evidence)).hexdigest()
                with self.assertRaisesRegex(ValueError, "atribuicao_coingecko.url"):
                    verify_evidence(canonical_json(stored) + b"\n")

                del sources["atribuicao_coingecko"]
                stored["sha256"] = new_digest
                with self.assertRaisesRegex(ValueError, "SHA-256 divergente"):
                    verify_evidence(canonical_json(stored) + b"\n")
                stored["sha256"] = old_digest
                self.assertEqual(verify_evidence(canonical_json(stored) + b"\n", old_digest), old_digest)

    def test_rejeita_estrutura_invalida_com_hash_recalculado(self):
        from export_evidence import export_evidence
        from verify_evidence import verify_evidence

        stored = json.loads(export_evidence(self.engine.analyze()))
        del stored["evidencia"]["fatos_on_chain"]["slot"]
        payload = json.dumps(stored["evidencia"], sort_keys=True, separators=(",", ":"))
        stored["sha256"] = hashlib.sha256(payload.encode()).hexdigest()
        bad = json.dumps(stored, sort_keys=True, separators=(",", ":")).encode() + b"\n"
        with self.assertRaisesRegex(ValueError, "slot"):
            verify_evidence(bad)

    def test_exporta_relatorio_existente_e_verifica_por_processos_separados(self):
        analysis = self.engine.analyze()
        report = {"casos": {"conhecido": {"tentativas": [analysis]}}}
        source = json.dumps(report, default=str).encode()
        with TemporaryDirectory() as directory:
            root = Path(directory)
            stored = root / "evidencia.json"
            export = subprocess.run(
                [sys.executable, "-B", str(SCRIPTS / "export_evidence.py"), "--case", "conhecido",
                 "--signature", fixtures.SIGNATURE],
                input=source, capture_output=True, check=True,
            )
            stored.write_bytes(export.stdout)
            verifier = root / "scripts" / "verify_evidence.py"
            verifier.parent.mkdir()
            copyfile(SCRIPTS / verifier.name, verifier)
            schema = root / "schemas" / "evidence-v1.schema.json"
            schema.parent.mkdir()
            copyfile(SCRIPTS.parent / "schemas" / schema.name, schema)
            command = [sys.executable, "-I", "-B", str(verifier), str(stored)]
            verify = subprocess.run(command, capture_output=True, check=True)
            self.assertEqual(verify.stdout.decode().strip(), json.loads(export.stdout)["sha256"])
            stored.write_bytes(export.stdout.replace(b'"slot":', b'"slot_falso":'))
            self.assertEqual(subprocess.run(command, capture_output=True).returncode, 1)

    def test_v2_rejeita_escopo_adulterado_e_alegacoes_invalidas(self):
        from export_evidence import export_evidence
        from verify_evidence import canonical_json, verify_evidence

        other, third = "A" * 32, "B" * 32
        result = self.engine.analyze()
        data = export_evidence(result, other_pools=[third, other])
        self.assertEqual(data, export_evidence(result, other_pools=[other, third]))
        with self.assertRaisesRegex(ValueError, "SHA-256 divergente"):
            verify_evidence(data.replace(third.encode(), b"C" * 32))

        for changes in ({"operacao_completa": True}, {"tipo": "transacao"},
                        {"pool_selecionada": other},
                        {"outras_pools_corroboradas": [result["pool"]]},
                        {"outras_pools_corroboradas": [other, other]},
                        {"outras_pools_corroboradas": [third, other]}):
            with self.subTest(changes=changes):
                stored = json.loads(data)
                evidence = stored["evidencia"]
                evidence["escopo"].update(changes)
                stored["sha256"] = hashlib.sha256(canonical_json(evidence)).hexdigest()
                with self.assertRaises(ValueError):
                    verify_evidence(canonical_json(stored) + b"\n")

    def test_verificador_offline_aceita_v1_e_v2(self):
        from export_evidence import export_evidence
        from verify_evidence import read_json

        result = self.engine.analyze()
        with TemporaryDirectory() as directory:
            root = Path(directory)
            verifier = root / "scripts" / "verify_evidence.py"
            verifier.parent.mkdir()
            copyfile(SCRIPTS / verifier.name, verifier)
            schemas = root / "schemas"
            schemas.mkdir()
            for version in (1, 2):
                name = f"evidence-v{version}.schema.json"
                copyfile(SCRIPTS.parent / "schemas" / name, schemas / name)
            file = root / "evidence.json"
            for version, options in ((1, {}), (2, {"other_pools": []})):
                with self.subTest(version=version):
                    data = export_evidence(result, **options)
                    doc = read_json(data)
                    self.assertEqual(doc["evidencia"]["versao_schema"], version)
                    file.write_bytes(data)
                    command = [sys.executable, "-I", "-B", str(verifier), str(file),
                               "--sha256", doc["sha256"]]
                    verified = subprocess.run(command, capture_output=True, check=True, cwd=root)
                    self.assertEqual(verified.stdout.decode().strip(), doc["sha256"])
