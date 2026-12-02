# Catálogo e seleção de skills

O catálogo reúne as skills distribuídas pelo Harness, as importadas pelo operador e as descobertas nos diretórios de Codex, Claude Code e OpenCode. Os comandos de descoberta leem metadados. O coordenador recebe somente uma seleção curta de skills habilitadas e abre as instruções pertinentes sob demanda. O antigo `harness skills` continua listando as skills nativas. `harness skills install --agent ...` continua oferecendo a instalação nativa por projeto.

## Descobrir e selecionar

Execute estes comandos na pasta do projeto ou indique o diretório de trabalho com `harness --project CAMINHO skills ...`.

```bash
harness skills list
harness skills discover --scope global
harness skills doctor --scope project
harness skills select --activity implementation --stack python --risk high --provider codex
```

`list` e `discover` mostram origem, estado, colisões e problemas de leitura. `doctor` retorna código 1 quando encontra uma fonte insegura, um pacote registrado inválido ou uma skill aprovada cujo conteúdo mudou. Use o `selector` completo quando um nome identificar mais de uma origem. A sessão usa `select` para recomendar skills. Uma recomendação só conta como uso depois que o agente abre a skill e registra seu uso na tarefa.

## Revisar, habilitar e atualizar

```bash
harness skills add /caminho/para/minha-skill --dry-run
harness skills add /caminho/para/minha-skill
harness skills inspect global:minha-skill:managed
harness skills inspect global:minha-skill:managed --read SKILL.md
harness skills inspect global:minha-skill:managed --read scripts/validar.sh
harness skills enable global:minha-skill:managed --sha256 SHA256_INSPECIONADO
harness skills inspect global:minha-skill:managed --instructions
harness skills update global:minha-skill:managed --dry-run
harness skills update global:minha-skill:managed
harness skills disable global:minha-skill:managed --scope project
```

Revise a origem, a licença, as instruções, as referências, as dependências e cada script antes de aprovar o SHA-256. `inspect` mostra o inventário, os hashes, os manifestos de dependências e os arquivos identificados como scripts ou executáveis. Para arquivos de revisão UTF-8 use `--read` com caminho relativo. `--instructions` exige uma aprovação válida e aplica a política do projeto. Ele abre o conteúdo de `SKILL.md` após o frontmatter. Use `--read` para abrir recursos citados no pacote. O Harness preserva diretórios relativos, arquivos binários e o atributo executável e nunca executa scripts durante essas operações.

Adicione `--scope project` em `add` para guardar a aprovação e o pacote no diretório Git comum do projeto. A instalação `global` guarda o registro no estado local do usuário em `${XDG_STATE_HOME:-$HOME/.local/state}/engineering-harness/skill-registry/`. Skills descobertas nos clientes permanecem no diretório original. O registro grava somente a aprovação vinculada ao hash e precisa de nova aprovação quando a origem muda. A desativação vale para seleção pelo Harness. O próprio cliente pode continuar reconhecendo as skills que o usuário já instalou nele. Uma desativação global prevalece sobre a aprovação do projeto.

Para importar de Git, informe um commit completo e, quando necessário, o caminho do pacote no repositório.

```bash
harness skills add /caminho/para/repositorio --path skills/minha-skill --revision COMMIT_SHA
harness skills add https://git.example.org/equipe/skills.git --path minha-skill \
  --revision COMMIT_SHA --allow-network --dry-run
```

O Harness lê os objetos da revisão fixada e deixa o checkout intacto. O acesso remoto usa exclusivamente HTTPS autorizado na chamada, com SHA completo, sem helper de credenciais, redirecionamentos ou submódulos. `--allow-network --dry-run` consulta a origem e deixa os registros intactos. Atualize origens Git com `update SELECTOR --revision COMMIT_SHA` e acrescente `--allow-network` se o Git for remoto. A cópia candidata fica pendente de aprovação e a revisão ativa permanece disponível até a substituição explícita. Para skills descobertas, edite na origem e reaprove o novo hash. O catálogo recusa aliases de diretório, links simbólicos, links físicos, entradas fora do pacote e pacotes acima dos limites de leitura.

## Política do projeto

Use `.harness/skills.yaml` para compartilhar a política permanente por Git. As aprovações por hash permanecem locais ao host ou ao diretório Git comum. Ao migrar para outro host, reinstale ou disponibilize a origem e confirme a revisão localmente.

```yaml
schema: 1
deny:
  - itinerario-antigo
prefer:
  minha-skill: project:minha-skill:managed
```

`allow` é uma lista opcional de nomes ou seletores permitidos. `deny` tem precedência. A seleção prefere uma skill elegível do projeto, depois global e depois nativa. Se houver duas origens elegíveis no mesmo escopo, defina `prefer` pelo seletor completo. Uma origem revisada pode ser excluída pela política local. Os nomes `engineering-harness`, `orchestration`, `security`, `session-recovery` e `testing` são reservados e só admitem a implementação nativa no Harness.

Declare a indicação contextual no frontmatter da skill. Os campos opcionais `metadata.harness-activities`, `harness-stacks`, `harness-complexities`, `harness-risks`, `harness-specialties` e `harness-providers` são textos separados por vírgulas. Quando presentes, todos os eixos declarados precisam corresponder à demanda. Exemplos de valores são `implementation`, `python`, `medium`, `high`, `backend` e `codex`. `metadata.version` e `metadata.harness-dependencies` descrevem a versão e os pré-requisitos. O formato segue a especificação Agent Skills. [Agent Skills](https://agentskills.io/specification)

## Diretórios dos clientes

| Cliente | Raízes globais consultadas | Raízes do projeto |
| --- | --- | --- |
| Codex | `~/.agents/skills`, `/etc/codex/skills` e descoberta de instalações existentes em `$CODEX_HOME/skills` ou `~/.codex/skills` | `.agents/skills` |
| Claude Code | `$CLAUDE_CONFIG_DIR/skills` ou `~/.claude/skills` | `.claude/skills` |
| OpenCode | `$OPENCODE_CONFIG_DIR/skills` ou `${XDG_CONFIG_HOME:-$HOME/.config}/opencode/skills`, além de `~/.claude/skills` e `~/.agents/skills` | `.opencode/skills`, `.claude/skills` e `.agents/skills` |

A busca começa no diretório de trabalho e vai até a raiz Git. O catálogo também reconhece Markdown avulso com metadados válidos nas raízes do OpenCode, um formato documentado no V2. Para o OpenCode V1 instalado, use um `SKILL.md` em diretório com o mesmo nome declarado no arquivo. Os testes automatizados usam diretórios e configuração isolados. A auditoria local verificou os executáveis Codex CLI 0.172.0, Claude Code 2.1.334 e OpenCode 1.18.34. Essa evidência cobre a descoberta pelo Harness. A invocação nativa, hooks, plugins e políticas organizacionais dependem de cada cliente. [Codex](https://learn.chatgpt.com/docs/build-skills#where-codex-loads-local-skills), [Claude Code](https://code.claude.com/docs/en/skills), [OpenCode V1](https://opencode.ai/v1/docs/skills/), [OpenCode V2](https://opencode.ai/docs/skills/)
