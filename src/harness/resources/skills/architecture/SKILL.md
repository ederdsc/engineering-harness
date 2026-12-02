---
name: architecture
description: "Definir ou revisar interfaces, limites de confiança e decisões estruturais com evidências de compatibilidade e recuperação."
---

# Arquitetura

1. Leia os requisitos e a arquitetura vigentes. Identifique pontos de entrada e desenhe os limites entre módulos e sistemas com entradas, saídas e atores autorizados.
2. Para cada limite alterado, trace o fluxo normal, uma falha externa e a retomada. Identifique contratos de clientes existentes, migrações requeridas e impacto em dados já persistidos.
3. Compare opções a partir das restrições do projeto. Registre em ADR contexto, decisão, consequências, dependências, hipótese verificável e retorno seguro quando aplicável.
4. Selecione testes unitários ou de contrato para as interfaces alteradas. Para mudança de armazenamento, valide leitura de dados atuais e anteriores em base descartável. Execute os gates configurados com `harness check all --json`.

Use os requisitos, ADRs e contratos versionados como referências. Use uma prova descartável quando uma decisão depender de hipótese ainda aberta. Preserve os contratos estabelecidos pelo recorte aprovado.

Exemplo de evidência para uma fila opcional. Reutilize um teste para verificar que a chamada síncrona devolve o contrato vigente durante indisponibilidade da fila e registre o status e a revisão que foram testados.

Conclua com decisão registrada, cada limite alterado associado a um teste e ação de recuperação ou risco remanescente explícito.
