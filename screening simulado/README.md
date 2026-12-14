# Experimento de triagem com LLM: execuções pré-computadas com replay auditável

Este diretório gera, registra e reproduz as classificações (inclusão/exclusão) feitas por uma LLM, para que o experimento com participantes use respostas reais gravadas antes, sem depender do provedor durante a sessão.

## O que se afirma aos revisores

1. Toda resposta mostrada aos participantes é uma saída real do modelo, obtida com o modelo identificado pelo nome completo, com a configuração fixa e com o prompt registrado (hash SHA-256).
2. O conjunto completo foi classificado em N rodadas independentes (requisições novas, sem histórico compartilhado), o que permite caracterizar a variabilidade de decisões, latência e tokens.
3. O replay reproduz o conteúdo e o ritmo do streaming de uma dessas rodadas reais, escolhida por uma regra definida a priori (`analyze.py`).
4. Os logs são encadeados por hash e podem ser verificados por terceiros (`verify.py`). O que cada participante viu fica registrado e vinculado ao registro original (`replay_served.jsonl`).

Isto não afirma que uma execução ao vivo produziria saídas idênticas. Uma execução ao vivo também não é reprodutível (o não determinismo da API persiste mesmo com temperature=0). O replay elimina essa fonte de variação entre os participantes.

## Prompt e leitura da resposta (iguais ao sistema)

O prompt é montado por `src/prompt.py`, o módulo de contrato do sistema, copiado sem nenhuma alteração. O SHA-256 dele fica no manifest de cada sessão (`prompt_contract`). O harness chama `prompt.generate_messages(artigo, critérios, extra_prompt="")` com o artigo contendo só título e resumo. A mensagem `system` vai por `--system-prompt-file` e a `user` vai pelo stdin do `claude -p`. A resposta é lida por `prompt.parse_criteria_response`, e a seleção é decidida por `prompt.is_selected`. Nenhuma regra é implementada no harness.

Os critérios vêm de `data/criterios.csv`: o tipo Inclusão vai para `Inclusion` e o tipo Exclusão para `Exclusion`, com o texto original.

As sessões do desenho v1 (prompt próprio do harness, 12–13/12/2026) e o prompt usado nelas estão arquivados em `runs/_v1_decisao_global/` e não entram na análise.

## Estrutura

```
config/experiment.yaml     modelo (snapshot), parâmetros, N, cache, pausas, caminhos
prompts/system.md          instruções + {{CRITERIA}}
prompts/user_template.md   {{PAPER_ID}}, {{TITLE}}, {{ABSTRACT}}
data/estudos.csv           estudos reais (Título, Resumo); IDs S01..S18 pela ordem das linhas
data/_exemplo_papers.csv   exemplo antigo, não usado
data/criterios.csv         critérios reais (IC1, IC2, EC1), lidos direto do CSV
data/_exemplos_criteria/   exemplos antigos, não usados
src/run_batch.py           executa as N rodadas e grava os logs
src/analyze.py             concordância, latência, tokens, cache; escolhe a rodada de replay
src/verify.py              verificação independente de integridade
src/replay.py              serve as respostas gravadas com o mesmo ritmo
src/analyze_combined.py    análise conjunta de várias sessões com a mesma configuração (confere hashes antes de juntar)
runs/<sessão>/             manifest.json, session.log, run_XX/calls.jsonl, analysis/, replay_served.jsonl
```

## Passo a passo (Windows, PowerShell, com a assinatura do Claude Code)

```powershell
python -m venv .venv; .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 1. Teste do parser sem gastar a assinatura (troque executable no config por ["python", "tests/fake_claude.py"])
#    ou teste o pipeline inteiro com o mock:
python src/run_batch.py --provider mock --runs 3 --pause 0

# 2. Teste real pequeno (1 rodada, sem pausa) para conferir que o claude -p responde:
python src/run_batch.py --runs 1 --pause 0

# 3. Execução completa (N rodadas do config)
python src/run_batch.py

# 4. Análise e escolha da rodada de replay
python src/analyze.py runs/<sessão>

# 5. Verificação (os revisores podem rodar o mesmo comando)
python src/verify.py runs/<sessão>
```

Apague as sessões de teste (`runs/*_MOCK` e a do passo 2) antes de congelar o pacote.

Congele `config/`, `prompts/`, `data/` e `src/` (por exemplo, com um commit git com tag) antes da sessão real. O manifest guarda o hash de cada um desses arquivos.

## Provedor claude_code (assinatura, sem chave de API)

Cada classificação é um processo `claude -p` novo, isolado e descartável:

- `--system-prompt-file`: substitui todo o prompt de sistema do Claude Code pelo nosso `prompts/system.md`.
- `--disallowedTools "*"`, `--strict-mcp-config` e `--disable-slash-commands`: sem ferramentas, MCP, skills ou comandos.
- `--setting-sources project` com um diretório de trabalho vazio: não carrega hooks nem configurações do usuário.
- `--no-session-persistence` e `--max-turns 1`: sessão de um turno que não é salva.
- `--model` com o nome completo do modelo e `--effort` fixo (o valor fica registrado).

O que fica registrado, além dos campos gerais:

- o evento `system/init`, com as ferramentas, MCP e plugins carregados e a versão do Claude Code. O relatório tem uma seção "Isolamento" que deve mostrar "nenhuma/nenhum";
- `duration_ms`, `duration_api_ms`, `num_turns` e `total_cost_usd` (estimativa do cliente) do evento `result`;
- os eventos `api_retry`;
- os pedaços de raciocínio (`thinking_chunks`) separados dos pedaços de resposta;
- o fluxo bruto completo de cada processo, com o instante de cada linha, em `run_XX/raw/`. O hash desse arquivo vai no registro encadeado.

