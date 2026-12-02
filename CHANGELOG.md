# Histórico de versões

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
