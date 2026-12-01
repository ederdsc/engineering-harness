# Avaliações comparativas

F5.1 e F5-A da Fase 5, em modo Feature. A comparação depende dos gates do MVP e da continuidade da Fase 4. O aceite exige tarefas, estado inicial, orçamento e critérios equivalentes, com resultados e medições disponíveis explícitos. A cobertura é local e usa fixtures descartáveis.

## Execução local

Os comandos abaixo partem da raiz do checkout e usam Python 3.11 ou superior, Git e o ambiente bloqueado do projeto.

```bash
uv run --locked python -m evals compare --suite evals/scenarios --output /tmp/harness-evaluation.json
uv run --locked pytest -q tests/phase5/test_evals.py
```

O comando grava JSON de esquema 1. O diretório pai do relatório deve existir, fora da suíte, e o arquivo de destino deve ser novo. O código de saída é `0` para uma comparação concluída, inclusive quando o resultado do cenário for reprovado, `1` para falha de infraestrutura ou verificação inconclusiva e `2` para argumentos ou manifestos inválidos. Um relatório concluído com verificações inconclusivas preserva as evidências obtidas.

Para selecionar um subconjunto, copie os manifestos desejados para um diretório separado e passe esse diretório em `--suite`. Cada arquivo `*.json` tem até 4 KiB e contém somente `schema` e um `id` do catálogo. O diretório deve ser real e conter ao menos um manifesto. Arquivos especiais, links simbólicos, campos desconhecidos e IDs repetidos são recusados antes da primeira execução. Briefs, critérios, fixtures e comandos ficam no catálogo versionado com o executor. Manifestos escolhem entradas desse catálogo.

## Método

Para cada cenário o executor cria um checkout Git inicial, copia esse estado para dois diretórios temporários independentes e confere o HEAD e o SHA-256 do inventário de conteúdo. O brief, os critérios e a sequência de verificações são comuns aos dois braços. Os dois executam o mesmo script de testes de aceitação e regressão antes e depois da ação roteirizada. Cada teste produz JUnit e um recibo do resultado. O relatório inclui as versões das ferramentas, os argumentos dos verificadores, os códigos de saída, os recibos e o estado final.

- `without_harness` chama os verificadores diretamente. Nos cenários de recuperação e continuidade, scripts locais registram e consultam o estado com Git e JSON.
- `with_harness` consulta o workflow configurado e executa os mesmos verificadores com `harness check integration --json` e `harness check unit --json`. Recuperação e continuidade também usam `harness checkpoint` e `harness recover --dry-run` quando aplicável.
- Os braços têm uma tentativa roteirizada, até 30 segundos por cenário, 8 por comando de controle e 5 por execução do verificador. O executor inicia um comando quando resta orçamento para seu timeout. O tempo registrado inclui o processamento do braço e exclui a geração e a cópia da fixture inicial. A ordem fixa é baseline primeiro e Harness depois.

O aceite exige as duas verificações finais aprovadas. Uma regressão é uma verificação de regressão aprovada na entrada e reprovada na saída. Uma verificação indisponível deixa sua conclusão em aberto. Os tempos observados variam com o host. Os hashes, resultados e demais evidências da execução bem-sucedida são reproduzíveis com o mesmo checkout e toolchain. O relatório registra zero intervenções humanas nas execuções automatizadas e zero chamadas pagas no orçamento. Registra modelo, tokens e custo como indisponíveis. O custo da infraestrutura local fica sem medição.

| Cenário | Comportamento exercitado |
| --- | --- |
| Bug | Cálculo com quantidade zero |
| Automação Python | Total de pedidos em CSV |
| API | Status e corpo JSON via WSGI em memória |
| Frontend | Associação de rótulo e campo HTML |
| Full stack | SQLite em memória, WSGI e codificação HTML |
| Refatoração | Normalizador compartilhado e comportamento preservado |
| Revisão | Achado de paginação com evidência e código preservado |
| Segurança defensiva | Campos permitidos na projeção pública de perfil sintético |
| Recuperação | Bloqueio da retomada após mudança de HEAD |
| Paralelização | Duas edições em worktrees Git locais e integração dos commits |
| Continuidade | Leitura de missão e próxima ação de outro worktree |

## Observações e limites

Os 11 cenários do catálogo partem com a verificação de aceite reprovada. Após as correções predefinidas, ela passa nos dois braços e as verificações de regressão continuam aprovadas. Esse resultado verifica o funcionamento da comparação, dos gates e das operações locais de continuidade. A execução de navegador, integrações remotas, runtimes de agentes e orquestração Orca ficam fora da medição local.

O executor usa um ambiente reduzido e diretórios temporários separados, inclusive para `HOME`. O código executável vem do checkout e do toolchain confiáveis. O isolamento de diretórios serve à repetibilidade e à proteção de dados dos manifestos. Uma barreira de rede ou um sandbox de sistema operacional exigiria isolamento externo. As fixtures locais realizam suas operações em memória ou no sistema de arquivos e ficam independentes de credenciais.

## Avaliação com modelos em uma rodada futura

1. Fixe o commit de partida, o brief, a suíte de aceite independente e a definição de regressão para cada tarefa autorizada. Reserve um conjunto de tarefas sem soluções expostas ao executor.
2. Abra uma sessão nova para cada braço. Use o mesmo cliente, modelo, esforço, ferramentas de projeto e limites de tempo, tokens e custo. Aplique o Harness somente ao braço de tratamento. Fixe as versões e registre qualquer diferença operacional inevitável.
3. Faça repetições pareadas e alterne a ordem dos braços. Defina previamente quais intervenções são permitidas e registre cada uma. Use verificadores idênticos e, quando houver julgamento, avalie os artefatos sem revelar o braço.
4. Registre modelo e esforço solicitados e efetivos, limites, uso real da conta, duração, intervenções, códigos de saída, aceite, regressões e custo com moeda e fonte da medição. Marque valores indisponíveis explicitamente. Publique resultados por par, dispersão, falhas e desvios do protocolo antes de tirar conclusões.

A rodada com modelos exige autorização para as contas, tarefas e orçamento. Fixe o catálogo e o método antes de coletar resultados.
