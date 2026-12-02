---
name: ui-ux
description: "Avaliar um fluxo de interface e comprovar navegação por teclado, foco, estados da tarefa e recuperação de erro."
---

# UI/UX

1. Identifique usuário, tarefa, estado inicial e ponto de conclusão. Consulte o sistema de design e os critérios de acessibilidade do projeto.
2. Percorra o fluxo com dados de desenvolvimento. Teste `Tab`, `Shift+Tab`, `Enter` e `Esc` quando pertinentes. Registre ordem de foco, foco inicial em diálogos e retorno ao controle de origem.
3. Inspecione nomes acessíveis, erro local com mensagem acionável e estados vazio, carregando e concluído pertinentes. Repita a tarefa em viewport estreito e largo.
4. Registre a discrepância com ambiente, passos, comportamento observado e teste de reteste. Execute o E2E configurado com `harness check e2e --json` quando disponível.

Use navegador de desenvolvimento, árvore de acessibilidade e capturas com dados sintéticos. Priorize as barreiras confirmadas na tarefa do usuário. Preserve decisões de produto e permissões do recorte aprovado.

Exemplo de reteste. Após abrir um modal pelo teclado, confirme que o foco entra no modal, que `Esc` fecha quando previsto e que a próxima interação volta ao botão de origem.

Conclua com passos reproduzíveis, estados exercitados, evidência por achado e resultado de reteste.
