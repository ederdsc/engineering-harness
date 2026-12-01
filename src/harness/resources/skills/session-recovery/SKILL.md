---
name: session-recovery
description: "Retomar um projeto após interrupção ou troca de sessão."
---

# session-recovery

Use esta skill quando precisar retomar um projeto após interrupção ou troca de sessão.

## Procedimento

Leia o checkpoint e o estado do projeto, confira branches, worktrees, commits e o runtime, quando aplicável, antes de seguir.

## Ferramentas

Use `harness checkpoint show`, Git e a inspeção documentada do orquestrador.

## Restrições

Se a autoridade ou o estado real divergir do checkpoint, resolva a incerteza antes de escrever. A transferência de Run exige autorização.

## Conclusão

Registre o que foi reconciliado e prossiga apenas com a ação confirmada.
