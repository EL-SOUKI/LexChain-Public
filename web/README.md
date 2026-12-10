# LexChain Web MVP

Na raiz do repositório, execute `python3 -B -m scripts.web_mvp` e abra
`http://127.0.0.1:8000`. Use `--port` para escolher outra porta. O servidor
local usa a biblioteca padrão do Python e lê `SOLANA_RPC_URL` (HTTPS) e
`COINGECKO_PRO_API_KEY` no ambiente do servidor ou em `.env.local` privado
(modo `0600`). O navegador se comunica apenas com o servidor local.

A descoberta analisa até 24 contas graváveis que não aparecem como contas SPL
nos saldos da transação. Os deltas devem pertencer à pool ou corresponder a
transferências SPL exatas na mesma invocação. Quando mais de uma pool é
corroborada com contas SPL distintas, a interface oferece seleção explícita e
exibe somente a perna escolhida. O JSON v1 não é exportado pela interface
nesse caso, pois o envelope não registra que a perna faz parte de uma rota.
A descoberta depende da cobertura de pools e trades pela CoinGecko. Para a estimativa,
seleciona o mint que não é USDC em pares com USDC e o mint base da pool nos
demais pares. A ausência de candle elegível preserva os fatos corroborados.

O download mantém os bytes do envelope canônico v1. A interface aceita o
arquivo e um SHA-256 de referência opcional na seção **Verify evidence**.

Execute `python3 -B -m unittest discover -s scripts` para verificar o fluxo HTTP
com fixtures sintéticas, sem credenciais ou consultas externas.
