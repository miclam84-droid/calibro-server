-- NON LANCIARE — ANNULLAMENTO non autorizzato (LOTTO-12: mai lanciato per prevenzione; ogni
-- esecuzione richiede una nuova autorizzazione legata all'md5 di questo file).
-- ============================================================================
-- HACCP T1 — ANNULLAMENTO di sql/haccp_t1_locale.sql
--
-- Toglie le 4 tabelle create dal comando (locale, locale_invito, locale_membro, locale_limiti),
-- con le loro sequenze e i loro indici. NON tocca nessun'altra tabella.
--
-- SI FERMA (STOP, nessuna modifica) se:
--   - l'impronta del database non è quella attesa (nodi 7418 / Prodotti 1647);
--   - le 4 tabelle non ci sono tutte (installazione parziale o assente) o non sono tabelle vere;
--   - la struttura non è esattamente quella del comando (stessa impronta strutturale);
--   - c'è anche una sola riga in una delle 4 tabelle: dopo il comando qualcuno le ha usate, e i dati
--     del locale non si cancellano con un annullamento (decisione M8: restano al locale);
--   - un'altra tabella o vista dipende da una delle 4 (chiavi esterne o viste).
-- DROP ... RESTRICT, senza CASCADE e senza IF EXISTS. Un solo blocco, lock_timeout 5 s.
-- ============================================================================

DO $$
DECLARE
    tabelle     text[] := ARRAY['locale', 'locale_invito', 'locale_membro', 'locale_limiti'];
    relazioni   text[] := ARRAY['locale', 'locale_invito', 'locale_membro', 'locale_limiti',
                                'locale_id_seq', 'locale_invito_id_seq', 'locale_membro_id_seq',
                                'locale_pkey', 'locale_invito_pkey', 'locale_invito_token_uq',
                                'locale_invito_aperti_ix', 'locale_membro_pkey', 'locale_membro_attivo_uq',
                                'locale_membro_utente_ix', 'locale_limiti_pkey'];
    atteso      text := 'd37167875b369fb3fbdb84fdc3487f74';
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
        RAISE EXCEPTION 'HACCP-T1 ANNULLA: impronta inattesa (nodi=%, Prodotti=%). STOP, nessuna modifica.',
            n_nodi, n_prodotti;
    END IF;

    SELECT count(*) INTO n_presenti
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = 'public' AND c.relname = ANY(tabelle) AND c.relkind = 'r';
    IF n_presenti <> 4 THEN
        RAISE EXCEPTION 'HACCP-T1 ANNULLA: % tabelle vere su 4 (installazione assente o parziale). STOP, nessuna modifica.',
            n_presenti;
    END IF;

    SELECT md5(coalesce(string_agg(riga, E'\n' ORDER BY riga), '')) INTO trovato FROM (
        SELECT 'colonna ' || table_name || '.' || column_name || ' ' || data_type || ' null=' || is_nullable
               || ' default=' || coalesce(column_default, '-') AS riga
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
    ) s;
    IF trovato <> atteso THEN
        RAISE EXCEPTION 'HACCP-T1 ANNULLA: struttura diversa da quella del comando (impronta %, attesa %). STOP.',
            trovato, atteso;
    END IF;

    -- lucchetto esclusivo prima di contare le righe: nessuna scrittura può entrare nel frattempo
    LOCK TABLE locale, locale_invito, locale_membro, locale_limiti IN ACCESS EXCLUSIVE MODE;
    SELECT (SELECT count(*) FROM locale) + (SELECT count(*) FROM locale_invito)
         + (SELECT count(*) FROM locale_membro) + (SELECT count(*) FROM locale_limiti) INTO n_righe;
    IF n_righe <> 0 THEN
        RAISE EXCEPTION 'HACCP-T1 ANNULLA: % righe nelle tabelle (dati di locali veri). STOP: non si cancellano (M8).',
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
    IF n_dip <> 0 THEN
        RAISE EXCEPTION 'HACCP-T1 ANNULLA: % oggetti esterni dipendono dalle tabelle. STOP, nessuna modifica.', n_dip;
    END IF;

    DROP TABLE locale_membro RESTRICT;
    DROP TABLE locale_invito RESTRICT;
    DROP TABLE locale_limiti RESTRICT;
    DROP TABLE locale RESTRICT;

    SELECT count(*) INTO n_presenti
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = 'public' AND c.relname = ANY(relazioni);
    IF n_presenti <> 0 THEN
        RAISE EXCEPTION 'HACCP-T1 ANNULLA: verifica fallita, % relazioni ancora presenti. Annullato tutto.', n_presenti;
    END IF;
    RAISE NOTICE 'HACCP-T1 ANNULLA ok: tolte locale, locale_invito, locale_membro, locale_limiti (erano vuote).';
END
$$;
