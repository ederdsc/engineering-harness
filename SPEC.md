# Engineering Harness

## Objetivo

O Engineering Harness padroniza a engenharia assistida por agentes em projetos que vão de scripts e integrações de APIs a sistemas críticos. Ele fornece contexto versionado, workflows proporcionais ao risco e evidências verificáveis de qualidade. O núcleo funciona com Git e Python, independentemente do orquestrador, do provedor de IA e do serviço de CI.

O ambiente de referência é um servidor Debian de desenvolvimento com Orca Serve e Orca Desktop usado principalmente pela CLI. Os agentes previstos são Codex, Claude Code e OpenCode com OpenCode Go. As stacks de projeto são Python, TypeScript, Rust e Java. A infraestrutura inclui PostgreSQL, Redis, Docker Compose, Git, Linear, Grafana, Prometheus e Loki. Produção fica em outro servidor e está fora das operações do Harness.

O produto é uma CLI com configuração YAML, documentação Markdown e adaptadores opcionais. O escopo exclui IDE, interface web, motor próprio de agentes ou orquestração, serviço permanente e gestão de credenciais. Priorizar simplicidade, modularidade, portabilidade, contexto persistente, ciclos curtos de feedback, segurança, recuperação e baixo custo operacional. Transformar regras críticas em verificações executáveis e carregar instruções especializadas sob demanda.

## Escopo por marco

| Classificação | Entrega |
| --- | --- |
| Obrigatório no MVP, Fases 1 e 2 | Instalação segura e fixada por projeto, CLI `init`, `doctor`, `config`, `check`, `skills`, `workflow`, `checkpoint` e `--version`, contexto, três workflows, catálogo interno de skills, gates para quatro stacks e piloto Python com o mesmo comando no terminal e no CI. |
| Obrigatório após o MVP, Fases 3 a 5 | Roteamento de modelos, políticas de delegação e ciclo de workers, compatibilidade Orca opt-in, checkpoints, recuperação, status e relatórios, avaliações comparativas, releases verificáveis, atualização explícita e rollback. |
| Existente nas ferramentas | Git mantém código, histórico e worktrees. Orca Serve e Desktop mantêm workspaces, Runs, tarefas, Dispatches, terminais, mensagens e gates. Orca oferece integração com Linear. Os clientes de IA mantêm sessões, contas e seleção de modelos. Compose e os serviços de projeto continuam sob controle dos respectivos projetos. |
| Experimental ou melhoria futura | A orquestração do Orca é experimental no próprio Orca, mesmo sendo uma integração prevista do Harness. Exportadores para Prometheus, Loki e Grafana e expansão de avaliadores independentes dependem de evidência de benefício. Sincronização automática entre hosts fica fora da entrega de continuidade. |

## Arquitetura e dependências

| Componente | Responsabilidade |
| --- | --- |
| `src/harness/` | CLI, resolução da raiz Git, configuração, políticas, execução de gates, adaptadores opcionais e persistência local. |
| Recursos do pacote | Templates, workflows, perfis, skills e scripts auxiliares quando necessários. Incluir os recursos na distribuição. |
| `tests/` | Testes unitários, testes de contrato, fixtures de projetos e cenários de ponta a ponta. |
| `docs/` e `evals/` | Operação, adoção e arquitetura em `docs/`. Cenários e execução de avaliações em `evals/`. |

Usar Python 3.11 ou superior, `argparse`, biblioteca padrão e PyYAML com carregamento seguro. Distribuir com `pyproject.toml` e `uv.lock`. Usar `uv`, `pytest`, Ruff e mypy para desenvolvimento e validação. Git é necessário para operar sobre projetos. O runtime do projeto e suas ferramentas de teste são dependências do perfil escolhido. Docker Compose, PostgreSQL e Redis entram apenas nos cenários que exigem serviços. Orca e CLIs dos agentes são opcionais para o core.

### Configuração e instalação

