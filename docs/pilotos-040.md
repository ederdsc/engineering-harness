# Pilotos em Bash da 0.4.0

Os pilotos usaram um único repositório descartável para as três demandas aceitas. O ambiente usou Bash, Git, Python, o Harness e as CLIs Codex e Claude Code, com as assinaturas já autorizadas. O processo de observação executou `harness status --watch --json` em outra sessão Bash. As instruções nativas de descoberta foram carregadas pelo cliente. Os prompts de abertura descreviam somente o trabalho de desenvolvimento.

Duas tentativas preliminares de Quick identificaram restrições reais. O sandbox padrão do Codex bloqueou escrita no diretório Git. Além disso, o shell de login carregou o binário 0.3.1 de um PATH diferente. No projeto da validação, a execução nativa manteve o sandbox de escrita, autorizou somente o diretório Git e a área temporária do teste e preservou o PATH da 0.4.0 com `allow_login_shell=false`. O cache do uv foi preparado localmente para que os gates pudessem rodar offline. Essa configuração faz parte da autorização inicial do ambiente.

| Piloto | Evidência real |
| --- | --- |
| Quick | Rótulos vazios passaram a falhar com `ValueError`. A descoberta precedeu a alteração, o modo Auto selecionou Quick, três testes passaram e a missão foi concluída com checkpoint. |
| Feature | Outra demanda na mesma sessão selecionou Feature. O lote deduplicou rótulos e reportou índices inválidos. Sete testes passaram. Um revisor nativo Codex em leitura confirmou o comportamento e entregou o parecer aceito como artefato verificável. |
| Engineering | Persistência SQLite, atomicidade, replay, rollback, concorrência e reabertura. Um especialista nativo analisou os riscos. O checkpoint permitiu que outra sessão assumisse a coordenação. O Claude Code encontrou uma lacuna no teste de concorrência. O novo coordenador tratou o achado e mostrou que os dois testes concorrentes reprovam com `BEGIN DEFERRED`. Os 14 testes passaram em `6da7dbf`. Claude Code revisou esse commit em leitura. A coordenação retomada registrou o parecer, salvou o checkpoint 4 e concluiu a missão após repetir os gates. |

O catálogo em uso recusou `claude-opus-5-5` como modelo do Codex no caso negativo e selecionou a alternativa autorizada `gpt-6.2-sol`. OpenCode estava fora do PATH do piloto. O probe real do Codex informou quota disponível. O backoff por saturação é coberto por fixtures. O plano de execução sem contagem confirmada no host recusou propor outro worker para revisão obrigatória. Os limites nativos e as reservas locais têm escopos distintos. [Roteamento](routing.md) · [Admissão](admission.md)

A saída redigida da execução fica em `dist/v0.4.0/pilots-bash.json`. Consultas, eventos e códigos de saída estão separados dos casos de teste automatizados. Os checkpoints legados também foram exercitados na instalação e no rollback do pin. [Distribuição](releases.md)
