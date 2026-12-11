"""Gera um PDF paginado a partir dos bytes canônicos de uma evidência LexChain."""

from textwrap import wrap

if __package__:
    from .verify_evidence import read_json, verify_evidence
else:
    from verify_evidence import read_json, verify_evidence

# A4, com fontes padrão do PDF. Courier 9 usa 5,4 pontos por caractere.
WIDTH, HEIGHT = 595, 842
MARGIN = 48
COLUMNS = 91
QUOTE_STATUS = {
    "estimada": "The estimate uses a traded candle closed before the event; it is a historical valuation.",
    "sem_candle": "No eligible traded candle closed within the 24-hour lookback.",
    "ambigua": "Conflicting candles prevented a historical estimate.",
    "indisponivel": "Historical pricing data was unavailable or could not be validated.",
}


def _report(evidence, digest):
    facts = evidence["fatos_on_chain"]
    scope = evidence.get("escopo")
    estimates = evidence["estimativas"]
    limits = evidence["limitacoes"]
    coverage = limits["cobertura_horaria"]
    sources = evidence["proveniencia"]
    tx, trade, quote = (sources[key] for key in ("transacao", "trade", "cotacao"))
    other_pools = (scope["outras_pools_corroboradas"] or ["None corroborated"]
                   if scope is not None else ["Not recorded in v1"])
    yield "Partial scope", [
        ("Report scope", "Selected pool leg only. Other legs may exist."),
        ("Selected pool", facts["pool"]),
        ("Other corroborated pools", "\n".join(other_pools)),
    ]
    yield "Transaction", [
        ("Signature", facts["assinatura"]),
        ("Network", facts["rede"]),
        ("Finalized slot", facts["slot"]),
        ("Event time (UTC)", facts["timestamp_utc"]),
        ("Transaction version", facts["versao_transacao"]),
        ("Priced mint", facts["mint"]),
        ("Counterparty mint", facts["mint_contraparte"]),
    ]
    for i, side in enumerate(facts["quantidades"], 1):
        yield f"Token movement {i}", [
            ("Mint", side["mint"]),
            ("Quantity (tokens, absolute)", side["quantidade"]),
            ("Raw delta (smallest units, signed)", side["delta_bruto"]),
            ("Token decimals", side["decimals"]),
            ("Matching SPL account indices", ", ".join(map(str, side["indices_correspondentes"]))),
        ]
    yield "Historical estimate", [
        ("Estimated pool-leg value (USD)", estimates["estimativa_usd"]),
        ("Historical close per token (USD)", estimates["preco_historico_usd"]),
        ("Candle closed (Unix seconds, UTC)", estimates["candle_fim"]),
        ("Age at event (seconds)", estimates["defasagem_s"]),
        ("Candle OHLCV (start in Unix seconds, UTC)", " / ".join(map(str, estimates["candle_ohlcv"]))
         if estimates["candle_ohlcv"] else None),
    ]
    coverage = coverage or {}
    yield "Hourly coverage", [
        ("Lookback / interval", f"{quote['idade_maxima_s']} / {quote['intervalo_s']} seconds"),
        ("Candles returned", coverage.get("n")),
        ("First / last candle starts (Unix seconds, UTC)",
         " / ".join(str(coverage[key]) if coverage[key] is not None else "Unavailable"
                    for key in ("primeiro_inicio", "ultimo_inicio")) if coverage else None),
        ("Intervals without an eligible candle", coverage.get("intervalos_sem_candle_elegivel")),
    ]
    options = tx["opcoes"]
    yield "Sources", [
        ("Transaction", f"{tx['provedor']} / {tx['metodo']}"),
        ("RPC options", f"{options['commitment']}, {options['encoding']}, "
         f"max transaction version {options['maxSupportedTransactionVersion']}"),
        ("Corroborating trade", f"{trade['provedor']} {trade['endpoint']}"),
        ("Historical pricing", f"{quote['provedor']} {quote['endpoint']}"),
        ("Pricing cutoff (Unix seconds, UTC)", quote["before_timestamp"]),
    ]
    yield "Limitations", [
        ("Historical pricing", QUOTE_STATUS[limits["cotacao_status"]]),
        ("Mints with ambiguous SPL account matches",
         "\n".join(limits["mints_com_contas_ambiguas"]) or "None reported"),
        ("Discovery coverage", "Corroboration is limited by indexed pools and trades."),
    ]
    yield "JSON evidence integrity", [
        ("Evidence format", f"JSON schema v{evidence['versao_schema']}"),
        ("SHA-256 of the canonical JSON evidence object", digest),
        ("Verification scope", "The digest checks JSON integrity. Transaction authenticity "
         "requires independent validation."),
    ]


