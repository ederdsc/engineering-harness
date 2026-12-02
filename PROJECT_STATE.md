# Estado do projeto

## Situação atual

| Campo | Estado |
| --- | --- |
| Data do checkpoint | 2026-12-02 |
| Marco atual | Candidata 0.3.1 em validação, após a entrega da 0.3.0. |
| Git | `b90e3a7` é a base 0.3.0. A tag `v0.2.0` aponta para `82646bb95ce6db99ac8bceab29be91b6e9d5b1b4`. |
| Goal | Painel, missões, adoção por demanda e registro de skills. A aprovação exige o piloto Orca com modelo real. |
| Orca | Run `run_da81c8a468d1` com os workers da Fase 3 liberados. Smoke `run_724365ed7374`, `task_bee93e145517`, `ctx_24b4ed231415`, liberado pelo adaptador. Run `run_31823fdde3d2` com os dois workers da Fase 4 liberados. |
| Fases | Fases 1 a 5 concluídas, com release e evidências locais em `dist/v0.2.0/`. |
| Run Fase 5 | `run_faae85b67a48`. Avaliações no Dispatch `ctx_6e95a1670f64` e pilotos no `ctx_01499e9e74dd`, ambos liberados. Smoke do piloto em `run_5435a31c6baa`, com Dispatch liberado. |

## Decisões aprovadas

- MVP termina na Fase 2 e exige piloto Python verificado com os mesmos gates no terminal e no CI.
- Core Python com configuração YAML, instruções Markdown, dependências bloqueadas e versão fixada por projeto. Orca e os provedores entram como adaptadores opcionais.
- Retomada usa o diretório Git comum no mesmo host e exportação/importação explícita entre hosts, com reconciliação antes de agir.
- O checkpoint de esquema 2 inclui evidências Git, gate e Orca, com leitura do esquema 1. A retomada é assistida. O lock local protege o checkout Git comum e o Orca controla a autoridade do Run. Eventos e relatórios usam metadados selecionados.
- A candidata local usa SemVer `0.2.0`. O atualizador troca somente o pin com hash revisado e guarda um recibo de rollback. A distribuição usa wheel, SHA-256 e revisão Git, com ambientes separados para cada pin.

## Evidências e pendências

