# Adaptador Orca

Integração explícita de compatibilidade. Use `harness status --watch --observe-orca`, `harness report --observe-orca` e `harness recover --dry-run --observe-orca` quando precisar da observação nativa. Para preservar ou atualizar um vínculo legado no checkpoint, use `checkpoint save --run RUN` ou `checkpoint save --observe-orca`. O fluxo diário de missões continua em [operação por capacidades](platform-independence.md).

O núcleo usa Git e Python. A integração explícita usa o executável indicado por `ORCA_CLI_COMMAND`, ou `orca-ide` no Debian fora de uma sessão gerenciada. Em checkout de desenvolvimento do Orca, `ORCA_DEV_REPO_ROOT` seleciona `orca-dev`. O adaptador consulta a versão da CLI, a versão do Serve e as capacidades de `status --json`. Mutações exigem `orchestration.contract.v1`. Seletores explícitos exigem `orchestration.worker-launch-preferences.v1`. Um cliente pode funcionar com o Serve headless, inclusive sem o Orca Desktop conectado. [CLI](https://orca.dev/docs/cli/reference) · [Servidores remotos](https://orca.dev/docs/remote-servers) · [Skills embarcadas](https://orca.dev/docs/cli/skills)

O adaptador atua no runtime do host local à CLI. Para trabalhar em outro host, execute o Harness no próprio host autorizado com seu Git e seus catálogos de modelos. O Harness compara o diretório Git comum do projeto com o worktree informado pelo Orca. Para virar origem de novos worktrees, cadastre um clone Git como projeto Git. Um workspace cadastrado como pasta pode não oferecer criação de worktrees. [Worktrees no Orca](https://orca.dev/docs/model/worktrees)

```bash
harness orca probe --json
harness orca discover --json
harness orca catalog codex --json
harness orca limits --json
```

## Execução coordenada

O Orca detém a autoridade de Run, tarefa e Dispatch. Operações gerenciadas são registradas no diretório Git comum, em `engineering-harness/orca.json`. O Harness exige vínculo com o coordenador para mutações. A criação de um Run é explícita. `status`, `worker` e `read` consultam o estado do runtime dentro do registro do projeto.

```bash
harness orca run-create --objective 'Validar a integração da API'
harness orca worktree-create --name validar-api --base main
harness orca plan --strategy external --spec ./tarefa.yaml --worktree path:/caminho/do/worktree
harness orca delegate --strategy external --spec ./tarefa.yaml --worktree path:/caminho/do/worktree
harness orca status --json
harness orca worker --dispatch "$DISPATCH"
harness orca messages
harness orca read --dispatch "$DISPATCH"
harness orca release --dispatch "$DISPATCH" --dry-run
harness orca release --dispatch "$DISPATCH" --evidence 'Teste de integração aprovado no commit revisado'
```

O modo `auto` escolhe execução direta para tarefas Quick simples, handoff nativo para pesquisa e revisão pontual sem escrita, e worker externo para implementação relevante ou risco alto. O handoff nativo retorna um brief estruturado para o coordenador usar o mecanismo do próprio provedor na sessão existente. A estratégia externa encaminha de fato o brief, agente e seletores validados ao Orca. Configure a [política de roteamento](routing.md) antes de delegar externamente.

Em uma missão ou Run com workflow escopado, risco ou complexidade altos exigem Engineering. Critérios médios ou dependências exigem ao menos Feature. Use `harness mode set auto` com o mesmo escopo e os critérios indicados no erro para elevar o rigor. O plano informa o modo efetivo e preserva a decisão persistida.

```yaml
id: validar-api
objective: Confirmar os contratos de resposta da API
context: Worktree dedicado e banco descartável de desenvolvimento
role: qa
complexity: medium
risk: medium
write: [tests/integration]
depends_on: []
acceptance: [O cenário de integração passa]
deliverables: [Teste e relatório em worker_done]
evidence: [Comando, código de saída e commit]
blockers: [Banco descartável indisponível]
```

O registro identifica responsabilidade por paths e evita lançar workers concorrentes com escopos sobrepostos. Para leitura, a lista de escrita pode ser vazia. Na criação automática do worktree, o setup do repositório fica desativado. Use `--worktree` com seletores explícitos para consultar o catálogo no ambiente efetivo. O Orca expõe `launch.effective` no recibo completo quando a evidência está disponível. O valor confirma a seleção de lançamento. A projeção do worker, quando disponível, é registrada separadamente como observação. [Orquestração](https://orca.dev/docs/cli/orchestration)

Após validar a tarefa e seus resultados, confirme que o worker está repousado. A liberação exige estado terminal conhecido, Git limpo, alterações commitadas dentro do escopo e referência de evidência. Se o commit ainda estiver em um branch independente, o registro indica a ausência de integração comprovada e a liberação preserva o worktree. A operação nativa arquiva o transcript do worker. A CLI exibe conteúdo de resultados apenas em `read` explícito. Trate esse conteúdo como dado vindo do agente.

## Revisão e liberação

Use `status` para conferir `provenance`, `review_status` e `recommendation`. Uma atividade `idle` exige observação explícita do runtime. A recomendação `inspect_release` orienta a consultar `release --dry-run`. O plano de liberação aplica as mesmas verificações de estado, processo, escopo e Git usadas pela operação explícita. Um terminal vivo requer prova de identidade e de ausência de espera quando o runtime anuncia a capacidade de observação. Mantenha o terminal aberto até concluir a revisão. [Orquestração e recuperação](https://orca.dev/docs/cli/orchestration) · [Contrato de observação de espera](https://github.com/stablyai/orca/blob/main/docs/reference/remote-wire-compatibility.md)

Para vincular uma aprovação executável, execute o gate no worktree do worker. Passe `--gate integration` no plano e na liberação para exigir um recibo aprovado e atual da revisão a liberar. `--evidence` identifica a revisão humana ou o artefato conferido.

```bash
harness orca release --dispatch "$DISPATCH" --dry-run --gate integration
harness orca release --dispatch "$DISPATCH" --gate integration --evidence 'Revisão dos critérios e do diff'
```

Um worker gerenciado que já foi liberado pelo Orca aparece com `review_status=pending` até a revisão. O comando de liberação registra a observação externa e devolve a reserva depois de confirmar que o processo saiu. Execute `release --review-released --dry-run` e depois `release --review-released --evidence ...` para registrar o aceite do trabalho preservado. A origem `external` permanece no registro.

## Proveniência e reconciliação

Use o Harness para delegar tarefas administradas e liberar seus workers. Essa é a instrução operacional dos agentes. O controle técnico usa a admissão e o recibo local em conjunto com o Run, a tarefa e o worktree observados. Um Dispatch iniciado diretamente no Run gerenciado fica `unverified`. Ele pode impedir a delegação conflitante e fica indisponível como dependência gerenciada. Uma dependência já concluída no Orca precisa de aceite registrado no Harness. O Orca controla as sessões e recebe operações nativas dentro do acesso já concedido ao operador. Os controles do Harness abrangem operações que ele administra e observações disponíveis para o Run selecionado.

Se o runtime devolver erro ambíguo, preserve a reserva e inspecione a requisição antes de tentar de novo. `harness recover --dry-run` mostra o que exige reconciliação. [Orquestração e recuperação](https://orca.dev/docs/cli/orchestration)

## Governança de worktrees

O Harness confere o Git common directory, o checkout principal, o cadastro Git do Orca, o runtime e o host antes de criar. Usa o projectId da configuração do host quando o Orca o informa. Um terminal vinculado a outro workspace, host ou runtime bloqueia a operação. Se o repositório foi cadastrado como pasta ou se o Orca aponta para um clone diferente, revise o cadastro canônico antes de delegar. Rode o Harness no host que mantém o Git e o runtime autorizado.

A hierarquia física no Orca é repositório Git, workspace do coordenador e worktrees filhas. A demanda agrupa seus workers pelo escopo da missão ou do Run. A associação aparece no registro do Harness. Uma demanda com implementação isolada usa `new-child`. A criação direta usa `--parent-worktree active` quando a sessão atual é o coordenador verificado. A seleção explícita de uma worktree existente exige a mesma linhagem. Revisões somente leitura podem usar o checkout limpo do coordenador. Uma tarefa relacionada pode reutilizar uma worktree livre, limpa e compatível com a base atual. Use mensagens ao Dispatch para continuar o mesmo trabalho com um worker ativo.

Os nomes visuais seguem o formato `projeto-demanda-papel`, como `ct-sync-back` e `crm-redesign-ux`. Na criação direta, `--name` fixa a branch técnica e o Harness gera o nome visual. Use `--role` para informar o papel, se necessário.

```sh
harness orca worktree-audit --json
harness orca worktree-archive --worktree "path:$WORKTREE" --dry-run
harness orca worktree-archive --worktree "path:$WORKTREE" \
  --preserve-ref refs/heads/main --apply
```

A auditoria compara inventário Git, cadastro Orca, vínculos e recibos. Um cadastro com o mesmo Git comum é uma duplicata. Clones vinculados ao mesmo remoto são candidatos para revisão. As recomendações exigem verificação antes de qualquer mudança no Orca.

O arquivamento explícito exige checkout limpo, revisão e liberação dos workers, ausência de sessões ou dependências ativas e um commit alcançável por uma referência Git. O Harness registra o arquivamento em seu estado local e conserva o checkout. A versão Orca Serve 1.4.278 não expõe uma ação de arquivamento de checkout na CLI instalada. A remoção de arquivos ou branches fica a cargo do operador. Para suspender um worker ocioso que já entregou, use primeiro `harness orca release --dry-run` e depois a liberação com evidência. Um worker ainda executando ou aguardando resposta mantém a sessão.

[Limites de admissão](admission.md) · [Orquestração oficial](https://orca.dev/docs/cli/orchestration) · [Worktrees no Orca](https://orca.dev/docs/model/worktrees)