Limitações a declarar no artigo:

- O Claude Code não expõe temperature, top_p nem max_tokens. A variabilidade medida nas N rodadas é a do modelo nas condições padrão.
- `total_ms` conta a partir do início do processo, então inclui a inicialização do CLI. `duration_api_ms` isola o tempo de API. O replay usa `total_ms`, o tempo que um usuário real esperaria.
- Não existe `request_id` de API. A rastreabilidade é feita pelo `session_id` e pelo `response_id` (`msg_...`).
- O cache de prompt é gerenciado pelo próprio Claude Code. O uso real aparece nos campos `cache_*`.
- O uso conta nos limites da assinatura. Bloqueios por limite aparecem como `api_retry`/erro no log, e a chamada é refeita até `max_retries`.
- Confira se `~/.claude/CLAUDE.md` existe. O tamanho de `input_tokens` deve ser constante para o mesmo conjunto de critérios. Se vier maior que o esperado, há contexto extra entrando.

## O que cada registro de `calls.jsonl` contém

Ids da sessão, da rodada e da ordem; conjunto de critérios; artigo; modelo solicitado e retornado; parâmetros; hashes do system prompt e da mensagem; `request_id` e `response_id` do provedor; horário de envio e de recebimento (UTC); `ttft_ms`; `total_ms`; `chunks` (cada pedaço de texto com seu instante em ms, usado no replay); tokens de entrada e saída; tokens de escrita e de leitura de cache; usage bruto; `stop_reason`; resposta bruta; decisão interpretada; tentativa e status. Erros e retries também são registrados. Cada registro inclui o hash do anterior.

## Decisões de método a reportar no artigo

- **Cache.** No provedor claude_code, `DISABLE_PROMPT_CACHING=1` desliga o cache de prompt. Toda chamada, em todas as rodadas, roda na mesma condição (sem cache). Sem isso, o cache de 1 h faria a rodada 2 ler o prompt gravado na rodada 1 e ficar artificialmente mais rápida. Os campos `cache_*` dos logs confirmam que o cache ficou desligado.
- **Calibração.** No início de cada sessão, uma chamada com prompt mínimo mede quantos tokens o ambiente do Claude Code acrescenta ao contexto. O valor fica em `manifest.json` → `calibration_probe` e deve ser reportado.
- **Ordem.** Embaralhada por rodada, com semente registrada.
- **Rodada de replay.** Uma rodada fixa para todos (padrão). Se preferir sortear uma rodada por participante, use `Replayer(session, run=k)` e registre o sorteio.
- **Divulgação aos participantes.** Se eles não forem informados de que as respostas são pré-gravadas, consulte o comitê de ética sobre o debriefing.
- **Validação opcional.** Faça algumas chamadas ao vivo na janela do experimento e mostre que caem dentro da distribuição gravada (por exemplo, TOST para latência, com margem definida antes).

## Outros provedores

Implemente em `src/providers.py` uma classe com `stream()` que emita os mesmos eventos normalizados (`start`, `delta`, `end`).

## Rodadas adicionais (caracterização)

As rodadas extras são feitas em sessões de 10, com o config e o código sem alteração (`python src/run_batch.py`, repetido). Assim, toda sessão é independente e verificável, e uma sessão interrompida (por limite de uso, por exemplo) pode ser descartada e refeita sem afetar as outras. A análise conjunta (`python src/analyze_combined.py --all`) só junta sessões cujos manifests registram hashes idênticos de entradas, config e código.

A rodada de replay é a escolhida pela regra do `analyze.py` na primeira sessão completa do desenho v2, definida antes das sessões extras. As sessões extras só caracterizam a variabilidade.

## Sessões incluídas e interrupções

O pacote contém as 7 sessões válidas do experimento, que somam 100 rodadas completas (1.800 chamadas). Todas usaram os mesmos arquivos de entrada, config e código, conferidos pelos hashes registrados nos manifests.

| Sessão | Rodadas completas | Planejadas | Pausa entre rodadas | Observação |
|---|---|---|---|---|
| 20261213T135123Z | 5 | 5 | 0 s | — |
| 20261213T141141Z | 5 | 5 | 0 s | — |
| 20261213T144021Z | 30 | 30 | 0 s | — |
| 20261213T145532Z | 16 | 30 | 0 s | Interrompida na rodada 17 pelo limite de uso de 5 horas da assinatura do Claude Code ("You've hit your 5-hour limit"). A rodada 17 ficou incompleta (5 chamadas ok, 17 tentativas com erro), não foi registrada no manifest e foi retirada da análise. As rodadas 1–16 estão completas e verificáveis. |
| 20261214T010733Z | 1 | 44 | 30 s | Interrompida manualmente durante a pausa após a rodada 1, para continuar sem pausa. Nenhuma rodada ficou incompleta. |
| 20261214T011141Z | 42 | 42 | 1 s | — |
| 20261214T013206Z | 1 | 1 | 1 s | — |

A pausa entre rodadas variou entre as sessões (passada pela opção `--pause` da linha de comando, sem alterar o config). Como o cache de prompt estava desligado (`DISABLE_PROMPT_CACHING=1`, com 0 tokens gravados e lidos em todas as chamadas), a pausa não afeta as condições de cada chamada.

As pastas citadas acima como arquivo do desenho anterior (`runs/_v1_decisao_global/`, `runs/_piloto/`) e a rodada descartada não fazem parte deste pacote.
