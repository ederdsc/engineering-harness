# Critérios de aceite

Uma fase fecha quando todos os critérios da seção correspondente têm evidência. Registre o commit ou a revisão testada, ambiente, comandos, códigos de saída, evidências e bloqueios no [PROJECT_STATE.md](PROJECT_STATE.md). Execute testes destrutivos, falhas induzidas e integrações em fixtures descartáveis de desenvolvimento. Um teste exigido que ficou pendente, foi omitido ou pulado mantém o critério aberto.

Os caminhos de teste e comandos abaixo são contratos para as fases de implementação. Na entrega documental, conferir `git diff --no-index --check /dev/null <arquivo>` para cada documento novo, os links locais e a lista em `git status --short`. No diff, a diferença de conteúdo contra `/dev/null` é esperada. O critério é saída de diagnóstico vazia.

## Validação comum a partir da Fase 1

Executar na raiz do checkout fixado do Harness. A suíte e os gates devem terminar com código `0` no caminho de sucesso.

```bash
uv sync --locked
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked mypy src/harness
uv run --locked pytest -q -m 'not orca_live'
uv build --wheel
```

## Fase 1 — Fundação

```bash
uv run --locked harness --version
uv run --locked harness --help
uv run --locked pytest -q tests/phase1/
```

| ID | Evidência exigida |
| --- | --- |
| F1-A | O wheel instala em ambiente limpo, publica o entrypoint `harness` e inclui todos os templates. Validar Python 3.11 e a versão disponível no Debian de desenvolvimento. |
| F1-B | Em fixture Git vazia e em fixture com documentos preexistentes, `harness --project <fixture> init --dry-run` lista o plano. Hashes e inventário do checkout são idênticos antes e depois. |
| F1-C | Duas chamadas a `harness --project <fixture> init` produzem o mesmo inventário e os mesmos hashes. `AGENTS.md`, `CLAUDE.md` e outros documentos existentes mantêm os bytes originais. Um destino com link que escape da raiz e uma configuração incompatível são rejeitados sem gravações parciais por esses conflitos. |
| F1-D | `harness --project <fixture> doctor` e `harness --project <fixture> config` identificam a raiz, o formato e o pin aplicáveis, inclusive quando iniciados em subdiretório. YAML inválido e versão incompatível geram erro. Os dois comandos preservam o checkout e deixam intacto um marcador que seria criado por um comando de projeto. |
| F1-E | Uma sessão consegue seguir as instruções de adoção usando um checkout separado fixado por commit. Todos os templates da seção de contexto do SPEC estão disponíveis e `AGENTS.md` referencia documentos canônicos. |

## Fase 2 — MVP

```bash
uv run --locked pytest -q tests/phase2/
uv run --locked harness skills
uv run --locked harness check all --json
```

Repetir `harness --project <piloto-python> check all --json` de um checkout limpo com `uv run --project <checkout-fixado-do-harness> --locked`. Usar a mesma invocação no job ou ambiente de CI limpo. O piloto executa uma variante verde e uma variante que reprova um gate obrigatório.

Para F2-E, confirmar que a skill instalada aparece no catálogo nativo do Codex e usar uma sessão efêmera para carregar um canário da fixture. Os comandos abaixo verificam que o cliente real do Claude Code ou OpenCode carrega a skill instalada. O transporte usa uma resposta controlada em loopback. O canário precisa ser observado no conteúdo carregado pelo cliente. Essa verificação independe da conta e do catálogo de modelos.

```bash
uv run --locked python tests/fixtures/agent_skill_smoke.py claude "$(command -v claude)"
uv run --locked python tests/fixtures/agent_skill_smoke.py opencode /caminho/do/opencode
```

| ID | Evidência exigida |
| --- | --- |
| F2-A | Os três workflows têm entrada, passos e conclusão verificáveis. Quick registra teste pertinente, Feature demonstra aceite, revisão e integração, Engineering registra arquitetura, riscos, evidências e aprovação exigida para operação crítica. |
| F2-B | Python, TypeScript, Rust e Java passam em fixtures com seus toolchains reais. Os testes de contrato cobrem todos os nomes públicos de gates, inclusive `setup` e `dev` fora de `all`. Cada gate executado produz status e duração. |
| F2-C | A fixture verde retorna `0`. Falha do executor, binário ausente, timeout e ausência de testes executados retornam `1` para gates obrigatórios. Configuração ou uso inválido retorna `2`. Gate opcional inaplicável aparece como tal. |
| F2-D | O piloto Python executa localmente e no CI por meio do mesmo entrypoint e pin, sem depender de Orca ou de autenticação de modelos. A execução verde aprova o job e a reprovação deliberada torna o job vermelho. |
| F2-E | As 13 skills previstas estão no catálogo. A instalação explícita é restrita ao projeto, preserva edições locais e relata colisões. Uma skill representativa é descoberta e invocada nas versões de Codex, Claude Code e OpenCode em uso. Registrar em qual host e versão cada cliente foi verificado. |
| F2-F | `harness checkpoint save` e `harness checkpoint show` persistem o registro entre processos e worktrees do mesmo Git. Dois salvamentos concorrentes com a mesma revisão esperada resultam em um sucesso e um conflito. O checkpoint fica fora da árvore rastreada. |

