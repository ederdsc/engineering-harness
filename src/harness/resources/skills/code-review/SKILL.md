---
name: code-review
description: "Revisar um diff a partir de uma base explícita e provar impacto, compatibilidade e riscos de regressão."
---

# Revisão de código

1. Identifique base e revisão com `git merge-base` e `git rev-parse HEAD`. Compare `git diff BASE...HEAD` com critérios de aceite e regras locais.
2. Rastreie callers, formatos persistidos, falhas e retries afetados. Para cada hipótese, encontre um caminho alcançável ou execute um teste isolado dentro do escopo.
3. Consulte `harness status --json` e verifique se os gates correspondem à revisão, ao worktree e à configuração revisados. Use `harness check all --json` se tiver permissão para reexecutar.

Use diff, código e testes como referências. Preserve o worktree quando a revisão tiver escopo somente leitura. Priorize achados comprovados por impacto e deixe as condições do ambiente explícitas.

Exemplo de achado. Uma função pública mudou a resposta para instruções antigas. Cite o caller, o contrato afetado e o comando que reproduz a regressão com dados sintéticos.

Conclua com severidade, arquivo, impacto e evidência por achado, além dos gates ou caminhos ainda sem verificação.
