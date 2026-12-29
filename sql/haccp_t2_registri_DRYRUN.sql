-- NON LANCIARE senza autorizzazione (LOTTO-1: ogni passo si autorizza a parte). SOLA LETTURA.
-- ============================================================================
-- HACCP T2 — DRY-RUN di sql/haccp_t2_registri.sql (LOTTO-8)
--
-- UNA SOLA SELECT (per la console di Railway): nessun BEGIN, nessun SET, nessun blocco DO, nessun DDL,
-- nessuna funzione che scrive. Si può anche racchiudere in BEGIN TRANSACTION READ ONLY; … ROLLBACK;
-- (i test la eseguono anche così: Postgres rifiuterebbe qualunque scrittura).
-- Nomi delle tabelle qualificati con lo schema; le impronte strutturali si calcolano come nel comando
-- e valgono con lo schema public nel search_path (lo controlla la riga «search_path»).
--
-- Restituisce una riga per controllo: (controllo, ok, dettaglio). L'ultima riga, «esito», dice che
-- cosa farebbe il comando:
--   ok = true  e dettaglio «crea»             → le 6 tabelle mancano, niente omonimi: il comando le crea;
--   ok = true  e dettaglio «nessuna modifica» → le 6 tabelle ci sono già con la struttura attesa;
--   ok = false                                → il comando si fermerebbe (vedi le righe con ok = false).
-- Impronte attese: T1 ef540076ab0c53fbd138992d2232d5fd, T2 ddbdc8b90d60d7f584a936787b866e34 (le stesse del comando).
-- ============================================================================

