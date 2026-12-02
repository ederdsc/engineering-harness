---
name: engineering-harness
description: "Operar um projeto com harness.yaml ao adotar, escolher workflow, delegar no Orca, validar alterações, liberar workers ou retomar uma missão."
---

# Operar o Engineering Harness

## Iniciar ou retomar

Ao receber uma demanda, use `harness session discover` se a sessão ainda não trouxe o contexto. Em desenvolvimento, leia `harness session guide` para registrar ou retomar a missão antes de alterar o código. Em um Dispatch, siga o procedimento de worker.

1. Execute `harness --version` e `harness config` na raiz Git autorizada. Se o projeto ainda estiver em adoção, confira `harness init --guided --dry-run` e acione a aplicação após confirmar perfil, workflow, gates e arquivos propostos.
2. Consulte `harness mode show` e `harness workflow`. Quick atende mudanças pequenas e independentes. Feature pede critérios de aceite e revisão. Engineering pede decisões de arquitetura, dependências e tratamento dos riscos. Para escopo de missão, use `harness mode show --mission IDENTIFICADOR` e `harness --mission-id IDENTIFICADOR workflow`. Para um Run Orca, use `harness mode show --run RUN` e `harness --workflow-run RUN workflow`.
3. Quando o risco exigir escalonamento, registre o modo para a missão ou Run. `harness mode set auto --mission IDENTIFICADOR --complexity high --risk medium --architecture` explicita os fatos que justificam a decisão. Consulte `mode set --help` para outras entradas.
4. Em retomada ou divergência, comece por `harness checkpoint show` e `harness recover --dry-run --json`, usando o mesmo seletor de missão ou Run que o workflow. Reconcilie estado Git e autoridade no Orca antes de agir. Preserve trabalho e capacidade reservada quando o efeito de uma operação for incerto.

## Coordenar workers

1. Use `harness orca probe` e `harness orca limits` para verificar capacidades e admissão. Para um modelo explícito, consulte `harness orca catalog PROVEDOR --worktree SELETOR` no ambiente de execução. Registre finalidade, critérios, escopo de escrita, dependências e evidência no brief.
2. Consulte `harness orca plan --spec TAREFA.yml`. Se a estratégia indicar worker independente, use `harness orca delegate --spec TAREFA.yml` com o seletor e o Run aprovados. Confira o modelo pedido e o efetivo quando houver recibo. Uma reserva recusada ou um catálogo indisponível exigem rever o plano dentro da política aprovada.
3. Use `harness orca worker --dispatch DISPATCH` e `harness orca read --dispatch DISPATCH` para inspecionar a entrega. Valide o diff, preserve o resultado no Git e confira `harness orca release --dispatch DISPATCH --dry-run`. Quando o plano autorizar, use `harness orca release --dispatch DISPATCH --evidence REFERÊNCIA`. Acrescente `--gate GATE` para vincular um recibo atual do worktree revisado. Estado incerto, alterações pendentes ou processos sem confirmação exigem reconciliação.

Use a CLI do Harness como entrada das operações gerenciadas. Esta instrução orienta a escolha do agente. O registro de admissões, a correspondência dos recibos e as verificações de liberação são controles técnicos do Harness. O Orca governa a autoridade do Run e o ciclo de vida do terminal. Trate operações externas sinalizadas como pendências de verificação.

## Validar e concluir

1. Execute `harness check all --json` ou o gate exigido pelos critérios. Em `harness status --json`, confirme que o recibo corresponde à revisão, ao worktree e ao estado atual. Reexecute gates afetados após editar código ou configuração.
2. Registre `harness checkpoint save --mission MISSÃO --next PRÓXIMA_AÇÃO --evidence REFERÊNCIA` com o mesmo seletor do trabalho. Use referências a testes e commits. Para acompanhar uma execução autorizada, use `harness status --watch` ou `harness report --notes .harness/generated/notes`.
3. Encerre após confirmar critérios, gates atuais, resultado preservado no Git e destino de cada worker. Registre impedimentos e a próxima ação no checkpoint quando algum desses itens ficar pendente.
