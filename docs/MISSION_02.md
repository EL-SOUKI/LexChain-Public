# Missão 2 — Aceite da exportação de evidências

**Aceite offline verificado.** `python3 -B -m unittest discover -s scripts` passou com 22 testes, incluindo os 16 anteriores disponíveis no workspace. Os seis novos testes cobrem determinismo, precisão decimal e limite SPL de 64 bits, ausência de cotação, cobertura, adulteração, esquema incompatível e execução do verificador em uma pasta isolada com apenas seu script e o schema. Os dados dos provedores são simulados nos testes. [Testes](../scripts/test_evidence.py) · [Aceite anterior](MISSION_01.md)

## Uso offline

Para exportar uma tentativa de um relatório JSON já salvo da sonda, use o nome do caso e a assinatura pública registrada.

```bash
python3 -B scripts/export_evidence.py --case conhecido --signature "$ASSINATURA" < relatorio.json > evidencia.json
python3 -B scripts/verify_evidence.py evidencia.json
python3 -B scripts/verify_evidence.py evidencia.json --sha256 "$SHA256_CONFIAVEL"
```

Para um JSON com apenas o resultado de `analyze_signature`, omita os dois argumentos da exportação. Em Python, `scripts.export_evidence.export_evidence(resultado)` retorna os bytes do artefato. O verificador precisa de `scripts/verify_evidence.py` e `schemas/evidence-v1.schema.json` na mesma estrutura relativa e usa a biblioteca padrão. Em caso de sucesso, imprime o resumo e retorna código 0. Em caso de falha de verificação, retorna 1.

## Contrato v1

O schema separa fatos on-chain corroborados, estimativas históricas, limitações e proveniência. Deltas SPL em unidades mínimas são inteiros com sinal representados como texto. Quantidades, preços, estimativas e os cinco valores numéricos de OHLCV também são gravados como texto decimal. Os timestamps numéricos são segundos Unix e o horário do evento também consta em ISO 8601 UTC. O candle é `[início, abertura, máxima, mínima, fechamento, volume]`. A proveniência registra provedor, endpoint relativo ou método, pool e parâmetros relevantes. A cobertura inclui a contagem de candles, os extremos e as lacunas da janela. Quando a cobertura é desconhecida, o campo vale `null`. A ausência de cotação mantém os fatos e registra o estado e o motivo disponíveis. [Schema JSON v1](../schemas/evidence-v1.schema.json)

O SHA-256 em hexadecimal minúsculo cobre somente o objeto `evidencia`, incluindo a versão. Serialize em UTF-8 sem BOM, com chaves de objetos ordenadas lexicograficamente, ordem dos arrays preservada, caracteres Unicode sem escape quando permitidos pelo JSON e separadores `,` e `:` sem espaços. O cálculo exclui a quebra de linha. O arquivo completo aplica as mesmas regras ao envelope `{"evidencia":...,"sha256":...}` e termina em um único LF.

O resumo embutido detecta alterações sem um novo cálculo. Para detectar a substituição conjunta do conteúdo e do resumo, forneça um SHA-256 obtido de uma fonte confiável. A verificação offline confere o contrato e a integridade do arquivo. A corroboração dos dados com as fontes ocorre no motor de análise.
