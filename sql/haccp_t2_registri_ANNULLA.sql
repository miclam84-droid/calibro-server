-- NON LANCIARE — ANNULLAMENTO non autorizzato (LOTTO-12: mai lanciato per prevenzione; ogni
-- esecuzione richiede una nuova autorizzazione legata all'md5 di questo file).
-- ============================================================================
-- HACCP T2 — ANNULLAMENTO di sql/haccp_t2_registri.sql
--
-- Toglie le 6 tabelle create dal comando (haccp_nc_verifica, haccp_controfirma, haccp_nc_chiusura,
-- haccp_nc, haccp_registrazione, haccp_punto), con le loro sequenze, i loro indici e i loro trigger, poi le
-- 5 funzioni (haccp_esito, haccp_solo_aggiunta, haccp_registrazione_controlla,
-- haccp_membro_controlla, haccp_nc_apri). NON tocca le tabelle della T1 né nessun'altra tabella.
--
-- SI FERMA (STOP, nessuna modifica) se:
--   - l'impronta del database non è quella attesa (nodi 7418 / Prodotti 1647);
--   - le 6 tabelle non ci sono tutte (installazione parziale o assente) o non sono tabelle vere;
--   - la struttura non è esattamente quella del comando (stessa impronta strutturale);
--   - c'è anche una sola riga in una delle 6 tabelle: i registri di un locale non si cancellano
--     con un annullamento (decisione M8: restano al locale; e il registro è solo in aggiunta);
--   - un'altra tabella o vista dipende da una delle 6 (chiavi esterne, viste o regole);
--   - un trigger o un vincolo di un'altra tabella usa una delle 5 funzioni.
-- DROP ... RESTRICT, senza CASCADE e senza IF EXISTS. Un solo blocco, lock_timeout 5 s.
-- ============================================================================

DO $$
DECLARE
    tabelle     text[] := ARRAY['haccp_punto', 'haccp_registrazione', 'haccp_nc', 'haccp_nc_chiusura',
                                'haccp_controfirma', 'haccp_nc_verifica'];
    funzioni    text[] := ARRAY['haccp_esito', 'haccp_solo_aggiunta', 'haccp_registrazione_controlla',
                                'haccp_membro_controlla', 'haccp_nc_apri'];
    relazioni   text[] := ARRAY['haccp_punto', 'haccp_registrazione', 'haccp_nc', 'haccp_nc_chiusura',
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
                                'haccp_nc_verifica_pkey', 'haccp_nc_verifica_nc_uq'];
    atteso      text := 'ddbdc8b90d60d7f584a936787b866e34';
    n_nodi      bigint;
    n_prodotti  bigint;
    n_presenti  int;
    n_righe     bigint;
    n_dip       int;
    trovato     text;
BEGIN
    SET LOCAL lock_timeout = '5s';
    SET LOCAL search_path = public, pg_catalog;

    SELECT count(*) INTO n_nodi FROM nodes;
    SELECT count(*) INTO n_prodotti FROM nodes WHERE type = 'Prodotto';
    IF n_nodi <> 7418 OR n_prodotti <> 1647 THEN
        RAISE EXCEPTION 'HACCP-T2 ANNULLA: impronta inattesa (nodi=%, Prodotti=%). STOP, nessuna modifica.',
            n_nodi, n_prodotti;
    END IF;

    SELECT count(*) INTO n_presenti
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = 'public' AND c.relname = ANY(tabelle) AND c.relkind = 'r';
    IF n_presenti <> 6 THEN
        RAISE EXCEPTION 'HACCP-T2 ANNULLA: % tabelle vere su 6 (installazione assente o parziale). STOP, nessuna modifica.',
            n_presenti;
    END IF;

    SELECT md5(coalesce(string_agg(riga, E'\n' ORDER BY riga), '')) INTO trovato FROM (
        SELECT 'colonna ' || table_name || '.' || column_name || ' ' || data_type
               || ' (' || coalesce(numeric_precision::text, '-') || ',' || coalesce(numeric_scale::text, '-') || ')'
               || ' null=' || is_nullable || ' default=' || coalesce(column_default, '-')
               || ' generata=' || coalesce(generation_expression, '-') AS riga
          FROM information_schema.columns
         WHERE table_schema = 'public' AND table_name = ANY(tabelle)
        UNION ALL
        SELECT 'vincolo ' || t.relname || ' ' || k.conname || ' ' || k.contype::text || ' ' || pg_get_constraintdef(k.oid)
          FROM pg_constraint k JOIN pg_class t ON t.oid = k.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace
         WHERE n.nspname = 'public' AND t.relname = ANY(tabelle)
           AND k.contype <> 'n'  -- PG18 mette anche i NOT NULL in pg_constraint: già coperti dalle colonne
        UNION ALL
        SELECT 'indice ' || t.relname || ' ' || i.relname || ' ' || pg_get_indexdef(i.oid)
          FROM pg_index x JOIN pg_class i ON i.oid = x.indexrelid JOIN pg_class t ON t.oid = x.indrelid
               JOIN pg_namespace n ON n.oid = t.relnamespace
         WHERE n.nspname = 'public' AND t.relname = ANY(tabelle)
        UNION ALL
        SELECT 'trigger ' || t.relname || ' ' || g.tgname || ' abilitato=' || g.tgenabled::text || ' '
               || pg_get_triggerdef(g.oid)
          FROM pg_trigger g JOIN pg_class t ON t.oid = g.tgrelid JOIN pg_namespace n ON n.oid = t.relnamespace
         WHERE n.nspname = 'public' AND t.relname = ANY(tabelle) AND NOT g.tgisinternal
        UNION ALL
        SELECT 'rls ' || t.relname || ' attiva=' || t.relrowsecurity::text || ' forzata=' || t.relforcerowsecurity::text
          FROM pg_class t JOIN pg_namespace n ON n.oid = t.relnamespace
         WHERE n.nspname = 'public' AND t.relname = ANY(tabelle)
        UNION ALL
        SELECT 'policy ' || t.relname || ' ' || p.polname || ' ' || p.polcmd::text || ' ' || p.polpermissive::text
               || ' ' || p.polroles::text || ' ' || coalesce(pg_get_expr(p.polqual, p.polrelid), '-')
               || ' ' || coalesce(pg_get_expr(p.polwithcheck, p.polrelid), '-')
          FROM pg_policy p JOIN pg_class t ON t.oid = p.polrelid JOIN pg_namespace n ON n.oid = t.relnamespace
         WHERE n.nspname = 'public' AND t.relname = ANY(tabelle)
        UNION ALL
        SELECT 'regola ' || t.relname || ' ' || w.rulename || ' ' || pg_get_ruledef(w.oid)
          FROM pg_rewrite w JOIN pg_class t ON t.oid = w.ev_class JOIN pg_namespace n ON n.oid = t.relnamespace
         WHERE n.nspname = 'public' AND t.relname = ANY(tabelle)
        UNION ALL
        SELECT 'funzione ' || p.proname || ' ' || pg_get_functiondef(p.oid)
          FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
         WHERE n.nspname = 'public' AND p.proname = ANY(funzioni)
    ) s;
    IF trovato <> atteso THEN
        RAISE EXCEPTION 'HACCP-T2 ANNULLA: struttura diversa da quella del comando (impronta %, attesa %). STOP.',
            trovato, atteso;
    END IF;

    -- lucchetto esclusivo prima di contare le righe: nessuna scrittura può entrare nel frattempo
    LOCK TABLE haccp_punto, haccp_registrazione, haccp_nc, haccp_nc_chiusura, haccp_controfirma,
        haccp_nc_verifica IN ACCESS EXCLUSIVE MODE;
    SELECT (SELECT count(*) FROM haccp_punto) + (SELECT count(*) FROM haccp_registrazione)
         + (SELECT count(*) FROM haccp_nc) + (SELECT count(*) FROM haccp_nc_chiusura)
         + (SELECT count(*) FROM haccp_controfirma) + (SELECT count(*) FROM haccp_nc_verifica) INTO n_righe;
    IF n_righe <> 0 THEN
        RAISE EXCEPTION 'HACCP-T2 ANNULLA: % righe nelle tabelle (registri di locali veri). STOP: non si cancellano (M8).',
            n_righe;
    END IF;

    -- dipendenze dall'esterno: chiavi esterne da altre tabelle, viste o regole
    SELECT count(*) INTO n_dip
      FROM pg_constraint k JOIN pg_class r ON r.oid = k.confrelid JOIN pg_class t ON t.oid = k.conrelid
     WHERE k.contype = 'f' AND r.relname = ANY(tabelle) AND NOT (t.relname = ANY(tabelle));
    SELECT n_dip + count(*) INTO n_dip
      FROM pg_depend d JOIN pg_rewrite w ON w.oid = d.objid JOIN pg_class v ON v.oid = w.ev_class
           JOIN pg_class r ON r.oid = d.refobjid
     WHERE d.classid = 'pg_rewrite'::regclass AND r.relname = ANY(tabelle) AND NOT (v.relname = ANY(tabelle));
    -- trigger di altre tabelle che usano le funzioni
    SELECT n_dip + count(*) INTO n_dip
      FROM pg_trigger g JOIN pg_proc p ON p.oid = g.tgfoid JOIN pg_namespace pn ON pn.oid = p.pronamespace
           JOIN pg_class t ON t.oid = g.tgrelid
     WHERE pn.nspname = 'public' AND p.proname = ANY(funzioni) AND NOT (t.relname = ANY(tabelle));
    -- vincoli di altre tabelle che usano le funzioni (es. un CHECK con haccp_esito)
    SELECT n_dip + count(*) INTO n_dip
      FROM pg_depend d JOIN pg_constraint k ON k.oid = d.objid JOIN pg_class t ON t.oid = k.conrelid
           JOIN pg_proc p ON p.oid = d.refobjid JOIN pg_namespace pn ON pn.oid = p.pronamespace
     WHERE d.classid = 'pg_constraint'::regclass AND d.refclassid = 'pg_proc'::regclass
       AND pn.nspname = 'public' AND p.proname = ANY(funzioni) AND NOT (t.relname = ANY(tabelle));
    IF n_dip <> 0 THEN
        RAISE EXCEPTION 'HACCP-T2 ANNULLA: % oggetti esterni dipendono dalle tabelle o dalle funzioni. STOP, nessuna modifica.', n_dip;
    END IF;

    DROP TABLE haccp_nc_verifica RESTRICT;
    DROP TABLE haccp_controfirma RESTRICT;
    DROP TABLE haccp_nc_chiusura RESTRICT;
    DROP TABLE haccp_nc RESTRICT;
    DROP TABLE haccp_registrazione RESTRICT;
    DROP TABLE haccp_punto RESTRICT;
    DROP FUNCTION haccp_nc_apri() RESTRICT;
    DROP FUNCTION haccp_membro_controlla() RESTRICT;
    DROP FUNCTION haccp_registrazione_controlla() RESTRICT;
    DROP FUNCTION haccp_solo_aggiunta() RESTRICT;
    DROP FUNCTION haccp_esito(text, numeric, integer, boolean, numeric, numeric, integer) RESTRICT;

    SELECT count(*) INTO n_presenti
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = 'public' AND c.relname = ANY(relazioni);
    SELECT n_presenti + count(*) INTO n_presenti
      FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
     WHERE n.nspname = 'public' AND p.proname = ANY(funzioni);
    IF n_presenti <> 0 THEN
        RAISE EXCEPTION 'HACCP-T2 ANNULLA: verifica fallita, % oggetti ancora presenti. Annullato tutto.', n_presenti;
    END IF;
    RAISE NOTICE 'HACCP-T2 ANNULLA ok: tolte haccp_punto, haccp_registrazione, haccp_nc, haccp_nc_chiusura, haccp_controfirma, haccp_nc_verifica (erano vuote) e le 5 funzioni.';
END
$$;
