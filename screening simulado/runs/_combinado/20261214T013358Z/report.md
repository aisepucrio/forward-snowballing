# Análise conjunta: 7 sessões, 100 rodadas, 1800 chamadas

## Condições

- Entradas, config e código idênticos em todas as sessões: sim
- Mesma configuração de modelo: sim; mesmas variáveis de ambiente: sim
- Versões do Claude Code: ['2.1.346 (Claude Code)']; modelo retornado: ['claude-opus-5-5']
- Cadeias de hash íntegras: sim
- Calibração (tokens do prompt mínimo) por sessão: [589]

## Estabilidade das decisões

- Itens com decisão unânime em todas as rodadas: 100.0% (18 itens)
- Chamadas que divergiram da decisão majoritária do item: 0 de 1800 (taxa 0.0; limite superior 95% Clopper-Pearson: 0.001663)
- Fleiss' κ entre rodadas: 1.0 (18 itens completos)
- Respostas textualmente distintas por item: mediana 1.0 de 100
- Tentativas com erro: 0; itens com rodada faltando: 0
- Respostas com algum critério sem Yes/No válido (error): 0; respostas só com o JSON: 100.0%

## Estabilidade por critério (Yes/No)

| Critério | Itens unânimes | Itens com maioria Yes | Chamadas divergentes | Limite sup. 95% | Fleiss' κ |
|---|---|---|---|---|---|
| IC1 | 100.0% | 14 de 18 | 0 de 1800 | 0.001663 | 1.0 |
| IC2 | 100.0% | 10 de 18 | 0 de 1800 | 0.001663 | 1.0 |
| EC1 | 100.0% | 3 de 18 | 0 de 1800 | 0.001663 | 1.0 |

## Tempo e tokens

- Latência por chamada: p50 1349.03 ms, p95 2072.85 ms, máx 17070.54 ms
- TTFT: p50 1130.01 ms, p95 1802.53 ms
- Tempo por rodada: média 25.81 s (dp 2.97), mín 19.39 s, máx 42.47 s
- Tokens de entrada por chamada: 1699–2186; saída: p50 37.0
- Cache gravado/lido (total): 0 / 0
- Custo estimado pelo cliente: US$ 15.3908

## Por item

| Item | Título | Maioria | Concordância | Textos distintos | Latência p50 (ms) |
|---|---|---|---|---|---|
| S01 | A German Gold-Standard Dataset for Sentiment Analysis in Sof | include | 1.0 | 1 | 1328.27 |
| S02 | Automatic Generation of Explainability Requirements and Soft | exclude | 1.0 | 1 | 1470.81 |
| S03 | Different and similar perceptions of communication among sof | include | 1.0 | 1 | 1478.65 |
| S04 | Enhancing Agile Project Management for Remote Teams: A Graph | exclude | 1.0 | 1 | 1779.12 |
| S05 | Enhancing Sentiment Analysis with Transformers: Tackling Sar | exclude | 1.0 | 1 | 1321.43 |
| S06 | Modeling Communication Perception in Development Teams Using | include | 1.0 | 1 | 1312.91 |
| S07 | PSYCHO-EMOTIONAL IMPACT OF DIGITAL CONTENT ON BEHAVIOR CONSU | exclude | 1.0 | 1 | 2033.48 |
| S08 | Towards Trustworthy Sentiment Analysis in Software Engineeri | include | 1.0 | 1 | 1309.2 |
| S09 | Understanding the low inter-rater agreement on aggressivenes | include | 1.0 | 1 | 1318.15 |
| S10 | A Systematic Mapping Study of the Empirical Explicit Aspect  | exclude | 1.0 | 1 | 1288.82 |
| S11 | CNN-Based Automatic Prioritization of Bug Reports | include | 1.0 | 1 | 1329.32 |
| S12 | Can We Use SE-specific Sentiment Analysis Tools in a Cross-P | include | 1.0 | 1 | 1299.61 |
| S13 | Emotion-based analysis of programming languages on Stack Ove | include | 1.0 | 1 | 1292.03 |
| S14 | How are Hybrid Development Approaches Organized? - A Systema | exclude | 1.0 | 1 | 1345.16 |
| S15 | On Using Grey Literature and Google Scholar in Systematic Li | exclude | 1.0 | 1 | 1342.63 |
| S16 | Parallel Worlds: Repeated Initializations of the Same Team t | exclude | 1.0 | 1 | 1331.24 |
| S17 | Sentiment Analysis for Software Engineering: How Far Can Pre | include | 1.0 | 1 | 1279.35 |
| S18 | Assessment of off-the-shelf SE-specific sentiment analysis t | include | 1.0 | 1 | 1324.51 |