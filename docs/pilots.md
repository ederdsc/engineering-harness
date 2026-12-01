# Pilotos da Fase 5

Recorte F5.1 da [Fase 5](../ROADMAP.md). Os pilotos validam os workflows do MVP e exercitam os recursos de planejamento da Fase 3 e de continuidade da Fase 4 em projetos Git descartáveis.

| Modo | Missão | Aceite |
| --- | --- | --- |
| Quick | Somar os valores de um lote em centavos. | O teste aceita lotes vazios e valores negativos. Um relatório com todos os testes pulados reprova o gate obrigatório. |
| Feature | Registrar uma nota pelo formulário e disponibilizá-la pela API. | API rejeita notas vazias, preserva notas após reabrir o banco e a página exibe o título com escape HTML. Gates aprovados no branch de implementação e após a integração local. |
| Engineering | Reservar estoque e registrar a reserva de forma atômica. | O replay mantém estoque e registro idempotentes. Uma falha SQLite no registro desfaz a alteração de estoque. Planejamento, checkout, recuperação e relatório preservam as evidências observadas. |

Os pilotos usam o Harness fixado pelo checkout em execução, Git, Python e as ferramentas bloqueadas por `uv.lock`. Feature e Engineering usam SQLite descartável, com um banco novo para cada teste. A inspeção automatizada do piloto Feature verifica o diff da integração e os critérios de comportamento acima.

## Reproduzir

Execute de um checkout do Harness fixado no commit a verificar. Os comandos gravam a evidência JSON no caminho escolhido e propagam o código de saída do gate obrigatório. A suíte automatizada cobre as cinco chamadas.

```bash
./scripts/phase5-pilots quick > /tmp/phase5-quick.json
./scripts/phase5-pilots feature > /tmp/phase5-feature.json
./scripts/phase5-pilots engineering > /tmp/phase5-engineering.json
./scripts/phase5-pilots quick red > /tmp/phase5-quick-red.json
./scripts/phase5-pilots engineering red > /tmp/phase5-engineering-red.json
uv run --locked pytest -q tests/phase5/test_pilots.py
```

O entrypoint usa `uv run --project <checkout-do-harness> --locked` para executar o piloto com o `harness`, o Pytest, o Ruff e o mypy desse ambiente. Cada execução cria um repositório Git temporário, chama `harness init --profile python --mode <modo>` e substitui somente os gates do perfil pelos da fixture. O pin vem do `init`. O JSON inclui `harness_revision`, `harness_checkout_dirty`, `harness_version`, configuração e workflow. Os checkouts, bancos e estado local são removidos ao sair. Os resultados JSON podem ser guardados fora do diretório temporário.

| Comando | Código esperado | Evidência |
| --- | --- | --- |
| `quick` | `0` | `check.result.gates` registra `unit` aprovado com JUnit produzido pelo Pytest. |
| `quick red` | `1` | O Pytest retorna `0` com todos os casos pulados. O Harness lê o JUnit e registra `test_evidence_missing` no gate obrigatório. |
| `feature` | `0` | `git` registra o commit base, o candidato, o resultado de `git diff --check` e o commit integrado. `check` e `integrated_check` registram `lint`, `unit`, `integration` e `e2e` aprovados antes e depois do fast-forward. |
| `engineering` | `0` | Os gates `lint`, `typecheck`, `unit`, `integration`, `e2e` e `security` passam. O JSON inclui plano de revisão, checkpoint compartilhado, diagnóstico bloqueado, confirmação da retomada, status e relatórios. |
| `engineering red` | `1` | A variante insere um `commit()` logo após atualizar o estoque. O trigger SQLite rejeita o registro da reserva e o teste de rollback detecta que o estoque foi alterado. `integration` retorna `1` e `status` registra `validation_failed`. Lint, tipos e unit passam. |

## Isolamento e cobertura

O piloto Feature usa uma aplicação WSGI com API, HTML gerado no servidor e acesso SQLite em módulos distintos. O cliente de teste constrói a requisição em memória, valida o contrato WSGI com `wsgiref.validate`, lê os campos do formulário HTML e segue o redirecionamento real da aplicação. Assim o gate `e2e` abrange formulário, rota, banco e resposta renderizada. Navegador, rede HTTP e serviço externo ficam fora desse teste.

O piloto Engineering separa política de estoque, armazenamento e serviço de reserva. O serviço usa uma transação SQLite com `BEGIN IMMEDIATE` para serializar as escritas. A integração abre conexões reais para conferir estado persistido, repetir uma reserva e induzir erro de escrita com um trigger. O E2E comprova persistência entre processos do CLI. O gate de segurança verifica que uma quantidade inválida é rejeitada antes de alterar estoque ou registro. O worktree auxiliar lê o checkpoint pelo Git comum. Um arquivo pendente altera seu estado e `recover --dry-run` bloqueia com `worktree_changed`. Ao retirar o arquivo induzido, o diagnóstico libera a retomada e `recover --apply --expect-revision` grava a confirmação local. O relatório mostra a revisão, os resultados por gate e o resultado agregado de `all`.

O `harness orca plan` valida o brief de revisão e seleciona a estratégia `native` localmente, com lista de escrita vazia. A indisponibilidade do executável do Orca é explícita no ambiente dos pilotos. O caso roda com o código real de planejamento e de recuperação, sem mock de resposta do Orca. O smoke obrigatório da Fase 3 verifica o ciclo real de dispatch, leitura e liberação em um Run autorizado e descartável. Execute-o separadamente no ambiente com Orca e um agente autorizado. O requisito de runtime, o método e as evidências anteriores estão nos documentos do projeto. [Critérios do smoke](../ACCEPTANCE.md#fase-3--orca-e-roteamento) · [Estado do projeto](../PROJECT_STATE.md) · [Adaptador Orca](orca.md)

Execute o smoke no checkout do próprio piloto Engineering em uma sessão coordenadora autorizada do Orca. Conclua ou reconcilie outros Runs desse coordenador antes de vinculá-lo ao Run descartável. Defina `HARNESS_ORCA_SMOKE_MODEL` para um seletor confirmado no catálogo do host.

```bash
fixture=$(mktemp -d /tmp/harness-orca-smoke.XXXXXX)
./scripts/phase5-pilots engineering --prepare-orca "$fixture" >"$fixture-prepare.json" &&
  "${ORCA_CLI_COMMAND:-orca}" repo add --path "$fixture/checkout" --kind git --environment local &&
  HARNESS_ORCA_SMOKE_PROJECT="$fixture/checkout" XDG_STATE_HOME="$fixture/state" \
    uv run --locked pytest -q tests/phase3/ -m orca_live
```

Os pilotos verificam comportamento e falhas determinísticas em desenvolvimento. Comparações com e sem Harness, medições de custo e resultados com modelos reais pertencem ao recorte de avaliações da Fase 5. [Critérios de avaliação](../ACCEPTANCE.md#fase-5--avaliações-e-distribuição)
