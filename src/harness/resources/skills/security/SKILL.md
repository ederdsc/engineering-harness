---
name: security
description: "Revisar defensivamente mudanças em permissões, dados, execução e dependências com evidências de controle."
---

# Segurança defensiva

1. Identifique ativos, papéis autorizados e limites de confiança a partir dos requisitos do projeto. Leia os caminhos de entrada, decisão de acesso, persistência e registro.
2. Exercite em fixture a matriz de acesso com identidades sintéticas. Para cada operação sensível alterada, confira o caso permitido e o caso negado, inclusive a ausência de gravação ou exposição de dados após a negativa.
3. Verifique segredos versionados, permissões, dependências bloqueadas e minimização de dados no log. Execute `harness check security --json` quando o projeto o declarar e confirme a disponibilidade dos scanners aprovados.

Use política de autorização, modelos de ameaça, arquivos de lock e testes versionados como referências. Limite o trabalho a testes defensivos locais, use entradas sintéticas e registre somente identificadores ou artefatos redigidos.

Exemplo de verificação. Em um checkout descartável, uma identidade sem papel de escrita recebe o status esperado e o inventário persiste os mesmos registros e valores.

Conclua com riscos associados a arquivo ou controle, verificação reproduzível dos casos permitido e negado e situação dos scanners pertinentes.
