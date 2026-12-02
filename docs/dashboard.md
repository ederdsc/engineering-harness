# Status, relatórios e notas

Abra o painel em um segundo terminal do projeto no Orca.

```sh
harness status --watch --interval 10 --notes .harness/generated
```

O painel mostra o workflow efetivo, o coordenador, as tarefas, os especialistas observados, as validações, os eventos recentes, os bloqueios e a próxima ação. A cada consulta ele se ajusta à largura e à altura disponíveis. Painéis menores priorizam missão, bloqueios, próxima ação e estado das tarefas. `Ctrl+C` encerra o acompanhamento. Use `NO_COLOR=1` para desativar as cores.

Uma única missão registrada pode ser acompanhada por outro terminal sem informar seu identificador. Quando há várias missões, o painel lista as opções. `harness mission list` mostra as referências necessárias para a seleção explícita.

```sh
harness --mission-id minha-missao status --watch
harness --workflow-run run_exemplo status --watch
```

Use `harness status --verbose` para uma leitura detalhada e `harness report --format markdown` para um relatório portátil. `harness status --json` e `harness report --format json` fornecem a projeção estruturada. Em `harness status --watch --json`, cada atualização é uma linha JSON. As consultas são somente leitura. A opção `--notes` habilita a gravação das notas.

## Dados e origem

- **Checkpoint** inclui a revisão, o resumo Git salvo, evidências e a próxima ação. Checkpoints do MVP são aceitos. Requisitos, decisões, referências de orquestração, worktrees e gates salvos aparecem quando registrados.
- **Tarefas** registradas pelo coordenador aparecem mesmo em missões sem workers. Uma tarefa ligada explicitamente a uma tarefa Orca pode usar o estado observado no runtime. A contagem considera somente conclusões registradas ou revisadas. Atividade ausente, liveness indefinida e descanso de um worker não promovem tarefas a concluídas.
- **Orquestração** inclui detalhes do Run, Dispatches, tarefas e operações na projeção técnica. A consulta ao Orca local verifica o worktree e atribui os workers ao repositório por referências Git. Um Run registrado pelo Harness pode ser consultado mesmo quando pertence a outro coordenador. Um Run sem registro local precisa estar vinculado à sessão e apresentar um worker associado ao projeto. Se a consulta falhar ou o escopo ficar indefinido, a saída indica a razão e mostra as referências locais e do checkpoint que estiverem disponíveis.
- **Git** mostra os worktrees registrados no repositório, seus branches, commits, condição de acesso e alterações reportadas por `git status --porcelain=v1`. Worktrees inacessíveis têm estado de alterações indisponível.
- **Gates e eventos** mostram o estado de cada gate no worktree consultado. `current` confirma o recibo para a revisão, configuração e árvore atuais. `stale` indica divergência e preserva `last_status`. `unverified` indica evidência incompleta, incluindo resultados legados e alterações detectadas durante a execução. Os gates copiados no checkpoint são históricos. O painel compacto prioriza até cinco eventos relevantes, com horário UTC. Validações sem escopo explícito aparecem como eventos do projeto.
- **Admissão e recursos** aparecem no painel compacto quando a leitura disponível atinge um alerta de política. A projeção técnica inclui disco, memória, swap, carga, política e reservas locais. As durações são dadas em segundos quando há horários ou medições disponíveis. O PID de uma reserva identifica o processo que a registrou. A contabilidade de admissão abrange os recursos gerenciados pelo Harness.

Campos de texto do checkpoint, como missão e evidências, são exibidos como metadados. Use referências aos artefatos no lugar de reproduzir logs. A projeção seleciona campos conhecidos e dispensa a leitura de transcrições, histórico de terminal ou conversas do Orca.

O recibo cobre o conteúdo visível no Git, inclusive arquivos novos e alterações no índice. Gates que leem insumos externos devem usar uma revisão ou lockfile versionado para registrar essa entrada. Submódulos, links externos e inventários acima do limite da captura podem deixar a validade indeterminada.

## Notas

`--interval` aceita de 1 a 300 segundos, com padrão de 5. `--notes .harness/generated` acompanha mudanças de checkpoint, tarefas, responsáveis, bloqueios, próxima ação, revisão de worker, workflow e gates observados. Quando há seleção explícita de missão ou Run, as notas são gravadas em um subdiretório do escopo. [Workflows por missão](workflows.md)

A geração é explícita. `write_notes(project, snapshot, directory)` recebe um diretório dentro do projeto, absoluto ou relativo à raiz, e devolve os caminhos dos arquivos criados ou atualizados.

| Nota | Conteúdo |
| --- | --- |
| `CURRENT_MISSION.md` | Missão, coordenador, modo, tarefas, especialistas, validações, bloqueios e próxima ação. |
| `CHECKPOINT.md` | Resumo do checkpoint registrado. |
| `DECISIONS.md` | Decisões presentes no checkpoint. |
| `COMMUNICATION_LOG.md` | Eventos operacionais recentes. |

Cada nota aponta para `PROJECT_STATE.md`, onde a equipe mantém o plano. A primeira linha das notas geradas contém um marcador e o SHA-256 do corpo. A execução seguinte atualiza somente notas com marcador e corpo correspondentes. Arquivos manuais, notas editadas e arquivos acima do limite de inspeção de 2 MiB são preservados. Links simbólicos, destinos reservados e arquivos de tipo incompatível são rejeitados na verificação do destino.