- Revalidação inicial em `f9361db`: Ruff, formatação, mypy e os 27 testes do MVP passaram. A instalação Orca 1.4.278 responde como Serve headless, com `orchestration.contract.v1` e seleção de modelos anunciadas pelo runtime.
- O workspace original estava registrado no Orca como pasta. Os dois primeiros pedidos de criação de worktree foram recusados antes de iniciar workers. Uma cópia Git exclusiva, registrada pelo comando documentado `repo add --kind git`, permitiu criar os dois worktrees isolados. O registro original foi preservado.
- O limite de uso interrompeu os dois workers. Após a retomada autorizada, os mesmos Dispatches voltaram a trabalhar. Os catálogos consultados neste host retornaram 10 modelos Codex, 13 seletores Claude Code com SDK opcional 0.2.189 e 29 modelos OpenCode Go. Esses números são evidência do catálogo observado e podem mudar com a conta e o ambiente.
- A revisão independente do adaptador confirmou a necessidade de `worker-start --full`, escopo no Git real e registro de operações incertas antes de repetir uma mutação. Os testes do adaptador usam recibos separados dos testes reais no Serve.
- F3-A–F3-F verificados. `pytest -q tests/phase3/ -m 'not orca_live'` aprovou 61 testes. A regressão completa aprovou 88 testes com os toolchains do MVP, além de Ruff, mypy e wheel. O smoke teve uma execução real aprovada no Orca Serve 1.4.278 em clone Git descartável. O recibo e a projeção do worker confirmaram `gpt-6.2-sol`, solicitado pela política. O canário chegou pelo Dispatch, e o adaptador liberou o terminal preservando a revisão Git e o worktree.
- Fase 4, Run `run_31823fdde3d2`: log de eventos integrado em `7fb34bf` e dashboard em `cef780e`. Os dois Dispatches `ctx_9fcebe3fa294` e `ctx_733f0ca6a53a` constam como liberados. A revisão de continuidade identificou as corridas de autoridade entre validação e delegação. O mesmo lock passou a proteger delegação e aceite do handoff, com testes de concorrência.
- F4-A–F4-C exercitados com transferência entre checkouts, leitura entre worktrees, corrupção, escrita interrompida, atualização concorrente, divergência Git, Orca indisponível e outro coordenador. A validação focada (Fase 4 e checkpoints do MVP) executou 56 testes com sucesso.
- F4-D exercitado no Run descartável `run_724365ed7374`. Checkpoint de esquema 2 registrou gate `lint` aprovado e worker liberado. `status --json` projetou `gpt-6.2-sol` do recibo de criação. `recover --dry-run` confirmou retomada sem bloqueios. O recibo de `orca file open` devolveu `kind=markdown` e `opened=true` para `CURRENT_MISSION.md`. O probe real do Codex devolveu `exhausted=false`. Backoff e persistência com saturação foram testados em simulação.
- Regressão da Fase 4 passou com 141 testes, além de Ruff, verificação de formatação, mypy e build do wheel. O smoke Orca é executado e reportado separadamente.
- Dez testes de atualização passaram. Exercitam preview, preservação de conteúdo e permissões, rollback, corrida entre processos Harness, edições concorrentes externas, interrupção, migração incompatível e symlink. A revisão independente encontrou e motivou a correção da janela de publicação, da durabilidade do recibo e do caminho de verificação do release.
- O primeiro ensaio de release instalou os wheels reais `0.1.0` (`f9361db`) e `0.2.0` (`e9c2833`) em dois ambientes limpos. Projetos com os dois pins coexistiram. O ensaio aplicou a migração com a candidata, preservou as instruções locais, reverteu o pin e executou `config` com o binário 0.1.0. Este ensaio será repetido com o artefato final.
- Em `ec9b8e1`, duas construções de wheel produziram o mesmo SHA-256, incluindo uma em clone com ref de substituição e atributos Git locais divergentes. O builder usou a árvore do commit aprovado.
- O Dispatch de pilotos `ctx_01499e9e74dd` foi integrado em `15f643f` e liberado. O teste Quick vermelho prova a rejeição de JUnit sem testes. O Engineering vermelho prova a detecção de perda de atomicidade. Engineering verde inclui continuação por checkpoint, gates E2E e de segurança e relatório agregado em `c150845`.
- Na candidata, as consultas de catálogo observaram novamente 10 modelos Codex, 13 seletores Claude Code e 29 modelos OpenCode Go. A descoberta e o carregamento da skill de recuperação foram reexecutados com os clientes reais Claude Code 2.1.333 e OpenCode 1.18.34, em transporte local controlado. O novo smoke Orca aguardou o encerramento dos Dispatches da Fase 5, conforme o bloqueio de Run ativo do adaptador.
- F5-A. O Dispatch de avaliações foi integrado em `5cbd61b` e liberado. Os 15 testes do executor passaram. O comando pareado aprovou 11 de 11 cenários em cada braço, com zero regressões, casos inconclusivos e intervenções humanas. Tempo acumulado observado de 2,74 s sem Harness e 11,52 s com Harness, na rodada local roteirizada. Modelos, tokens e custos ficaram indisponíveis nessa medição. O JSON está em `dist/v0.2.0/evaluation.json`.
- F5-B e F5-C. O wheel final de `82646bb` foi construído duas vezes com SHA-256 idêntico, `361215ec1b9db934218e3b32b97c9eca9d519dac4a56c0d9e4b219178b931659`. A candidata instalou em Python 3.11.16 e 3.13.5 em ambientes vazios com PyYAML 6.0.4 e 13 skills. O wheel 0.1.0 de `f9361db` coexistiu em venv separado. O teste reaplicou a atualização e o rollback, comparou os arquivos originais e leu a configuração revertida pelo binário antigo.
- F5-D. Pilotos verde Quick, Feature e Engineering aprovados e duas variantes vermelhas reprovadas, conforme o [guia de pilotos](docs/pilots.md). Smoke real de Engineering aprovado em 50,53 s no Orca Serve 1.4.278. Run `run_5435a31c6baa`, tarefa `task_bc8df97f0e35`, Dispatch `ctx_5f426dbc1233`. Modelo solicitado e efetivo `gpt-6.2-sol`. Os seis gates e `all` passaram, o Dispatch foi liberado, `recover --dry-run` autorizou retomada sem bloqueios e `orca file open` confirmou a nota Markdown. Recibo resumido em `dist/v0.2.0/orca-smoke.json`.
- F5-E. [Instalação e migração](docs/releases.md), [operação](docs/operations.md) e [adoção no CleanTerm e CRM CleanNet](docs/adoption.md) disponíveis. Verificação de 50 referências Markdown locais concluída sem falhas. O repositório de referência permanece local.
- Regressão final em `82646bb`: 171 testes aprovados com Python, TypeScript, Rust e Java reais nas fixtures, mais um smoke Orca real executado separadamente. Ruff, verificação de formatação, mypy e build reproduzível do wheel aprovados. A execução final por `harness check all --json` aprovou lint, typecheck, unit e build, com recibo em `dist/v0.2.0/quality-gates.json`.
- Ambiente observado em desenvolvimento: Debian 13, Python 3.13.5, Git 2.47.3, `uv` 0.12.9, Node 24.20.0, Java 17 e Docker Compose 5.5.0. Rust e Cargo estavam ausentes do `PATH` da sessão. Validar toolchains de fixture na Fase 2.
- Orca 1.4.278 respondeu a status, inventário, consulta de worktree e guias. A revisão independente identificou corridas de instalação e revalidação de diretórios entre gates. O instalador foi corrigido e os testes de regressão cobrem colisão de perfil e mudança do diretório entre gates.
- A segunda revisão verificou gates e checkpoints. Os testes de regressão cobrem gate inaplicável, XML opcional inválido, timeout de YAML fora do formato e identidade comum quando dois worktrees são inicializados separadamente.
- Fase 1 passou em Python 3.11.16 e no Python 3.13.5 do Debian. O wheel instalou em ambientes novos nas duas versões com entrypoint, templates e 13 skills.
- Os quatro testes de perfis passaram com ferramentas reais. Node 24.20.0, Cargo/Rust/Clippy 1.85.1 e Maven 3.9.11/JDK 17 foram usados em demonstrações isoladas. Rust e Maven foram preparados em diretórios temporários.
- Piloto Python reexecutado do mesmo pin Git em checkouts descartáveis (`bfc5eda60753986f52c0d0b02c95c972ff94fc42`). Resultado local `0`, CI limpo verde `0`, CI limpo vermelho `1` com falha registrada em `unit`. O repositório ainda não tem serviço de CI configurado.
- Codex 0.172.0 descobriu a skill via `skills/list` e retornou o canário em sessão efêmera. Claude Code 2.1.333 e OpenCode 1.18.34 carregaram a skill pelo mecanismo nativo e enviaram o canário ao transporte de teste local neste Debian. Esse teste verifica o cliente, a descoberta e a invocação. Catálogo e conta do OpenCode Go ficam na Fase 3.
- `uv sync --locked`, Ruff, formatação, mypy e `uv run --locked pytest -q -m 'not orca_live'` passaram na revisão final, com 27 testes. `uv run --locked harness check all --json` aprovou lint, typecheck, testes unitários e build. A suíte exercitou também `integration`, `e2e` e `security` com configuração explícita em fixture.
- `checkpoint save` e `checkpoint show` preservaram o registro deste repositório no diretório Git comum. A suíte comprovou leitura entre worktrees, inicialização independente por worktree e detecção de conflito de revisão.
- Nenhuma infraestrutura ou configuração global foi alterada durante a inspeção. Os comandos de aceitação da implementação estão definidos no [ACCEPTANCE.md](ACCEPTANCE.md).
- Na entrega inicial de planejamento, os links locais resolveram e todas as fases receberam critérios e comandos de aceite.

