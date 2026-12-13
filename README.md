# LexChain

**CoinGecko Long Tail Hackathon · Consumer Apps**

LexChain turns a finalized Solana swap signature into a pool-level report you can read, download, and verify. It shows which tokens moved, how much moved, and whether the pool has enough historical market data to estimate a USD value at the time.

[Open the live demo](https://lexchain-argo.onrender.com) · [Three real cases](#three-real-cases) · [Three-minute demo script](docs/DEMO_SCRIPT.md)

## Why this matters

A wallet history shows that a swap happened. To understand an older trade in a thin market, you still need to identify the pool, match the token movements, and find a usable price from that time. A ticker can refer to different tokens, and trading gaps can make a current or stale quote misleading.

Click **Try an example** to run SAMO/USDC. To use your own signature, paste it and click **Analyze swap**. The report displays the selected pool, corroborated SPL movements, historical coverage, and any available USD estimate. When multiple legs can be corroborated independently, choose a pool to inspect and export that leg.

## How it works

The HTML, CSS, and JavaScript interface calls a same-origin Python backend. The backend queries Solana RPC and CoinGecko Pro, then serves the analysis, JSON verification, and PDF rendering. It uses the Python standard library. [Web backend](scripts/web_mvp.py) · [Analysis engine](scripts/signature_analysis.py) · [Render configuration](render.yaml)

1. **Identify the trade.** The backend checks Solana mainnet and reads the finalized transaction. It searches writable accounts for candidate pools and uses CoinGecko Pro pool and token metadata to identify pairs by network and mint address. [Pool metadata](https://docs.coingecko.com/reference/pool-address) · [Token metadata](https://docs.coingecko.com/reference/token-data-contract-address)
2. **Corroborate the movements.** A CoinGecko pool trade must match the signature and block time. LexChain checks both token amounts against exact SPL balance deltas in integer base units. It requires pool ownership or matching SPL transfers in the same program invocation and rejects ambiguous attribution. [Trades by pool and time range](https://docs.coingecko.com/reference/pool-trades-contract-address-range)
3. **Estimate historical value.** LexChain multiplies the selected token quantity by the most recent eligible hourly USD close from the same pool. The candle must have traded, must have ended strictly before the swap, and can be at most 24 hours old. The report shows the source pool, interval, candle age, and coverage gaps. If the quote is missing or ambiguous, the corroborated movements remain available. [Pool OHLCV](https://docs.coingecko.com/reference/pool-ohlcv-contract-address)

The pool-specific approach gives smaller tokens and thinly traded pools the same evidence requirements as more liquid pairs. Coverage gaps appear in the report so users can see where the historical data runs out.

## Three real cases

The maintainer reported successful correlation across three real cases in the earlier acceptance run and confirmed that manual Render checks of WSOL/USDC and Wrapped FTT/USDC matched the local results. A fresh WSOL/USDC replay also matched the figures below, and its exported JSON passed SHA-256 verification. [Mission 0](docs/MISSION_00.md) · [Mission 1](docs/MISSION_01.md)

| Case | Pool | Public transaction signature |
| --- | --- | --- |
| Established pair (`conhecido`) | [WSOL/USDC · Raydium](https://www.geckoterminal.com/solana/pools/58oQChx4yWmvKdwLLZzBi4ChoCc2fqCUWBkwMihLYQo2) | [`3nf9rEgVMzXP8FDU9mcsYxBqkHMYQwKLwGFpjrHC3ki8wTBV3gPoKUye9YzgXuMahTxX4ZLM1h9rx5DtbqR857vY`](https://solscan.io/tx/3nf9rEgVMzXP8FDU9mcsYxBqkHMYQwKLwGFpjrHC3ki8wTBV3gPoKUye9YzgXuMahTxX4ZLM1h9rx5DtbqR857vY) |
| Long-tail token (`long-tail`) | [SAMO/USDC · Orca](https://www.geckoterminal.com/solana/pools/9vqYJjDUFecLL2xPUC4Rc7hyCtZ6iJ4mDiVZX7aFXoAe) | [`3Xz7LnmnWBAJsmdBxgFwfvAc7i77z59xfXurHRXrdACTpPhG1d4QZhn4Y6gQu84CrcDFSxSyNyvHgJK6fizRPjUt`](https://solscan.io/tx/3Xz7LnmnWBAJsmdBxgFwfvAc7i77z59xfXurHRXrdACTpPhG1d4QZhn4Y6gQu84CrcDFSxSyNyvHgJK6fizRPjUt) |
| Low-liquidity market (`iliquido`) | [Wrapped FTT (Sollet)/USDC · Raydium](https://www.geckoterminal.com/solana/pools/4C2Mz1bVqe42QDDTyJ4HFCFFGsH5YDzo91Cen5w5NGun) | [`c2ttqHa7CgFCy6mAw4TrkPiFcorXbRWKEAq5Nwiq1tUmxopE3Tg97g1ATLZyD7HS81dPhkApvUrNY7cSRZW7yXZ`](https://solscan.io/tx/c2ttqHa7CgFCy6mAw4TrkPiFcorXbRWKEAq5Nwiq1tUmxopE3Tg97g1ATLZyD7HS81dPhkApvUrNY7cSRZW7yXZ) |

| Manual Render check | Estimated USD | Hours without an eligible candle | Candle age |
| --- | ---: | ---: | ---: |
| WSOL/USDC | `9.91349892860562516782946` | 0/24 | 2750 s |
| Wrapped FTT/USDC | `0.30632319829552693777776` | 9/24 | 35 s |

Paste any of these signatures into the live demo, or use **Try an example** for SAMO/USDC. To replay with the local probe, use the case identifier and the corresponding `--signature`. Running the probe without `--signature` searches recent trades and may choose a different transaction. The linked mission notes also record a replay attempt that stopped at DNS resolution.

## Run locally

From the repository root, use Python 3.10 or later. Set `COINGECKO_PRO_API_KEY` and `SOLANA_RPC_URL` in the server environment for live analysis. Use a CoinGecko Pro key with access to the endpoints above and an HTTPS Solana mainnet RPC with the required transaction history. The local server also supports a private, Git-ignored `.env.local` with mode `0600`.

```sh
python3 -B -m scripts.web_mvp
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). With provider credentials configured, replay the bundled SAMO example with the probe.

```sh
python3 -B -m scripts.mission_00 --case long-tail --signature \
  3Xz7LnmnWBAJsmdBxgFwfvAc7i77z59xfXurHRXrdACTpPhG1d4QZhn4Y6gQu84CrcDFSxSyNyvHgJK6fizRPjUt
```

## Export and verify

- **Download JSON** saves canonical v2 evidence for the selected leg, including on-chain facts, estimate status, source details, and a SHA-256 digest of the canonical `evidencia` object. [Schema v2](schemas/evidence-v2.schema.json)
- **Download PDF** renders a readable report from the same validated JSON and prints its evidence digest.
- **Verify evidence** accepts v1 and v2 JSON in the browser UI. Supply a SHA-256 obtained through a trusted channel to detect replacement of both the evidence and the embedded digest. Verification checks format and integrity. Transaction authenticity requires independent source checks.

The command-line verifier runs offline, without provider credentials. Add `--sha256` followed by a trusted digest to check against that reference.

```sh
python3 -B -m scripts.verify_evidence lexchain-evidence.json
```

## Security, limits, and tests

The web flow requires only a public transaction signature. Provider credentials stay on the server, the CoinGecko key travels in a header to the official API over HTTPS, and the provider client rejects redirects. JSON verification and PDF rendering process uploaded evidence in memory without forwarding it to the providers. The backend limits request sizes, concurrency, and CoinGecko calls per process. [Operational details](web/README.md)

Coverage is limited to Solana mainnet and the corroborated pool leg. Use the earlier candle close as a historical reference. Determining the execution price or total transaction value requires separate analysis. Results depend on RPC retention, CoinGecko trade and OHLCV coverage, and the available API quota. Missing or ambiguous trades may prevent a report.

All **59 automated tests passed** locally with fixtures. The suite covers correlation, historical candle eligibility, evidence integrity, PDF export, and HTTP validation and quotas. Run it without provider credentials.

```sh
python3 -B -m unittest discover -s scripts
```
