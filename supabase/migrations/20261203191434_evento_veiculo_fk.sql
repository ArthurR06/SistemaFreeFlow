-- Formaliza o vínculo entre eventos de passagem e veículos cadastrados.
-- O UID bruto continua armazenado para rastreabilidade de tags não cadastradas.

alter table public.eventos_passagem
  add column if not exists veiculo_id bigint;

update public.eventos_passagem e
set veiculo_id = v.id
from public.veiculos v
where e.veiculo_id is null
  and upper(trim(e.id_veiculo)) = upper(trim(v.uid_rfid));

do $$
begin
  if not exists (
    select 1
    from pg_constraint
    where conname = 'eventos_passagem_veiculo_id_fkey'
      and conrelid = 'public.eventos_passagem'::regclass
  ) then
    alter table public.eventos_passagem
      add constraint eventos_passagem_veiculo_id_fkey
      foreign key (veiculo_id)
      references public.veiculos(id)
      on delete restrict;
  end if;
end
$$;

create index if not exists eventos_passagem_veiculo_id_idx
  on public.eventos_passagem (veiculo_id, timestamp_evento desc);

comment on column public.eventos_passagem.id_veiculo is
  'UID RFID recebido do dispositivo, preservado mesmo quando a tag ainda não possui cadastro.';

comment on column public.eventos_passagem.veiculo_id is
  'Chave estrangeira opcional para o veículo cadastrado correspondente ao UID RFID.';
