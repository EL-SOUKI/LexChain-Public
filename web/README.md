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

## Requisitos para publicação

- Execute em Linux com Python 3.10 ou superior, sob uma conta de serviço sem
  privilégios. Exponha o serviço pelo proxy reverso com TLS e HSTS. Use
  `127.0.0.1` quando o proxy compartilhar a rede local da aplicação. No
  Render, o proxy alcança a aplicação em `0.0.0.0:$PORT`. Sirva os arquivos
  pela lista de rotas da aplicação e valide o hostname público na borda.
- Use um gerenciador de segredos para injetar `SOLANA_RPC_URL` e
  `COINGECKO_PRO_API_KEY` no processo. Se usar `.env.local`, mantenha um arquivo
  regular de modo `0600`, com até 16 KiB, fora do pacote público. Revise a
  árvore, o histórico Git e os artefatos antes de publicar. Restrinja a saída
  HTTPS ao RPC autorizado da mainnet e a `pro-api.coingecko.com`. O cliente
  usa conexão direta e rejeita redirecionamentos.
- Na borda, imponha limites por cliente e globais, de conexões, cabeçalhos e
  corpo. Use 512 bytes para `/api/analyze` e 64 KiB para `/api/verify` e
  `/api/pdf`. Valide o enquadramento HTTP, armazene temporariamente o corpo antes
  do encaminhamento e envie um único `Content-Length`. Aplique prazos de
  leitura de cabeçalhos e corpo, e limite a resposta de análise na borda a
  35 segundos.
- Por processo, a aplicação aceita até 16 conexões atendidas em paralelo, duas
  análises simultâneas, 12 requisições de análise por minuto e 60 de verificação
  e PDF somadas por minuto. A leitura do corpo tem prazo de 5 segundos.
  Cada resposta de provedor tem limite de 2 MiB. As chamadas usam timeout de
  socket de até 5 segundos e compartilham o orçamento de 25 segundos da
  análise. A resolução DNS e a leitura dos cabeçalhos pelo cliente HTTP podem
  ultrapassar esse orçamento. Use o prazo da borda para limitar a espera do
  usuário e supervisão do processo para recuperar conexões presas.
- Ajuste `COINGECKO_RPM` ao plano e à margem disponível. A opção
  `--coingecko-rpm` tem precedência. O padrão local é 120 chamadas por
  minuto por processo. A cota inclui buscas sem cobertura. O
  servidor reutiliza metadados de mint dentro da análise e, ao receber HTTP
  429, pausa novas chamadas pelo `Retry-After` ou por 60 segundos quando o
  cabeçalho for inválido ou ausente. Cada réplica tem cotas independentes.
  Some os limites de todas as réplicas e de consumidores da mesma chave.
- Monitore latência, saturação e respostas 429, 502, 503 e 504 pela borda.
  Restrinja logs a rota normalizada, status e métricas. Exclua credenciais,
  URL do RPC, corpos e respostas brutas. A verificação e o PDF processam
  os arquivos em memória sem encaminhá-los aos provedores.
- Antes de abrir o acesso, confira se o plano CoinGecko autoriza a exibição
  pública, cobre os endpoints históricos usados e mantém a atribuição visível.
  Em homologação, valide com credenciais segregadas o exemplo SAMO/USDC,
  a seleção de pool, os downloads JSON/PDF e o comportamento dos limites na
  borda. A suíte local usa fixtures e a cotação depende da cobertura atual.

## Render

O [Blueprint](../render.yaml) usa a raiz do repositório, uma instância
`0.5c-512mb` (plano pago) e deploy automático por commit desativado. O
backend usa apenas a biblioteca padrão, portanto o build roda a suíte local.

| Configuração | Valor |
| --- | --- |
| Build | `python -B -m unittest discover -s scripts` |
| Start | `python -B -m scripts.web_mvp --host 0.0.0.0` |
| Health check | `GET /healthz` retorna 200 sem consultar provedores |
| `PORT`, `RENDER` | Preenchidas pelo Render |
| `PYTHON_VERSION` | `3.14.10` |
| `COINGECKO_RPM` | `60` como limite inicial por processo para homologação |
| `COINGECKO_PRO_API_KEY` | Chave Pro inserida em Environment |
| `SOLANA_RPC_URL` | URL HTTPS do RPC Solana mainnet inserida em Environment |

O Render redireciona HTTP público para HTTPS e termina TLS na borda. O
backend recebe HTTP interno, envia HSTS no Render e usa URLs relativas.
No Render, as credenciais vêm do ambiente e a inicialização rejeita
configuração ausente ou URL RPC inválida antes de abrir a porta. O health
check mede a resposta do processo e compartilha seus slots HTTP.
[TLS e redirecionamento](https://render.com/docs/tls) · [Health checks](https://render.com/docs/health-checks)

Dimensione a cota por minuto com margem para outros consumidores e para a
sobreposição de processos durante deploys. Reinícios zeram as janelas em
memória. Uma análise pode consultar até 24 pools candidatas antes das
consultas de mint, trades e candles. O limite de 60 RPM pode interromper
análises maiores ou concorrentes. Confirme os créditos mensais em separado,
pois todos os status consomem o limite por minuto e HTTP 200 consome
crédito mensal. [Créditos CoinGecko](https://support.coingecko.com/articles/1864417806-how-does-Coingecko-api-count-the-api-usage-credit)

Antes de abrir ao público, valide em homologação o redirecionamento
HTTPS, o health check, o acesso aos provedores e os limites na borda
descritos acima. Se houver proxy adicional, restrinja o acesso direto à
origem. O servidor HTTP da biblioteca padrão requer essas proteções para
este uso. [Documentação do Python](https://docs.python.org/3.14/library/http.server.html)
