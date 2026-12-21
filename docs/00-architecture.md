# Futverso — Especificação técnica e de produto
**Versão 1.0 · 19/12/2026 · Baseline proposta para implementação**

## 1. Visão e escopo
Futverso é um ecossistema de ferramentas originais para acompanhar, analisar e vivenciar futebol. O primeiro produto é um comparador de campanhas históricas e simulador do Brasileirão; as mesmas entidades sustentam previsões, jogos sociais, consultas por IA e fantasy. O uso deve ser recorrente a cada rodada, não depender de publicação editorial manual. Interface inicial pt-BR, código, contratos e artigos técnicos preferencialmente em inglês (proposta para portfólio internacional). Público: torcedores, criadores de conteúdo e analistas. Uso público como objetivo; código aberto é uma decisão a confirmar, não implica liberar dados de terceiros.

### Resultados esperados
- Até etapa 5: produto público de leitura, comparação reproduzível, links compartilháveis e páginas indexáveis.
- Até etapa 6: simulador determinístico e independente de probabilidades.
- Etapa 7: previsões auditáveis, não promessas de acerto.
- Etapa 8: jogos gratuitos, sociais, sem apostas, prêmios em dinheiro ou moeda conversível.
- Etapa 9: perguntas respondidas com evidência calculada e rastreável.
- Etapa 10: fantasy original, dependente de direitos e qualidade das estatísticas individuais.
- Métricas: retorno por rodada (usuários que voltam na rodada seguinte / usuários elegíveis), comparações concluídas, simulações compartilhadas, ligas ativas, porcentagem de respostas verificadas e cobertura dos dados. Não impor metas de aquisição antes de medir baseline.

### Fora do MVP
Aplicativos nativos, streaming de partidas, notícias, dados ao vivo segundo a segundo, finanças dos clubes, assinatura paga, mercado real, microserviços, multi-tenancy corporativa e todos os campeonatos do mundo. Série A inicialmente desde 2003 (meta, não cobertura verificada) e temporada corrente; Série B será segunda prioridade, importada só quando o regulamento e a cobertura por ano forem confirmados. Estaduais e copas são extensões do modelo, não exigência inicial.

## 2. Decisões arquiteturais (ADRs)
| ID | Decisão | Justificativa / trade-off |
|---|---|---|
| ADR-001 | FastAPI como único framework de backend HTTP | Aprendizado, tipagem, contratos e futuro ML; admin e contas exigem trabalho próprio. |
| ADR-002 | Monorepo, monólito modular, PostgreSQL único | Transações e releases simples; evitar dependência entre tabelas informais e separar processos pesados. |
| ADR-003 | SQLAlchemy 2.x async + psycopg 3, Alembic, Pydantic 2 | Sessão por request/tarefa; migrations revisadas; DTOs separados de ORM. |
| ADR-004 | Next.js App Router + React/TypeScript, TanStack Query, ECharts, Tailwind e shadcn/ui | SEO, visualização e interação; FastAPI detém todas as regras de negócio. |
| ADR-005 | Redis para cache e broker, Celery para jobs e beat único | Processos separados da API, entrega pelo menos uma vez; idempotência indispensável. Workers podem usar SQLAlchemy síncrono; sem event loop artificial. |
| ADR-006 | IDs próprios e adapters por fonte | API externa não vaza para entidades e contratos. Proveniência e política de uso explícitas. |
| ADR-007 | Regras por edição/fase, versionadas e vinculadas ao regulamento | As regras variam no tempo; jamais fixar 20 clubes/38 rodadas em toda a história. |
| ADR-008 | Resultado publicado imutável por revisão; correções geram nova versão | Reprodutibilidade de comparativos e jogos; recomputação e histórico. |
| ADR-009 | API de IA usa ferramentas tipadas e somente leitura | Sem SQL arbitrário de LLM; métricas calculadas pelo domínio. |
| ADR-010 | MVP anonymous-first; identidade só para recursos que precisam dela | Menor atrito e coleta de dados; contas na etapa 8. |
| ADR-011 | Build reproduzível, lockfiles, versões de runtime documentadas | Proposta: Python 3.13, Node LTS compatível, PostgreSQL 17, Redis 7+; confirmar suporte e patches na etapa 1. |
| ADR-012 | Nenhuma dependência obrigatória de provedor de ML | Baselines estatísticos locais; LLM plugável na etapa 9. |

