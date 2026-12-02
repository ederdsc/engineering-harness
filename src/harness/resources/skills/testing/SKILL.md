---
name: testing
description: "Traduzir critérios de aceite em testes, verificar evidências de execução e detectar resultados obsoletos."
---

# Testes

1. Mapeie cada critério a um teste e identifique o executor canônico em `harness config` e `harness.yaml`. Inclua caminho normal, falha relevante e fronteira quando aplicáveis.
2. Para regressão, reproduza a falha original em fixture descartável e execute o mesmo teste após corrigir. Valide efeitos persistidos ou saídas, além do código de processo.
3. Execute `harness check all --json`. Confira que os gates de teste produziram evidência de casos executados e que todos os resultados obrigatórios ficaram verdes na revisão atual em `harness status --json`.

Use suítes existentes e relatórios JUnit, Cargo ou Maven conforme o contrato do gate. Suítes ausentes, vazias ou totalmente puladas ficam sem evidência de teste executado.

Exemplo de teste de evidência. Em uma fixture, marque os únicos casos como pulados e confira que o gate obrigatório reprova apesar do código de saída do executor.

Conclua com critérios cobertos, comando, status, evidência de testes executados e referência a revisão e worktree.
