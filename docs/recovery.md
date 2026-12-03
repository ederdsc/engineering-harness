# Continuidade e recuperação

O Git fornece branches, worktrees, commits e alterações pendentes. O Harness registra contexto de engenharia no diretório Git comum. Referências de execução externa, quando registradas, indicam o que precisa ser reconciliado pelo mecanismo autorizado. `PROJECT_STATE.md` concentra decisões e contexto editorial. [Dashboard](dashboard.md)

```bash
harness status --json
harness doctor
harness checkpoint save --mission "Revisar integração" --next "Executar os gates" \
  --requirement "F4-C" --decision "Usar revisão explícita" --evidence "docs/recovery.md"
harness checkpoint show
harness recover --dry-run --json
harness report --notes .harness/notes
```

Use `--run RUN` ao salvar para escolher explicitamente um Run gerenciado no projeto. Use `--expect-revision N` ao atualizar um checkpoint após ler a revisão anterior, principalmente em operações concorrentes. O formato 2 inclui os dados Git e os gates observados. O leitor aceita o formato 1 do MVP. A escrita é atômica e conserva a revisão válida anterior para diagnóstico quando a atual estiver corrompida. Registre referências a evidências e decisões. Cite um artefato em vez de colar transcrições, variáveis ou logs.

## Transferência

```bash
harness checkpoint export --output /caminho/privado/checkpoint.json
harness --project /caminho/do/checkout checkpoint import \
  --input /caminho/privado/checkpoint.json --expect-revision 0
harness --project /caminho/do/checkout recover --dry-run --json
```

Use um checkout confiável com a mesma identidade do projeto e o commit salvo disponível localmente. Revise os arquivos e commits pendentes em todos os worktrees e preserve o trabalho antes de reconciliar. Uma exportação carrega metadados. Transfira o trabalho Git e os artefatos referenciados pelos meios autorizados do projeto. Worktrees do mesmo repositório no mesmo host compartilham a revisão pelo Git.

Use `HARNESS_COORDINATOR` para fornecer um identificador auditável que permaneça estável quando necessário. A CLI usa a identidade da sessão local quando a variável estiver ausente. Para assumir a coordenação, confirme que a pessoa responsável encerrou sua atuação, inspecione Git e confira a revisão. Aplique `harness recover --apply --expect-revision N`. Se houver um aceite local registrado por outro coordenador, use também `--previous-owner IDENTIFICADOR`. Checkouts independentes têm locks independentes. Referências externas antigas exigem reconciliação explícita, por exemplo com `recover --dry-run --observe-orca` para a integração Orca. A autoridade externa continua sob controle do executor original. [Atualização e compatibilidade](platform-independence.md)

Um diagnóstico bloqueante retorna código 1 e informa os impedimentos. Trate operações sem recibo e workers de estado incerto como pendentes. Valide o trabalho, os processos e os recibos antes de liberar ou reemitir operações. A recuperação é assistida. A aplicação apenas registra a reconciliação e a autorização local.

## Limites do provedor

```bash
harness provider-limit probe
harness provider-limit probe --record
harness provider-limit record --agent claude --renews-at 2026-12-02T09:00:00-03:00
harness provider-limit show
```

O probe verifica a janela padrão informada pelo app-server Codex. `--record` grava somente saturação observada. Para Claude e OpenCode, registre a informação verificada no provedor. Adicione `--task` e `--dispatch` se os dois identificadores forem conhecidos. Durante o backoff, o roteamento usa apenas as alternativas autorizadas pela política. Um checkpoint preserva o contexto do trabalho interrompido. Observe o estado do provedor, reconcilie a atribuição no ambiente de execução e autorize a retomada após o horário registrado. [Codex app-server e limites](https://learn.chatgpt.com/docs/app-server#6-rate-limits-chatgpt)

## Telemetria local

Use a saída JSON de `status` e o log JSONL para transformar observações em métricas ou logs. O painel usa duração, falhas, reservas locais, disco, memória, swap e carga do host quando observáveis. A origem e a última atividade têm função distinta de um sinal de conclusão. Leia a nota no terminal ou abra o Markdown em uma interface disponível. Prometheus, Grafana e Loki ficam como consumidores opcionais da saída estruturada. [Eventos e retenção](events.md)