## Fase 3 — Orca e roteamento

```bash
uv run --locked pytest -q tests/phase3/ -m 'not orca_live'
uv run --locked pytest -q tests/phase3/ -m orca_live
```

A segunda invocação usa ambiente autorizado com Orca ativo e um Run descartável. Se o ambiente não oferecer os pré-requisitos, a execução retorna falha com diagnóstico e a fase permanece aberta. Antes do teste, inspecionar o runtime e o guia encontrado pela própria sessão. Em uma sessão Orca que exporte o executável, usar os comandos abaixo. Fora dela, seguir a resolução de executável do guia instalado.

```bash
"$ORCA_CLI_COMMAND" --version
"$ORCA_CLI_COMMAND" skills get orca-cli --json
"$ORCA_CLI_COMMAND" skills get orchestration --full --json
"$ORCA_CLI_COMMAND" status --json
"$ORCA_CLI_COMMAND" orchestration worker-start --help
```

| ID | Evidência exigida |
| --- | --- |
| F3-A | Sem Orca, os comandos do MVP continuam operacionais. Com Orca, descoberta e inspeção identificam o worktree de teste e os clientes do host sem modificar a configuração global. |
| F3-B | Preferência por projeto prevalece sobre a global. Seletor válido, seletor indisponível, esforço incompatível e catálogo inacessível têm testes. Rotas explícitas sem validação falham antes de lançar. Registrar evidência dos catálogos de Codex, Claude Code e OpenCode Go no contexto autorizado. |
| F3-C | O Run de teste comprova dispatch, acompanhamento, inspeção e liberação. O recibo liga tarefa, Dispatch e worker. O relatório preserva solicitado e efetivo quando observável, e indica ausência de evidência quando a ferramenta não informa o efetivo. |
| F3-D | Testes de contrato cobrem tentativa de quarto worker, interrupção, recibo ambíguo, processo de vida desconhecida e runtime indisponível. Confirmação pendente fica visível e a repetição não cria outro worker. |
| F3-E | Reservas entre processos e projetos demonstram limites de workers e builds. Um limite de recursos bloqueia a operação antes da execução. O relatório identifica que processos externos ao Harness estão fora do controle local. |
| F3-F | O Git comprova a separação de worktrees. A liberação recusa alteração suja, Dispatch alheio, processo incerto e mudanças fora do escopo. Mudanças commitadas são registradas como integradas ou preservadas no branch. |

## Fase 4 — Continuidade e observabilidade

```bash
uv run --locked pytest -q tests/phase4/
uv run --locked harness status --json
uv run --locked harness report --format markdown
```

Os testes da fase exercitam `harness checkpoint`, `harness recover`, `harness status` e `harness report` sobre fixtures com e sem Orca.

| ID | Evidência exigida |
| --- | --- |
| F4-A | Um checkpoint sobrevive ao fim da sessão e fica disponível em dois worktrees do mesmo repositório. A exportação/importação para outro checkout preserva as referências e exige reconciliação no destino. A saída inclui os campos do contrato sem credenciais. |
| F4-B | Escrita interrompida deixa o último checkpoint válido legível. Atualizações concorrentes produzem revisões válidas sem perda silenciosa. Dados malformados, de outra identidade de projeto ou com caminhos inconsistentes são diagnosticados. |
| F4-C | `recover` começa em leitura. Simulações de HEAD divergente, worktree removido, Orca indisponível, worker ainda ativo e autoridade incerta produzem diagnóstico e bloqueiam nova execução. Importar o checkpoint não modifica vínculo de Run. |
| F4-D | `status` e os relatórios refletem tarefas, workers, progresso, bloqueios, gates, recursos do ambiente e checkpoint da fixture. O relatório Markdown abre como nota no Orca e o JSON é validado pelo teste de contrato. |

## Fase 5 — Avaliações e distribuição

