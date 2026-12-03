# Independência do ambiente de execução

## Auditoria anterior à alteração

Classes usadas na matriz: 1 universal de engenharia, 2 política genérica, 3 dependência de plataforma, 4 duplicação de responsabilidade, 5 referência documental ou histórica e 6 integração legítima de engenharia ou provedor.

| Superfície auditada | Classe | Evidência e decisão |
| --- | --- | --- |
| Configuração, init, modos, missões, eventos, validação e atividades | 1 | `config`, `installation`, `modes`, `missions`, `events`, `gates` e `validation` já têm contratos lógicos. Preservar YAML, escopos e recibos com vinculação ao checkout. |
| Brief, concorrência, orçamento, classificação e isolamento | 2 | `delegation`, `admission` e `modes` separam tarefas, registram reservas e escalam exigências. A política vale para mecanismos nativos. Reserva local cobre somente operações que a utilizam. |
| Descoberta, autoridade e identidade no fluxo padrão | 3 | `session.authority` consultava workers se havia `ORCA_TERMINAL_HANDLE`; `recovery.current_coordinator` preferia esse identificador. A descoberta rotulava o terminal por plataforma. Preservar o reconhecimento de atribuições legadas a partir dos registros locais e usar papéis portáteis na operação padrão. |
| Dashboard, checkpoint e recuperação | 1, 3 | `dashboard` consultava Run, workers e tarefas por padrão; `continuity_command` capturava Runs e `recovery` consultava efeitos de operações. Manter projeções lógicas, Git, recibos e verificação explícita para referências legadas. |
| Aceite de tarefas externas | 1, 3 | `missions._require_external_review` só aceitava operações de `orca.json`. Preservar a verificação de recibos legados e oferecer evidência auditável para revisões em outros ambientes. |
| Cliente Orca e efeitos operacionais | 3, 4 | `orca`, `orca_command`, `orchestration` e `worktree_policy` usam a CLI documentada, flags de ambiente, estados de processos, Run, Dispatch, repoId, projectId, hostId e runtimeId. Buscam `ORCA_CLI_COMMAND`, `ORCA_DEV_REPO_ROOT` e `ORCA_TERMINAL_HANDLE`. Recrutamento, terminais, hierarquia, registro e liberação pertencem ao ambiente; preservar os comandos explicitamente selecionados e seus controles para instalações existentes. Nenhum acesso direto à base nativa foi encontrado. |
| Descoberta de clientes, instalação, skills e modelos | 6 | `bootstrap`, `skill_registry`, `routing_catalog`, `routing` e `quota` integram instruções nativas, catálogos, CLI e app-server de provedores. São opcionais, utilizam credenciais preexistentes e não compõem um contrato de orquestração. A adoção já condicionava a verificação Orca a `--verify-orca`. |
| Git e gates de stack | 6 | `project`, `git_state`, `checkpoint`, `gates` e os perfis chamam Git e comandos declarados do projeto. Git mantém a identidade canônica e comprova revisão e estado local. |
| Instruções instaladas | 3 | Ponteiro em `bootstrap`, guia de sessão, template `AGENTS.md`, workflows e skills de operação indicavam comandos específicos para delegar e recuperar. Generalizar instruções distribuídas; tratar referências de runtime como correlação opcional. |
| Documentação de operação e histórico | 3, 5 | `docs/dashboard.md`, `missions.md`, `operations.md`, `recovery.md`, `workflows.md` e `bootstrap.md` descreviam consulta e IDs específicos no caminho diário. `docs/orca.md` descreve a compatibilidade; changelog, pilotos e os checkpoints de fases preservam fatos históricos. |
| Testes e efeitos externos | 3, 5 | Fixtures `tests/phase3`–`phase7` simulam o CLI; a validação padrão exclui `orca_live`. O smoke opcional criava Run, worktree e worker em uma instância previamente registrada. Os pilotos históricos em `PROJECT_STATE.md` deixaram recibos, Runs e histórico externo, mesmo após liberação e ocultação dos projetos descartáveis. A auditoria usa as evidências já registradas e não tenta alterar ou confirmar esses registros por acesso ao ambiente externo. |

A fronteira proposta mantém políticas no caminho universal e reserva a integração legada para comandos e opções explícitos. A descoberta de capacidades é feita pelo coordenador com as ferramentas nativas, skills e evidências disponíveis. Uma revisão obrigatória sem revisor fica pendente. O aceite depende de evidência rastreável e da árvore validada. A regressão deve provar execução sem binário de plataforma, ausência de subprocessos implícitos, coexistência de escopos e conservação de dados antigos.

## Antes e depois

