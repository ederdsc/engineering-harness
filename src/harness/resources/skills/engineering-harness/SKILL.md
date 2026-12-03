---
name: engineering-harness
description: "Operar projetos com Engineering Harness ao descobrir ou adotar um projeto, coordenar uma demanda, validar alterações ou retomar uma missão."
---

# Operar o Engineering Harness

1. Execute `harness session discover` se o contexto ainda não estiver disponível. Siga o campo `next`. Consulte `harness session guide` para registrar ou retomar a demanda. Workers preservam a atribuição, o escopo e o canal de entrega recebidos.
2. Selecione Quick, Feature ou Engineering com o risco observado. Consulte `harness --mission-id ID workflow`. Escale a mesma missão com `harness mode set MODO --mission ID` quando surgirem riscos. Preserve o padrão versionado do projeto.
3. Leia apenas os recursos relevantes. Aproveite skills e mecanismos nativos disponíveis. Para delegar, confirme comunicação, isolamento e limites de recursos. Use `harness execution plan --spec BRIEF.yml` e `harness route --role PAPEL --agent CLIENTE` quando precisar avaliar a política. Preserve a identidade Git do projeto e os limites de escrita. Execute sequencialmente quando necessário. Registre falta de revisão independente obrigatória como bloqueio.
4. Rode os gates aplicáveis e confirme a validade dos recibos na árvore atual. Inspecione os resultados delegados, preserve trabalho e evidências e confirme o estado antes de liberar o executor. Em retomadas, consulte `checkpoint show` e `recover --dry-run` antes de editar.
5. Conclua com critérios satisfeitos, tarefas e evidências registradas, gates atuais e checkpoint. Se houver interrupção, registre o próximo passo e quem pode desbloqueá-lo.

O Harness verifica escopo lógico, aceite, revisão registrada, recibos e reservas de operações que passam pela admissão. A escolha do mecanismo e o cumprimento dos limites no ambiente nativo são responsabilidades do coordenador.
