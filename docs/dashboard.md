# Status, relatórios e notas

A visualização da Fase 4, item F4.3, reúne missão, modo, coordenador, bloqueios, andamento e evidências do projeto. Use `harness status --json` para consultar o estado, `harness report --format json` para integrar com outras ferramentas e `harness report --format markdown` para gerar um documento que possa abrir no Orca. Essas consultas são somente leitura.

## Dados e origem

- **Checkpoint** inclui a revisão, o resumo Git salvo, evidências e a próxima ação. Checkpoints do MVP são aceitos. Requisitos, decisões, referências de orquestração, worktrees e gates salvos aparecem quando registrados.
- **Orquestração** mostra o Run, tarefas, Dispatches, operações registradas e contagens por estado. A consulta ao Orca local verifica o worktree e atribui os workers ao repositório por referências Git. Um Run registrado pelo Harness pode ser consultado mesmo quando pertence a outro coordenador. Um Run sem registro local precisa estar vinculado à sessão e apresentar um worker associado ao projeto. Se a consulta falhar ou o escopo ficar indefinido, a saída indica a razão e mostra as referências locais e do checkpoint que estiverem disponíveis.
- **Git** mostra os worktrees registrados no repositório, seus branches, commits, condição de acesso e alterações reportadas por `git status --porcelain=v1`. Worktrees inacessíveis têm estado de alterações indisponível.
- **Gates e eventos** mostram até 50 eventos recentes do projeto e o estado de cada gate no worktree consultado. `current` confirma o recibo para a revisão, configuração e árvore atuais. `stale` indica divergência e preserva `last_status`. `unverified` indica evidência incompleta, incluindo resultados legados e alterações detectadas durante a execução. Os gates copiados no checkpoint são históricos.
- **Admissão e recursos** incluem disco, memória, swap, carga, política e reservas locais do projeto. As durações são dadas em segundos quando há horários ou medições disponíveis. O PID de uma reserva identifica o processo que a registrou. A contabilidade de admissão abrange os recursos gerenciados pelo Harness.

Campos de texto do checkpoint, como missão e evidências, são exibidos como metadados. Use referências aos artefatos no lugar de reproduzir logs. A projeção seleciona campos conhecidos e dispensa a leitura de transcrições, histórico de terminal ou conversas do Orca.

O recibo cobre o conteúdo visível no Git, inclusive arquivos novos e alterações no índice. Gates que leem insumos externos devem usar uma revisão ou lockfile versionado para registrar essa entrada. Submódulos, links externos e inventários acima do limite da captura podem deixar a validade indeterminada.

## Notas

Use `harness status --watch` para atualizar a projeção sem serviço permanente. `--interval` aceita de 1 a 300 segundos, com padrão de 5. Em `--json`, cada atualização ocupa uma linha. `--notes .harness/generated` atualiza as projeções quando mudam checkpoint, estado da tarefa, revisão de worker, workflow ou gates observados. `Ctrl+C` encerra o acompanhamento. Em modo com escopo, o dashboard identifica a missão ou Run e os eventos recentes continuam sendo os do projeto. [Workflows por missão](workflows.md)

A geração é explícita. `write_notes(project, snapshot, directory)` recebe um diretório dentro do projeto, absoluto ou relativo à raiz, e devolve os caminhos dos arquivos criados ou atualizados.

| Nota | Conteúdo |
| --- | --- |
| `CURRENT_MISSION.md` | Missão, coordenador, modo, bloqueios e próxima ação. |
| `CHECKPOINT.md` | Resumo do checkpoint registrado. |
| `DECISIONS.md` | Decisões presentes no checkpoint. |
| `COMMUNICATION_LOG.md` | Metadados dos eventos locais recentes. |

Cada nota aponta para `PROJECT_STATE.md`, onde a equipe mantém o plano. A primeira linha das notas geradas contém um marcador e o SHA-256 do corpo. A execução seguinte atualiza somente notas com marcador e corpo correspondentes. Arquivos manuais, notas editadas e arquivos acima do limite de inspeção de 2 MiB são preservados. Links simbólicos, destinos reservados e arquivos de tipo incompatível são rejeitados na verificação do destino.
