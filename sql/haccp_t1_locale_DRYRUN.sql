-- NON LANCIARE senza autorizzazione (LOTTO-1: ogni passo si autorizza a parte). SOLA LETTURA.
-- ============================================================================
-- HACCP T1 — DRY-RUN di sql/haccp_t1_locale.sql (LOTTO-8: SELECT in sola lettura)
--
-- Non crea, non modifica e non cancella niente: la transazione è READ ONLY, quindi Postgres
-- rifiuterebbe qualunque scrittura anche se qualcuno ne aggiungesse una per sbaglio. Alla fine
-- ROLLBACK. Nessun blocco DO, nessun DDL.
--
-- Restituisce una riga per controllo: (controllo, ok, dettaglio). L'ultima riga, «esito», dice che
-- cosa farebbe il comando:
--   ok = true  e dettaglio «crea»          → le 4 tabelle mancano, niente omonimi: il comando le crea;
--   ok = true  e dettaglio «nessuna modifica» → le 4 tabelle ci sono già con la struttura attesa;
--   ok = false                              → il comando si fermerebbe (vedi le righe con ok = false).
-- L'impronta strutturale attesa è la stessa del comando (stessa query: colonne, vincoli, indici,
-- trigger con il loro stato, RLS, policy, regole e definizione della funzione del trigger).
-- ============================================================================

BEGIN TRANSACTION READ ONLY;
SET LOCAL search_path = public, pg_catalog;

WITH
par AS (
    SELECT ARRAY['locale', 'locale_invito', 'locale_membro', 'locale_limiti']::text[] AS tabelle,
           ARRAY['locale', 'locale_invito', 'locale_membro', 'locale_limiti',
                 'locale_id_seq', 'locale_invito_id_seq', 'locale_membro_id_seq',
                 'locale_pkey', 'locale_invito_pkey', 'locale_invito_token_uq',
                 'locale_invito_aperti_ix', 'locale_membro_pkey', 'locale_membro_attivo_uq',
                 'locale_membro_utente_ix', 'locale_limiti_pkey']::text[] AS relazioni,
           'ef540076ab0c53fbd138992d2232d5fd'::text AS atteso
),
impronta AS (
    SELECT (SELECT count(*) FROM nodes) AS nodi,
           (SELECT count(*) FROM nodes WHERE type = 'Prodotto') AS prodotti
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
      FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
     WHERE n.nspname = 'public' AND p.proname = 'locale_almeno_un_titolare'
),
struttura AS (
    SELECT md5(coalesce(string_agg(riga, E'\n' ORDER BY riga), '')) AS trovato FROM (
        SELECT 'colonna ' || table_name || '.' || column_name || ' ' || data_type || ' null=' || is_nullable
               || ' default=' || coalesce(column_default, '-') AS riga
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
          FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
         WHERE n.nspname = 'public' AND p.proname = 'locale_almeno_un_titolare'
    ) s
),
controlli AS (
    SELECT 1 AS ord, 'database' AS controllo, true AS ok,
           current_database() || ' / schema ' || current_schema() || ' / search_path ' || current_setting('search_path')
               || ' / sola lettura ' || current_setting('transaction_read_only') AS dettaglio
    UNION ALL
    SELECT 2, 'impronta', (nodi = 7418 AND prodotti = 1647),
           'nodi=' || nodi || ' Prodotti=' || prodotti || ' (attesi 7418 e 1647)' FROM impronta
    UNION ALL
    SELECT 3, 'tabelle_presenti', (SELECT count(*) FROM presenti) IN (0, 4),
           coalesce((SELECT string_agg(relname || '=' || relkind::text, ', ' ORDER BY relname) FROM presenti), 'nessuna')
               || ' (ammesso: nessuna oppure tutte e 4)'
    UNION ALL
    SELECT 4, 'tipo_relazioni', NOT EXISTS (SELECT 1 FROM presenti WHERE relkind <> 'r'),
           'le tabelle presenti devono essere tabelle vere (relkind r)'
    UNION ALL
    SELECT 5, 'omonimi', ((SELECT count(*) FROM presenti) > 0 OR NOT EXISTS (SELECT 1 FROM omonimi)),
           coalesce((SELECT string_agg(nome, ', ' ORDER BY nome) FROM omonimi), 'nessuno')
    UNION ALL
    SELECT 6, 'struttura', ((SELECT count(*) FROM presenti) = 0 OR trovato = (SELECT atteso FROM par)),
           'impronta trovata ' || trovato || ' / attesa ' || (SELECT atteso FROM par) FROM struttura
    UNION ALL
    SELECT 7, 'utenti', to_regclass('public.utenti') IS NOT NULL,
           'tabella utenti presente (le rotte leggono l''account da sessioni/utenti; nessuna chiave esterna)'
)
SELECT controllo, ok, dettaglio FROM (
    SELECT ord, controllo, ok, dettaglio FROM controlli
    UNION ALL
    SELECT 99, 'esito', bool_and(ok),
           CASE WHEN NOT bool_and(ok) THEN 'il comando si fermerebbe: vedi le righe con ok = false'
                WHEN (SELECT count(*) FROM presenti) = 4 THEN 'nessuna modifica (già presenti con la struttura attesa)'
                ELSE 'crea (le 4 tabelle mancano, nessun omonimo)' END
      FROM controlli
) z ORDER BY ord;

ROLLBACK;