```bash
uv run --locked pytest -q tests/phase5/
uv build --wheel
uv run --locked python -m evals compare --suite evals/scenarios --output <relatorio>
uv run --locked harness --project <fixture> update --dry-run
```

Os argumentos entre `<` e `>` são referências a substituir antes de executar. A avaliação com modelos reais usa apenas contas, tarefas e orçamento autorizados. A suíte em CI verifica o executor de avaliações com entradas determinísticas.

| ID | Evidência exigida |
| --- | --- |
| F5-A | A comparação usa tarefas equivalentes e registra modelo, orçamento, critérios, método e resultados para execução com e sem Harness. O relatório inclui aceite, regressões, intervenções humanas, tempo e custo quando disponível, e explicita medições ausentes. |
| F5-B | O wheel publicado para teste corresponde ao checksum, instala em ambiente limpo e oferece a versão esperada com `harness --version`. Instalações fixadas de duas versões coexistem em projetos distintos. |
| F5-C | O dry-run deixa o projeto intacto e apresenta mudanças e conflitos. Atualizar em fixture preserva arquivos editados, altera o pin apenas na aplicação explícita e permite voltar à versão anterior com verificação pós-rollback. |
| F5-D | Os três pilotos isolados validam Quick, Feature e Engineering. Variantes deliberadamente inválidas reprovam o gate observado. Engineering demonstra recuperação, observabilidade e o smoke Orca no próprio checkout quando o runtime está disponível. [Comandos dos pilotos](docs/pilots.md) |
| F5-E | O guia documenta instalação, configuração, uso, atualização, rollback, portabilidade e adoção. O estado do projeto identifica resultados reais, medições indisponíveis e a referência privada da candidata. [Guia de operação](docs/operations.md) |

## 0.3.0 — Operação cotidiana

Execute `uv run --locked harness check all --json` em Python 3.11 e 3.13, com os toolchains das fixtures e Gitleaks instalado por `scripts/install-gitleaks`. A suíte também aceita `uv run --locked pytest -q tests/phase6/` para diagnóstico focado.

| ID | Evidência exigida |
| --- | --- |
| H1 | Um gate passa e fica `stale` após alterar o código ou a configuração. Outro worktree, entrada histórica e alteração durante execução ficam sem confirmação de validade. |
| H2 | O mesmo entrypoint cobre Ruff, formatação, mypy, pytest, wheel, secret scanning e dependências nas duas versões de Python. Secret scanning reprova canário redigido. Segurança obrigatória falha quando indisponível. |
| H3 | Dry-run guiado preserva bytes, a reaplicação é idempotente e o catálogo mantém as 13 skills anteriores. Dispatch externo no escopo gerenciado permanece sem aceite até revisão. Recomendação de liberação é somente leitura e identifica impedimentos. |
| H4 | Duas missões simultâneas mantêm modos e revisões independentes. As precedências são observáveis, uma missão crítica resiste a downgrade e o modo acompanha transferência e recovery. O pin e os templates customizados sobrevivem ao rollback. |
| H5 | O watch entrega JSON por linha, reflete mudanças reais, encerra com sinal e preserva notas manuais. A conclusão exige sinal explícito do runtime. |
| H6 | Planos e relatórios reais registram protocolo e métricas observadas, orçamento e autorização. A comparação de eficácia depende de rodadas autorizadas com o modelo e critérios equivalentes. |

## 0.3.1 — Operação sem inicialização recorrente

```bash
uv run --locked pytest -q tests/phase7/ tests/phase4/ tests/phase6/
uv run --locked harness check all --json
```

Execute o gate completo em Python 3.11 e 3.13. No host dos clientes disponíveis, rode o diagnóstico nativo em ambiente descartável e transporte controlado. O piloto com geração real exige autorização de cota e recibos próprios.

