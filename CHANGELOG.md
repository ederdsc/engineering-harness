# Histórico de versões

## 0.4.0

- Missões, roteamento, workflows, gates, painel e recuperação operam com Git e capacidades do ambiente. A integração histórica permanece explícita.
- A adoção valida modelo e esforço no catálogo do provedor. Limitações de lançamento da integração histórica são verificadas somente quando ela é solicitada.
- O painel distingue revisão declarada, evidência verificável e evidência indisponível. O aceite de revisão obrigatória exige artefato atual com hash, além do vínculo com Git e da identificação distinta declarada.
- Atualização e rollback preservam o pin revisado e os checkpoints existentes. [Distribuição e atualização](docs/releases.md)

## 0.3.1

- Descoberta de missões e checkpoints no checkout e nos worktrees do mesmo Git. O painel compacto acompanha tarefas diretas, atividades declaradas, evidências do Orca e gates com indicação de validade.
- Bootstrap global com escopo autorizado para Codex, Claude Code e OpenCode. A descoberta e a seleção de workflow acontecem por demanda. Adoção preserva instruções existentes e exige autorização de escrita.
- Registro de skills nativas, globais e de projeto com seleção contextual, importação de pacotes completos, revisão por hash e atualização explícita.
- Compatibilidade com JSON, Markdown, escopos e checkpoints anteriores. Migração explícita a partir da 0.3.0 e preservação de notas editadas.
- Adoção automática de testes TypeScript com arquivos explícitos no executor Node, preservando o relatório JUnit exigido pelo gate.

## 0.3.0

- Separa a validade atual dos resultados históricos de qualidade por worktree.
- Valida o mesmo entrypoint local e em CI nas versões Python 3.11 e 3.13, com secret scanning e auditoria de dependências.
- Adiciona adoção guiada e uma skill central de operação. Reaproveita instruções, políticas e scripts específicos do projeto.
- Registra decisões de workflow por missão ou Run, com Auto Mode, escalonamento e checkpoints transferíveis.
- Adiciona `status --watch`, notas por missão e recomendações de liberação. Expõe Dispatches cuja proveniência precisa de reconciliação.

## 0.2.0 — candidata local

- Adiciona integração com Orca Serve, isolamento por worktree Git, ciclo de vida de workers e admissão real por projeto e host.
- Aplica Model Routing declarativo com catálogos locais de Codex, Claude Code e OpenCode Go, além de alternativas explícitas e backoff quando o provedor está indisponível.
- Adiciona status, relatórios Markdown e JSON, log local de eventos e checkpoints 2. O leitor continua aceitando checkpoints 1.
- Adiciona recuperação assistida, dry-run, transferência explícita de checkpoint e reconciliação com Git e Orca.
- Adiciona preview, atualização controlada e rollback do pin. A configuração do projeto permanece no esquema 1 e os templates continuam na edição 1.

## 0.1.0 — MVP

- CLI Python, instalação idempotente em projetos Git e configuração declarativa com pin por projeto.
- Workflows Quick, Feature e Engineering, perfis Python, TypeScript, Rust e Java, quality gates por stack e 13 skills.
- Checkpoint de esquema 1 compartilhado pelo diretório Git comum.
