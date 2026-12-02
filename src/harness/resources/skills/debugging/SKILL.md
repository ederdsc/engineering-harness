---
name: debugging
description: "Investigar uma falha ou regressão de desempenho com reprodução mínima, hipótese testável e comparação verificável."
---

# Debugging

1. Registre revisão, worktree, configuração efetiva e ambiente. Capture comando, código de saída e sintoma redigido.
2. Reduza entradas e dependências em uma fixture até obter uma reprodução curta. Formule a hipótese que explica o resultado observado e defina qual saída a refutaria.
3. Altere uma variável por execução. Reteste o comando original e o caso isolado depois da correção. Use `harness check` no gate associado e valide o recibo atual em `harness status --json`.

Use a suíte local, logs sanitizados, depurador e medições comparáveis. Para desempenho, controle entrada, duração e versão antes de comparar. Preserve o ambiente e os dados autorizados.

Exemplo de regressão. Reproduza uma falha intermitente com dois pedidos sintéticos simultâneos, confirme o efeito persistido, aplique a correção e repita o mesmo cenário.

Conclua com causa observada, reprodução antes e depois e teste que detecta a regressão.
