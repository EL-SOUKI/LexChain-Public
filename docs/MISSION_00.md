# Missão 0 — Reconstrução financeira histórica na Solana

Hackathon CoinGecko Long Tail, categoria Consumer Apps. Entrega em 15/12/2026.

**Missão 0: GO 3/3 informado após o ajuste das credenciais e de `maxSupportedTransactionVersion` para `1`.** O critério original exigia ao menos duas transações distintas com mint, quantidades dos dois lados do swap, timestamp e candle histórico corroborados.

## Reexecução na Missão 1

Em 09/12/2026 às 21:49:50 UTC, a sonda saiu com código 2. CoinGecko Pro e Solana RPC falharam na resolução DNS (`-3`) antes de HTTP. O resultado desta execução foi 0/3. As assinaturas do GO anterior não constavam na documentação nem nos scripts consultados.

| Caso | Assinatura fixa | Evidência nesta execução |
| --- | --- | --- |
| Conhecido · WSOL/USDC | Indisponível | RPC, trade e candle sem confirmação |
| Long-tail · SAMO/USDC | Indisponível | RPC, trade e candle sem confirmação |
| Ilíquido · Wrapped FTT/USDC | Indisponível | RPC, trade, candle e teste de fontes inativas sem confirmação |

`python3 -B -m unittest discover -s scripts` passou com 4 testes originais antes da extração e 16 no total após a mudança. A suíte usa dados simulados e cobre versões `legacy`, `0` e `1`, versão desconhecida, erros RPC, correlação e limites de precisão e de tempo.

## Evidência da execução original bloqueada

| Verificação | Resultado observado |
| --- | --- |
| `.env.local` | Modo `0600`. A regra `.env*` ignorou o arquivo em um repositório temporário com cópia do `.gitignore`. A pasta `.git` do workspace estava vazia e o índice e o histórico ficaram sem verificação. |
| CoinGecko Pro | Base oficial identificada. Chave Pro ausente no arquivo e nas variáveis reconhecidas. A sondagem de conectividade sem chave retornou erro de resolução DNS `-3`, antes de HTTP. Autorização e respostas de tokens, pools, OHLCV e fontes inativas ficaram sem confirmação. |
| RPC configurado | `getGenesisHash` retornou erro de resolução DNS `-3`, antes de HTTP. Mainnet e retenção histórica ficaram sem confirmação. |
| Testes locais | Quatro testes com dados sintéticos passaram. Cobrem a cadeia de correlação, divergências de mint, timestamp e quantidade, sinal e precisão dos deltas e exclusão de candles inválidos para a data. |

