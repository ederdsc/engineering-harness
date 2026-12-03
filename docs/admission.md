# Admissão de workers e builds no Debian

A F3.6 usa Git, Python e o sistema de arquivos local. Os processos do Harness que compartilham a conta e os diretórios XDG no host compartilham a capacidade, inclusive quando operam em repositórios diferentes. Use os mesmos diretórios XDG locais nos terminais e na automação do host.

## Configuração

`load_policy(project)` lê `$XDG_CONFIG_HOME/engineering-harness/policy.yaml` e depois `.harness/policy.yaml` no worktree principal do repositório. Todos os worktrees vinculados usam essa configuração para aplicar a mesma cota. O caminho padrão do arquivo global é `~/.config/engineering-harness/policy.yaml`. Os arquivos são opcionais.

| Campo | Padrão | Escopo e unidade |
| --- | --- | --- |
| `max_project_workers` | `4` | Inteiro a partir de 0 por repositório Git, somando os worktrees |
| `max_project_worktrees` | `8` | Inteiro a partir de 0 para worktrees vinculadas ativas e criações pendentes do projeto |
| `max_host_workers` | `4` | Inteiro ≥ 0, configurável no arquivo global, somando todos os projetos |
| `max_concurrent_builds` | `1` | Inteiro ≥ 0, configurável no arquivo global, somando todos os projetos |
| `max_attempts` | `1` | Inteiro ≥ 1, incluindo a primeira tentativa |
| `worker_timeout_seconds` | `60` | Prazo de início do worker, em segundos |
| `build_timeout_seconds` | `300` | Prazo de execução do build, em segundos |
| `min_disk_free_bytes` | `null` | Bytes disponíveis no sistema de arquivos do worktree que pede admissão |
| `min_memory_available_bytes` | `null` | `MemAvailable` do host, convertido em bytes |
| `min_swap_free_bytes` | `null` | `SwapFree` do host, convertido em bytes |
| `max_load_1m` | `null` | Média de carga do host em um minuto |

Limites de concorrência iguais a zero desabilitam a admissão no escopo correspondente. Os prazos aceitam valores acima de zero e até 86400 segundos. Os limiares de recursos aceitam valores não negativos, com passagem no valor de fronteira. `null` deixa o limiar desativado quando o arquivo global também o deixa desativado. O projeto pode tornar um limiar global mais restritivo. Se uma medição exigida estiver indisponível, a tentativa de admissão é recusada.

`resource_snapshot(project)` consulta o disco que contém o caminho informado, `/proc/meminfo` e a média de carga do kernel. O resultado inclui `disk_total_bytes`, `disk_free_bytes`, `memory_total_bytes`, `memory_available_bytes`, `swap_total_bytes`, `swap_free_bytes` e `load_1m`. Uma medição indisponível tem valor `None`. Em um host sem swap, os valores de swap são zero.

## Reservas de workers

Crie `Admission(project, load_policy(project))` e chame `reserve_worker(operation)` antes de pedir o lançamento. Use um identificador opaco, único para aquela tentativa, estável durante a reconciliação e composto de letras ASCII, dígitos e os caracteres `._:/-`. A reserva é persistida antes de retornar. Uma nova reserva com a mesma operação pendente, uma cota atingida ou um limiar violado levanta `AdmissionDenied`, uma subclasse de `HarnessError`.

`active_workers()` lista as reservas do projeto. Passe `host=True` para incluir outros projetos. Cada registro tem `operation`, `project_key` (diretório Git comum canônico), `worktree`, `reserved_at` (horário UTC) e `reserving_pid`. O registro fica em `$XDG_STATE_HOME/engineering-harness/admission-workers.json`, com padrão `~/.local/state/engineering-harness/admission-workers.json`. Uma trava compartilhada serializa as alterações e a troca atômica do arquivo mantém as leituras consistentes.

Quando houver Orca, mantenha a associação entre `operation` e os IDs de ambiente, Run, tarefa e requisição no estado estruturado da integração. Acrescente os IDs de Dispatch, worker e recibo conforme se tornem disponíveis no Orca. Guarde apenas identificadores e o resultado verificado necessário para retomar. Texto da tarefa, saídas integrais e transcrições permanecem nas ferramentas de origem. A reserva local cobre capacidade. A autoridade para lançar, inspecionar e liberar continua no Orca.

Após timeout, interrupção da CLI, resultado incerto ou indisponibilidade do runtime, mantenha a reserva. Use o PID e a idade para auditoria e consulte o recibo e o runtime para verificar o estado do worker. Chame `settle_worker(operation)` somente após confirmar ausência de efeito do lançamento ou liberação concluída. A chamada retorna `True` quando remove a reserva e `False` se já estiver ausente. Use um novo identificador para uma nova tentativa confirmadamente segura. Quando a CLI do Orca fornecer `--retry-request`, use o ID de requisição indicado para recuperar seu resultado.

A integração aplica `worker_timeout_seconds` ao início do worker e usa `max_attempts` como orçamento para repetir lançamentos confirmadamente sem efeito. Carregue a política antes de novas admissões para incorporar mudanças no YAML.

## Vagas de build

`with admission.build_slot() as fd:` reserva uma vaga sem esperar por outro build terminar. O executor aplica `build_timeout_seconds` ao comando. O descritor mantém o lock até o kernel fechar a última referência. Para um subprocesso que possa continuar após o encerramento do Harness, forneça `pass_fds=(fd,)` ao iniciá-lo. Mantenha a posse do descritor no processo que representa a execução do build. Os arquivos de lock permanecem no diretório de estado para reutilização entre processos.

Acima de quatro workers, a admissão exige medições de memória disponível e disco com pelo menos 512 MiB de cada. Com menos de 1 GiB de memória e sem um limite de swap explícito, exige também 256 MiB de swap livre. Os mínimos e máximos configurados continuam valendo. A criação verifica o volume de destino quando a configuração do Orca o informa.

## Planejamento em executores nativos

`harness execution plan` avalia capacidades e totais observados pelo coordenador. As reservas locais desta página são controles técnicos apenas dos caminhos que as usam. O executor nativo continua responsável por limites aplicáveis fora desses caminhos. Informe workers do projeto e do host, incluindo atividades externas ao Harness. Quando o total necessário estiver desconhecido, o plano orienta execução sequencial ou bloqueia a etapa de revisão independente. Escritas paralelas dependem de isolamento, contagem confiável e escopo disjunto. O painel distingue reservas do Harness de atividade observada do executor.