WITH
par AS (
    SELECT ARRAY['haccp_punto', 'haccp_registrazione', 'haccp_nc', 'haccp_nc_chiusura',
                 'haccp_controfirma', 'haccp_nc_verifica']::text[] AS tabelle,
           ARRAY['haccp_esito', 'haccp_solo_aggiunta', 'haccp_registrazione_controlla',
                 'haccp_membro_controlla', 'haccp_nc_apri']::text[] AS funzioni,
           ARRAY['locale', 'locale_invito', 'locale_membro', 'locale_limiti']::text[] AS t1,
           ARRAY['haccp_punto', 'haccp_registrazione', 'haccp_nc', 'haccp_nc_chiusura',
                 'haccp_controfirma', 'haccp_nc_verifica',
                 'haccp_punto_id_seq', 'haccp_registrazione_id_seq', 'haccp_nc_id_seq',
                 'haccp_nc_chiusura_id_seq', 'haccp_controfirma_id_seq', 'haccp_nc_verifica_id_seq',
                 'haccp_punto_pkey', 'haccp_punto_id_locale_uq', 'haccp_punto_locale_ix',
                 'haccp_registrazione_pkey', 'haccp_registrazione_id_locale_uq',
                 'haccp_registrazione_id_locale_punto_uq', 'haccp_registrazione_chiave_uq',
                 'haccp_registrazione_corregge_uq', 'haccp_registrazione_giorno_ix',
                 'haccp_nc_pkey', 'haccp_nc_id_locale_uq', 'haccp_nc_registrazione_uq',
                 'haccp_nc_locale_ix',
                 'haccp_nc_chiusura_pkey', 'haccp_nc_chiusura_nc_uq',
                 'haccp_controfirma_pkey', 'haccp_controfirma_uq',
                 'haccp_nc_verifica_pkey', 'haccp_nc_verifica_nc_uq']::text[] AS relazioni,
           'ef540076ab0c53fbd138992d2232d5fd'::text AS atteso_t1,
           'ddbdc8b90d60d7f584a936787b866e34'::text AS atteso
),
impronta AS (
    SELECT (SELECT count(*) FROM public.nodes) AS nodi,
           (SELECT count(*) FROM public.nodes WHERE type = 'Prodotto') AS prodotti
),
t1_presenti AS (
    SELECT c.relname
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace, par
     WHERE n.nspname = 'public' AND c.relname = ANY(par.t1) AND c.relkind = 'r'
),
presenti AS (
    SELECT c.relname, c.relkind
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace, par
     WHERE n.nspname = 'public' AND c.relname = ANY(par.tabelle)
),
omonimi AS (
    SELECT c.relname || '(' || c.relkind::text || ')' AS nome
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace, par
     WHERE n.nspname = 'public' AND c.relname = ANY(par.relazioni)
    UNION ALL
    SELECT t.typname || '(tipo)'
      FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace, par
     WHERE n.nspname = 'public' AND t.typname = ANY(par.tabelle) AND t.typrelid = 0
    UNION ALL
    SELECT p.proname || '(funzione)'
      FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace, par
     WHERE n.nspname = 'public' AND p.proname = ANY(par.funzioni)
),
struttura_t1 AS (
    SELECT md5(coalesce(string_agg(riga, E'\n' ORDER BY riga), '')) AS trovato FROM (
            SELECT 'colonna ' || table_name || '.' || column_name || ' ' || data_type || ' null=' || is_nullable
                   || ' default=' || coalesce(column_default, '-') AS riga
              FROM information_schema.columns, par
             WHERE table_schema = 'public' AND table_name = ANY(par.t1)
            UNION ALL
            SELECT 'vincolo ' || t.relname || ' ' || k.conname || ' ' || k.contype::text || ' ' || pg_get_constraintdef(k.oid)
              FROM pg_constraint k JOIN pg_class t ON t.oid = k.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace, par
             WHERE n.nspname = 'public' AND t.relname = ANY(par.t1) AND k.contype <> 'n'
            UNION ALL
            SELECT 'indice ' || t.relname || ' ' || i.relname || ' ' || pg_get_indexdef(i.oid)
              FROM pg_index x JOIN pg_class i ON i.oid = x.indexrelid JOIN pg_class t ON t.oid = x.indrelid
                   JOIN pg_namespace n ON n.oid = t.relnamespace, par
             WHERE n.nspname = 'public' AND t.relname = ANY(par.t1)
            UNION ALL
            SELECT 'trigger ' || t.relname || ' ' || g.tgname || ' abilitato=' || g.tgenabled::text || ' '
                   || pg_get_triggerdef(g.oid)
              FROM pg_trigger g JOIN pg_class t ON t.oid = g.tgrelid JOIN pg_namespace n ON n.oid = t.relnamespace, par
             WHERE n.nspname = 'public' AND t.relname = ANY(par.t1) AND NOT g.tgisinternal
            UNION ALL
            SELECT 'rls ' || t.relname || ' attiva=' || t.relrowsecurity::text || ' forzata=' || t.relforcerowsecurity::text
              FROM pg_class t JOIN pg_namespace n ON n.oid = t.relnamespace, par
             WHERE n.nspname = 'public' AND t.relname = ANY(par.t1)
            UNION ALL
            SELECT 'policy ' || t.relname || ' ' || p.polname || ' ' || p.polcmd::text || ' ' || p.polpermissive::text
                   || ' ' || p.polroles::text || ' ' || coalesce(pg_get_expr(p.polqual, p.polrelid), '-')
                   || ' ' || coalesce(pg_get_expr(p.polwithcheck, p.polrelid), '-')
              FROM pg_policy p JOIN pg_class t ON t.oid = p.polrelid JOIN pg_namespace n ON n.oid = t.relnamespace, par
             WHERE n.nspname = 'public' AND t.relname = ANY(par.t1)
            UNION ALL
            SELECT 'regola ' || t.relname || ' ' || w.rulename || ' ' || pg_get_ruledef(w.oid)
              FROM pg_rewrite w JOIN pg_class t ON t.oid = w.ev_class JOIN pg_namespace n ON n.oid = t.relnamespace, par
             WHERE n.nspname = 'public' AND t.relname = ANY(par.t1)
            UNION ALL
            SELECT 'funzione ' || p.proname || ' ' || pg_get_functiondef(p.oid)
              FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace, par
             WHERE n.nspname = 'public' AND p.proname = 'locale_almeno_un_titolare'
    ) s
),
struttura AS (
    SELECT md5(coalesce(string_agg(riga, E'\n' ORDER BY riga), '')) AS trovato FROM (
            SELECT 'colonna ' || table_name || '.' || column_name || ' ' || data_type
                   || ' (' || coalesce(numeric_precision::text, '-') || ',' || coalesce(numeric_scale::text, '-') || ')'
                   || ' null=' || is_nullable || ' default=' || coalesce(column_default, '-')
                   || ' generata=' || coalesce(generation_expression, '-') AS riga
              FROM information_schema.columns, par
             WHERE table_schema = 'public' AND table_name = ANY(par.tabelle)
            UNION ALL
            SELECT 'vincolo ' || t.relname || ' ' || k.conname || ' ' || k.contype::text || ' ' || pg_get_constraintdef(k.oid)
              FROM pg_constraint k JOIN pg_class t ON t.oid = k.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace, par
             WHERE n.nspname = 'public' AND t.relname = ANY(par.tabelle)
               AND k.contype <> 'n'  -- PG18 mette anche i NOT NULL in pg_constraint: già coperti dalle colonne
            UNION ALL
            SELECT 'indice ' || t.relname || ' ' || i.relname || ' ' || pg_get_indexdef(i.oid)
              FROM pg_index x JOIN pg_class i ON i.oid = x.indexrelid JOIN pg_class t ON t.oid = x.indrelid
                   JOIN pg_namespace n ON n.oid = t.relnamespace, par
             WHERE n.nspname = 'public' AND t.relname = ANY(par.tabelle)
            UNION ALL
            SELECT 'trigger ' || t.relname || ' ' || g.tgname || ' abilitato=' || g.tgenabled::text || ' '
                   || pg_get_triggerdef(g.oid)
              FROM pg_trigger g JOIN pg_class t ON t.oid = g.tgrelid JOIN pg_namespace n ON n.oid = t.relnamespace, par
             WHERE n.nspname = 'public' AND t.relname = ANY(par.tabelle) AND NOT g.tgisinternal
            UNION ALL
            SELECT 'rls ' || t.relname || ' attiva=' || t.relrowsecurity::text || ' forzata=' || t.relforcerowsecurity::text
              FROM pg_class t JOIN pg_namespace n ON n.oid = t.relnamespace, par
             WHERE n.nspname = 'public' AND t.relname = ANY(par.tabelle)
            UNION ALL
            SELECT 'policy ' || t.relname || ' ' || p.polname || ' ' || p.polcmd::text || ' ' || p.polpermissive::text
                   || ' ' || p.polroles::text || ' ' || coalesce(pg_get_expr(p.polqual, p.polrelid), '-')
                   || ' ' || coalesce(pg_get_expr(p.polwithcheck, p.polrelid), '-')
              FROM pg_policy p JOIN pg_class t ON t.oid = p.polrelid JOIN pg_namespace n ON n.oid = t.relnamespace, par
             WHERE n.nspname = 'public' AND t.relname = ANY(par.tabelle)
            UNION ALL
            SELECT 'regola ' || t.relname || ' ' || w.rulename || ' ' || pg_get_ruledef(w.oid)
              FROM pg_rewrite w JOIN pg_class t ON t.oid = w.ev_class JOIN pg_namespace n ON n.oid = t.relnamespace, par
             WHERE n.nspname = 'public' AND t.relname = ANY(par.tabelle)
            UNION ALL
            SELECT 'funzione ' || p.proname || ' ' || pg_get_functiondef(p.oid)
              FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace, par
             WHERE n.nspname = 'public' AND p.proname = ANY(funzioni)
    ) s
),
controlli AS (
    SELECT 1 AS ord, 'database' AS controllo, true AS ok,
           current_database() || ' / schema ' || coalesce(current_schema(), '-') || ' / search_path '
               || current_setting('search_path') || ' / sola lettura ' || current_setting('transaction_read_only')
               AS dettaglio
    UNION ALL
    SELECT 2, 'search_path', 'public' = ANY(current_schemas(false)),
           'lo schema public deve essere nel search_path (le impronte strutturali si calcolano così)'
    UNION ALL
    SELECT 3, 'impronta', (nodi = 7418 AND prodotti = 1647),
           'nodi=' || nodi || ' Prodotti=' || prodotti || ' (attesi 7418 e 1647)' FROM impronta
    UNION ALL
    SELECT 4, 't1_presente', (SELECT count(*) FROM t1_presenti) = 4,
           coalesce((SELECT string_agg(relname, ', ' ORDER BY relname) FROM t1_presenti), 'nessuna')
               || ' (servono le 4 tabelle della T1: sql/haccp_t1_locale.sql)'
    UNION ALL
    SELECT 5, 't1_struttura', trovato = (SELECT atteso_t1 FROM par),
           'impronta T1 trovata ' || trovato || ' / attesa ' || (SELECT atteso_t1 FROM par) FROM struttura_t1
    UNION ALL
    SELECT 6, 'tabelle_presenti', (SELECT count(*) FROM presenti) IN (0, 6),
           coalesce((SELECT string_agg(relname || '=' || relkind::text, ', ' ORDER BY relname) FROM presenti), 'nessuna')
               || ' (ammesso: nessuna oppure tutte e 6)'
    UNION ALL
    SELECT 7, 'tipo_relazioni', NOT EXISTS (SELECT 1 FROM presenti WHERE relkind <> 'r'),
           'le tabelle presenti devono essere tabelle vere (relkind r)'
    UNION ALL
    SELECT 8, 'omonimi', ((SELECT count(*) FROM presenti) > 0 OR NOT EXISTS (SELECT 1 FROM omonimi)),
           coalesce((SELECT string_agg(nome, ', ' ORDER BY nome) FROM omonimi), 'nessuno')
    UNION ALL
    SELECT 9, 'struttura', ((SELECT count(*) FROM presenti) = 0 OR trovato = (SELECT atteso FROM par)),
           'impronta T2 trovata ' || trovato || ' / attesa ' || (SELECT atteso FROM par) FROM struttura
)
SELECT controllo, ok, dettaglio FROM (
    SELECT ord, controllo, ok, dettaglio FROM controlli
    UNION ALL
    SELECT 99, 'esito', bool_and(ok),
           CASE WHEN NOT bool_and(ok) THEN 'il comando si fermerebbe: vedi le righe con ok = false'
                WHEN (SELECT count(*) FROM presenti) = 6 THEN 'nessuna modifica (già presenti con la struttura attesa)'
                ELSE 'crea (le 6 tabelle mancano, nessun omonimo)' END
      FROM controlli
) z ORDER BY ord;