## Checkpoint para a próxima sessão

- **Missão** — construir o Engineering Harness conforme o [SPEC.md](SPEC.md), mantendo o core independente de agentes e orquestradores.
- **Próximo recorte** — fechar a matriz e o ensaio de migração da 0.3.1. Depois, executar o [piloto Orca](docs/missions.md#piloto-no-orca) com geração quando houver autorização de cota.
- **Antes de escrever** — conferir `git status --short --branch`, inspecionar alterações existentes e reler os critérios do recorte. Se a tarefa depender de Orca, consultar seu estado e reconciliar Run, tarefas e Dispatches.
- **Ao encerrar** — registrar objetivo, fase, coordenador, Run se houver, tarefas, workers, branches, worktrees, commits, comandos e evidências, bloqueios e próximas ações. Atualizar o marco após verificar os critérios aplicáveis.

## Operação 0.3.0

- Baseline auditada em `baaafd1`. A tag `v0.2.0` continua em `82646bb`. As duas versões de Python aprovaram 171 testes offline antes das mudanças. A repetição isolada da matriz confirmou que o conflito inicial do build vinha da identidade de admissão compartilhada.
- A auditoria reproduziu um verde histórico após mudar o conteúdo, os argumentos do gate e o worktree. A nova suíte exercita os três casos, além de alterações durante o gate.
- Adoção, skill central, CI, controle de proveniência, watch e workflow por missão ou Run fazem parte deste recorte. Os checkpoints com escopo usam schema 3 e transferem o modo. Os checkpoints legados continuam legíveis.
- A matriz local executou `uv run --locked harness check all --json` em Python 3.11.16 e 3.13.5, em checkouts isolados. Lint, formatação, mypy, pytest com 222 testes selecionados, Gitleaks, auditoria de dependências e wheel passaram. O único teste excluído da matriz foi o smoke vivo do Orca. O workflow GitHub Actions foi verificado com actionlint.
- A consulta somente leitura ao Orca Serve 1.4.278 confirmou execução headless e a capacidade de orquestração. Os cenários de proveniência, bloqueio, review e liberação foram testados com fixtures. Os experimentos reais estão preparados com `plan-real` e `compare-real` e aguardam orçamento e autorização de consumo.
- Wheels 0.2.0 e 0.3.0 coexistiram em ambientes limpos. A candidata instalou em Python 3.11 e 3.13. Atualização, modo por missão, checkpoint com escopo e rollback foram exercitados em fixture. O binário 0.2.0 voltou a ler o checkpoint legado e as instruções da equipe mantiveram seus bytes.

## Candidata 0.3.1 — Missões e adoção por demanda

- **Base auditada.** Em `b90e3a7`, um checkout descartável reproduziu o evento `checkpoint_created` com missão e checkpoint vazios em `status --json`. O mesmo estado apareceu com o seletor de missão. O watch anterior imprimiu 137 linhas de Markdown técnico em um terminal real. O SGC ficou fora do recorte.
- **Estado e painel.** Um registro local no Git comum mantém missões e tarefas declaradas. A projeção observa o Orca em seu escopo, exige revisão para fechamento de uma entrega externa e lista opções em caso de ambiguidade. O watch pode aguardar a primeira adoção. A revisão de integração acrescentou reconciliação de checkpoint legado, captura de atividade declarada e proteção contra adoção durante uma operação Git.
- **Bootstrap e catálogo.** Instruções globais curtas orientam a descoberta. A CLI controla a autorização de adoção, o pin e a autoridade para ações gerenciadas. Skills externas ficam pendentes de revisão por hash. Somente skills pertinentes são sugeridas. O worker do Orca recebe o contexto do Dispatch e da missão.
- **Testes focados.** Ruff e mypy passaram, com 48 testes aprovados nas regressões focadas de sessão, modo e dashboard. O teste de PTY redimensionou a janela de 36×9 para 96×28. Python e TypeScript foram validados com os toolchains reais em fixtures. Codex 0.172.0, Claude Code 2.1.334 e OpenCode 1.18.34 carregaram a instrução global em ambientes descartáveis, com entrada nativa ou transporte local. O Serve 1.4.278 respondeu às consultas e confirmou um Dispatch histórico liberado.
- **Orca real, sem geração.** Um terminal Orca acompanhou um checkout descartável desde a espera pela adoção até uma missão Quick com tarefa direta, lint aprovado, checkpoint e nota de conclusão. A entrada do coordenador foi roteirizada. A leitura do painel com o registro real de um Run histórico confirmou o worker Codex liberado e revisado e o modelo registrado no recibo. A sessão de observação foi fechada. As capturas estão em `dist/v031-orca-observation`.
- **Próximas verificações.** Encerrar a matriz comum com isolamento de testes e conferir instalação, migração e rollback dos wheels. O piloto com duas demandas comuns e uma delegação externa exige autorização de cota. Nenhuma mudança global foi aplicada ao host real do usuário.

[Critérios 0.3.1](ACCEPTANCE.md#031--operação-sem-inicialização-recorrente) · [Migração](docs/releases.md#migração-de-030-para-031) · [Protocolo de piloto](docs/missions.md#piloto-no-orca)
