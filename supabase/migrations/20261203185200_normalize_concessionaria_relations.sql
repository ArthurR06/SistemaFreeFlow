-- Normaliza os vínculos de concessionárias e remove cópias redundantes.
-- Os dados originais são preservados em schema privado antes da remoção.

create schema if not exists freeflow_backup_20261203;

create table freeflow_backup_20261203.usuarios_concessionarias_antes_normalizacao as
select * from public.usuarios_concessionarias;

create table freeflow_backup_20261203.logs_acesso_antes_normalizacao as
select * from public.logs_acesso;

revoke all on schema freeflow_backup_20261203
  from public, anon, authenticated, freeflow_backend;

revoke all on table
  freeflow_backup_20261203.usuarios_concessionarias_antes_normalizacao,
  freeflow_backup_20261203.logs_acesso_antes_normalizacao
  from public, anon, authenticated, freeflow_backend;

comment on table freeflow_backup_20261203.usuarios_concessionarias_antes_normalizacao
  is 'Snapshot privado anterior à normalização dos vínculos de concessionárias em 2026-12-03.';

comment on table freeflow_backup_20261203.logs_acesso_antes_normalizacao
  is 'Snapshot privado anterior à normalização dos vínculos de concessionárias em 2026-12-03.';

do $$
begin
  if exists (
    select 1
    from public.usuarios_concessionarias u
    left join public.concessionarias c
      on c.id = u.concessionaria_ref_id
    where c.id is null
  ) then
    raise exception 'Há usuários sem concessionária válida; normalização cancelada.';
  end if;

  if exists (
    select 1
    from public.logs_acesso l
    where l.usuario_concessionaria_id is not null
      and not exists (
        select 1
        from public.usuarios_concessionarias u
        where u.id = l.usuario_concessionaria_id
      )
  ) then
    raise exception 'Há logs administrativos sem usuário correspondente; normalização cancelada.';
  end if;

  if exists (
    select 1
    from public.logs_acesso l
    join public.usuarios_concessionarias u
      on u.id = l.usuario_concessionaria_id
    join public.concessionarias c
      on c.id = u.concessionaria_ref_id
    where l.concessionaria_id is distinct from c.codigo
  ) then
    raise exception 'Há divergência entre logs e concessionárias; normalização cancelada.';
  end if;

  if exists (
    select 1
    from public.usuarios_concessionarias u
    join public.concessionarias c
      on c.id = u.concessionaria_ref_id
    where u.concessionaria_id is distinct from c.codigo
       or u.concessionaria_nome is distinct from c.nome
  ) then
    raise exception 'Há dados legados divergentes; normalização cancelada.';
  end if;
end
$$;

-- A concessionária do usuário passa a ser obtida exclusivamente pela FK.
-- As faixas autorizadas passam a ser derivadas de pontos_captura.
alter table public.usuarios_concessionarias
  drop column concessionaria_id,
  drop column concessionaria_nome,
  drop column faixas_permitidas;

-- O log administrativo já referencia o usuário; a concessionária é obtida
-- pelo caminho logs_acesso -> usuarios_concessionarias -> concessionarias.
-- Logs de clientes continuam sem vínculo administrativo.
alter table public.logs_acesso
  drop column concessionaria_id;
