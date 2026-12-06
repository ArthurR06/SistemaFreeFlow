-- Os horários antigos das cobranças sem offset foram gravados em UTC.
-- A conversão também preserva o offset explícito dos horários de cadastro.
do $$
declare
  formato_iso constant text :=
    '^[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}:[0-9]{2}([.][0-9]{1,6})?(Z|[+-][0-9]{2}(:?[0-9]{2})?)?$';
begin
  perform set_config('lock_timeout', '5s', true);
  perform set_config('TimeZone', 'UTC', true);
  lock table public.cobrancas, public.usuarios_concessionarias in access exclusive mode;

  if exists (
    select 1 from public.cobrancas
    where timestamp_criacao !~* formato_iso
       or not pg_input_is_valid(timestamp_criacao, 'timestamp with time zone')
  ) then
    raise exception 'As datas de criação das cobranças contêm um formato inválido.';
  end if;

  if exists (
    select 1 from public.usuarios_concessionarias
    where criado_em !~* formato_iso
       or not pg_input_is_valid(criado_em, 'timestamp with time zone')
  ) then
    raise exception 'As datas de criação dos usuários contêm um formato inválido.';
  end if;

  alter table public.cobrancas
    alter column timestamp_criacao type timestamptz using timestamp_criacao::timestamptz,
    alter column timestamp_criacao set default now();

  alter table public.usuarios_concessionarias
    alter column criado_em type timestamptz using criado_em::timestamptz,
    alter column criado_em set default now();
end $$;
