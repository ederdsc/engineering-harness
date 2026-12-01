---
name: docker
description: "Revisar ou usar Docker Compose em desenvolvimento e testes."
---

# docker

Use esta skill quando precisar revisar ou usar Docker Compose em desenvolvimento e testes.

## Procedimento

Inspecione os serviços e volumes requeridos. Valide Compose e rode apenas os serviços isolados necessários.

## Ferramentas

Use `docker compose config --quiet`, health checks e um nome de projeto exclusivo para fixtures.

## Restrições

Preserve produção e recursos de outros projetos. Use dados descartáveis em testes.

## Conclusão

Confirme prontidão, teste de integração e remoção dos recursos descartáveis autorizados.