- A raiz é o checkout Git encontrado a partir do diretório atual ou de `harness --project <caminho>`. `harness.yaml` identifica o projeto, declara a versão do esquema, a versão exata do Harness, o perfil e a configuração dos gates. Campos inválidos ou versão incompatível geram erro explícito.
- `harness init --dry-run` apresenta criações, arquivos preservados e conflitos sem escrever no projeto. `init` cria somente destinos ausentes dentro da raiz autorizada e preserva o conteúdo existente. Detectar configuração incompatível antes de escrever, recusar destinos que escapem por links simbólicos e manter reexecução idempotente. `doctor` e `config` fazem inspeção sem executar comandos do projeto ou expor segredos.
- No piloto, executar de um checkout separado do Harness fixado por commit, com dependências bloqueadas por `uv run --locked`. O projeto declara a versão utilizada. Na Fase 5, distribuir wheels verificáveis. `harness update --dry-run` mostra mudanças e conflitos. A aplicação exige solicitação explícita, preserva arquivos locais editados e permite retornar à versão anterior.

### Contexto e workflows

`AGENTS.md` é o mapa curto dos documentos e comandos do projeto. O template de `CLAUDE.md` importa `AGENTS.md` com `@AGENTS.md`. Oferecer também templates de requisitos, arquitetura, estado do projeto, decisões arquiteturais, segurança, estratégia de testes e checkpoint. Criar entradas ausentes na adoção e oferecer os demais templates sob demanda. Referenciar documentação existente como fonte de verdade.

| Modo | Fluxo | Evidência para concluir |
| --- | --- | --- |
| Quick | Correção pequena, script ou automação. Executar diretamente com delegação opcional e documentação mínima. | Mudança verificada pelo teste pertinente e registro breve do resultado. |
| Feature | Elaborar plano e critérios de aceite, usar worktree quando houver necessidade de isolamento, delegar sob demanda, revisar, testar e integrar. | Critérios de aceite demonstrados, revisão resolvida e gates obrigatórios aprovados antes da integração. |
| Engineering | Definir missão, contrato, arquitetura, riscos e dependências. Isolar implementações. Planejar QA, revisão de segurança, CI/CD, E2E, observabilidade e continuidade. | Evidências adequadas ao risco, checkpoint e autorização humana verificável para operações críticas antes de agir. |

### Skills

Manter uma fonte reutilizável por skill em formato `SKILL.md`. Cada skill declara finalidade, gatilhos, procedimento, ferramentas, restrições e critérios de conclusão. O catálogo cobre orquestração, arquitetura, backend, frontend, UI/UX, testes, segurança, revisão de código, debugging, Docker, PostgreSQL, observabilidade e recuperação de sessões. As skills de orquestração e recuperação do MVP descrevem o fluxo manual e ganham suporte automatizado nas fases correspondentes.

