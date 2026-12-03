# Distribuição e atualização

Cada projeto fixa a versão do pacote em `harness.yaml`. Instale um wheel ou use um checkout do repositório privado na revisão Git aprovada. Fixe também a origem e o SHA no CI. Use ambientes independentes para manter vários pins no mesmo host ou testar uma migração.

## Artefato privado

No checkout do Harness, selecione um SHA ou tag de confiança. O script constrói a partir dos arquivos versionados na referência e registra o SHA resolvido. Forneça um diretório de saída novo, com diretório pai já existente.

```bash
scripts/build-release "$HARNESS_COMMIT" "$ARTEFATOS" --offline &&
  (cd "$ARTEFATOS" && sha256sum --strict --check SHA256SUMS) &&
  test "$(cat "$ARTEFATOS/SOURCE_COMMIT")" = "$HARNESS_COMMIT" &&
  uv venv "$HARNESS_VENV" &&
  uv pip install --python "$HARNESS_VENV/bin/python" "$ARTEFATOS"/engineering_harness-*.whl &&
  test "$("$HARNESS_VENV/bin/harness" --version)" = "harness $HARNESS_VERSAO"
```

A opção `--offline` exige que as dependências de build já estejam acessíveis pelo cache local. A instalação requer PyYAML em uma origem de dependências aprovada. Para instalação offline, disponibilize o wheel correspondente de PyYAML no diretório de dependências aprovado e acrescente `--no-index --find-links "$DEPENDENCIAS"` ao `uv pip install`. Valide o checksum de dependências por sua política. O checksum e a referência Git do release devem ser recebidos de uma origem confiável. O script registra integridade do artefato e sua origem declarada. O registro local continua sujeito à confiança no repositório e no trust store do host.

## Migração de 0.1.0 para 0.2.0

Prepare o binário candidato em outro ambiente e execute os passos em um checkout de teste primeiro. O comando de atualização é executado pelo **binário 0.2.0**, que conhece a migração. Confira `previous`, `target` e `documents` no preview. O exemplo usa `jq` para extrair o hash do plano que acabou de ser revisado.

```bash
candidate="$HARNESS_VENV/bin/harness"
"$candidate" --project "$PROJETO" update --dry-run >"$PLANO"
cat "$PLANO"
hash=$(jq -er '.expected_sha256' "$PLANO")
"$candidate" --project "$PROJETO" update --apply --expect-sha256 "$hash"
"$candidate" --project "$PROJETO" config
"$candidate" --project "$PROJETO" check all --json
```

