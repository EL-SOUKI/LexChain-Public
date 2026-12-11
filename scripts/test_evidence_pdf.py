"""Regressões do PDF com as mesmas fixtures da evidência JSON."""

from decimal import Decimal
import json
import re
import unittest

import test_signature_analysis as fixtures
from export_evidence import export_evidence


class EvidencePDFTest(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.SignatureAnalysisTest()
        fixture.setUp()
        self.analysis = fixture.analyze()

    def test_report_contains_scope_sources_and_exact_values(self):
        from evidence_pdf import render_pdf

        other = "B" * 44
        data = export_evidence(self.analysis, other_pools=[other])
        pdf = render_pdf(data)
        evidence = json.loads(data)
        for line in (
            self.analysis["assinatura"], self.analysis["pool"], other,
            str(self.analysis["estimativa_usd"]), evidence["sha256"],
            "Solana RPC / getTransaction", "CoinGecko Pro",
            "Partial scope", "authenticity", "Hourly coverage", "Limitations",
            "Raw delta", "Historical estimate",
        ):
            with self.subTest(line=line):
                self.assertIn(line.encode(), pdf)
        self.assertEqual(pdf, render_pdf(data))
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            render_pdf(data.replace(b'"slot":37', b'"slot":38'))

    def test_legacy_and_unavailable_quote(self):
        from evidence_pdf import render_pdf

        fixture = fixtures.SignatureAnalysisTest()
        fixture.setUp()
        fixture.rows = []
        pdf = render_pdf(export_evidence(fixture.analyze()))
        self.assertIn(b"JSON schema v1", pdf)
        self.assertIn(b"Not recorded in v1", pdf)
        self.assertIn(b"No eligible traded candle", pdf)

    def test_multi_page_has_valid_offsets_and_wraps_exact_decimals(self):
        from evidence_pdf import render_pdf

        number = "0." + "1234567890" * 16
        self.analysis["estimativa_usd"] = Decimal(number)
        pdf = render_pdf(export_evidence(self.analysis, other_pools=[]))
        count = len(re.findall(rb"/Type /Page\b", pdf))
        self.assertGreater(count, 1)
        for page in range(1, count + 1):
            self.assertIn(f"Page {page} / {count}".encode(), pdf)
        lines = re.findall(rb"\(([^()]+)\) Tj", pdf)
        self.assertIn(number.encode(), b"".join(lines))
        offset = int(re.search(rb"startxref\n(\d+)", pdf)[1])
        self.assertEqual(pdf[offset:offset + 4], b"xref")
        xref = pdf[offset:].splitlines()
        for index, entry in enumerate(xref[3:3 + int(xref[1].split()[1]) - 1], 1):
            position = int(entry.split()[0])
            self.assertTrue(pdf[position:].startswith(f"{index} 0 obj\n".encode()))
