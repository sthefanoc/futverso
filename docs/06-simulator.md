# Etapa 06 — Simulador determinístico de campeonatos
## Objetivo
Editar resultados futuros hipotéticos e recalcular tabela com o motor 04, isolando fatos reais. Suportar pontos corridos inicialmente; playoff futuro explícito, jamais declarar acesso por posição quando regras exigirem eliminatória.
## UX
Simulador (rota /simulador/[competition]/[season]): tabela lado a lado real/projetada, lista rodada a rodada dos jogos restantes, inputs de gols, reset de partida/todas, presets vitória/empate/derrota (placar hipotético explícito), indicador quantos jogos preenchidos e classificação provisória, compartilhar cenário público voluntariamente. Não completar automaticamente placares sem ação do usuário; modo não preenchido ignora jogos restantes e informa efeito parcial. Usuário anônimo edita no estado local; servidor calcula. 
## Modelo e API
simulation_scenario(id, stage_id, base_dataset_version, ruleset_id, owner_id? ou anonymous_owner_hash, visibility private/unlisted, created_at, expires_at, base_snapshot_ref, immutable_payload JSONB, scenario_hash, algorithm_version). Cenários compartilhados imutáveis com token aleatório forte, expiração proposta 90 dias e aviso, sem dado pessoal. 
POST /simulations/preview {stage_id,dataset_version,overrides:[{match_id,home_goals,away_goals}]} → 200 {data:{standings,overridden_count,unfilled_count,outcomes},meta}. POST /simulations {same,visibility:"unlisted"} → 201 {scenario_id,share_url,expires_at}; GET /simulations/{id} com owner/token conforme visibilidade; POST /simulations/{id}/rebase-preview calcula IDs ainda válidos e conflitos, não altera original.
Limite 500 overrides, gols inteiros 0–99 (limite UX técnico), IDs únicos, mesma fase, somente jogos não contáveis na versão base e elegíveis (não cancelados). 409 para versão desatualizada quando cliente pede latest; versão fixa permanece utilizável se retenção permitir. Dados reais exclusivos: proibir update em matches; overlay em memória sobre fatos.
## Regras e resultados
Motor da etapa 04 com overlay de partidas hipotéticas counted=true no cenário; deduções oficiais existentes preservadas. Não supor cartões futuros; se desempate depende deles, declarar indeterminado (não usar ordem do nome). Se todos os jogos preenchidos, mostrar tabela final hipotética, não previsão. Outcome slots via ruleset, distinguir vagas diretamente por posição de vagas condicionadas a copas/playoffs não modeladas. 
Extensão playoff: resolver pares/mandos via regra da edição, gerar IDs sintéticos de cenário sem inserir matches oficiais, placares por ida/volta, resolver critério de empate específico, seeded bracket e testes; até implementação, mostrar "classificado ao playoff" sem campeão/acesso final. Série B 2026 deve usar regras oficiais da edição quando suportada.
## Aceitação
- Alterar um jogo restante atualiza pontos, V/E/D, GF/GA; reset recupera baseline.
- Cenário sem overrides = tabela para a mesma versão; simular todos os resultados conhecidos numa base anterior = tabela final equivalente salvo dados de desempate/ajustes posteriores.
- Placares inválidos/duplicados/partidas já encerradas e cross-season rejeitados. Banco oficial inalterado comprovado em teste.
- Link compartilhado reproduz cenário original após nova rodada; rebase detecta partida já realizada; estado incompleto identificado.
- Playwright edição→reset→share; performance síncrona medida para 380 jogos; se exceder limite, 202 job e polling.
## Artigo
06-deterministic-simulator.md — "A deterministic league simulator with immutable scenarios": pure domain engine, overlays, versionamento e motor reutilizável.