| ID | Evidência exigida |
| --- | --- |
| O1 | Terminal independente e worktree vinculado encontram uma missão única, mostram múltiplas opções e respeitam `--mission-id` e `--workflow-run`. Checkpoint legado é identificado como registrado. Retomada de outra sessão exige evidência atual e reconciliação. |
| O2 | Uma missão Quick acompanha tarefas sem Dispatch. Atrasos, tarefas nativas e workers Orca mantêm proveniência distinta. Progresso exige critérios e evidências. Uma tarefa externa exige o Run correto e entrega liberada e revisada. |
| O3 | Terminal estreito e redimensionável mantém leitura em `status --watch`. A visão padrão omite IDs, recibos e bytes brutos. JSON, JSON por linha, Markdown e visualização `--verbose` permanecem disponíveis. As notas refletem marcos e preservam edições manuais. Gates históricos são identificados. |
| O4 | Bootstrap seco, aplicação, reaplicação, atualização e desinstalação preservam instruções, permissões e skills existentes. Binário ausente ou pin incompatível tem diagnóstico. Os clientes instalados são verificados com o mecanismo nativo em ambiente isolado. |
| O5 | Leituras são passivas. Projeto novo, já configurado, existente com instruções e projeto sem stack são tratados conforme a política. Exclusão, diretório protegido, alterações pendentes relevantes e operação concorrente não geram sobrescritas. Uma missão começa com tarefa, critério, workflow e checkpoint verificáveis. |
| O6 | A mesma sessão retoma a missão correta e alterna modos por demanda. O pin e o modo padrão mantêm seus bytes. Um worker reconhecido herda o escopo e tem operações de coordenação recusadas. |
| O7 | O catálogo descobre skill nativa de cliente sem copiá-la. Importação por diretório ou Git preserva scripts, referências e assets. Casos de colisão, caminho inválido, symlink, atualização e mudança de hash são verificáveis. A revisão e ativação são explícitas. A seleção respeita stack, atividade, risco, provedor e política do projeto. |
| O8 | Wheels 0.3.0 e 0.3.1 coexistem. Preview, atualização, leitura de checkpoints anteriores e rollback são exercitados. O arquivo de instruções customizado e o checkpoint original preservam os dados. |
| O9 | Em projeto autorizado e isolado no Orca real, um prompt comum aciona descoberta, missão, tarefas, workflow, validações e atualização do painel em outro terminal. Uma segunda demanda demonstra o ciclo de worker e o recibo de liberação. Os registros distinguem clientes reais com transporte de fixture de turnos com modelos reais. |

## Governança de worktrees no Orca

- Cadastros e recibos confirmam Git common directory, repoId, host e pai do workspace. Testes rejeitam divergência de terminal, host, pai e repositório.
- A criação direta preserva nomes visuais e técnicos separados. Um worker com escrita recebe uma worktree filha. Uma atividade de leitura pode compartilhar o checkout limpo do coordenador.
- A admissão contabiliza worktrees vinculadas, operações pendentes e workers concorrentes. Auditoria e previsão de arquivamento são somente leitura. Arquivamento explícito mantém o checkout e exige uma referência Git válida.
- No piloto real, o checkout principal, o workspace coordenador e dois workers compartilham o Git common directory e o mesmo repoId. Os workers aparecem como filhos do coordenador e são liberados após a validação.

## Independência de plataforma

- P1. `session discover/start`, status, relatório, checkpoint e recuperação funcionam com Git e configuração local. Um identificador legado de terminal não inicia consultas nativas.
- P2. Uma única sessão alterna Quick, Feature e Engineering por demanda. O plano usa capacidades observadas, fallback sequencial e bloqueio para revisão obrigatória indisponível. Escrita paralela exige isolamento e capacidade observada.
- P3. Revisão independente exige evidência relacionada à árvore atual e identidade distinta. Gates ausentes, falhos ou desatualizados continuam impedindo aceite. O painel não conta atividade externa histórica como execução atual.
- P4. Routing respeita disponibilidade, catálogos, alternativas, quota e autorização. A retomada preserva contexto e exige revisão Git e handoff explícito quando a autoridade muda.
- P5. Checkpoints antigos e comandos de integração seletiva permanecem operáveis. O teste opcional de plataforma é somente leitura. Nenhum teste padrão depende do executor do usuário.

Validação: `uv run --locked pytest -q tests/phase8` e `harness check all --json`. A suíte principal usa fixtures locais e exclui o marcador opt-in `orca_live`.

## Entrega 0.4.0

- A adoção valida esforço por catálogo de modelo. O teste de OpenCode com catálogo controlado assegura que a integração histórica não participa do caminho padrão.
- A revisão por referência textual permanece declarada. O aceite obrigatório exige um artefato válido no checkout e um vínculo atual com Git. Hash divergente, caminho fora do projeto ou árvore alterada invalidam a evidência.
- Execute Quick, Feature e Engineering com clientes reais em Bash, projeto descartável e assinatura autorizada. Guarde classificação, gates, revisão, modelos observados, observação de outro terminal e resultado da recuperação. Registre capacidades indisponíveis e diferencie testes de catálogo e quota controlados das consultas reais.
- Gere o wheel de um commit identificado. Verifique SHA-256, instalação, atualização de pin, checkpoint e rollback em checkout descartável.