O preview é somente leitura e mostra a transição de pin com hashes. A aplicação exige o hash revisado e altera apenas o escalar `harness_version` no YAML. O texto restante, comentários, permissões do arquivo e documentos do projeto são preservados. Faça a aplicação no Linux em sistema de arquivos que suporte troca atômica. Em caso de conflito, o comando tenta restaurar a edição simultânea e identifica o arquivo de recuperação privado se precisar preservar duas versões. Em `documents`, `preservado_divergente` inclui customizações e arquivos diferentes da edição distribuída. O `AGENTS.md` sempre aparece como conteúdo do projeto, inclusive quando foi criado pelo template. Skills instaladas são cópias pertencentes ao projeto e têm adoção ou atualização explícita. Perfis, workflows, templates e catálogo embutidos pertencem ao wheel. [Troca atômica no Linux](https://man7.org/linux/man-pages/man2/rename.2.html)

## Rollback

```bash
"$candidate" --project "$PROJETO" update --rollback --dry-run >"$PLANO"
cat "$PLANO"
hash=$(jq -er '.expected_sha256' "$PLANO")
"$candidate" --project "$PROJETO" update --rollback --apply --expect-sha256 "$hash"
"$HARNESS_ANTERIOR/bin/harness" --project "$PROJETO" config
```

O recibo de rollback é gravado no diretório Git comum antes da alteração, com hashes e versões. Se o YAML tiver sido editado depois da atualização, revise as mudanças no Git e reconcilie manualmente o pin. Para abrir o projeto depois do rollback, use o binário anterior. O 0.1.0 rejeita a leitura e a escrita sobre checkpoint ativo de esquema 2. Exporte o esquema 2 antes do rollback e mantenha o checkout original como evidência. Para gravar um checkpoint 1, use um clone Git novo com o pin anterior e inicie sua continuidade a partir do contexto revisado. Worktrees vinculados ao checkout original compartilham seu estado Git local.

## Compatibilidade

| Componente | 0.1.0 | 0.2.0 |
| --- | --- | --- |
| Pacote e pin SemVer | `0.1.0` | `0.2.0` |
| Configuração `harness.yaml` | Esquema 1 | Esquema 1 |
| Checkpoint | Escreve e lê 1 | Escreve 2 e lê 1 e 2 |
| Report JSON e eventos | Ausentes | Esquema 1 |
| Templates copiados | Edição 1 | Edição 1 |
| Orca | Opcional, sem adaptador | Negocia `orchestration.contract.v1` e recursos anunciados |
| Model Routing | Ausente | Política de esquema 1. Catálogo por adaptador disponível |

Mudanças futuras de esquema exigem testes de compatibilidade e migração explícita. Um checkout que ainda utiliza 0.1.0 pode permanecer naquela versão e no esquema de checkpoint original. [Histórico](../CHANGELOG.md) · [Orca](orca.md) · [Recuperação](recovery.md)

## Migração de 0.2.0 para 0.3.0

Use o binário 0.3.0 no mesmo procedimento de preview, aplicação e rollback acima. Mantenha wheel e venv separados para cada pin. O schema de configuração continua 1 e o checkpoint sem escopo continua 2. Os checkpoints de missão ou Run usam schema 3 e arquivos próprios. Exporte esses checkpoints com a 0.3.0 antes do rollback e reabra-os com um binário compatível. Os logs e checkpoints legados continuam legíveis na 0.3.0 e seus gates são históricos até uma validação com novo recibo. [Arquivos operacionais e workflows](workflows.md)

## Migração de 0.3.0 para 0.3.1

Instale o wheel 0.3.1 em um ambiente separado e use seu binário para revisar e aplicar a atualização de pin. Repita o procedimento de rollback com o mesmo binário quando precisar voltar. Compare `harness checkpoint show` com o mesmo escopo antes e depois. Os checkpoints de esquema 2 e 3 são lidos pelas duas versões. O registro de tarefas declaradas da 0.3.1 fica no Git comum e só é exibido pela 0.3.1.

Revise a integração global primeiro com `harness bootstrap --dry-run`. Comece com raízes de teste e mantenha a política em `preview` para conferir a adoção. Antes de liberar escrita, valide a configuração e as instruções existentes de cada projeto e confirme o `PATH` dos terminais Orca. O bootstrap é independente da troca de pin. [Bootstrap, autorização e remoção](bootstrap.md) · [Operação e recuperação](missions.md)

## Migração de 0.3.1 para 0.4.0

Mantenha os dois wheels e venvs disponíveis. As versões compartilham o esquema 1 de configuração e a leitura dos checkpoints de esquema 1, 2 e 3. A versão 0.4.0 apresenta declaração de revisão e verificação do artefato separadamente. Uma missão em andamento que exija revisão independente precisa registrar o arquivo da revisão no estado atual. Checkpoints, notas e registros legados permanecem legíveis.

No checkout a atualizar, confira o plano antes de aplicar. Use o mesmo binário 0.4.0 para preparar e executar o rollback. Execute os comandos no checkout de teste antes de aplicá-los em um projeto ativo.

```bash
(cd "$ARTEFATOS" && sha256sum --strict --check SHA256SUMS)
uv venv "$HARNESS_V040"
uv pip install --python "$HARNESS_V040/bin/python" \
  "$ARTEFATOS/engineering_harness-0.4.0-py3-none-any.whl"
candidate="$HARNESS_V040/bin/harness"
"$candidate" --version
"$candidate" --project "$PROJETO" update --dry-run > "$PLANO"
cat "$PLANO"
"$candidate" --project "$PROJETO" update --apply \
  --expect-sha256 "$(jq -er '.expected_sha256' "$PLANO")"
"$candidate" --project "$PROJETO" check all --json
```

Para voltar ao pin anterior, prepare um plano novo e use o binário anterior após aplicar.

```bash
"$candidate" --project "$PROJETO" update --rollback --dry-run > "$PLANO"
cat "$PLANO"
"$candidate" --project "$PROJETO" update --rollback --apply \
  --expect-sha256 "$(jq -er '.expected_sha256' "$PLANO")"
"$HARNESS_V031/bin/harness" --project "$PROJETO" config
```

Se a sessão de IA usar sandbox, disponibilize o binário do pin no PATH que o shell do agente realmente recebe. Autorize escrita no diretório Git comum do checkout de desenvolvimento e no armazenamento de estado do Harness, dentro do escopo aprovado. Um sandbox que bloqueie esses diretórios pode permitir descoberta e impedir registro da missão. Use `bootstrap --dry-run` antes de atualizar blocos gerenciados. [Recuperação](recovery.md) · [Integração histórica](platform-independence.md#descontinuação-da-integração-histórica)

A validação da versão inclui três demandas reais iniciadas em Bash e acompanhadas em uma sessão separada. [Pilotos 0.4.0](pilotos-040.md)
