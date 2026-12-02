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

O coordenador registra uma tarefa direta, nativa ou externa por meio de `mission task add`. Use `mission task update` nos marcos, com critérios e evidências verificáveis. Para uma tarefa externa, associe seu identificador Orca com `--runtime-task` e associe o Run à missão com `checkpoint save --run`. O Harness verifica o recibo de entrega revisada e preservada antes de contabilizar a conclusão externa. `mission finish` exige evidências para as tarefas concluídas e recibos atuais para os gates obrigatórios configurados.

Dentro do mesmo host, o registro de tarefas, o modo e os checkpoints ficam no diretório Git comum. Em outro terminal, o painel pode observar o registro. Para trocar coordenadores, revise Git e Orca, execute `recover --dry-run --json`, aplique `recover` com a revisão esperada e retome o escopo com `session start --intent development --resume`. Para outro host, exporte e importe o checkpoint. O checkpoint leva as referências e o contexto registrado nos campos de evidência e próximas ações. O registro de tarefas local, por si só, não é transferido. [Procedimentos de recovery e handoff](recovery.md)

O worker usa o Dispatch do Orca, a tarefa atribuída e os limites do brief. Um worker reconhecido pela CLI tem operações de coordenação recusadas. O ponteiro global orienta a identificação de um Dispatch nativo antes de iniciar qualquer missão. O Orca continua autorizado a administrar o vínculo das sessões e os processos do worker.

## Piloto no Orca

Use um checkout Git descartável num caminho autorizado e um perfil descartável de instruções onde o cliente possa usar credenciais já autorizadas. A configuração inicial ocorre antes dos prompts. Inicie o observador em outro terminal do mesmo checkout com `harness status --watch --interval 2 --notes .harness/generated`. Use o coordenador no primeiro terminal. Estabeleça um limite de agentes e tentativas antes de gerar turnos.

Envie ao coordenador uma tarefa pequena, por exemplo “Corrija o filtro de usuários inativos e inclua o teste de regressão.” Preserve o prompt literal, a abertura da missão e da tarefa, o modo, o gate e a atualização de painel ou nota. A verificação exige que o prompt enviado por quem opera o piloto seja suficiente para acionar a integração nativa.

Depois, use uma demanda com benefício concreto de revisão ou implementação independente, por exemplo “Implemente o gerenciamento de usuários com papéis, permissões e filtros.” Confira critérios, Run, Dispatch, modelo quando disponível, recibos revisados, liberação e checkpoint. Preserve uma captura do painel em tamanho típico de split e outra com o painel mais estreito. Preserve também o JSON com fonte e timestamps. Retire dados sensíveis de todas as evidências.

Descreva separadamente a regressão, o diagnóstico dos clientes com transporte local, a leitura do Serve e os turnos reais do piloto. Dentro do piloto, se faltar cota ou autorização, mantenha a última evidência e registre o estado observado.