| Caso configurado | Identidade pública | Correlação |
| --- | --- | --- |
| Conhecido | [WSOL/USDC, Raydium](https://www.geckoterminal.com/solana/pools/58oQChx4yWmvKdwLLZzBi4ChoCc2fqCUWBkwMihLYQo2) | Bloqueada pelos provedores |
| Long-tail | [SAMO/USDC, Orca](https://www.geckoterminal.com/solana/pools/9vqYJjDUFecLL2xPUC4Rc7hyCtZ6iJ4mDiVZX7aFXoAe) | Bloqueada pelos provedores |
| Ilíquido | [Wrapped FTT (Sollet)/USDC, Raydium](https://www.geckoterminal.com/solana/pools/4C2Mz1bVqe42QDDTyJ4HFCFFGsH5YDzo91Cen5w5NGun). A página marca baixa liquidez. | Bloqueada pelos provedores |

As páginas públicas confirmam os pares configurados. Na execução original bloqueada ficaram sem evidência as assinaturas, as quantidades, o horário de cada swap e a cobertura de candles. A inatividade da pool de FTT também ficou sem evidência.

## Reprodução

Use Python 3.10 ou superior, sem dependências externas. Configure `COINGECKO_PRO_API_KEY` e `SOLANA_RPC_URL` no ambiente ou em `.env.local` privado. `COINGECKO_BASE_URL` é opcional e, se definida, deve apontar para `https://pro-api.coingecko.com/api/v3`.

```bash
python3 -B -m unittest discover -s scripts -v
python3 -B scripts/mission_00.py
python3 -B scripts/mission_00.py --case long-tail
```

A execução completa retorna JSON e código 0 para duas ou mais correlações, ou código 2 abaixo do limiar. O modo de descoberta usa os trades recentes de cada pool e tenta até quatro assinaturas distintas. Para fixar a reprodução, use `--case <caso> --signature <assinatura_publica>` para cada uma das três assinaturas corroboradas. A reconsulta requer acesso ao endpoint de trades por intervalo. [Trades da pool por intervalo](https://docs.coingecko.com/reference/pool-trades-contract-address-range)

O motor reutilizável `scripts.signature_analysis.analyze_signature` recebe a assinatura, a pool, o mint e os clientes Solana RPC mainnet e CoinGecko Pro já validados. O mint de contraparte tem USDC como padrão. O resultado registra rede, slot, versão quando informada, timestamp UTC, quantidades em `Decimal`, deltas em inteiros e proveniência. `cotacao_status` indica estimativa disponível, candle ausente, cotação ambígua ou fonte indisponível. Falhas na correlação geram `ProbeError`. O JSON da sonda serializa valores `Decimal` como texto para preservar a precisão.

## Critério de correlação

1. Confirmar o hash de gênese da mainnet e ler um slot finalizado. Fixar a pool e validar os mints do par nas relações da CoinGecko. Obter a transação finalizada pela assinatura do swap e conferir o sucesso, a presença da pool e a igualdade entre o `blockTime` do RPC e o timestamp do trade. [Estruturas RPC](https://solana.com/developers/docs/rpc/json-structures) · [Metadados de pool](https://docs.coingecko.com/reference/pool-address)
2. Comparar quantidades de entrada e saída com deltas de saldos SPL por índice de conta. Converter o número decimal do trade em unidades mínimas exatas e verificar mint, precisão, valor e sinal. A presença de deltas compatíveis corrobora a quantidade. Vários trades da pool com a mesma assinatura são tratados como ambíguos. Em uma transação com múltiplas pernas, pode haver vários índices correspondentes. O motor sinaliza essa ambiguidade e a atribuição a uma instrução de swap fica fora da análise.
3. Usar o fechamento horário em USD da pool fixada, com volume e preço positivos, encerrado estritamente antes do segundo da transação e com defasagem máxima de 24 h. Pedir apenas intervalos negociados e checar o fim do candle localmente. `before_timestamp` sozinho pode devolver o intervalo que contém o corte. Sem candle elegível, o caso fica sem avaliação. A estimativa é quantidade vezes o fechamento anterior. O preço efetivo do swap e a disponibilidade da série naquele instante ficam fora dessa verificação. [OHLCV por pool](https://docs.coingecko.com/reference/pool-ohlcv-contract-address)
4. Registrar número de candles e extremos de cobertura no retorno horário e contar os intervalos sem candle elegível nas 24 horas anteriores. Fazer uma consulta diária adicional com corte de 180 dias. Esse recorte mede alcance por pool. A CoinGecko documenta até seis meses por consulta e cobertura dependente do plano e do início do rastreamento. Para o caso ilíquido, comparar OHLCV do token com `include_inactive_source=false/true`. Essa opção pode escolher outra pool e exige confirmar a origem antes de atribuir o resultado à pool fixada. [OHLCV por pool](https://docs.coingecko.com/reference/pool-ohlcv-contract-address) · [OHLCV por token](https://docs.coingecko.com/reference/token-ohlcv-token-address)

## Recomendação

Para o aceite da Missão 1, registre e reexecute as três assinaturas fixas em um ambiente com acesso aos provedores. Use o FTT para medir o comportamento com baixa liquidez e registre explicitamente a ausência de preço quando a janela de 24 horas estiver vazia. Se a consulta com fontes inativas divergir, verifique a pool de origem antes de atribuir o resultado à pool de FTT.

### Regressões de vínculo SPL por pool

A correlação passou a validar os índices SPL e exigir propriedade pela pool ou
transferências CPI exatas na mesma invocação. A suíte local executou 34 testes
com fixtures, incluindo os 27 existentes. As regressões distinguem deltas
emprestados de pernas com contas SPL distintas. Sem novas consultas externas.

### Verificação local do transporte para publicação

A suíte `python3 -B -m unittest discover -s scripts` executou 56 testes com
sucesso, incluindo os 42 existentes. Os novos casos cobrem credenciais e
permissões do arquivo local, limites de corpo e de resposta, cotas, reação
ao HTTP 429, timeouts e preservação dos fatos quando a cotação falha. A
execução usou fixtures e não consultou os provedores.