| Antes | Depois |
| --- | --- |
| Uma variável do executor podia disparar descoberta nativa e definir o dono da missão. | A identidade lógica vem da sessão local ou de `HARNESS_COORDINATOR`. A atribuição comunica o papel do worker. Registros locais antigos mantêm proteção para atribuições já administradas. |
| Painel, checkpoint e recuperação tentavam consultar uma plataforma. | Painel, checkpoint e recuperação leem o estado lógico e Git por padrão. A consulta externa é explícita e uma referência antiga pendente continua exigindo reconciliação. |
| Escolha de estratégia, recursos e modelos estava exposta principalmente pelo adaptador. | O plano avalia capacidades informadas pelo coordenador, sem lançamento. A resolução de modelos usa catálogos autorizados e backoff independentemente do executor. |
| Uma tarefa externa somente era concluída mediante um recibo nativo específico. | A missão aceita uma revisão com revisor distinto, evidência e identidade Git da árvore. Um vínculo específico antigo continua exigindo o seu recibo próprio. |
| O teste real da integração criava Run e worktree e recrutava um worker. | A regressão principal é local com fixtures. A inspeção complementar do executor é opt-in e somente leitura. |

## Planejamento e execução

```shell
harness --mission-id ID execution plan --spec tarefa.yaml \
  --capability delegation --capability communication --capability parallel \
  --capability isolation --project-workers 0 --host-workers 0 \
  --active-isolations 0 --concurrent

harness route --role qa --agent codex --agent claude --risk medium
```

O plano usa capacidades e contagens declaradas para o mesmo ambiente onde o trabalho ocorrerá. Informe `--concurrent` quando pretender sobrepor execuções. Os totais de workers e de ambientes isolados devem incluir trabalho externo ao Harness. O mecanismo de isolamento pode usar um checkout vinculado, uma área de escrita isolada ou outro recurso nativo que preserve a identidade e o escopo do projeto. O limite de isolamentos usa a chave de configuração existente `max_project_worktrees`. Quando o brief revelar risco acima do workflow em uso, escale o escopo antes de delegar. Quando a contagem necessária for desconhecida, o plano segue de forma conservadora. Confirme dependências, isolamento, permissões, limites de escrita e cotas antes de interagir com o executor. Se a intenção envolver uma revisão obrigatória, use a classificação `--independent-review` no workflow e confirme essa capacidade no plano. Quando indisponível, registre o bloqueio e a ação necessária no escopo da missão. O plano é uma consulta. O executor nativo aplica o limite no ponto de admissão e mantém a autoridade de processos.

```shell
harness --mission-id ID mission task update TAREFA \
  --reviewer revisor-id --review-artifact .harness/generated/reviews/entrega.md
harness --mission-id ID status --watch
```

A revisão declarada referencia um resultado que o coordenador verificou. Use identidades estáveis, confirme que representam pessoas ou agentes distintos e registre a entrega e a revisão que ela cobre. A CLI vincula o arquivo de revisão ao checkout e verifica seu SHA-256 e a identidade Git no aceite. Uma referência textual fica como revisão declarada. Arquivo ausente ou alterado e árvore divergente tornam a evidência indisponível. Uma alteração no objeto revisado exige evidência atualizada. Para mudanças críticas, preserve também as aprovações exigidas pelo projeto.

## Atualização de projetos

1. Instale o wheel autorizado para o pin do projeto. Preserve `harness.yaml`, configuração, skills, checkpoints e recibos existentes. Use o fluxo de atualização verificada caso a versão distribuída exija outro pin.
2. O ponteiro instalado em clientes conhecidos continua chamando `session discover`. Para adotar o texto portátil, use `harness bootstrap --dry-run` e aplique separadamente se autorizado. Arquivos customizados e blocos editados passam por revisão. Uma sessão existente pode precisar reler as instruções nativas.
3. Rode `harness session discover` e `harness status`. Se a missão tiver mudado de coordenador, confirme a revisão por `recover --dry-run`, `recover --apply --expect-revision N` e retome o escopo. Em outro host, transfira a revisão Git e os artefatos autorizados junto do checkpoint exportado.
4. Use `--observe-orca` nos comandos de continuidade quando houver vínculo antigo que ainda dependa de observação nativa. A atualização preserva as referências e deixa as sessões, cadastros e worktrees existentes sob controle de seu executor.

As CLIs conhecidas oferecem descoberta automática pelo ponteiro instalado. Outros ambientes usam as instruções locais do projeto ou seu mecanismo nativo autorizado para chamar `session discover`. A CLI sozinha só pode operar depois de ser invocada. A verificação cobre o artefato e o estado Git. A independência e a identidade do revisor são declarações auditáveis do coordenador. A capacidade e eventual ganho de tokens dependem do cliente. O caminho padrão elimina chamadas implícitas ao executor, mas esta entrega não mediu tokens em sessões reais.


## Descontinuação da integração histórica

A versão 0.4.0 mantém os comandos explícitos de compatibilidade para missões, checkpoints e recibos já existentes. Mantenha as instruções do fluxo diário livres de comandos de plataforma. Para planejar a descontinuação, inventarie vínculos ainda ativos, permita seu encerramento pela ferramenta nativa e exporte checkpoints e evidências. Teste a leitura das referências históricas e a retomada de missões sem vínculos ativos em um checkout descartável. Preserve um wheel verificável com os comandos antigos para os casos que ainda precisem da consulta histórica. Qualquer retirada futura exige aviso de versão, evidência de leitura e recuperação compatíveis e um procedimento opt-in reversível. Os dados locais e registros externos permanecem sob controle de seus proprietários.