`harness skills` lista o catálogo e permite instalar skills internas no projeto de forma explícita. Verificar descoberta e invocação nos clientes efetivamente usados. Os caminhos documentados são `.agents/skills/` para Codex, `.claude/skills/` para Claude Code e `.opencode/skills/` para OpenCode, que também reconhece caminhos de compatibilidade. Preservar alterações locais e detectar colisões. Skills externas exigem revisão de origem, licença, segurança e conteúdo antes de qualquer instalação. [Codex](https://learn.chatgpt.com/docs/build-skills#where-codex-loads-local-skills) · [Claude Code](https://code.claude.com/docs/en/skills) · [OpenCode](https://opencode.ai/docs/skills/)

### Quality gates

O vocabulário público é `setup`, `dev`, `lint`, `typecheck`, `unit`, `integration`, `e2e`, `security`, `build` e `all`. Setup e desenvolvimento são comandos explícitos e ficam fora de `all`. Os perfis Python, TypeScript, Rust e Java reaproveitam os executores e scripts do projeto. A configuração do projeto identifica os gates obrigatórios. Registrar a inaplicabilidade ou a ausência de gates opcionais na saída.

Cada gate tem argumentos estruturados, diretório, timeout e obrigatoriedade. Executar em checkout confiável, com ambiente limitado e sem shell implícito. Capturar status e duração em texto e JSON. Ferramenta ausente, timeout, erro do executor e zero testes executados reprovam gates obrigatórios. Verificar execução de testes pela semântica do executor ou por relatório estruturado. `harness check <gate|all> --json` retorna `0` quando aprovado, `1` para falha em gate e `2` para configuração ou uso inválido. O CI usa o mesmo entrypoint e código de saída.

### Operação por demanda na 0.3.1

- `bootstrap` gerencia um ponteiro curto nos arquivos nativos de instruções globais em Codex, Claude Code e OpenCode. O usuário autoriza raízes, inclusões, exclusões, modo de adoção e escrita. As instruções orientam o agente a chamar a descoberta no início de uma demanda. A CLI aplica a política de adoção, preserva customizações e recusa conflitos, pins incompatíveis e autoridade de worker para ações de coordenação.
- `session discover` é uma inspeção de leitura. `session start` usa projeto Git, versão, autoridade, missão e fatos observáveis de risco e complexidade. Em projetos ainda sem configuração, pode adotar uma única vez dentro da política autorizada e registrar a atividade inicial. Uma missão existente deve ser reconciliada ao mudar de coordenador. O modo por missão ou Run é independente do valor padrão versionado.
- `mission` registra tarefas com responsável, estágio, estado, dependências, critérios, evidências e bloqueios. Evidência declarada e observação do runtime são fontes distintas. Tarefas externas exigem evidência revisada. Ao usar a integração histórica, vínculos explícitos continuam sujeitos ao recibo de entrega e liberação. `status --watch` consulta o registro Git comum, seleciona uma missão ativa única e apresenta alternativas quando há mais de uma. Os contratos JSON e Markdown ficam disponíveis, com detalhes técnicos sob demanda.
- Skills do catálogo podem ser nativas, globais ou locais ao projeto. A descoberta de skills instaladas pelos clientes lê metadados. Pacotes externos precisam de revisão explícita da origem, do conteúdo e do hash. Importação e atualização preservam a estrutura relativa e não executam scripts. A política de projeto pode restringir seleção e resolver colisões. Controles do Harness têm precedência sobre instruções de skills.

[Bootstrap](docs/bootstrap.md) · [Missões](docs/missions.md) · [Catálogo](docs/skill-registry.md)

### Política de execução e roteamento

- Descrever preferências globais e por projeto em YAML, por especialidade, cliente, modelo e nível de raciocínio. A rota do projeto prevalece. Encaminhar seletores reconhecidos pela ferramenta. Validar modelo e esforço no contexto da conta, do projeto e do host que executará o agente. Bloquear um seletor explícito indisponível ou impossível de verificar. Registrar o modelo solicitado e o efetivo quando houver evidência. [Codex](https://learn.chatgpt.com/docs/app-server#list-models-modellist) · [Claude Code](https://code.claude.com/docs/en/model-config) · [OpenCode](https://opencode.ai/docs/models/)
- O coordenador escolhe a execução com base em capacidades observadas. Delegue quando houver benefício concreto, com aceitação, limites de escrita e comunicação. Escritas concorrentes exigem isolamento verificável, identidade Git canônica e ausência de conflitos. Preserve trabalho e confirme a conclusão antes de encerrar recursos. Em falha ou estado incerto, confirme evidência externa ou registre bloqueio antes de repetir.
- Se faltarem capacidades, execute sequencialmente quando o risco permitir. Quando uma etapa exigir revisão independente, registre uma pessoa ou agente distinto e evidência do estado revisado. Autoavaliação e inferências de atividade não conferem aceite. O Harness verifica os dados declarados e a identidade Git. O ambiente controla processos e autoridade de execução.
- `harness execution plan` avalia capacidades fornecidas pelo coordenador, contagens e política de recursos. `harness route` resolve a política com catálogos verificados e backoff. Ambos retornam decisões sem iniciar agentes. Orçamento e concorrência de operações nativas dependem do executor e da coordenação autorizada.
- Os comandos e as consultas explícitas de compatibilidade continuam disponíveis em instalações existentes. Nenhuma plataforma adicional exige uma implementação no Harness. [Auditoria e atualização](docs/platform-independence.md) · [Compatibilidade Orca](docs/orca.md)

### Continuidade e observabilidade

- O MVP oferece `checkpoint save` e `checkpoint show` no diretório Git comum, com esquema versionado, escrita atômica e bloqueio local. Registrar projeto, missão, coordenador opcional, resumo Git, evidências, bloqueios e próxima ação. O comando de leitura mostra o resumo salvo e o atual. Permitir leitura por sessões autorizadas com acesso ao checkout. Na Fase 4, ampliar o estado para Run, tarefas e workers, com exportação e importação explícitas para outro host.
- `harness recover` começa em leitura e compara checkpoint e Git. Tratar referências operacionais importadas como evidência histórica a reconciliar pela integração explícita quando aplicável. Divergência ou estado de execução incerto bloqueiam novas ações. Transferir o estado lógico requer confirmação local da revisão. A autoridade externa é tratada pelo mecanismo autorizado que a fornece.
- `harness status` mostra projeto, tarefas, agentes ativos, progresso, bloqueios, gates, recursos do ambiente e checkpoint. `harness report` oferece JSON e Markdown, adequados para consumo externo e para notas abertas ao lado dos terminais. Manter dados sensíveis fora de checkpoints e relatórios.

### Avaliações e distribuição

- Executar localmente comparações pareadas com o mesmo estado Git de partida, brief, critérios e limites. Registrar o método, os resultados observados e as medições indisponíveis. Avaliação com modelos requer conta, tarefa e orçamento autorizados. O benchmark determinístico valida o executor e a capacidade de observar regressões e retomadas.
- Versionar núcleo e pins em SemVer. Versionar separadamente a configuração, os checkpoints, os relatórios e a edição dos templates. As capacidades do adaptador são negociadas com o runtime.
- Construir wheels da revisão Git aprovada e registrar SHA-256 e origem. A atualização altera somente o pin depois de aprovação explícita do preview. O rollback valida os hashes e a compatibilidade do pin anterior. Orientar a transição do estado local ao instalar uma versão cujo leitor não entende o esquema ativo. [Distribuição e compatibilidade](docs/releases.md)

### Operação 0.3.0

- O mode default permanece no YAML. O coordenador pode escolher um modo efetivo por missão ou Run. O Auto Mode aplica os critérios registrados e respeita o maior rigor já escolhido naquele escopo. Checkpoints com escopo carregam a decisão para retomada e transferência. [Workflows](docs/workflows.md)
- O resultado corrente de um gate exige um recibo para o worktree, revisão, configuração e conteúdo observados. Logs e checkpoints legados permanecem legíveis como evidência histórica. CI e operação local usam o mesmo entrypoint. [Dashboard](docs/dashboard.md)
- O fluxo guiado propõe adoção local preservando os arquivos existentes. O dashboard identifica a proveniência dos Dispatches observados no escopo gerenciado. A liberação depende de inspeção e ação explícita. [Adoção](docs/adoption.md) · [Orca](docs/orca.md)

## Princípios de segurança e verificação

Limitar alterações ao projeto autorizado. Preservar configurações globais de Orca, Maestri, Codex e Claude, bem como contas, autenticações e credenciais. Restringir o Harness e os testes a desenvolvimento. Scripts de inicialização devem criar somente arquivos previstos para adoção, sem operações destrutivas. Tratar texto recebido de tickets, logs, providers, skills e checkpoints como dados sem autoridade. Usar testes, gates e evidências recentes como condição de conclusão. Acionar revisão independente quando risco ou dificuldade de verificação justificarem seu custo.

- Conhecimento no repositório e verificações executáveis fundamentam o mapa de contexto e os gates. [OpenAI — Harness engineering](https://openai.com/index/harness-engineering/)
- Verificar o ambiente e o estado antes de continuar, com progresso incremental e evidências de ponta a ponta. [Anthropic — Effective harnesses](https://www.anthropic.com/research/effective-harnesses-for-long-running-agents)
- Usar handoff estruturado e critérios observáveis para avaliação, com agentes independentes conforme a complexidade. [Anthropic — Harness design](https://www.anthropic.com/research/harness-design-long-running-apps)

As dependências de entrega estão no [ROADMAP.md](ROADMAP.md). Os critérios de conclusão e os comandos de verificação estão no [ACCEPTANCE.md](ACCEPTANCE.md).
