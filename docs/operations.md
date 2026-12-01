# Operação do Engineering Harness

## Componentes

O core Python carrega o projeto Git, valida a configuração YAML e executa os comandos dos gates. Os perfis sugerem comandos por stack. Workflows, templates e skills são recursos do pacote. As cópias instaladas servem ao projeto e podem ser editadas pela equipe. Os comandos locais funcionam em um terminal convencional. [Especificação](../SPEC.md)

O adaptador Orca resolve o projeto e o worktree, verifica as capacidades e delega a execução ao Orca. Catálogos de provedores informam a política de modelos. A admissão trava reservas por projeto e host antes de lançar workers ou builds. A escrita compartilhada usa o diretório Git comum quando o dado pertence ao projeto. [Orca](orca.md) · [Roteamento](routing.md) · [Admissão](admission.md)

O status projeta Git, checkpoints, eventos, gates e metadados do runtime. As notas Markdown reutilizam a mesma projeção. O Run e seus Dispatches continuam sob autoridade do Orca. [Dashboard](dashboard.md) · [Eventos](events.md) · [Recovery](recovery.md)

## Comandos por situação

| Situação | Comandos |
| --- | --- |
| Adotar um projeto | `init --dry-run`, `init`, `doctor`, `config` |
| Planejar e testar | `workflow`, `skills`, `skills install --dry-run`, `check all --json` |
| Coordenar Orca | `orca probe`, `orca discover`, `orca catalog`, `orca plan`, `orca delegate`, `orca status`, `orca release` |
| Acompanhar | `status --json`, `report --format markdown`, `report --notes .harness/notes` |
| Retomar | `checkpoint save`, `checkpoint show`, `checkpoint export/import`, `recover --dry-run`, `provider-limit show` |
| Atualizar | `update --dry-run`, `update --apply --expect-sha256 HASH`, `update --rollback --dry-run` |

## Diagnóstico

| Sintoma | Primeira verificação |
| --- | --- |
| Gate obrigatório falhou ou ferramenta ausente | Use `doctor` e o comando do gate no diretório configurado. Verifique a evidência JUnit, Cargo ou Maven nos gates de teste. |
| Pin incompatível | Compare `harness --version` com `harness_version`. Use o ambiente fixado ou siga a migração aprovada. |
| Catálogo indisponível | Use `harness orca catalog PROVEDOR --json` no host e contexto de execução. Confira a instalação da CLI e as dependências opcionais em [roteamento](routing.md). |
| Lançamento ou liberação incerta | Consulte o recibo no Orca e o plano de `recover --dry-run`. Preserve o worktree e confirme o processo antes de repetir a operação. |
| Nota editada recusou atualização | Abra a versão manual e gere a projeção em outro diretório local. |
| Dado de execução indisponível | Confira a origem do campo. Estados do worker e modelos observados dependem das capacidades do runtime. |

## Limites operacionais

- As contas, o acesso aos modelos e os limites continuam sob controle dos provedores. O fallback usa somente as alternativas declaradas. Consulte a quota pela origem disponível e retome com autorização.
- A admissão mede reservas administradas pelo Harness no host. Trabalhos iniciados em outros orquestradores ou shells têm sua própria administração. Locks em checkouts independentes exigem coordenação entre operadores.
- Checkpoints e relatórios contêm referências e metadados. O diretório Git local e os artefatos exportados devem permanecer sob controle de acesso do projeto. Gate e toolchain devem vir de checkout confiável, pois executam programas do projeto.
- A observabilidade exporta JSON, JSONL e Markdown. `status --watch`, métricas servidas por HTTP e recuperação autônoma ficam para evolução após evidência de necessidade.
