-- Normaliza o horário de ocorrência e separa recebimento/processamento.
-- Os timestamps históricos sem offset foram gerados pelo firmware anterior
-- com configTime(-3 * 3600, 0, ...), portanto representam America/Sao_Paulo.
-- Não inventa horários de recebimento ou processamento para eventos antigos.

alter table public.eventos_passagem
  add column if not exists recebido_em timestamptz,
  add column if not exists processado_em timestamptz;

do $$
declare
  tipo_atual text;
begin
  select data_type
    into tipo_atual
  from information_schema.columns
  where table_schema = 'public'
    and table_name = 'eventos_passagem'
    and column_name = 'timestamp_evento';

  if tipo_atual = 'text' then
    alter table public.eventos_passagem
      alter column timestamp_evento type timestamptz
      using case
        when timestamp_evento ~* '(Z|[+-][0-9]{2}:[0-9]{2})$'
          then timestamp_evento::timestamptz
        else timestamp_evento::timestamp
          at time zone 'America/Sao_Paulo'
      end;
  end if;
end
$$;

create index if not exists eventos_passagem_timestamp_evento_idx
  on public.eventos_passagem (timestamp_evento);

create index if not exists eventos_passagem_recebido_em_idx
  on public.eventos_passagem (recebido_em);
