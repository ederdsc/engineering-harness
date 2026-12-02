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

## Comparação pareada com agentes reais

O fluxo da 0.3.0 prepara uma agenda e confere registros preenchidos pelo operador. Planejar e comparar funciona localmente e dispensa chamadas a modelos. A execução das sessões acontece no cliente autorizado, com um limite aplicado pelo operador ou pelo runtime. A auditoria do relatório compara as medições declaradas ao plano.

### Fixar o plano

De um checkout do Harness, selecione o commit Git completo da tarefa, o brief e o arquivo que define critérios, verificadores, regressões e intervenções permitidas. Use os identificadores observáveis de provedor, modelo e esforço. Registre o runtime e o ambiente com identificadores que fixem a versão do cliente, o sistema e os toolchains. Os limites a seguir são ilustrativos e devem corresponder ao orçamento autorizado.

```bash
uv run --locked python -m evals plan-real \
  --project "$EVAL_CHECKOUT" --commit "$EVAL_COMMIT" \
  --task "$EVAL_BRIEF" --acceptance "$EVAL_ACCEPTANCE" --criteria-total 3 \
  --provider "$EVAL_PROVIDER" --model "$EVAL_MODEL" --effort "$EVAL_EFFORT" \
  --runtime "$EVAL_RUNTIME" --environment "$EVAL_ENVIRONMENT" \
  --pairs 2 --max-wall-seconds 600 --max-tokens 10000 \
  --max-cost-microusd 500000 --output "$EVAL_PLAN"
```

O plano de esquema 1 contém SHA-256 do brief e do aceite, SHA completo do commit, versão do Harness, contexto e agenda. Nos pares ímpares, `without_harness` vem primeiro. A ordem é invertida nos pares pares. O teto de orçamento se aplica a cada braço. O teto total inclui os dois braços de cada par. Use inteiros em segundos, tokens e milionésimos de USD, onde `500000` representa USD 0,50.

### Executar as sessões autorizadas

1. Obtenha a autorização para a conta, o conteúdo que irá ao provedor e o orçamento total. Registre seu identificador. Antes de iniciar cada braço, aplique os limites no cliente ou no runtime e guarde a referência que comprova o controle. Escolha um runtime que possa aplicar e informar o orçamento de forma confiável.
2. Prepare um checkout limpo e uma sessão nova por braço, sempre no commit e no ambiente planejados. Confirme os hashes do brief e do aceite. Configure o mesmo provedor, modelo e esforço, e confirme os valores efetivos. Passe o mesmo brief e preserve as mesmas ferramentas e critérios. Ative o workflow do Harness no braço `with_harness`.
3. Siga a ordem da agenda. Encerre a execução ao atingir um teto. Registre o que efetivamente ocorreu, inclusive custos, valores indisponíveis ou braço interrompido. Atribua a cada sessão um identificador distinto.
4. Execute a mesma suíte independente e avalie os artefatos sem revelar o braço ao avaliador. Conte ciclos extras de correção depois da primeira avaliação e intervenções humanas segundo as regras do plano. Preserve os recibos no local aprovado.

### Registrar observações

O arquivo de observações de esquema 1 tem `schema: 1`, `plan_sha256` com o hash do arquivo gerado e `arms` na ordem da agenda. Cada entrada contém `pair`, `position` (1 ou 2), `variant`, `context`, `harness_version`, `execution_ref`, `budget_control_ref` e `measurements`. Preencha `context` com os valores observados e compare-os ao plano antes de registrar. Use a versão efetiva no braço `with_harness` e `null` em `without_harness`. Referências identificam recibos, sessões, controles e aprovações. Guarde as evidências brutas separadamente.

| Métricas obrigatórias no registro | Unidade |
| --- | --- |
| `acceptance_passed`, `tests_passed`, `tests_total` | Critérios ou testes |
| `regressions`, `rework_cycles`, `human_interventions` | Ocorrências |
| `wall_ms`, `cpu_ms` | Milissegundos |
| `peak_rss_bytes` | Bytes |
| `tokens_total` | Tokens |
| `cost_microusd` | Milionésimos de USD |

Cada medição disponível contém `value` inteiro, `source` e `reference`. As fontes aceitas são `clock`, `provider`, `reviewer`, `runner`, `test_report` e `manual`. Use os mesmos limites de medição nos dois braços. Para duração, anote o intervalo do envio do brief até o encerramento da sessão. Use o mesmo escopo de processos para CPU e memória, e os totais da sessão informados pelo provedor para tokens e custo. Uma medição indisponível usa `{"value":null,"source":"unavailable","reason":"counter_not_reported"}`. Zero representa uma medida observada.

```bash
uv run --locked python -m evals compare-real \
  --plan "$EVAL_PLAN" --observations "$EVAL_OBSERVATIONS" \
  --authorization "$EVAL_APPROVAL_REF" --output "$EVAL_REPORT"
```

O relatório registra hashes, referências, medidas e diferenças `with_harness - without_harness` por par. Diferenças exigem uma medida em ambos os braços e a mesma fonte. Limite excedido ou sem medição exclui o par dos deltas e retorna `1`, com as observações preservadas. Entrada incompatível retorna `2`. A publicação recusa destinos existentes. A referência de autorização documenta a decisão do operador. A evidência de eficácia vem dos resultados pareados e da revisão independente dos artefatos.
