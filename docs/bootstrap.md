# Bootstrap global

Instale uma versão do Harness no host em que os terminais do Orca executam os agentes. O executável `harness` precisa estar no `PATH` desses terminais. Use o mesmo usuário e ambiente que iniciam os clientes. Execute a instalação uma vez por host e por usuário.

Confirme `command -v harness` e `harness --version` em um terminal do próprio cliente. A ordem de busca de um shell de login pode trazer uma instalação anterior para o início do `PATH`. Ajuste a configuração de lançamento daquele cliente uma vez e mantenha o pin de cada projeto.

## Configuração inicial

Revise os caminhos e as operações previstas sem escrever arquivos.

```shell
harness bootstrap --dry-run
```

Para autorizar a adoção automática, indique as raízes de desenvolvimento. Use `--allow-root` mais de uma vez quando necessário. Os padrões de inclusão e exclusão são relativos a cada raiz.

```shell
harness bootstrap --dry-run \
  --allow-root /srv/dev/projects --exclude 'vendor/**' \
  --adoption auto --allow-write

harness bootstrap \
  --allow-root /srv/dev/projects --exclude 'vendor/**' \
  --adoption auto --allow-write

harness bootstrap status
```

A opção `--interactive` coleta as raízes e a permissão de escrita, mostra o plano e aguarda confirmação. Use `--client codex`, `--client claude` ou `--client opencode` para selecionar clientes. O status informa o arquivo de instruções ativo e a versão quando o binário responde a `--version`.

A política fica em `${XDG_CONFIG_HOME:-~/.config}/engineering-harness/session.yaml`. Sem uma política com raízes, o bootstrap só instala as instruções dos clientes. O modo `off` desativa a adoção, `preview` permite planejá-la e `auto` exige autorização explícita de escrita. Conflitos exigem revisão. O bootstrap protege a política existente e informa conflitos caso sejam solicitadas opções diferentes. Para mudar as raízes ou os padrões, revise o arquivo deliberadamente.

## Clientes e descoberta

| Cliente | Instrução global ativa | Binário inspecionado |
| --- | --- | --- |
| Codex | Primeiro arquivo não vazio entre `${CODEX_HOME:-~/.codex}/AGENTS.override.md` e `AGENTS.md` no mesmo diretório | 0.172.0 |
| Claude Code | `${CLAUDE_CONFIG_DIR:-~/.claude}/CLAUDE.md` | 2.1.334 |
| OpenCode | `${XDG_CONFIG_HOME:-~/.config}/opencode/AGENTS.md` ou `~/.claude/CLAUDE.md` quando o primeiro estiver ausente e a compatibilidade estiver habilitada | 1.18.34 |

O bootstrap mantém a ordem de descoberta dos clientes. Se o OpenCode já usa as instruções globais do Claude, o plano usa esse arquivo compartilhado para preservar as regras existentes. O status apresenta `inherited` quando um cliente lê o bloco pela configuração de outro. Confira a documentação de cada cliente e a resolução na versão inspecionada do OpenCode. [Codex](https://learn.chatgpt.com/docs/agent-configuration/agents-md) · [Claude Code](https://code.claude.com/docs/en/memory) · [OpenCode](https://opencode.ai/docs/instructions/) · [Código do OpenCode 1.18.34](https://github.com/anomalyco/opencode/blob/v1.18.34/packages/opencode/src/session/instruction.ts#L80)

O bloco gerenciado orienta o agente a executar `harness session discover` antes da primeira edição de cada demanda e ler o guia indicado quando necessário. A ferramenta aplica as regras de adoção e de escopo. O cliente carrega a instrução e o agente decide quando chamar a ferramenta. A escrita direta fora do Harness continua sujeita aos controles do cliente e do ambiente.

Codex e Claude Code oferecem eventos nativos como `SessionStart`. Esta integração carrega o ponteiro pelos arquivos de instruções dos clientes. A decisão de iniciar uma missão depende da demanda e da autoridade da sessão. Em sessões antigas, atualize a leitura das instruções conforme o cliente ou reabra o terminal e retome a missão existente. O Codex aplica o limite `project_doc_max_bytes` ao contexto de instruções. Verifique o carregamento quando as instruções existentes estiverem perto desse limite. [Hooks do Codex](https://learn.chatgpt.com/docs/hooks) · [Hooks do Claude Code](https://code.claude.com/docs/en/hooks) · [Limite de instruções do Codex](https://learn.chatgpt.com/docs/agent-configuration/agents-md)

A descoberta de skills continua usando seus diretórios nativos e o catálogo do Harness. O bootstrap instala somente o ponteiro, preservando as skills e as configurações já presentes. [Skills do Codex](https://learn.chatgpt.com/docs/skills) · [Skills do Claude Code](https://code.claude.com/docs/en/skills) · [Skills do OpenCode](https://opencode.ai/docs/skills/)

## Atualização, desinstalação e migração

Reexecute `harness bootstrap --dry-run` e `harness bootstrap` após atualizar o pacote. O instalador altera somente o bloco marcado cuja integridade foi confirmada. Instruções editadas dentro do bloco e destinos com links simbólicos exigem revisão manual. Alterações fora do bloco são preservadas.

```shell
harness bootstrap --uninstall --dry-run
harness bootstrap --uninstall
```

A desinstalação remove os blocos gerenciados e os arquivos criados exclusivamente para esses blocos. Mantém a política do host para que a autorização de adoção continue explícita. Se apenas um cliente for selecionado e o arquivo for compartilhado, as instruções necessárias aos demais clientes são preservadas. Confirme os caminhos efetivos com `harness bootstrap status`.

Projetos já configurados conservam seu `harness.yaml`, instruções, skills e pin. Comece com `preview` para revisar os projetos existentes. Para habilitar a escrita depois, altere os campos `adoption` para `auto` e `allow_write` para `true` na política do host. Autorize clones com origem remota por uma raiz específica ou um padrão de inclusão explícito. Confira mudanças pendentes e retome a missão existente após atualizar o cliente. Migre um pin incompatível pelo procedimento de atualização do projeto.

## Evidências

Os testes em diretórios temporários cobrem preservação de instruções e credenciais, instalação idempotente, dry-run, precedência de arquivos, conflito de edições e desinstalação. O diagnóstico do Codex 0.172.0 usa `codex debug prompt-input`. Claude Code 2.1.334 e OpenCode 1.18.34 enviaram o ponteiro para o transporte local controlado, com um prompt comum e sem credenciais de provedor. Os três diagnósticos confirmam a leitura de instruções pelo cliente. O piloto de desenvolvimento no Orca requer um ambiente autorizado e um turno real.

```sh
uv run --locked python tests/fixtures/agent_skill_smoke.py codex "$(command -v codex)" --bootstrap
uv run --locked python tests/fixtures/agent_skill_smoke.py claude "$(command -v claude)" --bootstrap
uv run --locked python tests/fixtures/agent_skill_smoke.py opencode "$(command -v opencode)" --bootstrap
```