def _text(value, x, y, font="F1", size=10, color="0.09 0.17 0.14"):
    literal = value.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    return f"{color} rg BT /{font} {size} Tf {x} {y} Td ({literal}) Tj ET"


def _layout(sections):
    pages = [[]]
    y = 732

    def start_page():
        nonlocal y
        pages.append([])
        y = 732

    for heading, fields in sections:
        if y < 112:
            start_page()
        pages[-1].append(_text(heading, MARGIN, y, "F2", 13, "0.13 0.35 0.26"))
        y -= 19
        for label, value in fields:
            if y < 83:
                start_page()
            pages[-1].append(_text(label, MARGIN, y, "F2", 9))
            y -= 12
            for paragraph in str(value if value is not None else "Unavailable").split("\n"):
                for line in wrap(paragraph, COLUMNS, break_on_hyphens=False):
                    if y < 61:
                        start_page()
                        pages[-1].append(_text(label + " (continued)", MARGIN, y, "F2", 9))
                        y -= 12
                    pages[-1].append(_text(line, MARGIN + 3, y, "F3", 9))
                    y -= 12
            y -= 1
        y -= 12
    return pages


def _encode_pdf(pages):
    page_ids = " ".join(f"{6 + 2 * index} 0 R" for index in range(len(pages)))
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R /Lang (en) >>",
        f"<< /Type /Pages /Kids [{page_ids}] /Count {len(pages)} >>".encode("ascii"),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>",
    ]
    for index, body in enumerate(pages, 1):
        stream = "\n".join([
            "0.07 0.17 0.14 rg 0 760 595 82 re f",
            _text("LEXCHAIN", MARGIN, 811, "F2", 11, "0.73 0.89 0.79"),
            _text("Solana swap evidence", MARGIN, 779, "F2", 24, "1 1 1"),
            *body,
            "0.79 0.85 0.82 RG 48 49 m 547 49 l S",
            _text("LexChain | Selected pool leg", MARGIN, 32, "F1", 9),
            _text(f"Page {index} / {len(pages)}", 476, 32, "F1", 9),
        ]).encode("ascii")
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {WIDTH} {HEIGHT}] "
            f"/Resources << /Font << /F1 3 0 R /F2 4 0 R /F3 5 0 R >> >> "
            f"/Contents {7 + 2 * (index - 1)} 0 R >>".encode("ascii")
        )
        objects.append(f"<< /Length {len(stream)} >>\nstream\n".encode("ascii")
                       + stream + b"\nendstream")

    pdf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for index, obj in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(f"{index} 0 obj\n".encode("ascii") + obj + b"\nendobj\n")
    xref = len(pdf)
    pdf.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for offset in offsets:
        pdf.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    pdf.extend(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
               f"startxref\n{xref}\n%%EOF\n".encode("ascii"))
    return bytes(pdf)


def render_pdf(data, expected_sha256=None):
    """Valida schema e digest antes de derivar o relatório."""
    digest = verify_evidence(data, expected_sha256)
    return _encode_pdf(_layout(_report(read_json(data)["evidencia"], digest)))
