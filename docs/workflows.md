# Workflows no dia a dia

`harness.yaml` define o modo padrão versionado. Uma missão ou Run pode escolher outro modo sem editar esse arquivo. Use um identificador estável por demanda. A escolha de um escopo vale para a sessão que o selecionou e pode ser retomada em outra sessão.

```bash
harness mode show
harness mode set quick --mission corrigir-filtro
harness mode set auto --mission migrar-relatorio \
  --complexity medium --risk low --dependencies
harness --mission-id corrigir-filtro workflow
harness --mission-id migrar-relatorio status --json
```

Para trabalhar por Run, use `harness mode set feature --run "$RUN"` e `harness --workflow-run "$RUN" status`. `HARNESS_MISSION` ou `HARNESS_RUN` podem selecionar o escopo no ambiente de uma sessão. Prefira flags ao alternar entre duas demandas no mesmo terminal. Os seletores de `mode show/set` prevalecem sobre as opções gerais, que prevalecem sobre o ambiente. A última fonte é o padrão do projeto. `harness workflow engineering` abre o guia indicado. `harness mode set` registra a decisão.

## Auto Mode e escalonamento

Informe `--complexity` e `--risk` como `low`, `medium`, `high` ou `critical`. Use também os sinais que a demanda apresentar.

| Condição de maior rigor | Modo mínimo |
| --- | --- |
| Risco e complexidade baixos, sem outros sinais | Quick |
| Risco ou complexidade médios, `--dependencies`, `--independent-review` ou `--parallel` | Feature |
| Risco ou complexidade altos ou críticos, `--architecture` ou `--critical` | Engineering |

Ao descobrir um risco novo, registre-o no mesmo escopo. A CLI acumula os sinais já informados. O modo explícito permite aumentar o rigor e o Auto Mode mantém o nível mais alto que a missão já adotou. Uma missão de fato diferente começa em outro escopo. A classificação é registrada pelo coordenador e pode usar revisão humana quando o impacto for incerto.

```bash
harness mode set auto --mission migrar-relatorio \
  --complexity medium --risk high --architecture
harness --mission-id migrar-relatorio checkpoint save \
  --mission "Migrar relatórios" --next "Revisar dependências e compatibilidade"
harness --mission-id migrar-relatorio status --watch --interval 5 \
  --notes .harness/generated
```

O escopo tem checkpoint, revisão e coordenação locais próprios. Para transferir, exporte e importe selecionando o mesmo identificador nos dois ambientes. A recuperação verifica Git e aponta referências externas que precisam de reconciliação. A decisão de modo acompanha o checkpoint. O executor mantém sua autoridade sobre a sessão.

```bash
harness --mission-id migrar-relatorio checkpoint export --output "$TRANSFERENCIA"
harness --project "$DESTINO" --mission-id migrar-relatorio checkpoint import --input "$TRANSFERENCIA"
harness --project "$DESTINO" --mission-id migrar-relatorio recover --dry-run --json
```

As reservas de CPU e workers continuam sujeitas à política do host e do projeto. O isolamento de escrita em Git continua aplicável entre missões. Alterar apenas o modo dispensa commit. [Política de execução](platform-independence.md) · [Recuperação](recovery.md)

## Onde cada arquivo vive

| Local | Conteúdo e propriedade |
| --- | --- |
| Ambiente Python ou checkout versionado no servidor | CLI, perfis, workflows, templates e catálogo de skills distribuídos pelo Harness. O mesmo binário atende vários repositórios com o pin correspondente. |
| Projeto versionado | `harness.yaml`, `.harness/routing.yaml`, `.harness/policy.yaml`, instruções e documentação de engenharia. As skills instaladas podem ser versionadas conforme a política do projeto. As personalizações pertencem à equipe. |
| Configuração local do host | Defaults e limites de host em `$XDG_CONFIG_HOME/engineering-harness`. As reservas compartilhadas usam `$XDG_STATE_HOME/engineering-harness`. |
| Diretório Git comum | Checkpoints, decisões por escopo, estado de recovery, recibos e log local. Os worktrees compartilham o armazenamento. Os recibos identificam a árvore que foi efetivamente validada. |
| Árvore do projeto, saída opt-in | `.harness/generated/` para projeções Markdown. O diretório ganha um subdiretório por missão ou Run quando há escopo. O estado canônico permanece no Git local e nos documentos versionados. |
| Destino de evidência de CI ou transferência | Relatórios, métricas de teste, logs redigidos e exportações em destinos escolhidos pelo operador. Artefatos exportados seguem o controle de acesso do projeto. |

Use `/.harness/generated/` para excluir as notas geradas do Git. Os arquivos permanentes de configuração em `.harness/` continuam elegíveis para versionamento. [Distribuição](releases.md) · [Adoção](adoption.md)
