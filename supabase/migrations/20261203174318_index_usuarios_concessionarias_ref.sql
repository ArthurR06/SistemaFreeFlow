-- Índice para consultas e joins pela concessionária associada ao usuário.
-- Migração aditiva e idempotente: não altera registros nem a chave estrangeira.

create index if not exists usuarios_concessionarias_concessionaria_ref_id_idx
  on public.usuarios_concessionarias using btree (concessionaria_ref_id);