## 3. Arquitetura lógica
```mermaid
flowchart TD
  U[Browser] --> W[Next.js]
  W --> A[FastAPI /api/v1]
  A --> D[(PostgreSQL)]
  A --> R[(Redis cache)]
  A --> O[Outbox/jobs]
  O --> Q[Celery broker]
  Q --> C[Workers]
  C --> D
  C --> R
  S[Scheduler único] --> Q
  P[Provedores de dados] --> C
  C --> B[Raw storage privado quando permitido]
  A --> L[LLM adapter - etapa 9]
```
A API não depende diretamente de respostas de feeds esportivos durante requests públicos. A ingestão e o processamento de simulações dispendiosas ocorrem em workers; previsões não recalculam no browser. Next.js renderiza páginas públicas e faz proxy/rewrite de /api para mesmo origin, enquanto SSR usa endereço interno FastAPI. Nada de banco ou regras de domínio em Next.js. URLs públicas canônicas; frontend e backend podem ter deploys distintos. Cache descartável, PostgreSQL como fonte canônica.

### Limites e dependências
- catalog: clubes, competição, edição, fase, rodada, participantes.
- matches: partidas e revisões, atletas/eventos quando disponíveis. Depende catalog.
- ingestion: adapters, mapeamentos, runs, staging e reconciliação; invoca serviços públicos de catalog/matches.
- standings: regras, penalidades e snapshots; depende catalog/matches.
- analytics: consultas e comparações; depende standings/matches.
- simulations: cenários isolados e motor de standings reutilizado; não escreve partidas reais.
- predictions: treino e inferência; usa dados históricos imutáveis e motor de simulação.
- identity: usuário, sessões/RBAC; sem dependência esportiva.
- games: ligas, palpites, sobrevivência e ledger; lê fixtures publicados, depende identity.
- intelligence: tool registry de consultas sobre analytics/predictions; acesso de escrita proibido.
- fantasy: elencos, preços, estatísticas, pontuação; depende identity/matches.
Comunicação por serviços/DTOs públicos, não importar repositórios de outros módulos; eventos de revisão em outbox persistente. Evitar abstrações genéricas sem segunda implementação. Transações de comandos começam no service/UoW; repositório faz flush, não commit; domínio não importa FastAPI.

## 4. Estrutura alvo
```text
futverso/
  apps/api/
    pyproject.toml; uv.lock; alembic.ini
    src/futverso/
      main.py
      core/{config,db,security,errors,logging,events}.py
      modules/<domain>/{router,schemas,models,repository,service}.py
      workers/{celery_app,tasks,scheduler}.py
      cli/
    migrations/versions/
    tests/{unit,integration,contract,fixtures}/
  apps/web/
    app/; features/; components/; lib/; tests/
  packages/api-client/          # gerado do OpenAPI
  packages/ui/                  # extrair apenas quando houver duplicação real
  infra/
  docs/{adr,architecture,stages,blog}/
  .github/workflows/
  compose.yaml
  .env.example
  README.md
```
Arquivos de cada módulo crescem sob necessidade. Python src layout, imports absolutos; nomes snake_case nos JSONs; IDs UUID; datas ISO 8601 UTC, exibição America/Sao_Paulo; data local sem horário é date, nunca inventar meia-noite. Match kickoff desconhecido é null, com precisão date_only.

