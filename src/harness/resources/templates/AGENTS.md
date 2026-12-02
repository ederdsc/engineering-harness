# Orientações do projeto

- **Engineering Harness** — consulte a skill `engineering-harness` ao adotar, escolher workflow, delegar, liberar workers ou retomar. Use `harness orca` para operações gerenciadas.
- **Validação** — execute `harness check all --json` no worktree autorizado e confirme os recibos atuais em `harness status --json`.
- **Continuidade** — registre evidências com `harness checkpoint save` e confira `harness recover --dry-run --json` antes de retomar após uma interrupção.

{context_links}
