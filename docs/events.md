# Log local de eventos

O Harness mantém `engineering-harness/events.jsonl` no diretório Git comum. Todos os worktrees desse repositório compartilham o arquivo. O log funciona com Git e Python e pode alimentar o dashboard e os relatórios.

## Interface

`emit_event(project, kind, source=..., **fields)` publica um evento e devolve o objeto gravado. `read_events(project, limit=200)` devolve até `limit` eventos recentes em ordem de publicação, do mais antigo ao mais recente. Passe `limit=0` para obter uma lista vazia. A leitura em um repositório sem log devolve uma lista vazia e dispensa a criação de diretório ou lock.

Cada linha tem os campos `id` (UUID em hexadecimal), `timestamp` (ISO 8601 em UTC com microssegundos), `project`, `kind` e `source`. `project` vem do nome associado ao diretório Git comum, com um identificador opaco quando o nome não cabe no formato de identificadores. O log dispensa a leitura de `harness.yaml` e de configuração do runtime.

O vocabulário de `kind` inclui `task_created`, `agent_started`, `task_dispatched`, `agent_blocked`, `task_completed`, `validation_started`, `validation_failed`, `validation_passed`, `checkpoint_created`, `worker_released`, `recovery_started` e `recovery_completed`.

| `source` | Origem da informação |
| --- | --- |
| `git` | Fato observado diretamente no Git, como a revisão do checkout. |
| `runtime` | Estado observado no runtime, como um recibo de Dispatch ou de liberação. |
| `harness` | Registro criado ou verificação executada pelo próprio Harness. |
| `operator` | Ação ou declaração do operador. |
| `agent` | Ação ou declaração do agente. |

Preserve a origem ao projetar status e relatórios. Um `task_completed` com `source="agent"` continua sendo um relato do agente, inclusive quando cita `evidence`. Para afirmar aprovação de gates ou reconciliação, use evidência observada na fonte correspondente. O log serve como histórico local para consulta. A autoridade sobre Run, tarefa e Dispatch continua no runtime.

## Campos opcionais

Os campos ficam na raiz do objeto. Um valor `None` em campo opcional é omitido. Tipos, fontes, chaves e valores fora do formato geram `HarnessError`.

| Campos | Formato |
| --- | --- |
| `task`, `agent`, `run`, `dispatch` | Identificadores ASCII de até 128 caracteres. Começam com letra ou dígito e aceitam também `.`, `_`, `:`, `-`. |
| `model` | Identificador do modelo, com um `/` opcional entre provedor e modelo, no máximo 128 caracteres no total. |
| `status`, `reason` | Códigos ASCII em minúsculas de até 64 caracteres, iniciados por letra. Exemplo `tool_missing`. |
| `gate` | Nome de gate público, inclusive `all` para execução agregada. |
| `duration_seconds`, `process_id` | Duração finita não negativa e PID inteiro positivo. |
| `revision` | Revisão inteira positiva do checkpoint ou hash Git hexadecimal em minúsculas, com sete a 64 caracteres. |
| `evidence` | Um identificador ou até oito identificadores, como `runtime_receipt`, `gate_result` ou uma revisão Git. |
| `gates` | Lista com até uma linha por gate. Cada linha inclui `gate` e `status` e aceita `required`, `duration_seconds` e `exit_code`. `exit_code` aceita `null` se o executor não forneceu código. |

Os produtores devem fornecer exclusivamente IDs e códigos normalizados. Transcripts, comandos, `argv`, mensagens, configurações, variáveis de ambiente e credenciais ficam fora do esquema. O validador verifica o formato dos identificadores e recusa alguns formatos comuns de credencial. A origem dos identificadores deve ser validada pelo produtor, já que uma credencial arbitrária pode ter a forma de um identificador.

## Persistência e recuperação

Os escritores usam um lock exclusivo por processo em `engineering-harness/events.jsonl.lock`. A publicação sincroniza um arquivo temporário privado e substitui o log atomicamente. Os leitores abrem uma versão completa do arquivo e dispensam lock. O snapshot retém os eventos mais recentes, até **2.000 registros ou 2 MiB**, aplicando ambos os limites na mesma publicação. Cada linha ocupa até 8 KiB. Contagens históricas derivadas do log representam a janela retida.

A leitura ignora um fragmento final sem quebra de linha. Uma publicação posterior preserva os registros completos e substitui esse fragmento. Uma linha completa inválida gera erro com o número da linha e preserva o arquivo para diagnóstico. Uma interrupção antes da substituição mantém o snapshot anterior legível. Um arquivo temporário deixado por término abrupto permanece separado do log.