## 5. Contrato da API
REST JSON /api/v1; plural e identificadores estáveis; API documentada por OpenAPI. GET seguro, POST cria/comanda, PATCH muda campos permitidos. HTTP 200 consulta, 201 criação síncrona, 202 job, 204 operação sem corpo, 400 inválido sintaticamente quando aplicável, 401 não autenticado, 403 sem permissão, 404 ausente, 409 conflito/versionamento/lock, 422 validação de domínio/schema, 429 quota, 503 serviço/coverage temporariamente indisponível. 
Listas {items, next_cursor, meta}; limite padrão 25, máximo 100, ordenação estável (campo + ID), cursor opaco com filtros vinculados. Respostas analíticas {data, meta}; meta contém dataset_version, ruleset_version quando aplicável, as_of, generated_at, coverage, warnings, source_refs. Objetos de CRUD retornam recurso diretamente. Não incluir dados que a licença impeça.
Erros application/problem+json: {type, title, status, detail, instance, code, request_id, errors?}; detalhe não contém stack/segredos. Exemplos de code: DATA_INCOMPLETE, TIE_UNRESOLVED, DEADLINE_PASSED, VERSION_CONFLICT, SOURCE_UNAVAILABLE.
POST sensível a retry exige Idempotency-Key (escopo user/anon session + rota; hash de payload; replay mesmo resultado; 409 payload divergente). ETag em consultas estáveis; mutações concorrentes usam versão esperada ou If-Match. Limite de payload 256 KiB inicial, filtros enumerados, não permitir coluna SQL escolhida pelo usuário. Rate limit por IP/identidade, sem confiar em X-Forwarded-For fora do proxy confiável.
OpenAPI exportado deterministicamente em CI e client regenerado (openapi-typescript); mudança incompatível requer ADR e versão. Job GET /jobs/{id} retorna status queued/running/succeeded/failed/cancelled, progress opcional, result_url, error_code; ownership/token de acesso de jobs privados. SSE e WebSocket adiados.

## 6. Dados, correções e fonte
Cada publicação carrega dataset_version global monotônico; alterações materiais registram revisão, source_record, observed_at, published_at, checksum e autor/razão. Leituras históricas filtram revisão observável no cutoff apropriado; dados publicados posteriormente não podem entrar em backtests. Manter catálogo de fonte com license_url, escopos permitidos (armazenar, exibir, redistribuir, derivados, ML, fantasy), atribuição, revisão dos termos, retenção e decisão approved/pending/rejected. Bloquear importação/publicação incompatível. Não usar escudos, fotos ou marcas sem permissão; placeholder inicial. Sem scraping de serviço com acesso vedado. Dados licenciados e segredos não entram no Git. 
Correção: publicar em transação, emitir evento data.changed, invalidar cache, recalcular snapshots afetados, reprocessar jogos conforme suas políticas congeladas. Se snapshot ainda não pronto, devolver última versão com stale=true ou 503 para pedido estrito. Nunca misturar versões de partidas e snapshots. Logs e UI exibem atualização, lacunas e correções. Raw storage só com permissão; se proibido, preservar hashes e transformação permitida.

