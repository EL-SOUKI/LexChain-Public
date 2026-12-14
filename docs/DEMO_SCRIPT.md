# LexChain demo script

**CoinGecko Long Tail Hackathon · Consumer Apps**

Open the [live demo](https://lexchain-argo.onrender.com) before recording and load the SAMO/USDC example once. Prepare JSON and PDF for the download segment only if exports are authorized and enabled. If a provider times out during the recording, identify any authorized saved result as a previous run. Use the values shown in the report you present.

## 0:00–0:25 · The problem

*Show the home page.*

“If you look up an old Solana swap, a transaction signature tells you which transaction to inspect. To understand what happened in a smaller market, you still have to identify the pool, match the token movements, and find a price from before the swap. LexChain puts that evidence into one report.”

## 0:25–1:00 · The long-tail trade

*Read and accept the displayed Terms of Use, then click **Try an example**. Open a corroborated pool if the selector appears.*

“This is SAMO against USDC on Orca. LexChain reads the finalized Solana transaction and matches it to a trade in the same pool using CoinGecko Pro. It checks the signature, block time, and exact amounts for both mints against the SPL token movements.”

## 1:00–1:40 · The historical estimate

*Show **Corroborated SPL token movements**, **Historical estimate**, and **Hourly coverage**.*

“Here are the token movements and their raw integer deltas. The estimate uses the latest traded hourly close from this pool that ended strictly before the swap, within a 24-hour lookback. You can see the candle’s age and where coverage is missing. When there’s no eligible candle, the report can still show the corroborated movements. Each report covers the selected pool leg.”

## 1:40–2:30 · Keep and verify the evidence

*When downloads are enabled, download JSON and PDF and show the evidence SHA-256. While downloads are paused, show the pause notice and use a previously issued report you are authorized to use or a fixture for the verification segment. Upload the JSON in **Verify evidence**, paste its trusted digest and click **Verify integrity**.*

“The PDF is readable, and the JSON carries the data and provenance for the same pool leg. The verifier checks the JSON and its SHA-256. Comparing the result with a digest you already trust helps detect a replacement of both the file contents and the embedded digest. To authenticate the transaction itself, check the source data.”

## 2:30–2:50 · Close

*Show the three cases in the README.*

“Earlier online acceptance covered a familiar WSOL pair, SAMO, and a low-liquidity Wrapped FTT pool. LexChain gives you a record of what the transaction and the market data support, with gaps visible in the report.”
