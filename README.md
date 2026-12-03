# Engineering Harness

CLI de adoção incremental para organizar contexto, selecionar workflows e executar quality gates de projetos Git. O Debian é o ambiente de referência. A instalação exige Git, Python 3.11+ e `uv`. Orca e credenciais de modelos são opcionais. Cada perfil requer as ferramentas do projeto escolhido.

## Instalar de um checkout fixado

Também é possível instalar um wheel em ambiente isolado. Use a [distribuição privada e atualização](docs/releases.md) para verificar o artefato, migrar um projeto 0.1.0 e executar rollback.

Use um checkout separado do Harness na revisão aprovada. Após o primeiro commit ou release do projeto, obtenha o SHA com `git rev-parse HEAD` no checkout de origem. Use o mesmo SHA em desenvolvimento e CI. O exemplo considera uma origem Git local e um projeto consumidor que já é um checkout Git.

```bash
git clone "$HARNESS_ORIGEM" "$HARNESS_CHECKOUT"
git -C "$HARNESS_CHECKOUT" switch --detach "$HARNESS_COMMIT"
uv sync --project "$HARNESS_CHECKOUT" --locked

run_harness() {
  uv run --project "$HARNESS_CHECKOUT" --locked harness --project "$PROJETO" "$@"
}

run_harness --version
run_harness init --profile python --mode feature --with-context --dry-run
run_harness init --profile python --mode feature --with-context
run_harness doctor
run_harness config
```

Use `--profile custom` para declarar os comandos do projeto diretamente. `init` cria somente arquivos ausentes. `--with-context` oferece os templates suplementares. Se já houver documentação equivalente em outro local, adote a base sem essa opção e aponte `AGENTS.md` para os documentos existentes. O pin `harness_version` deve coincidir com a versão executada.

Para desenvolver a partir da árvore atual do Harness, execute `uv run --locked harness --project "$PROJETO" --help` na raiz do repositório.

## Executar localmente e em CI

```bash
run_harness workflow
run_harness check setup
run_harness check all --json
```

Os perfis geram configurações em `harness.yaml`. Adapte os argumentos aos scripts existentes do projeto. O perfil Python espera Ruff, mypy e pytest disponíveis no ambiente bloqueado do projeto. TypeScript espera scripts npm `lint`, `typecheck`, `test` e `build`, com o template de teste preparado para `node --test`. Rust usa Cargo e Clippy. Java usa Maven/Surefire e o JDK do projeto. A suíte de demonstração TypeScript usa Node 24 para rodar arquivos TypeScript no executor nativo. A demonstração Java usa JDK 17.

| Campo de gate | Uso |
| --- | --- |
| `argv` | Lista de argumentos. Use um executável ou caminho para script confiável do repositório. |
| `cwd` | Diretório relativo ao projeto. O padrão é a raiz. |
| `timeout` | Segundos, com padrão de 300. |
| `required` | Booleano, com padrão `true`. Use `null` como valor do gate para declará-lo inaplicável. |
| `evidence` | `junit`, `cargo` ou `maven` para `unit`, `integration` e `e2e`. Para JUnit, inclua `{report}` no argumento que informa o destino do relatório. |

Por exemplo, um projeto Python pode declarar uma suíte de integração existente assim.

```yaml
integration:
  argv: [uv, run, --locked, pytest, tests/integration, '--junitxml={report}']
  timeout: 600
  required: true
  evidence: junit
```

`all` inclui os gates de verificação. `setup` e `dev` são explícitos. O resultado JSON lista status, duração e código do executor. Um gate obrigatório sem execução comprovada deixa o job vermelho. Um gate opcional `null` aparece como `not_applicable` em `all`. Solicitá-lo diretamente retorna `1` porque o gate não foi executado. Códigos do Harness são `0` para aprovação, `1` para falha de gate e `2` para erro de uso ou configuração. Para diagnosticar a saída detalhada de um gate em desenvolvimento, execute o `argv` correspondente diretamente. O runner descarta a saída bruta em lote e fornece ao processo somente variáveis de ambiente operacionais. Execute comandos de projeto apenas em checkouts confiáveis.

O script de piloto é independente de plataforma de CI. O cenário `red` devolve o código do gate reprovado e deve falhar no job.

```bash
bash scripts/python-pilot green
CI=true bash scripts/python-pilot green
CI=true bash scripts/python-pilot red
```

## Workflows, skills e checkpoints

Use `run_harness workflow quick`, `run_harness workflow feature` ou `run_harness workflow engineering` para consultar cada guia. `run_harness workflow` consulta a seleção persistida no projeto.

```bash
run_harness skills
run_harness skills install --agent codex --dry-run testing
run_harness skills install --agent codex testing
run_harness checkpoint save --mission 'Validar piloto' --next 'Revisar gates' --evidence 'unit passou'
run_harness checkpoint show
```

Os clientes de instalação aceitos são `codex`, `claude` e `opencode`. A instalação é local e colisões são reportadas. Abra uma nova sessão no checkout para o cliente descobrir a skill.

O checkpoint fica no diretório Git comum do projeto, acessível por worktrees vinculados. Registre referências e evidências sem dados sensíveis. `show` apresenta o estado salvo e o resumo Git atual. Passe `--expect-revision` no salvamento para detectar atualizações concorrentes. Use o próximo passo registrado somente depois de conferir o Git e o contexto real.

Consulte a [especificação](SPEC.md) para os contratos e os [critérios de aceite](ACCEPTANCE.md) para executar a suíte.

Use os mecanismos nativos do ambiente para delegação, isolamento e comunicação, respeitando os limites do projeto. O painel e a retomada funcionam a partir do estado lógico do Harness. [Operação diária](docs/operations.md) · [Política de execução e atualização](docs/platform-independence.md) · [Compatibilidade Orca](docs/orca.md)

Use `harness status --json` para verificar o andamento e `harness recover --dry-run --json` para diagnosticar a retomada. Confira a [transferência de checkpoints e recuperação](docs/recovery.md), os [relatórios e notas](docs/dashboard.md) e o [log local de eventos](docs/events.md).

Consulte o [guia de operação e diagnóstico](docs/operations.md) para o mapa de comandos e o [plano de adoção](docs/adoption.md) para aplicar o processo a projetos existentes.

Os [projetos piloto](docs/pilots.md) exercitam os três workflows em checkouts descartáveis. A [comparação local](docs/evaluations.md) cobre 11 tarefas sintéticas com e sem Harness.

Na 0.3.0, `harness init --guided --dry-run` prepara a adoção e `harness mode show` verifica o modo efetivo. Use `harness status --watch` para acompanhar gates atuais, evidências históricas e o estado dos workers. [Workflows e distribuição de arquivos](docs/workflows.md) · [Adoção guiada](docs/adoption.md)

Na 0.4.0, quem usa agentes diariamente pode configurar o host uma vez com `harness bootstrap --dry-run` e depois aplicar o plano com as raízes autorizadas. Abra um projeto autorizado e envie a demanda normalmente. Em outro terminal do mesmo repositório, `harness status --watch` acompanha a missão e suas tarefas. Use `harness skills list` para consultar o catálogo e `harness status --verbose` para inspecionar evidências técnicas. [Bootstrap global](docs/bootstrap.md) · [Registro de missões e piloto](docs/missions.md) · [Catálogo de skills](docs/skill-registry.md)
