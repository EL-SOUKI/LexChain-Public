# LexChain

**CoinGecko Long Tail Hackathon · Consumer Apps**

LexChain turns a finalized Solana swap signature into a pool-level analysis. It shows which tokens moved, how much moved, and whether the pool has enough historical market data to estimate a USD value at the time. You can verify existing evidence files and download new ones when exports are enabled.

[Live demo on Render Free](https://lexchain-argo.onrender.com) · [Demo video (1:45)](https://youtu.be/X3iPwaNV1e8) · [Three real cases](#three-real-cases)

Render Free may take about a minute to start after 15 minutes without traffic. [Render Free limits](https://render.com/docs/free#free-web-services)

Public JSON and PDF downloads are paused by default. Analysis and verification of existing evidence remain available.

## Why this matters

A wallet history shows that a swap happened. To understand an older trade in a thin market, you still need to identify the pool, match the token movements, and find a usable price from that time. A ticker can refer to different tokens, and trading gaps can make a current or stale quote misleading.

Read and accept the current Terms of Use, then click **Try an example** to run SAMO/USDC. To use your own signature, paste it and click **Analyze swap**. The report displays the selected pool, corroborated SPL movements, historical coverage, and any available USD estimate. When multiple legs can be corroborated independently, choose a pool to inspect that leg. [Terms of Use and Privacy Notice](web/terms.html)

## Screenshots

Desktop and mobile screenshots of the public SAMO/USDC example from an earlier run of the live Render demo, before versioned terms acceptance and the default download pause. [Powered by CoinGecko API](https://www.coingecko.com/en/api).

![Desktop view of the live SAMO/USDC evidence report](docs/lexchain-desktop.png)

![Mobile view of the live SAMO/USDC evidence report and verification form](docs/lexchain-mobile.png)

## How it works

The HTML, CSS, and JavaScript interface calls a same-origin Python backend. The backend queries Solana RPC and CoinGecko Pro, then serves the analysis, JSON verification, and PDF rendering. It uses the Python standard library. [Web backend](scripts/web_mvp.py) · [Analysis engine](scripts/signature_analysis.py) · [Render configuration](render.yaml)

### How CoinGecko API is used

LexChain looks up candidate pools and their token metadata on the `solana` network, identifying each token by mint. It matches a pool trade by transaction signature, block time, and both token amounts. [Pool metadata](https://docs.coingecko.com/reference/pool-address) · [Token metadata](https://docs.coingecko.com/reference/token-data-contract-address) · [Trades by pool and time range](https://docs.coingecko.com/reference/pool-trades-contract-address-range)

For the historical USD estimate, LexChain multiplies the selected token quantity by the most recent eligible hourly close from that pool. The candle must have traded, ended strictly before the swap, and closed within the preceding 24 hours. The report shows the candle age and coverage gaps. When the quote is missing or ambiguous, the corroborated token movements remain available. [Pool OHLCV](https://docs.coingecko.com/reference/pool-ohlcv-contract-address)

### How Solana is used

The backend confirms mainnet with `getGenesisHash` and reads the finalized transaction with `getTransaction`. It checks writable accounts for candidate pools and calculates exact SPL balance deltas in integer base units. Pool ownership or matching SPL transfers in the same program invocation are required to attribute a movement. Ambiguous matches are rejected. Analysis is read-only and requires only a public transaction signature. [Solana RPC](https://solana.com/docs/rpc/http/gettransaction)

## Built during the hackathon

The repository records the historical swap probe and evidence verifier from December 9, 2026, followed by the web interface, pool selection, JSON and PDF downloads, and the Render demo. [Initial implementation and acceptance](docs/MISSION_00.md) · [Offline evidence format](docs/MISSION_02.md) · [Web implementation](web/README.md)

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

Data provided by [CoinGecko](https://www.coingecko.com/en/api). LexChain calculates the estimates from the same pool's earlier hourly close.

Paste any of these signatures into the live demo, or use **Try an example** for SAMO/USDC. To replay with the local probe, use the case identifier and the corresponding `--signature`. Running the probe without `--signature` searches recent trades and may choose a different transaction. The linked mission notes also record a replay attempt that stopped at DNS resolution.

## Run locally

From the repository root, use Python 3.10 or later. For live analysis, configure a key for the CoinGecko Pro API with access to the endpoints above and an HTTPS Solana mainnet RPC with the transaction history you need. Set `COINGECKO_PRO_API_KEY` and `SOLANA_RPC_URL` in the server environment, or copy the blank [configuration template](.env.example) into a private local file and fill it in there.

```sh
(umask 077; cp -n .env.example .env.local)
chmod 600 .env.local
```

```sh
python3 -B -m scripts.web_mvp
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). With provider credentials configured, replay the bundled SAMO example with the probe.

```sh
python3 -B -m scripts.mission_00 --case long-tail --signature \
  3Xz7LnmnWBAJsmdBxgFwfvAc7i77z59xfXurHRXrdACTpPhG1d4QZhn4Y6gQu84CrcDFSxSyNyvHgJK6fizRPjUt
```

## Export and verify

Public JSON and PDF downloads are paused by default. Online analysis still shows the pool leg, historical estimate and coverage. **Verify evidence** still accepts files you already have. The server returns only the fields used for display while downloads are paused, including the historical close but excluding the raw OHLCV candle, source endpoints and evidence digest.

When the operator enables downloads, the report offers both formats.

- **Download JSON** saves canonical v2 evidence for the selected leg, including on-chain facts, estimate status, source details, and a SHA-256 digest of the canonical `evidencia` object. [Schema v2](schemas/evidence-v2.schema.json)
- **Download PDF** renders a readable report from the same validated JSON and prints its evidence digest.
- **Verify evidence** accepts v1 and v2 JSON in the browser UI. Supply a SHA-256 obtained through a trusted channel to detect replacement of both the evidence and the embedded digest. Verification checks format and integrity. Transaction authenticity requires independent source checks.

The command-line verifier runs offline, without provider credentials. Add `--sha256` followed by a trusted digest to check against that reference.

```sh
python3 -B -m scripts.verify_evidence lexchain-evidence.json
```

### Market data attribution and export rights

[Powered by CoinGecko API](https://www.coingecko.com/en/api). The interface and PDF link to CoinGecko next to the historical estimate. New JSON reports include the credit and URL in `evidencia.proveniencia.atribuicao_coingecko`, covered by the evidence SHA-256. Transaction data is credited separately to Solana RPC. Use the current verifier with new exports. It also accepts earlier v1 and v2 reports with their original digests. JSON and PDF can include individual OHLCV values and derived USD estimates.

Confirm that the applicable CoinGecko plan permits public display for this deployment and authorizes both report formats before enabling downloads. The [operator guide](web/README.md#controle-de-exportações-públicas) describes the environment setting and review of the [Terms of Use and Privacy Notice](web/terms.html). [API terms](https://www.coingecko.com/en/api_terms) · [Licensing guidance](https://support.coingecko.com/articles/1043089972-what-are-the-differences-between-commercial-and-custom-licenses) · [Attribution guide](https://brand.coingecko.com/resources/attribution-guide)

## Security, limits, and tests

The web analysis flow requires a public transaction signature and explicit acceptance of the current Terms of Use. Provider credentials stay on the server, the CoinGecko key travels in a header to the official API over HTTPS, and the provider client rejects redirects. JSON verification and PDF rendering process uploaded evidence in memory without forwarding it to the providers. The backend limits request sizes, concurrency, and CoinGecko calls per process. [Operational details](web/README.md)

Coverage is limited to Solana mainnet and the corroborated pool leg. Use the earlier candle close as a historical reference. Determining the execution price or total transaction value requires separate analysis. Results depend on RPC retention, CoinGecko trade and OHLCV coverage, and the available API quota. Missing or ambiguous trades may prevent a report.

The automated tests use local fixtures and cover correlation, historical candle eligibility, attribution, evidence integrity, export settings, and HTTP validation and quotas. Run them without provider credentials.

```sh
python3 -B -m unittest discover -s scripts
```
