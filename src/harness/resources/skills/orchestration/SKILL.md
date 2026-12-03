---
name: orchestration
description: "Planejar delegação, concorrência, comunicação, revisão independente e integração quando a demanda se beneficia de trabalho separado."
---

# Coordenação por capacidades

1. Decomponha a missão em tarefas verificáveis, com dependências, critério de aceite, entregáveis e caminhos de escrita. Deixe correções pequenas em execução direta.
2. Identifique capacidades pela documentação e pelas skills do ambiente. Verifique provedor, disponibilidade de modelos, quota, limites de concorrência e recursos. Use `harness execution plan --spec BRIEF.yml` para avaliar o brief com as capacidades e contagens observadas.
3. Delegue pela interface nativa autorizada. Compartilhe um checkout somente quando for seguro. Isole escritas concorrentes, preserve o Git common directory e mantenha cada worker no escopo atribuído. Sem comunicação ou isolamento confiável, use execução sequencial ou registre a capacidade obrigatória indisponível.
4. Integre após revisar evidências, diff e gates atuais. Em revisão independente, registre revisor distinto, resultado e revisão Git. Confirme estado, trabalho preservado e dependências antes de encerrar recursos. Se uma operação tiver efeito incerto, reconcilie pelo mecanismo nativo antes de repetir.

Conclua com tarefas, resultados, limites, critérios e evidências registrados no escopo da missão.
