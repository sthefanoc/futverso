# Etapa 01 — Fundação do monorepo
## Objetivo e escopo
Criar infraestrutura local que qualquer desenvolvedor consiga subir, com API FastAPI, web Next.js, banco PostgreSQL e testes. Sem domínio fictício em produção; sem dados reais, login, IA ou microserviços.
## Implementação
1. Criar estrutura conforme 00, pyproject com src layout e lock via uv; declarar versões exatas resolvidas no lock. Configurar pydantic-settings (APP_ENV, DATABASE_URL, REDIS_URL, LOG_LEVEL, ALLOWED_ORIGINS, WEB_BASE_URL) e .env.example sem credenciais reais. Separar env de migrações.
2. FastAPI application factory, lifespan para engines/pools e HTTP client, APIRouter /api/v1, handler central de Problem Details, X-Request-ID. SQLAlchemy async_sessionmaker(expire_on_commit=False) e dependency yield com rollback/close. Sessão não compartilhada entre tasks; worker pode usar sessão síncrona própria.
3. Compose com api, web, postgres, redis; migração one-shot, dependências com healthchecks e volumes persistentes; containers não root em produção. Blank Alembic baseline versionado. Evitar create_all em startup.
4. Frontend Next.js App Router, layout responsivo mínimo, página inicial explicando produto, client OpenAPI gerado e chamada de readiness para smoke test; erro com retry. Sem regras de negócio em server actions.
5. Worker Celery e beat podem ser profiles opcionais até etapa 03; job smoke sem efeito externo. Scripts Makefile: setup, dev, down, migrate, test, lint, openapi, seed-demo, build. Documentar acesso, troubleshooting e limpar volumes apenas explicitamente.
6. CI: lock sync, lint/typecheck, unit, Postgres integration + migration zero→head, frontend tests/build, export OpenAPI e diff de client; smoke docker compose em staging. Dependabot ou similar; não publicar credenciais em PR.
## Contratos
GET /health/live → 200 {status:"ok"} sem depender de DB. GET /health/ready → 200 ou 503 {status:"ready"|"not_ready"}; consulta SELECT 1 com timeout e cache/broker somente se obrigatórios à instância. GET /api/v1/version → {service, version, commit}; sem expor internals. GET /openapi.json; docs Swagger ligados em dev (produção deliberadamente configurável).
## Testes e aceitação
- Clone limpo + comandos README sobe API, web e Postgres; migrations chegam ao head em banco vazio; restart mantém dados.
- Health readiness falha controladamente sem DB; liveness continua 200; logs têm request_id e nenhum secret.
- Contratos de erro capturam 404/422; client TypeScript compila via schema.
- CI verifica lint, tipos, testes, build e lockfiles; teste prova sessão fechada após request e rollback após erro.
- Deploy smoke local; nenhuma dependência de fontes esportivas.
## Artigo e entregáveis
ADR-001 a 005/011, README e scripts; docs/blog/01-fastapi-foundation.md — "From Django to FastAPI: building a modular football platform". Mostrar DI, lifecycle, trade-offs e comandos validados.
