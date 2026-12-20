# Etapa 05 — Comparador histórico (primeiro lançamento)
## Produto e jornadas
Usuário anônimo entra pela página do campeonato, seleciona 2–4 campanhas (clube+edição+fase), escolhe eixo (rodada, partidas efetivas ou % de jogos previstos) e métrica, vê linhas e tabela; compartilha link com seleção. Outra jornada: compara a campanha atual com campeões/vices, analisa pontuação histórica no mesmo recorte. Sem autenticação obrigatória.
## Telas e requisitos
- /: última atualização, acesso a Série A/B disponíveis e comparador; sem conteúdo duplicado.
- /campeonatos/[slug]/[season]: classificação, calendário, status de dados, seleção de rodada/data.
- /clubes/[slug]/[season]: série da campanha e resultados, splits casa/fora.
- /comparar?series=<ids>&axis=round&metric=points&cutoff=30&version=...: seleção, gráfico, tabela com valores/fontes, diferença no ponto escolhido, link e export CSV autorizado. A página pode copiar link; parâmetros canônicos, versão opcional para relatório fixo. Comparações arbitrárias noindex para não criar páginas infinitas.
- /historico/[competition]: campeões/vices, pontos em posições relevantes, máximo/mínimo e distribuição; só edições certificadas no agregado default; informar n e excluídas.
Estados loading, empty, partial, unavailable, error/retry; não traçar zero onde falta dado, não extrapolar linha como observação. Unidades visíveis, legenda por temporada; navegação teclado, tabela alternativa.
## Métricas
points, earned_points, PPG, efficiency, gd, wins, goals_for/against, position, games_played; escala do eixo em % usa J/planned_games e informa calendário diferente; PPG e aproveitamento são preferíveis para formatos de duração distinta. Percentuais 0–100 no UI, 0–1 API; arredondar para display apenas. 
Análises adicionais nesta etapa: pontos mínimos do vice + 1 (suficiente sem desempate, não "pontuação campeã"), diferenças 3º–6º e 3º–2º, pontos perdidos contra clubes rebaixados (max_possible − earned_points nos jogos pertinentes; classificação final usada explicitamente, não previsão); rolling window de jogos de 31 dias [dia, dia+31) em data local; só se outras competições cobertas para carga total, caso contrário "jogos da competição". Ranking G6 vs demais sempre define G6 final ou contemporâneo. Outras análises, como desfalques e treinadores, futuras.
## API
GET /analytics/compare?campaign_ids=...&axis=round&metric=points&cutoff=30&dataset_version=123; campaign usa participação+fase (ID composto estruturado e documentado). GET /analytics/position-history?competition_id&position=2&from_season=2006&to_season=2025. GET /analytics/campaigns/{id}/splits?by=venue|opponent_final_position. GET /analytics/calendar-load?club_id&from&to&window_days=31. GET /analytics/compare.csv mesmos filtros; bloquear licença que impeça export.
CompareData {series:[{campaign_id,label,planned_games,points:[{x,y|null,games_played,points,provisional}]}], metric, axis, cutoff, delta_at_cutoff?}; meta version, sources, excluded, quality. Agregações SQL parametrizadas / serviço analytics; evitar N+1; máximo 4 séries, 100 pontos cada, limite 30 edições por consulta e paginação de outros históricos.
## SEO/telemetria
SSR/ISR com revalidação após publicação quando possível; canonical e sitemap só páginas de catálogo certificadas. Metadados title/description; links úteis. Eventos anonimizados compare_started/completed/shared e chart_metric_changed (sem IDs pessoais); revisar política antes de tracking. Cache do Next e API por versão; revalidateTag/alternativa na publicação.
## Aceitação
- Uma comparação real certificada de duas campanhas pode ser repetida via URL com mesmo número por versão; tabela e gráfico coerentes; 2–4 séries, diferença de duração e faltas explícitas.
- Legendas, responsivo desktop/mobile, teclado e dados alternativos; screenshots e Playwright cobrem seleção→compartilhamento→reload.
- Regras de arredondamento e timezone testadas, CSV corresponde à tabela ou é desabilitado por licença.
- Targets de performance medidos em staging; release público apenas se licença e cobertura da etapa 03 permitirem; caso contrário demo sintética.
## Artigo
05-historical-comparison.md — "Building a historical football analytics explorer": séries temporais, normalização, charts acessíveis, URLs reproduzíveis e performance medida.
