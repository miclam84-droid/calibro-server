-- Conta le righe di ogni tabella dello schema public. Solo lettura.
-- Uscita: una riga "tabella<TAB>righe" per tabella (psql -At -F tab).
SELECT string_agg(format('SELECT %L, count(*) FROM public.%I', table_name, table_name),
                  E'\nUNION ALL ' ORDER BY table_name) || ';'
FROM information_schema.tables
WHERE table_schema = 'public' AND table_type = 'BASE TABLE';