## 7. Segurança, privacidade e qualidade
- HTTPS, proxy allowlist, CORS desativado no mesmo origin em produção; origens explícitas em dev; sem wildcard credentialed.
- Cookies Secure, HttpOnly, SameSite=Lax, CSRF token e Origin check nas mutações autenticadas. Token de sessão opaco, hash no DB, expiração/revogação; Argon2id, email verificado, reset de uso único. Convites aleatórios hashed; RBAC user/moderator/admin e autorização por objeto.
- Primeiro release público somente leitura; conta após etapa 8. Admin via API/CLI protegida, sem dashboard genérico obrigatório.
- Secrets via env/secret manager; evitar tokens, emails e prompts pessoais em logs. Escopo SQL de leitura separado para IA; limites de rate e custo.
- Retenção proposta: logs técnicos 30 dias, sessões expiram em 30 dias (inatividade configurável), exportação e exclusão/anônimização mediante solicitação; definir política de privacidade, bases e prazos antes de contas públicas (revisão LGPD pendente).
- Acessibilidade WCAG 2.2 AA como meta: teclado, rótulos, contraste, tabelas alternativas de gráficos, não depender só de cor. Layout responsivo e timezone explícito.
- Testes unitários do domínio, propriedades/invariantes, integração PostgreSQL real em CI, testes de API com HTTPX/TestClient, contracts de providers com payload sintético/licenciado, frontend Vitest/RTL e Playwright em fluxos críticos. Não usar SQLite para provar SQL do Postgres.
- Meta inicial ≥80% cobertura dos módulos de domínio sem substituir testes de casos extremos. Ruff, Pyright, format, ESLint, TS strict, secrets scan, dependency audit. Sem rede real em testes automatizados.
- Operação: logs estruturados request_id, job_id, dataset_version; métricas latência/status, freshness/lag, backlog, falhas de ingestão, cache hit, custo IA. OpenTelemetry preparado, collector quando necessário.
- SLO inicial (metas a validar em staging): p95 leitura cacheada ≤300 ms, consulta histórica ≤1 s em amostra de 30 req/s por 5 min; disponibilidade mensal alvo 99,5% após lançamento; atualização de resultado até 15 min depois da disponibilidade na fonte; não garantir dados live. Simulações longas 202 e meta p95 ≤60 s para 10 mil iterações em worker medido.
- Backups DB diários criptografados, retenção 14 dias proposta, RPO 24h/RTO 4h, teste de restauração antes do lançamento e trimestral. Infra dev/staging/prod, migrations em job único antes do deploy, expand/contract, rollback de imagem compatível com schema, restore testado.

## 8. Roadmap, dependências e gate
| Etapa | Produto entregue | Depende |
|---|---|---|
| 01 | Setup executável, CI e documentação | — |
| 02 | Modelo de domínio e regulamentos | 01 |
| 03 | Ingestão histórica + atualização e reconciliação | 02 |
| 04 | API de classificação e snapshots | 03 |
| 05 | Comparador público | 04 |
| 06 | Simulador determinístico | 04, 05 |
| 07 | Modelos, backtests e Monte Carlo | 03, 06 |
| 08 | Contas, palpites e sobrevivência | 03, 04; independente de 07 |
| 09 | Consultas IA rastreáveis | 05, 07 (previsões opcionais) |
| 10 | Fantasy clássico original | 08, cobertura individual autorizada |

Entrega incremental por PR pequeno; não iniciar desenvolvimento de dados em produção sem gate de licença da etapa 03. Não pressupor que as etapas têm duração igual. Cada etapa inclui artigo técnico em docs/blog/NN-slug.md (frontmatter title, slug, date, tags, summary, status: draft/published; contexto, problema, alternativas, implementação, testes, trade-offs, próximos passos; código real e resultados reais). Blog não deve anunciar testes que não rodaram.

### Definition of Done comum
Critérios específicos atendidos; código revisável, testes executados, migration compatível/rollback planejado, OpenAPI sincronizado, documentação/readme atualizados, métricas e riscos documentados, artigo rascunhado, demo reproduzível com fixtures, sem dados secretos ou direitos não aprovados. PR inclui comandos, evidências reais, screenshots quando UI, limites e ADRs novos. Cada etapa começa lendo 00 e sua especificação e termina com status/pendências; alterações de arquitetura registradas, não silently drift.

## 9. Decisões pendentes
Confirmar: nome/domínio/marca; repositório/caminho; licença do código; orçamento mensal e provedor de hospedagem; licenças e cobertura de dados; regras anuais oficiais; política LGPD e email; provedor LLM (apenas etapa 9); pesos e economia fantasy (etapa 10). Não há contratação, scraping, implantação nem validação de API realizada neste documento. Candidatos e fontes em 03. Todas as metas, limites e regras de jogos são propostas deste baseline; regulamentos reais devem ser verificados por edição.
