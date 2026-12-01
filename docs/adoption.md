# Adoção em projetos existentes

Use um clone descartável na versão Git aprovada de cada projeto. Ambos os planos começam com um único workflow e os gates que o projeto já usa. A revisão dos arquivos, o piloto limpo e um gate vermelho deliberado devem preceder a incorporação ao projeto real.

## CleanTerm

1. Em clone autorizado, inventarie comandos de instalação, lint, testes e build, CIs existentes e as instruções dos agentes. Use o perfil correspondente à stack verificada. Use `custom` quando o build exigir uma composição de comandos.
2. Execute `harness init --mode quick --profile "$PERFIL" --dry-run`. Preserve o mapa de contexto e o diretório de skills existentes. Configure os gates para chamar os scripts já utilizados e executar a mesma sequência no CI.
3. Use Quick para uma correção pequena com teste reproduzível. Use Feature em uma mudança isolável depois de aprovar o piloto inicial. Para a primeira delegação Orca, selecione um único worker e um worktree com escopo de escrita explícito.
4. Aceite a adoção quando um checkout limpo passar nos gates via CLI e CI, uma falha intencional no teste bloquear a validação, e o preview de atualização preservar as instruções próprias. Mantenha disponível o pin anterior para rollback.

## CRM CleanNet

1. Em clone autorizado, inventarie módulos, permissões, fluxos críticos, migrações, integrações e a documentação vigente. Aponte os agentes para esses documentos e instale apenas skills relevantes ao piloto.
2. Escolha uma funcionalidade restrita e use Feature. Configure `integration` e `e2e` com dados sintéticos, fixtures e instâncias descartáveis. Compare gates e evidências com o CI. Configure chaves e serviços de desenvolvimento pelo fluxo já aprovado no projeto.
3. Para uma mudança crítica em sessão posterior, use Engineering com requisitos, riscos, estratégia de testes, segurança e regras de aprovação explícitas. Delegue escopos independentes, confirme revisão de segurança defensiva, e faça um ensaio de handoff e recuperação antes de ampliar o uso.
4. Aceite a adoção quando API e frontend passarem contra a fixture isolada, os testes impedirem regressões de autorização, os artefatos de checkpoint e notas forem legíveis, e segunda sessão confirmar o Run e o estado Git antes de agir. Trate qualquer alteração de produção como operação separada que exige autorização.

Para ambos, use o [guia de instalação](../README.md), a [migração de versões](releases.md) e o [workflow de recuperação](recovery.md).
