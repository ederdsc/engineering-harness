# Missões e operação diária

Configure o [bootstrap do host](bootstrap.md) uma vez. Abra ou retome um cliente em um projeto Git autorizado e informe a demanda normalmente. O ponteiro global pede que o agente consulte o Harness antes da primeira edição. O agente resume a demanda, identifica a missão ou registra uma nova, classifica risco e complexidade e escolhe um workflow. Os comandos abaixo também permitem inspecionar ou operar o fluxo explicitamente.

```bash
harness session discover
harness mission list
harness status --watch --interval 2 --notes .harness/generated
harness status --verbose
harness --mission-id "$MISSAO" status --json
```

O painel e as notas acompanham o Git comum do projeto. O watch pode ser aberto antes da primeira demanda. Ele aguarda a configuração e começa a exibir a missão quando ela for registrada. Em revisões vinculadas use uma versão do Harness compatível com o pin local. Se houver mais de uma missão, o painel lista as opções. Se todas estiverem fechadas, o painel pode mostrar a última missão encerrada. Um checkpoint anterior sem registro de missão aparece como contexto salvo e pode ser retomado após `recover`. [Opções do painel e notas](dashboard.md)

## Autoridade, tarefas e retomada

O coordenador registra tarefas diretas, nativas ou com entrega revisada por meio de `mission task add`. Use `mission task update` nos marcos e registre critérios e evidências verificáveis. Quando o workflow exigir revisão independente, registre a identidade do revisor e a referência à revisão com `--reviewer REVISOR --review-artifact ARQUIVO_RELATIVO`. A CLI rejeita o próprio coordenador ou responsável como revisor, verifica o SHA-256 do arquivo e vincula a revisão à árvore Git e à configuração atuais. Use `--review-evidence` para uma referência textual declarada. Somente evidência verificável atende a uma revisão independente obrigatória. A origem do arquivo e a identidade do revisor permanecem sob responsabilidade do coordenador. `mission finish` exige tarefas concluídas com evidências e recibos atuais para os gates obrigatórios.

Dentro do mesmo host, tarefas, modo e checkpoints ficam no diretório Git comum. Outro terminal pode acompanhar o registro. Para mudar de coordenador, execute `recover --dry-run --json`, aplique com a revisão esperada e retome com `session start --intent development --resume`. Entre hosts, exporte e importe o checkpoint. A exportação preserva modo, contexto, evidências, bloqueios e próxima ação registrados. Transfira os registros detalhados de tarefas e os artefatos relevantes por meios autorizados do projeto. [Recuperação](recovery.md)

Um worker atua somente no escopo recebido. Informe `HARNESS_ROLE=worker` e, quando houver referência, `--assignment IDENTIFICADOR` para a descoberta. A CLI impede ações de coordenação nesse contexto. A autorização para atuar na sessão e o acesso real aos arquivos continuam sob controle do ambiente.

Para tarefas vinculadas a um Run externo pela integração histórica, use o vínculo e os recibos originais. [Compatibilidade Orca](orca.md)

## Piloto no Orca

Use um checkout Git descartável num caminho autorizado e um perfil descartável de instruções onde o cliente possa usar credenciais já autorizadas. A configuração inicial ocorre antes dos prompts. Inicie o observador em outro terminal do mesmo checkout com `harness status --watch --interval 2 --notes .harness/generated`. Use o coordenador no primeiro terminal. Estabeleça um limite de agentes e tentativas antes de gerar turnos.

Envie ao coordenador uma tarefa pequena, por exemplo “Corrija o filtro de usuários inativos e inclua o teste de regressão.” Preserve o prompt literal, a abertura da missão e da tarefa, o modo, o gate e a atualização de painel ou nota. A verificação exige que o prompt enviado por quem opera o piloto seja suficiente para acionar a integração nativa.

Depois, use uma demanda com benefício concreto de revisão ou implementação independente, por exemplo “Implemente o gerenciamento de usuários com papéis, permissões e filtros.” Confira critérios, Run, Dispatch, modelo quando disponível, recibos revisados, liberação e checkpoint. Preserve uma captura do painel em tamanho típico de split e outra com o painel mais estreito. Preserve também o JSON com fonte e timestamps. Retire dados sensíveis de todas as evidências.

Descreva separadamente a regressão, o diagnóstico dos clientes com transporte local, a leitura do Serve e os turnos reais do piloto. Dentro do piloto, se faltar cota ou autorização, mantenha a última evidência e registre o estado observado.
