-- Etapa 2: retirar os atributos redundantes após a aplicação nova estar ativa.
-- O vínculo oficial é usuarios_concessionarias.concessionaria_ref_id.
-- As faixas permitidas são derivadas dos pontos de captura associados.

do $$
begin
  if exists (
    select 1
    from public.usuarios_concessionarias u
    left join public.concessionarias c
      on c.id = u.concessionaria_ref_id
    where c.id is null
  ) then
    raise exception 'Há usuários sem concessionária válida; remoção cancelada.';
  end if;

  if exists (
    select 1
    from public.logs_acesso l
    where l.usuario_concessionaria_id is not null
      and not exists (
        select 1 from public.usuarios_concessionarias u
        where u.id = l.usuario_concessionaria_id
      )
  ) then
    raise exception 'Há logs administrativos sem usuário correspondente; remoção cancelada.';
  end if;
end
$$;

alter table public.usuarios_concessionarias
  drop column concessionaria_id,
  drop column concessionaria_nome,
  drop column faixas_permitidas;

-- O log administrativo identifica a concessionária pelo relacionamento
-- com o usuário; registros de clientes não possuem concessionária.
alter table public.logs_acesso
  drop column concessionaria_id;
