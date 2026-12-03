-- Snapshot operacional para permitir restaurar os valores originais de timestamp_evento
-- caso seja necessário reverter a conversão de texto para timestamptz.
-- O schema fica fora do schema público da API e sem acesso pelo backend.

create schema if not exists freeflow_backup_20261203;
revoke all on schema freeflow_backup_20261203 from public, anon, authenticated, freeflow_backend;

create table freeflow_backup_20261203.eventos_passagem_antes_timezone as
select * from public.eventos_passagem;

revoke all on table freeflow_backup_20261203.eventos_passagem_antes_timezone
from public, anon, authenticated, freeflow_backend;
