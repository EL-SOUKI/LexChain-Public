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
exibe somente a perna escolhida. Tanto com uma como com várias pools
corroboradas, o download JSON v2 registra em `evidencia.escopo` a pool
selecionada, as demais pools corroboradas observadas (ordenadas por endereço)
e `operacao_completa: false`. Uma lista vazia significa que a descoberta não
corroborou outras pools com os dados disponíveis. Para várias pools, o HTTP 409
mantém `pools` para visualização e oferece em `downloads` o JSON canônico de
cada perna, indexado pelo endereço de sua pool.

A descoberta depende da cobertura de pools e trades pela CoinGecko. Para a estimativa,
seleciona o mint que não é USDC em pares com USDC e o mint base da pool nos
demais pares. A ausência de candle elegível preserva os fatos corroborados.

O download preserva os bytes canônicos do envelope. O SHA-256 cobre o objeto
`evidencia`, incluindo o escopo no v2. A seção **Verify evidence** aceita
arquivos v1 e v2 e um SHA-256 de referência opcional. Essa verificação roda
no servidor local, sem consultar provedores. Também é possível verificar o
arquivo offline pela linha de comando, com o script e os schemas na
estrutura original do repositório.

```sh
python3 -B -m scripts.verify_evidence lexchain-evidence.json --sha256 DIGEST_DE_REFERENCIA
```

O exportador de relatórios históricos continua gerando v1 por padrão.

Execute `python3 -B -m unittest discover -s scripts` para verificar o fluxo HTTP
com fixtures sintéticas, sem credenciais ou consultas externas.


**Download PDF** gera um relatório paginado em inglês para a perna exibida.
O servidor local valida os bytes canônicos do mesmo JSON e confere o digest
exibido antes de gerar o PDF. O PDF registra o SHA-256 do objeto de evidência
JSON. Confirmar a autenticidade da transação exige validação independente.
