# Orientações do projeto

- **Engineering Harness** — inicie demandas com `harness session discover` e consulte `harness session guide` quando houver missão ou adoção. Em um Dispatch, preserve o escopo delegado. Use `harness orca` para operações gerenciadas.
- **Validação** — execute `harness check all --json` no worktree autorizado e confirme os recibos atuais em `harness status --json`.
- **Continuidade** — registre evidências com `harness checkpoint save` e confira `harness recover --dry-run --json` antes de retomar após uma interrupção.

{context_links}
