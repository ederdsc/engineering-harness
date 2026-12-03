# Roteamento de agentes

O Harness resolve uma especialidade no checkout em que o agente será executado. A política global fica em `$XDG_CONFIG_HOME/engineering-harness/routing.yaml`. Se a variável estiver ausente, vazia ou contiver caminho relativo, o Harness usa `~/.config/engineering-harness/routing.yaml`. A política do projeto fica em `.harness/routing.yaml`. Os dois arquivos são opcionais.

## Política

Cada arquivo usa o esquema `1`. Uma especialidade declarada no projeto substitui a entrada global inteira, inclusive sua lista de alternativas. As demais especialidades são herdadas. `default_agent` é herdado quando omitido e pode ser limpo no projeto com `default_agent: null`.

```yaml
schema: 1
default_agent: codex
roles:
  backend:
    primary:
      agent: codex
      model: gpt-6.2-sol
      effort: high
      cost: 20
    alternatives:
      - agent: opencode
        model: opencode-go/deepseek-v4-pro
        max_complexity: medium
        max_risk: low
        cost: 5
      - agent: claude
        model: sonnet
        effort: high
        cost: 25
```

`complexity` e `risk` usam a ordem `low`, `medium`, `high` e `critical`. `max_complexity` e `max_risk` são limites inclusivos e usam `critical` quando omitidos. Entre rotas autorizadas para a tarefa, o resolvedor tenta primeiro o menor `cost`. O custo é um inteiro relativo definido pela política, com valor padrão `0`. Em empate, a rota primária tem preferência e as alternativas seguem a ordem declarada. No exemplo, OpenCode Go tem o menor custo para uma tarefa de baixo risco e até média complexidade.

Para aceitar uma rota, o cliente precisa estar disponível no host e o catálogo do cliente precisa confirmar o modelo e o esforço explícitos. `effort` exige `model`. Use o seletor do cliente diretamente em `model`. No OpenCode Go, use `opencode-go/<id>` sem sufixo de variante no campo `model`. O catálogo da CLI informa variantes disponíveis, mas o Orca 1.4.278 não oferece `--effort` para OpenCode. Ao filtrar capacidades do host, o chamador deve bloquear qualquer combinação de seletores que o runtime de lançamento não consiga encaminhar.

## Rota padrão e diagnóstico

Ao configurar uma candidata com apenas `agent`, a política autoriza o uso do padrão nativo daquele cliente sem flags de modelo ou esforço. `default_agent` concede a mesma autorização para especialidades sem entrada própria. Um erro em especialidade declarada só permite tentar as alternativas nela configuradas. Isso vale também quando há um `default_agent` geral.

`resolve_route` retorna `Route(agent, model, effort, alternatives)`. Cada entrada de `alternatives` identifica uma candidata preterida e traz o motivo. Uma candidata posterior à vencedora pode ser classificada por custo e ordem sem exigir outra consulta de catálogo. `RouteUnavailable` expõe o mesmo diagnóstico quando todas as rotas são bloqueadas.

`RouteNotConfigured` indica que a política não atribui uma rota ou agente padrão à especialidade. A CLI pode tratar apenas essa exceção como ausência de override quando o operador tiver autorizado explicitamente um agente padrão disponível no host. Nesse caso, a rota direta deve usar `model=None` e `effort=None`. Erros de política e `RouteUnavailable` bloqueiam essa escolha direta. `model` e `effort` registram a solicitação do resolvedor. O lançamento registra os seletores efetivos quando o runtime os informa e indica quando essa evidência estiver ausente.

Use `harness route --role backend --agent codex --agent claude --complexity medium --risk medium` para avaliar os clientes verificados e autorizados no ambiente. O comando respeita `provider-limit`, retorna a solicitação proposta e as alternativas e dispensa iniciar um agente. Use os mecanismos nativos para aplicar a seleção e registre o modelo observado somente quando houver evidência do executor.

## Evidência do catálogo

`provider_catalog(project, agent)` consulta o cliente instalado no `PATH` e executa no diretório do checkout com o contexto de conta da sessão. Use a mesma instalação, ambiente e conta do lançamento. O Harness não abre arquivos de credenciais, não extrai tokens e não solicita login, refresh explícito ou alterações de conta. As consultas não enviam prompts e não iniciam turnos de inferência.

| Cliente | Evidência exigida |
| --- | --- |
| Codex | `account/read` com `refreshToken: false` e todas as páginas de `model/list` do app-server. A rota exige conta OpenAI reconhecida e uma entrada visível com metadados de acesso do provedor em `availableAccessPrograms`. Sem esse sinal, a entrada pode vir do catálogo embutido e é descartada. A disponibilidade verificada corresponde ao catálogo nativo, que pode usar um cache vinculado à conta. [Protocolo do app-server](https://learn.chatgpt.com/docs/app-server#list-models-modellist) · [Contrato do Codex 0.172.0](https://github.com/openai/codex/blob/rust-v0.172.0/codex-rs/app-server-protocol/src/protocol/v2/model.rs) · [Catálogo e cache](https://github.com/openai/codex/blob/rust-v0.172.0/codex-rs/models-manager/src/manager.rs) |
| Claude Code | `claude auth status --json` e `ClaudeSDKClient.get_server_info()` pelo pacote opcional `claude-agent-sdk`, usando a mesma CLI instalada e o checkout. O Harness aceita os seletores `value` e esforços presentes na inicialização para a conta. O seletor especial `default` é representado por uma candidata somente com o agente. SDK ausente, resposta incompatível ou conta sem confirmação bloqueiam seletores explícitos. A documentação pública pode orientar o preenchimento da política. [Agent SDK para Python](https://code.claude.com/docs/en/agent-sdk/python) · [Modelos e esforços](https://code.claude.com/docs/en/model-config) |
| OpenCode Go | A CLI OpenCode 1.18.34 precisa identificar a conexão Go em `auth list --pure` e listar o seletor em `models opencode-go --verbose --pure` no checkout. A consulta ignora plugins externos e verifica o formato local da conexão Go via API. Formato diferente ou uma conexão que não apareça nessa consulta são tratados como falha de verificação. A lista pública de modelos Go pode incluir modelos sem uma conexão configurada. [OpenCode Go](https://opencode.ai/docs/go/) · [Comando de catálogo na versão 1.18.34](https://github.com/anomalyco/opencode/blob/v1.18.34/packages/opencode/src/cli/cmd/models.ts) |

Essas verificações confirmam seletores no catálogo do cliente e na configuração de conta disponível no host. Quota, disponibilidade durante a inferência e o modelo que de fato respondeu dependem do runtime. Falhas de consulta retornam `CatalogUnavailable` com diagnóstico local. Um erro só permite escolher outra rota quando a política a autoriza.
