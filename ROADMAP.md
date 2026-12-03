# Roadmap de implementação

O MVP abrange as Fases 1 e 2. As Fases 3 a 5 completam a arquitetura aprovada. As tarefas abaixo começam quando houver solicitação de execução. Use o [SPEC.md](SPEC.md) para comportamento e o [ACCEPTANCE.md](ACCEPTANCE.md) para concluir cada fase.

| Fase | Depende de | Marco |
| --- | --- | --- |
| 1. Fundação | Documentação e autorização de execução | Checkout do Harness instalável, CLI mínima e adoção segura por projeto. |
| 2. Workflows e gates | Fase 1 | MVP demonstrado em piloto Python, com execução local e CI. |
| 3. Orca e modelos | Fase 2, runtime de desenvolvimento acessível e agentes autorizados | Ciclo de workers validado no ambiente alvo e roteamento sem mudanças de conta. |
| 4. Continuidade | Fase 2 para gates, Fase 3 para reconciliação Orca | Retomada entre sessões e hosts, com diagnóstico e relatórios. |
| 5. Avaliação e distribuição | MVP como baseline e Fases 3 e 4 para o cenário completo | Comparação repetível e atualização verificável por projeto. |

## Fase 1 — Fundação

- **F1.1** Criar o pacote Python instalável, o entrypoint `harness`, `uv.lock` e as ferramentas de desenvolvimento. Definir o esquema inicial de `harness.yaml`, a resolução de raiz Git e o pin de versão.
- **F1.2** Implementar `--version`, `init`, `doctor` e `config`. `init` depende de F1.1. Implementar preflight, dry-run e criação que preserve arquivos existentes.
- **F1.3** Empacotar os templates e documentar instalação por checkout fixado. Os testes de instalação dependem de F1.2 e usam fixtures descartáveis.

## Fase 2 — Workflows, skills e quality gates

- **F2.1** Implementar `check`, o contrato de saída JSON, os códigos de saída e as regras de execução. Reutilizar o esquema e a resolução de raiz da Fase 1.
- **F2.2** Entregar os perfis Python, TypeScript, Rust e Java sobre F2.1. Validar cada perfil com ferramentas reais em fixtures. Exercitar serviços descartáveis apenas nos cenários de integração que os exigirem.
- **F2.3** Documentar Quick, Feature e Engineering Mode com critérios operacionais. Entregar o catálogo interno de skills, `harness skills` e distribuição explícita no repositório. Validar a descoberta dos clientes identificados no host de desenvolvimento.
- **F2.4** Demonstrar instalação e gates no piloto Python com os mesmos comandos no terminal e em ambiente limpo de CI. Se houver CI configurado no repositório, ligar o job aos comandos do piloto. Exercitar também o perfil TypeScript em demonstração isolada.
- **F2.5** Entregar leitura e salvamento de checkpoints locais persistentes, compartilhados entre worktrees. Depende da identidade e resolução Git implementadas na Fase 1.

## Fase 3 — Orca, roteamento e workers

- **F3.1** Verificar documentação, guia embarcado, versões, capacidades e hosts. Implementar descoberta e inspeção por respostas documentadas da CLI. Os testes de contrato usam respostas representativas, incluindo runtimes indisponíveis e versões divergentes.
- **F3.2** Resolver rotas globais e por projeto por especialidade. Implementar consulta de modelo e esforço no contexto de execução e registrar solicitado e efetivo. A seleção via Orca usa as capacidades identificadas em F3.1.
- **F3.3** Implementar lançamento, acompanhamento e liberação em Run autorizado. Usar IDs de Dispatch e recibos, respeitar o limite de três workers lançados pelo Harness e identificar operações interrompidas. Depende de F3.1 e F3.2.
- **F3.4** Validar o ciclo com um Run descartável em desenvolvimento. Usar a integração nativa para Linear quando houver tarefa vinculada e autorização. Registrar suporte efetivamente verificado por cliente, conta, host e versão.

## Fase 4 — Continuidade e observabilidade

- **F4.1** Ampliar o checkpoint local do MVP com referências de orquestração e exportação/importação explícita.
- **F4.2** Implementar `recover` sobre F4.1. Comparar Git, checkpoints e o adaptador Orca quando aplicável. Bloquear novas ações em caso de divergência ou autoridade indeterminada.
- **F4.3** Implementar `status` e `report`. Reusar informações dos gates, checkpoints e adaptadores. Gerar JSON para consumo externo e Markdown para leitura no Orca.
- **F4.4** Demonstrar retomada entre worktrees e exportação/importação entre checkouts em ambientes descartáveis. Testar interrupções de escrita, estado concorrente e perda de acesso ao runtime.

