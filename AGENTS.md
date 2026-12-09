# LexChain

- Siga o AGENTS.md global e comunique-se em português brasileiro.
- Mantenha credenciais no ambiente ou em `.env.local`, com permissão `0600`. Nunca registre valores, URLs privadas ou respostas brutas dos provedores.
- Correlacione ativos por rede e mint. Preserve quantidades inteiras em unidades mínimas e use UTC para timestamps.
- Para estimativas históricas, use candles negociados e inteiramente encerrados antes do evento. Registre pool, intervalo, idade e lacunas de cobertura.
- Execute `python3 -B -m unittest discover -s scripts` ao alterar a validação da Missão 0. Registre a evidência em `docs/MISSION_00.md`.
