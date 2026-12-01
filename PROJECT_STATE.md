# Estado do projeto

## Situação atual

| Campo | Estado |
| --- | --- |
| Data do checkpoint | 2026-12-01 |
| Marco atual | MVP 0.1.0 implementado e validado. |
| Git | Branch `main` sem commits e sem remoto na abertura do Goal. |
| Goal | F1.1–F1.3 e F2.1–F2.5, com aceite F1-A–F1-E e F2-A–F2-F. |
| Orca | Run de revisão `run_6070067e79a9`. Instalação e isolamento na tarefa `task_0cc3e555cf00`, Dispatch `ctx_0c9969e9b362`. Gates e checkpoint na tarefa `task_6e4641a8c5c6`, Dispatch `ctx_350adb9009a0`. Ambos os workers têm recibo `released`. |
| Fases | Fases 1 e 2 concluídas com os critérios F1-A–F1-E e F2-A–F2-F comprovados. Fases 3 a 5 fora do Goal. |

## Decisões aprovadas

- MVP termina na Fase 2 e exige piloto Python verificado com os mesmos gates no terminal e no CI.
- Core Python com configuração YAML, instruções Markdown, dependências bloqueadas e versão fixada por projeto. Orca e os provedores entram como adaptadores opcionais.
- Retomada usa o diretório Git comum no mesmo host e exportação/importação explícita entre hosts, com reconciliação antes de agir.
- O Goal inclui checkpoints locais persistentes a pedido do usuário. A exportação entre hosts, a reconciliação com o Orca e as demais capacidades de recuperação permanecem na Fase 4.

## Evidências e pendências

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
- Verificação documental concluída. Os links locais resolvem, todas as fases têm critérios e comandos de aceite, e a árvore de trabalho contém apenas os cinco documentos solicitados.

## Checkpoint para a próxima sessão

- **Missão** — construir o Engineering Harness conforme o [SPEC.md](SPEC.md), mantendo o core independente de agentes e orquestradores.
- **Próximo recorte** — adoção do MVP pelo mantenedor conforme o [README.md](README.md). A Fase 3 exige um Goal separado.
- **Antes de escrever** — conferir `git status --short --branch`, inspecionar alterações existentes e reler os critérios do recorte. Se a tarefa depender de Orca, consultar seu estado e reconciliar Run, tarefas e Dispatches.
- **Ao encerrar** — registrar objetivo, fase, coordenador, Run se houver, tarefas, workers, branches, worktrees, commits, comandos e evidências, bloqueios e próximas ações. Atualizar o marco após verificar os critérios aplicáveis.
