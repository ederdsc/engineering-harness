# Operação do Engineering Harness

## Componentes

O core Python carrega o projeto Git, valida a configuração YAML e executa os comandos dos gates. Os perfis sugerem comandos por stack. Workflows, templates e skills são recursos do pacote. As cópias instaladas servem ao projeto e podem ser editadas pela equipe. Os comandos locais funcionam em um terminal convencional. [Especificação](../SPEC.md)

O coordenador identifica as capacidades a partir das ferramentas, das skills e das instruções nativas do ambiente. O Harness resolve as políticas de execução, admissão e modelos. O executor nativo mantém a autoridade sobre sessões, comunicação, isolamento e liberação. [Política de execução](platform-independence.md) · [Roteamento](routing.md) · [Admissão](admission.md)

O status projeta missões, tarefas, Git, checkpoints, eventos, gates e referências externas quando fornecidas. As notas Markdown usam a mesma projeção. [Dashboard](dashboard.md) · [Eventos](events.md) · [Recuperação](recovery.md)

## Comandos por situação

| Situação | Comandos |
| --- | --- |
| Adotar um projeto | `init --dry-run`, `init`, `doctor`, `config` |
| Planejar e testar | `workflow`, `skills`, `skills install --dry-run`, `check all --json` |
| Planejar delegação e modelos | `execution plan --spec BRIEF.yml`, `route --role PAPEL --agent CLIENTE` |
| Acompanhar | `status --json`, `report --format markdown`, `report --notes .harness/notes` |
| Retomar | `checkpoint save`, `checkpoint show`, `checkpoint export/import`, `recover --dry-run`, `provider-limit show` |
| Atualizar | `update --dry-run`, `update --apply --expect-sha256 HASH`, `update --rollback --dry-run` |

## Diagnóstico

| Sintoma | Primeira verificação |
| --- | --- |
| Gate obrigatório falhou ou ferramenta ausente | Use `doctor` e o comando do gate no diretório configurado. Verifique a evidência JUnit, Cargo ou Maven nos gates de teste. |
| Pin incompatível | Compare `harness --version` com `harness_version`. Use o ambiente fixado ou siga a migração aprovada. |
| Catálogo indisponível | Use `harness route --role PAPEL --agent CLIENTE` no host e contexto de execução. Confira a instalação da CLI e as dependências opcionais em [roteamento](routing.md). |
| Lançamento ou liberação incerta | Consulte o recibo no executor e o plano de `recover --dry-run`. Preserve o worktree e confirme o processo antes de repetir a operação. |
| Nota editada recusou atualização | Abra a versão manual e gere a projeção em outro diretório local. |
| Dado de execução indisponível | Confira a origem do campo. Estados do worker e modelos observados dependem das capacidades do runtime. |

## Limites operacionais

- As contas, o acesso aos modelos e os limites continuam sob controle dos provedores. O fallback usa somente as alternativas declaradas. Consulte a quota pela origem disponível e retome com autorização.
- A admissão mede reservas administradas pelo Harness no host. Trabalhos iniciados em outros orquestradores ou shells têm sua própria administração. Locks em checkouts independentes exigem coordenação entre operadores.
- Checkpoints e relatórios contêm referências e metadados. O diretório Git local e os artefatos exportados devem permanecer sob controle de acesso do projeto. Gate e toolchain devem vir de checkout confiável, pois executam programas do projeto.
- A observabilidade exporta JSON, JSONL e Markdown. Use `status --watch` para acompanhar os marcos de uma demanda.