## Fase 5 — Avaliações, releases e atualização

- **F5.1** Criar cenários reproduzíveis e comparar execução com e sem Harness sob condições equivalentes. Publicar método, observações e limitações.
- **F5.2** Construir releases com wheel, checksums e instruções de verificação. Instalar o artefato em ambiente limpo e confirmar a versão escolhida pelo projeto.
- **F5.3** Implementar `update` com preview, detecção de conflito e atualização explícita de pin. Demonstrar rollback para o release anterior. Depende de F5.2.

## Execução orientada a Goal

Adotar um Goal por fase ou por conjunto coerente de tarefas com o mesmo marco. Identificar os IDs do roadmap, os critérios correspondentes e os limites de autorização. Registrar início, evidências e próximo passo no [PROJECT_STATE.md](PROJECT_STATE.md). Concluir o Goal somente quando todos os critérios do recorte tiverem evidência. Manter trabalho futuro fora do Goal ativo. Exportadores para a infraestrutura de observabilidade e novos experimentos de avaliação exigem uma decisão de escopo própria.

## 0.3.0 — Hardening e uso cotidiano

1. **H1 · Recibos.** Comprovar validade por conteúdo, revisão, configuração e worktree. Fazer o painel e os checkpoints distinguirem histórico.
2. **H2 · Pipeline.** Reaproveitar o entrypoint local em uma matriz 3.11/3.13 com Ruff, mypy, pytest, wheel e segurança.
3. **H3 · Operação.** Criar adoção guiada e skill central. Tornar desvios de proveniência, condições de liberação e verificações pendentes visíveis no Orca.
4. **H4 · Workflow dinâmico.** Manter o padrão versionado, persistir decisão por missão ou Run, escalar rigor e recuperar o modo pelo checkpoint.
5. **H5 · Acompanhamento.** Adicionar watch e projeções Markdown por marco e escopo. Depende da validade de H1 e da identidade de H4.
6. **H6 · Avaliação.** Preparar protocolo pareado e evidências para agentes reais. A coleta que usa provedor começa com autorização e orçamento.

## 0.3.1 — Missões, bootstrap e catálogo de skills

1. **O1 · Diagnóstico e estado.** Reproduzir a perda de checkpoints sem seletor. Adicionar descoberta de missões pelo Git comum, tarefas com proveniência e reconciliação de escopos legados. Depende de H1 e H4.
2. **O2 · Acompanhamento.** Entregar painel compacto, seleção explícita, projeções JSON compatíveis, watch responsivo e notas por marco. Depende de O1 e da projeção de proveniência do Orca.
3. **O3 · Adoção por demanda.** Entregar bootstrap global revisável, descoberta de versão e autoridade, adoção opt-in sem sobrescrita e início de missão por instruções nativas dos clientes. Depende de O1 e da adoção guiada.
4. **O4 · Skills.** Indexar as três origens, revisar pacotes por hash, fixar revisões Git e limitar recomendações ao contexto autorizado. Ligar a seleção ao início da missão e registrar apenas o uso declarado.
5. **O5 · Regressão e migração.** Validar Python 3.11 e 3.13 pelo entrypoint comum, confirmar instalação do wheel, migrar e reverter a 0.3.0 em checkout descartável e verificar a leitura das instruções pelos clientes disponíveis.
6. **O6 · Piloto vivo.** Com autorização de cota, executar demandas comuns em projeto descartável do Orca, uma resolvida diretamente e outra com worker, observadas de um segundo terminal. Depende de O1–O5. [Protocolo](docs/missions.md#piloto-no-orca)

## Governança de worktrees

1. Validar a identidade canônica e conservar a linhagem do workspace coordenador em criação direta, lançamento e reaproveitamento.
2. Aplicar limites de workers e worktrees, consolidar indicadores de status e disponibilizar auditoria e arquivamento explícito.
3. Verificar a proteção de recursos, a hierarquia de dois workers no Orca Serve e a preservação dos commits após a liberação. [Critérios](ACCEPTANCE.md#governança-de-worktrees-no-orca)

## Independência do ambiente de execução

- Auditar usos específicos e registrar a estratégia de atualização e compatibilidade.
- Separar descoberta, painel e recuperação lógica das consultas opcionais.
- Expor planejamento por capacidades, política de routing e aceite de revisão independente com evidência verificável.
- Atualizar o guia portátil, testar degradação e compatibilidade e executar a validação completa.

[Aceite](ACCEPTANCE.md#independência-de-plataforma) · [Auditoria e atualização](docs/platform-independence.md)
