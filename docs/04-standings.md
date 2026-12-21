# Etapa 04 — Motor de classificação e API
## Objetivo
Calcular tabelas reproduzíveis, respeitando regras de cada fase e fornecendo base única para histórico, simulador e previsões.
## Semânticas de recorte (explícitas na UI)
- round: jogos contáveis associados a rodadas com sequência ≤ N, mesmo se disputados depois (retrospectivo, não fotografia daquele dia).
- chronological: resultados publicados/conhecidos até timestamp (e evento efetivo); ajustes efetivos e conhecidos até data. Exige histórico de disponibilidade verificável; se inexistente, usar modo retrospective_date baseado em data de jogo com aviso de reconstrução, não declarar fotografia contemporânea.
- games_played: série por N-ésima partida efetivamente realizada de cada clube, útil para campanas com jogos atrasados; empate de data sem horário usa ordem nominal estável e aviso. Não confundir com tabela global na mesma data.
Consulta dataset_version fixa com revisões até versão; timestamp as_of distingue conhecimento da data esportiva. Penalidades entram conforme cutoff do modo; no recorte round, usar mapping validado para rodada efetiva ou informar incompletude, sem aplicar penalidade final retroativamente.
## Motor
Input: participantes da fase, regras validadas, lista de fatos match result, cartões quando disponíveis e adjustments. Output StandingsRow: club_id, position?, played, won, drawn, lost, gf, ga, gd, earned_points, adjustment_points, points, points_per_game?, efficiency?, home/away splits, unresolved_tie_group?. 
3/1/0 onde definido: P=3W+D+ajustes; aproveitamento esportivo=(3W+D)/(3J), não inclui penalidade; PPG oficial=P/J, null quando J=0. Generalizar ao score config. Inicializar clubes com zero partidas. Somatório jogos=2×matches, GF total=GA total, W total=L total, D total=2×empates.
Ordenar grupos empatados por critérios oficiais em sequência; confronto direto requer grupo elegível (ex.: dois clubes) e partidas exigidas; cartões faltantes ou sorteio não documentado provocam unresolved_tie_group, rank compartilhado conforme contrato e status provisional=true; ordenar exibição por ID só para estabilidade, não como desempate esportivo. Vagas dependentes de empate não resolvido ficam indeterminadas. Exibir status de lacuna.
A fonte oficial da Série A 2027 indica desempate por vitórias, saldo, gols pró, confronto direto quando dois empatados, cartões vermelhos, amarelos e sorteio; implementar somente com regra daquele ano confirmada. Fonte: https://www.cbf.com.br/futebol-brasileiro/noticias/campeonato-brasileiro-serie-a/a/conselho-tecnico-cbf-apresenta-novidades-do-brasileirao-de-2027 . Série B 2026 possui playoffs com regras próprias, não usar a tabela como definição final do acesso: https://stcbfsiteprdimgbrs.blob.core.windows.net/img-site/cdn/REC_Brasileiro_Serie_B_2026_85d55b9f72.pdf .
## API
GET /stages/{id}/standings?mode=round&round=30&dataset_version=123 (ou mode=chronological&as_of=...; default latest published). GET /stages/{id}/standings/rounds?from=1&to=38. GET /clubs/{id}/campaigns?season_id&stage_id&axis=round|games_played. GET /stages/{id}/outcomes: posições configuradas, status confirmed/provisional/unknown. DTOs meta comum + expected_matches, played_matches, missing_matches, criteria_coverage.
Exemplo sintético:
```json
{"data":[{"club_id":"00000000-0000-4000-8000-000000000001","position":1,"played":30,"won":19,"drawn":7,"lost":4,"gf":50,"ga":23,"gd":27,"earned_points":64,"adjustment_points":0,"points":64,"points_per_game":2.1333,"efficiency":0.7111}],"meta":{"dataset_version":123,"ruleset_version":"demo-v1","mode":"round","round":30,"provisional":false,"warnings":[]}}
```
## Persistência e performance
standings_snapshot(id, stage_id, mode, cutoff_key, dataset_version, ruleset_id, computed_at, status, algorithm_version); standings_row(snapshot_id, participation_id, métricas, rank_info) unique snapshot+participation. Cache key inclui edition/stage/mode/round/date/version/algorithm. SQL aggregations/CTEs para extração dos fatos, motor puro Python para aplicar critérios complexos. Atualização assíncrona por evento; publicar snapshot completo em uma transação; índice unique do recorte. Não aplicar cache velho como se fosse novo.
## Testes e aceitação
- Fixtures pequenas com empates simples, 2/3 equipes empatadas, confronto direto parcial, cartões faltantes, sorteio, WO conforme regras, times sem jogos, dedução/retificação e jogo adiado.
- Testes de propriedades: invariantes de soma; ordem de entrada não altera tabela; simular fatos reais retorna mesmo resultado.
- Pelo menos duas tabelas finais certificadas da etapa 03 batem integralmente com referência oficial ou têm exceções documentadas e bloqueiam certified; conferir recorte de rodada intermediária independentemente.
- APIs diferenciam rodada de data, não apresentam valores não resolvidos como definitivos, respeitam versão e tratamento de cache.
## Artigo
04-standings-engine.md — "Rebuilding football standings from first principles": algoritmo, SQL, regras históricas e testes de propriedades.
