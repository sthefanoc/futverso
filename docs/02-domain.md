# Etapa 02 — Modelagem de competições e partidas
## Objetivo
Modelar histórico, calendários, formatos, regras, ajustes de pontos e proveniência sem supor que todas as temporadas seguem o formato atual.
## Modelo relacional (núcleo; PK UUID salvo indicação)
| Tabela | Campos-chave e constraints |
|---|---|
| club | id, canonical_name, slug unique, country_code, state_code?, founded_date?, active; clubes homônimos distintos |
| club_alias | club_id FK, name, normalized_name, source_id?, valid_from?, valid_to?; não impor unique global no alias |
| competition | id, slug unique, name, country_code, level?, category; edição separada |
| season | id, competition_id FK, label, start_date?, end_date?, status, ruleset_id FK; unique competition+label |
| ruleset | id, competition_id, version, config JSONB validado, regulation_uri, checksum, effective_from; imutável |
| stage | id, season_id, slug, type (league/group/knockout/playoff), sequence, ruleset_id; unique season+slug |
| participation | id, season_id, club_id; unique season+club; stage_membership(stage_id, participation_id, group_code?) unique |
| round | id, stage_id, number?, label, sequence; unique stage+sequence |
| venue | id, name, city?, state_code?, country_code |
| match | id, stage_id, round_id?, home_participation_id, away_participation_id, leg?, venue_id?, external slot; checks clubes distintos e mesma edição; status/projeção corrente |
| match_revision | id, match_id, version, scheduled_at?, played_at?, local_date?, time_precision, status, home_goals?, away_goals?, extra_home?, extra_away?, pens_home?, pens_away?, decision, counted, source_record_id, observed_at, published_at, dataset_version; unique match+version |
| point_adjustment | id, stage_id, participation_id, delta signed, reason, effective_at, source_record_id, dataset_version, supersedes_id?; ajuste revogado via nova revisão |
| dataset_release | version bigint PK, created_at, cause, source_run_id? |
| source / source_record | id, provider, terms metadata; record_type, external_id, checksum, acquired_at, reference_uri?, payload_ref? |
| external_mapping | source_id, entity_type, external_id, canonical_id, status, reviewed_by?; unique source+type+external_id; integridade via serviços (ou mapas separados por tipo) |
| outbox_event | id, event_type, aggregate_id, dataset_version, payload, attempts, delivered_at?, next_attempt_at |
Campos comuns created_at/updated_at timestamptz. IDs e aliases internos nunca derivados diretamente de nome. Match não tem unique home+away global: fases, replay e remarcações existem; deduplicação por slot confirmado ou mapping.
```mermaid
erDiagram
 COMPETITION ||--o{ SEASON : has
 COMPETITION ||--o{ RULESET : defines
 RULESET ||--o{ SEASON : governs
 SEASON ||--o{ STAGE : contains
 SEASON ||--o{ PARTICIPATION : registers
 CLUB ||--o{ PARTICIPATION : enters
 STAGE ||--o{ ROUND : orders
 STAGE ||--o{ MATCH : contains
 ROUND o|--o{ MATCH : schedules
 PARTICIPATION ||--o{ MATCH : home
 PARTICIPATION ||--o{ MATCH : away
 MATCH ||--o{ MATCH_REVISION : revises
 PARTICIPATION ||--o{ POINT_ADJUSTMENT : receives
 SOURCE ||--o{ SOURCE_RECORD : records
 SOURCE_RECORD ||--o{ MATCH_REVISION : supports
 DATASET_RELEASE ||--o{ MATCH_REVISION : publishes
```
## Regras
Config versionada: scoring {win,draw,loss}, tie_breakers ordenados, direct_encounter_scope, group handling, scheduled_games_expected opcional, outcome_slots (position range e tipo), advancement_rules, extra_time/penalty rules, data_requirements por critério, source URI. Um ruleset por fase pode sobrepor edição. Sem default silencioso se falta regulamento. Pontos corridos e fase de playoffs não são uma única tabela. Status scheduled, live, suspended, postponed, cancelled, finished, awarded, abandoned; só counted=true com resultado validado e regra oficial entra na classificação. Mudança de status revisada; finished exige gols regulares não negativos; jogos abandonados/WO dependem de decisão oficial. Gols de pênaltis não contam como gols da liga. Preservar fases e data das penalidades.
## API/CLI
GET /competitions, /competitions/{slug}/seasons, /seasons/{id}, /seasons/{id}/stages, /stages/{id}/rounds, /clubs, /clubs/{id}, /matches?season_id&stage_id&club_id&status&round_id&from&to. Recurso match expõe IDs, clubes, fase, rodada, data/precisão e score nullable, source_refs. CLI admin catalog import-rules <file>, validate-rules, map-club, add-adjustment; idem/revisões auditadas. API pública read-only inicialmente.

> Implemented (task 03.4b): `source_refs` on the match resource, derived from published revisions and limited to display-approved sources ([ADR-025](adr/ADR-025-source-references-on-the-match-resource.md)).
## Índices e testes
match(stage_id,round_id), match(home_participation_id), match(away_participation_id), match_revision(match_id,dataset_version DESC), participation(season_id,club_id), club_alias(normalized_name), point_adjustment(stage_id,effective_at), outbox pending parcial. FK compostas ou validação transacional para participação/rodada na fase; checks DB para gols e clubes distintos. Testar clubes homônimos, edição com 24/22/20 clubes, partida remarcada e jogo sem horário, knockout com pênaltis, ajuste revogado e snapshots por versão. Migration revisada e seed sintético de duas edições e playoff, sem dados não autorizados.
## Aceitação
ERD e dicionário atualizados; relações válidas testadas no PostgreSQL; ruleset inválido rejeitado; nenhum hardcode de 38 rodadas; APIs permitem navegar de competição a partida; alterações não apagam revisões.
## Artigo
02-modeling-football.md — "Modeling football competitions beyond a 38-round league": ERD, invariantes, identidade e regras temporais.
