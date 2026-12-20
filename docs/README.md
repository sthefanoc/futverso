# Futverso — pacote de documentação técnica
Versão 1.0, dezembro de 2026. Markdown pronto para copiar para a pasta docs de um futuro repositório. Comece por 00-architecture.md; avance pelos documentos numerados, respeitando dependências. São especificações, não código já implementado.
## Índice
- [Arquitetura, produto e padrões globais](00-architecture.md)
- [01 — Setup](01-setup.md)
- [02 — Modelo de domínio](02-domain.md)
- [03 — Ingestão e provedores](03-ingestion.md)
- [04 — Classificação](04-standings.md)
- [05 — Analytics](05-analytics.md)
- [06 — Simulador](06-simulator.md)
- [07 — Previsões](07-predictions.md)
- [08 — Jogos](08-games.md)
- [09 — Inteligência artificial](09-intelligence.md)
- [10 — Fantasy](10-fantasy.md)
## Referências de engenharia
- FastAPI: https://fastapi.tiangolo.com/tutorial/bigger-applications/ ; https://fastapi.tiangolo.com/tutorial/testing/ ; https://fastapi.tiangolo.com/tutorial/dependencies/
- SQLAlchemy 2: https://docs.sqlalchemy.org/en/20/orm/session_basics.html — sessão por task/thread.
- Outras referências para consulta durante a implementação: https://alembic.sqlalchemy.org/ ; https://docs.pydantic.dev/ ; https://nextjs.org/docs ; https://docs.celeryq.dev/ ; https://www.postgresql.org/docs/ .
- Dados e regulamentos: referências específicas em 03 e 04. Links não significam autorização de uso; cobertura e preços devem ser confirmados.
## Como usar com um agente de programação
Leia 00-architecture.md e o documento da etapa atual integralmente. Inspecione o repositório existente, proponha plano incremental, registre decisões divergentes como ADR, não avance a etapas futuras, implemente contratos e testes e valide os critérios antes de concluir. Use dados sintéticos se direitos ainda não aprovados. Atualize README, OpenAPI e rascunho do artigo técnico quando a implementação estiver pronta. Não declare testes que não executou. Reporte comandos e resultados reais, limitações e próximos passos. Todo backend HTTP usa FastAPI.
