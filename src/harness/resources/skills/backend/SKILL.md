---
name: backend
description: "Implementar ou revisar serviços e integrações com contratos, autorização, idempotência e consistência verificáveis."
---

# Backend

1. Trace o ponto de entrada pelo validador, autorização, domínio e persistência. Liste os formatos e códigos de resposta que callers existentes usam.
2. Para escritas, defina o limite de consistência. Exercite repetição de uma entrada válida, operações concorrentes quando aplicáveis e falha do serviço dependente durante a escrita.
3. Use fixtures locais e interfaces existentes. Verifique o efeito persistido, além do status HTTP ou retorno da função. Execute os gates `unit` e `integration` aplicáveis e depois `harness check all --json`.

Consulte contrato da API, migrations e testes de integração versionados. Mantenha tokens e dados reais fora da fixture. Use o perfil do projeto para localizar os executores.

Exemplo de teste de idempotência. Envie duas vezes a mesma solicitação sintética com a mesma chave e confirme a resposta esperada e um único registro persistido.

Conclua com evidência do caminho normal, da rejeição de entrada inválida e das falhas ou concorrência relevantes sem alteração indevida do estado.
