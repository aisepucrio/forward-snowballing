# Relatório da sessão 20261213T135123Z

- Modelo solicitado: `claude-opus-5-5`; retornado: claude-opus-5-5
- Parâmetros: {"max_tokens": 1024, "temperature": 0.0}
- Prompt caching: True; pausa entre rodadas: 0.0 s
- Rodadas: 5; itens por rodada: 18 (1 conjuntos de critérios × 18 artigos)
- Integridade da cadeia de hashes: OK em todas as rodadas

## Estabilidade das decisões entre rodadas

- Itens com decisão unânime: 100.0%
- Itens com inversão include↔exclude em alguma rodada: 0.0%
- Fleiss' κ entre rodadas: 1.0
- Respostas com algum critério sem Yes/No válido (error): 0; respostas só com o JSON, sem texto extra: 100.0%

## Estabilidade por critério (Yes/No)

| Critério | Itens unânimes | Itens com maioria Yes | Chamadas divergentes | Fleiss' κ |
|---|---|---|---|---|
| IC1 | 100.0% | 14 de 18 | 0 de 90 | 1.0 |
| IC2 | 100.0% | 10 de 18 | 0 de 90 | 1.0 |
| EC1 | 100.0% | 3 de 18 | 0 de 90 | 1.0 |

Respostas lidas por prompt.parse_criteria_response e decisão por prompt.is_selected (módulo do sistema).

## Tempo e tokens

| Rodada | Tempo total (s) | Latência p50 (ms) | p95 (ms) | TTFT p50 (ms) | Tokens in | Tokens out | Cache write | Cache read | Erros | Concordância c/ maioria |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 23.62 | 1210.7 | 1722.43 | 995.9 | 34440 | 872 | 0 | 0 | 0 | 100.0% |
| 2 | 22.803 | 1150.95 | 1775.4 | 960.55 | 34440 | 850 | 0 | 0 | 0 | 100.0% |
| 3 | 22.873 | 1159.07 | 1821.22 | 940.23 | 34440 | 909 | 0 | 0 | 0 | 100.0% |
| 4 | 23.223 | 1152.07 | 2123.43 | 909.02 | 34440 | 955 | 0 | 0 | 0 | 100.0% |
| 5 | 19.466 | 1023.49 | 1267.73 | 795.36 | 34440 | 747 | 0 | 0 | 0 | 100.0% |

Tempo total por rodada: média 22.4 s (dp 1.49), mín 19.47 s, máx 23.62 s.

Duração reportada pela API (p50): 795.0 ms; custo estimado total: US$ 0.7755.

## Isolamento da sessão (claude_code)

- Ferramentas carregadas: nenhuma; MCP: nenhum; plugins: ['cc-plugin-agents-md', 'cc-plugin-plugin-authoring', 'cc-plugin-privacy', 'cc-plugin-verbs']; versões do Claude Code: ['2.1.346']; turnos por chamada: {1: 90}
- Calibração (prompt mínimo): 589 tokens de entrada; variáveis de ambiente aplicadas: {'DISABLE_PROMPT_CACHING': '1', 'CLAUDE_CODE_DISABLE_CLAUDE_MDS': '1', 'CLAUDE_CODE_DISABLE_BUNDLED_SKILLS': '1', 'DISABLE_AUTOUPDATER': '1', 'CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC': '1'}

## Rodada escolhida para replay

- Rodada **3** — maior concordância com a decisão majoritária entre as N rodadas; desempate pelo tempo total de rodada mais próximo da mediana.
- SHA-256 do calls.jsonl dessa rodada: `ac8751f42a576c647a9b7621aeddf565864e8fc4e28034f6afdd787d9228a9c1`
