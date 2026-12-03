# Plano seguro — migração de timestamps do FreeFlow

## Estado verificado em 03/12/2026

A migração `20261203190000_event_timestamps_timezone.sql` está versionada na branch `correcoes-banca`, mas **ainda não foi aplicada ao banco Supabase principal**.

Verificação somente leitura no projeto:
- PostgreSQL: `17.6`
- `public.eventos_passagem.timestamp_evento`: `text`
- Total de eventos: `35`
- Timestamps vazios/nulos: `0`
- Valores com fuso explícito (Z ou offset): `0`
- Valores que o PostgreSQL não consegue interpretar como `timestamptz`: `0`
- Migrações registradas no banco: a migração de concessionárias/pontos de captura está registrada; a migração temporal ainda não.

**Interpretação:** os 35 horários existentes não carregam offset. A migração os interpreta como horário de Brasília (`America/Sao_Paulo`) e os converte para `timestamptz`. Isso preserva o instante real assumido pelo projeto, mas é uma decisão de dados: só executar se a origem desses horários como horário de Brasília estiver confirmada.

## O que a migração faz

1. Adiciona `recebido_em timestamptz` e `processado_em timestamptz`, inicialmente nulos.
2. Converte `timestamp_evento` de texto para `timestamptz`.
3. Interpreta valores sem offset como `America/Sao_Paulo` e preserva valores com `Z` ou offset explícito.
4. Cria índices para `timestamp_evento` e `recebido_em`.
5. Não inventa horários históricos de recebimento ou processamento.

A migração foi exercitada em PostgreSQL 16 isolado pelo CI, incluindo conversões com horário local, UTC e offset, reexecução idempotente, colunas e índices. Isso não substitui backup nem validação no banco real.

## Migração adicional de desempenho — índice da concessionária

Durante a revisão do Performance Advisor, foi identificado que a FK
`usuarios_concessionarias.concessionaria_ref_id` não possui índice de cobertura.
A verificação de `pg_indexes` confirmou que há índice em `concessionaria_id`,
mas não na coluna `concessionaria_ref_id`.

Foi criada separadamente a migração
`20261203191000_index_usuarios_concessionarias_ref.sql`, que adiciona um índice
B-tree com `CREATE INDEX IF NOT EXISTS`. Ela não altera dados, constraints ou
permissões e não foi aplicada ao Supabase principal.

O CI executa essa migração duas vezes em PostgreSQL isolado e verifica a existência
do índice. A validação automatizada passou em 03/12/2026.

Pré-checagem somente leitura:

```sql
SELECT indexname, indexdef
FROM pg_indexes
WHERE schemaname = 'public'
  AND tablename = 'usuarios_concessionarias'
ORDER BY indexname;
```

Pós-checagem:

```sql
SELECT to_regclass(
  'public.usuarios_concessionarias_concessionaria_ref_id_idx'
) AS indice_fk_concessionaria;
```

A migração de índice é independente da conversão temporal. Sua aplicação no banco
principal também deve ocorrer pelo fluxo de migrações, após revisão e autorização;
não executar SQL diretamente nem considerar a validação isolada como aplicação em produção.

## Pré-requisitos antes de aplicar

- [ ] Confirmar que os 35 timestamps históricos representam horário de Brasília.
- [ ] Confirmar um backup recente e utilizável do projeto no Supabase.
- [ ] Escolher janela de baixo tráfego e interromper temporariamente novas leituras do ESP32 durante a alteração.
- [ ] Confirmar que o Preview/versão de aplicação que será validada está compatível com as colunas novas.
- [ ] Confirmar que ninguém está executando outra migração no banco.
- [ ] Ter acesso para observar erros da aplicação e do PostgreSQL durante e após a mudança.

Se qualquer pré-requisito falhar, adiar a aplicação.

## Pré-checagem somente leitura

Executar antes da migração e guardar o resultado:

```sql
SELECT
  current_setting('server_version') AS postgres_version,
  (
    SELECT data_type
    FROM information_schema.columns
    WHERE table_schema = 'public'
      AND table_name = 'eventos_passagem'
      AND column_name = 'timestamp_evento'
  ) AS timestamp_evento_type,
  count(*) AS total_eventos,
  count(*) FILTER (
    WHERE timestamp_evento IS NULL OR btrim(timestamp_evento::text) = ''
  ) AS timestamps_vazios,
  count(*) FILTER (
    WHERE timestamp_evento ~ '(Z|[+-][0-9]{2}(:?[0-9]{2})?)$'
  ) AS com_fuso_explicito,
  count(*) FILTER (
    WHERE pg_input_is_valid(timestamp_evento, 'timestamptz') IS FALSE
  ) AS timestamps_invalidos
FROM public.eventos_passagem;
```

No estado observado em 03/12/2026, os resultados foram: `text`, 35, 0 vazios, 0 com fuso explícito e 0 inválidos.

## Execução controlada

1. Confirmar backup e janela de manutenção.
2. Pausar o envio do ESP32 e evitar gravações em `eventos_passagem`.
3. Aplicar **somente** a migração versionada `20261203190000_event_timestamps_timezone.sql`, uma única vez, pelo fluxo de migrações do projeto.
4. Não editar manualmente o tipo da coluna em paralelo e não executar a migração de concessionárias novamente.
5. Se houver erro, interromper a sequência e investigar antes de tentar novamente.

## Pós-checagem

```sql
SELECT
  data_type
FROM information_schema.columns
WHERE table_schema = 'public'
  AND table_name = 'eventos_passagem'
  AND column_name IN ('timestamp_evento', 'recebido_em', 'processado_em')
ORDER BY column_name;

SELECT
  count(*) AS total_eventos,
  count(*) FILTER (WHERE timestamp_evento IS NULL) AS timestamp_evento_nulos,
  count(*) FILTER (WHERE recebido_em IS NOT NULL) AS recebimentos_preenchidos,
  count(*) FILTER (WHERE processado_em IS NOT NULL) AS processamentos_preenchidos
FROM public.eventos_passagem;

SELECT
  to_regclass('public.eventos_passagem_timestamp_evento_idx') AS indice_timestamp,
  to_regclass('public.eventos_passagem_recebido_em_idx') AS indice_recebido;
```

Critérios mínimos:
- `timestamp_evento` deve ser `timestamp with time zone`.
- As colunas `recebido_em` e `processado_em` devem existir como `timestamp with time zone`.
- A contagem de eventos deve permanecer 35, salvo gravações explicitamente esperadas.
- `timestamp_evento_nulos` deve permanecer 0.
- Os dois índices devem existir.
- Para os registros antigos, `recebido_em` e `processado_em` podem continuar nulos; isso é intencional.
- Executar smoke tests do login, dashboard, eventos, recebíveis, CSV e nova leitura controlada do ESP32 antes de encerrar a janela.

## Plano de recuperação

Não tentar reverter com um simples cast de `timestamptz` para `text`: isso pode serializar os valores em outro fuso e não recompõe exatamente a representação original.

Se a conversão produzir horários incorretos ou a aplicação falhar:
1. manter o ESP32 pausado;
2. preservar logs e resultados das verificações;
3. acionar o procedimento de restauração do backup confirmado antes da migração, conforme a capacidade de backup/PITR disponível no plano;
4. validar a restauração antes de reabrir a ingestão.

A migração só deve ser considerada concluída depois da pós-checagem e dos smoke tests.

## Limites desta etapa

Este documento é um roteiro de preparação. **Nenhuma alteração temporal foi aplicada ao Supabase principal.** A execução no banco real depende de autorização explícita e da confirmação dos pré-requisitos acima.
