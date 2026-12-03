# Adoção em projetos existentes

Use um clone descartável na versão Git aprovada de cada projeto. Ambos os planos começam com um único workflow e os gates que o projeto já usa. A revisão dos arquivos, o piloto limpo e um gate vermelho deliberado devem preceder a incorporação ao projeto real.

## Adoção guiada

```bash
harness init --guided --dry-run
harness init --guided --interactive
```

O roteiro guiado identifica manifestos Python, TypeScript, Rust e Java e lista documentos conhecidos no projeto. Quando houver várias stacks, passe `--profile` ou escolha um `--component` que identifique uma stack. Se vários componentes usarem o mesmo perfil, indique o componente ou forneça um mapeamento de gates que descreva todos os diretórios. Timeouts, requisitos e evidências seguem o esquema usual de `harness.yaml`. A adoção de um projeto sem manifesto começa com perfil `custom`.

Na adoção automática, o perfil TypeScript reconhece `node --test` e scripts simples que também listam arquivos relativos de teste. Para preservar JUnit em scripts mais elaborados, configure o gate explicitamente com o comando e o formato de evidência do projeto.

O modo interativo separa a coleta de escolhas da confirmação de escrita. Use `--dry-run` para gerar o plano sem escrita. Em automações, reaplique os mesmos argumentos sem `--dry-run`. O JSON inclui arquivos preservados, criações, conflitos, gates, skills, roteamento e verificações opcionais. Um conflito de escopo ou de destino impede aplicar o plano. Os documentos e as configurações existentes permanecem com os bytes originais.

Quando o projeto estiver sem `.gitignore`, a adoção guiada propõe a regra `/.harness/generated/` para as projeções locais. Em projetos com um `.gitignore` próprio, a indicação `review_generated_ignore` pede que o mantenedor revise e acrescente a regra ao arquivo existente antes de gerar notas.

```bash
harness init --guided --profile python --mode feature \
  --agent codex --routing-agent codex --max-project-workers 2 \
  --min-disk-free-mib 512 --dry-run
```

- **Gates** — confira os executores e diretórios propostos. Para usar o pipeline do projeto, passe `--gate-config caminho/relativo.yml` com o mapeamento do campo `gates`. Revise dependências e scripts antes de executar `harness check setup` e `harness check all --json`. O perfil Java usa Maven. Em um projeto Gradle, forneça os próprios gates.
- **Skills** — repita `--agent` para instalar em mais de um cliente. A seleção padrão inclui `engineering-harness`, `testing` e as skills da stack e do modo. Use `--skill` repetidamente para escolher uma lista específica. Arquivos customizados são preservados e aparecem como conflito se a seleção tentar instalá-los.
- **Roteamento** — `--routing-agent` sem seletores escreve o padrão autorizado para o projeto. Use `--routing-role`, `--routing-model` e, quando aplicável, `--routing-effort` para uma especialidade. A prévia identifica a verificação como pendente quando o catálogo ainda precisa ser consultado. A delegação continua sujeita à validação do catálogo e dos controles de capacidade. [Roteamento](routing.md)
- **Admissão** — o worktree principal recebe a política local quando você informa limites. Worktrees vinculados herdam essa política. Limites globais continuam sob controle do operador do host. [Admissão](admission.md)
- **Catálogo** — a adoção consulta o catálogo do próprio provedor para modelos explícitos. Modelo, esforço ou catálogo indisponível impedem aplicar a rota proposta. Uma rota somente com o cliente usa o padrão nativo e pode ficar com verificação adiada.
- **Compatibilidade Orca** — quando solicitado, `--verify-orca` inspeciona o checkout, o cliente disponível e a capacidade legada de encaminhar os seletores. Um runtime ausente é indicado no plano de adoção. [Integração legada](orca.md)

## Workflow por missão ou Run

`harness.yaml` mantém o modo padrão do projeto. Escolha um modo da missão conforme o risco e a complexidade quando ela exigir tratamento próprio.

```bash
harness mode show --mission piloto-validacao
harness mode set auto --mission piloto-validacao --complexity medium --risk medium --independent-review
harness --mission-id piloto-validacao workflow
harness --mission-id piloto-validacao status --json
```

Para usar um escopo de execução identificado por Run, use `mode show --run RUN` ou `mode set MODE --run RUN`. Use o mesmo escopo em outras consultas e checkpoints com `harness --workflow-run RUN ...`. Depois de interrupção, reconcilie o escopo com `recover --dry-run` antes de retomar. [Recuperação](recovery.md)

## CleanTerm

1. Em clone autorizado, inventarie comandos de instalação, lint, testes e build, CIs existentes e as instruções dos agentes. Use o perfil correspondente à stack verificada. Use `custom` quando o build exigir uma composição de comandos.
2. Execute `harness init --guided --mode quick --profile "$PERFIL" --dry-run`. Preserve o mapa de contexto e o diretório de skills existentes. Configure os gates para chamar os scripts já utilizados e executar a mesma sequência no CI.
3. Use Quick para uma correção pequena com teste reproduzível. Use Feature em uma mudança isolável depois de aprovar o piloto inicial. Na primeira delegação, escolha uma tarefa separável com critérios e escopo de escrita explícitos.
4. Aceite a adoção quando um checkout limpo passar nos gates via CLI e CI, uma falha intencional no teste bloquear a validação, e o preview de atualização preservar as instruções próprias. Mantenha disponível o pin anterior para rollback.

## CRM CleanNet

1. Em clone autorizado, inventarie módulos, permissões, fluxos críticos, migrações, integrações e a documentação vigente. Aponte os agentes para esses documentos e instale apenas skills relevantes ao piloto.
2. Escolha uma funcionalidade restrita e use Feature. Configure `integration` e `e2e` com dados sintéticos, fixtures e instâncias descartáveis. Compare gates e evidências com o CI. Configure chaves e serviços de desenvolvimento pelo fluxo já aprovado no projeto.
3. Para uma mudança crítica em sessão posterior, use Engineering com requisitos, riscos, estratégia de testes, segurança e regras de aprovação explícitas. Delegue escopos independentes, confirme revisão de segurança defensiva, e faça um ensaio de handoff e recuperação antes de ampliar o uso.
4. Aceite a adoção quando API e frontend passarem contra a fixture isolada, os testes impedirem regressões de autorização, os artefatos de checkpoint e notas forem legíveis, e segunda sessão confirmar o Run e o estado Git antes de agir. Trate qualquer alteração de produção como operação separada que exige autorização.

Para ambos, use o [guia de instalação](../README.md), a [migração de versões](releases.md) e o [workflow de recuperação](recovery.md).
