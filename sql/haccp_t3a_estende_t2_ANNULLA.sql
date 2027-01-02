-- NON LANCIARE — ANNULLAMENTO non autorizzato (LOTTO-12: mai lanciato per prevenzione; ogni
-- esecuzione richiede una nuova autorizzazione legata all'md5 di questo file).
-- PRIMA DI TUTTO (R5): il DRY-RUN T3a, riga «uso_t3a».
--   uso_t3a = 0 (prima del primo uso) → ritirare il deploy della PR-A (tornare al deploy precedente su
--                                        Railway), POI questo file;
--   uso_t3a > 0 (dopo il primo uso)   → NON ritirare il deploy e NON lanciare questo file (si fermerebbe):
--                                        il ritorno è SOLO IN AVANTI, con una correzione in una nuova PR sul
--                                        codice della PR-A (HACCP_T3A_SPENTO=1 nasconde le funzioni nuove e
--                                        continua a leggere ed esportare il registro). Il codice precedente
--                                        alla PR-A non legge i registri con la T3a (500 su oggi, PDF e CSV).
-- Ordine di ritorno generale: annullamento T3c → T3b → T3a → T2.
-- ============================================================================
-- HACCP T3a — ANNULLAMENTO di sql/haccp_t3a_estende_t2.sql (progetto T3 v2.1, §5.1)
--
-- Riporta le tabelle T2 ESATTAMENTE all'impronta T2 ddbdc8b90d60d7f584a936787b866e34 (FUNZIONI_T2):
--   - i 5 vincoli riscritti tornano al testo esatto di sql/haccp_t2_registri.sql (stesso nome);
--   - i 5 vincoli nuovi si tolgono;
--   - haccp_registrazione_controlla() torna al corpo T2 copiato byte per byte dal file T2 (l'impronta
--     contiene pg_get_functiondef, che conserva anche gli spazi; un test confronta i due testi);
--   - le 7 colonne si tolgono; haccp_esito2() si toglie (RESTRICT).
-- ULTIMA ISTRUZIONE: ricalcola l'impronta T2; se non è ddbdc8b90d60d7f584a936787b866e34 (o se
-- haccp_esito2 esiste ancora) → RAISE: l'annullamento si annulla da solo, nessuna modifica.
--
-- SI FERMA (STOP, nessuna modifica) se:
--   - l'impronta del database non è quella attesa (nodi 7418 / Prodotti 1647);
--   - la T3b è presente (haccp_piano o haccp_piano_versione): prima va annullata la T3b;
--   - lo stato non è esattamente «T2 + T3a» (impronta b7164e02bc3cf671fa3fb3cb449abec6, FUNZIONI_T3A);
--   - c'è anche una sola riga di tipo «cottura» o con una delle 7 colonne nuove non NULL (dopo un
--     lucchetto esclusivo sulle due tabelle, preso PRIMA di contare): le registrazioni non si cancellano
--     (M8) e dopo il primo uso il ritorno è solo in avanti (vedi sopra). Stesso conteggio della riga
--     «uso_t3a» del DRY-RUN.
-- DROP ... RESTRICT, senza CASCADE e senza IF EXISTS. Un solo blocco, lock_timeout 5 s.
-- ============================================================================

DO $$
DECLARE
    tabelle      text[] := ARRAY['haccp_punto', 'haccp_registrazione', 'haccp_nc', 'haccp_nc_chiusura',
                                 'haccp_controfirma', 'haccp_nc_verifica'];
    funzioni_t2  text[] := ARRAY['haccp_esito', 'haccp_solo_aggiunta', 'haccp_registrazione_controlla',
                                 'haccp_membro_controlla', 'haccp_nc_apri'];
    funzioni_t3a text[] := ARRAY['haccp_esito', 'haccp_solo_aggiunta', 'haccp_registrazione_controlla',
                                 'haccp_membro_controlla', 'haccp_nc_apri', 'haccp_esito2'];
    atteso_t2    text := 'ddbdc8b90d60d7f584a936787b866e34';
    atteso_t3a   text := 'b7164e02bc3cf671fa3fb3cb449abec6';
    n_nodi       bigint;
    n_prodotti   bigint;
    quanti       bigint;
    trovato      text;
BEGIN
    SET LOCAL lock_timeout = '5s';
    SET LOCAL search_path = public, pg_catalog;

    SELECT count(*) INTO n_nodi FROM nodes;
    SELECT count(*) INTO n_prodotti FROM nodes WHERE type = 'Prodotto';
    IF n_nodi <> 7418 OR n_prodotti <> 1647 THEN
        RAISE EXCEPTION 'HACCP-T3a ANNULLA: impronta inattesa (nodi=%, Prodotti=%). STOP, nessuna modifica.',
            n_nodi, n_prodotti;
    END IF;

    SELECT count(*) INTO quanti
      FROM pg_class c JOIN pg_namespace ns ON ns.oid = c.relnamespace
     WHERE ns.nspname = 'public' AND c.relname IN ('haccp_piano', 'haccp_piano_versione');
    IF quanti <> 0 THEN
        RAISE EXCEPTION 'HACCP-T3a ANNULLA: la T3b è presente: prima il suo annullamento. STOP, nessuna modifica.';
    END IF;

    -- stato «T2 + T3a» esatto (FUNZIONI_T3A), altrimenti STOP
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
         WHERE n.nspname = 'public' AND p.proname = ANY(funzioni_t3a)
    ) s;
    IF trovato <> atteso_t3a THEN
        RAISE EXCEPTION 'HACCP-T3a ANNULLA: lo stato non è «T2 + T3a» (impronta %, attesa %). STOP, nessuna modifica.',
            trovato, atteso_t3a;
    END IF;

    -- lucchetto esclusivo prima di contare: nessuna scrittura può entrare nel frattempo
    LOCK TABLE haccp_punto, haccp_registrazione IN ACCESS EXCLUSIVE MODE;
    SELECT (SELECT count(*) FROM haccp_punto
             WHERE tipo = 'cottura' OR tempo_min_min IS NOT NULL OR soglia_inizio IS NOT NULL
                OR piano_versione_id IS NOT NULL)
         + (SELECT count(*) FROM haccp_registrazione
             WHERE tipo = 'cottura' OR valore_inizio IS NOT NULL OR soglia_inizio IS NOT NULL
                OR tempo_min_min IS NOT NULL OR piano_versione_id IS NOT NULL) INTO quanti;
    IF quanti <> 0 THEN
        RAISE EXCEPTION 'HACCP-T3a ANNULLA: % righe usano già la T3a (cottura, partenza, tempo minimo o versione del piano). STOP, nessuna modifica: le registrazioni non si cancellano (M8). Dopo il primo uso il ritorno è SOLO IN AVANTI: correzione con una nuova PR sul codice della PR-A (HACCP_T3A_SPENTO=1 nasconde le funzioni nuove). NON ritirare il deploy della PR-A: il codice precedente non legge i registri con la T3a (se è già stato ritirato, rimetterlo subito).',
            quanti;
    END IF;

    -- 1) vincoli riscritti: di nuovo il testo ESATTO della T2 (prima di togliere le colonne: un DROP
    --    COLUMN toglierebbe in silenzio i vincoli che le nominano)
    ALTER TABLE haccp_registrazione
        DROP CONSTRAINT haccp_registrazione_esito_calcolato_ck,
        ADD CONSTRAINT haccp_registrazione_esito_calcolato_ck CHECK (
                esito = haccp_esito(tipo, valore, durata_min, eseguito, soglia_min, soglia_max, tempo_max_min)),
        DROP CONSTRAINT haccp_registrazione_tipo_ck,
        ADD CONSTRAINT haccp_registrazione_tipo_ck CHECK (tipo IN ('temperatura', 'sanificazione', 'merce', 'olio',
                                                                   'abbattimento')),
        DROP CONSTRAINT haccp_registrazione_campi_ck,
        ADD CONSTRAINT haccp_registrazione_campi_ck CHECK (
                (tipo = 'temperatura' AND valore IS NOT NULL AND durata_min IS NULL AND eseguito IS NULL
                    AND merce_esito IS NULL AND olio_azione IS NULL AND prodotto IS NULL AND fornitore IS NULL
                    AND lotto IS NULL)
                OR (tipo = 'sanificazione' AND eseguito IS NOT NULL AND valore IS NULL AND durata_min IS NULL
                    AND merce_esito IS NULL AND olio_azione IS NULL AND prodotto IS NULL AND fornitore IS NULL
                    AND lotto IS NULL)
                OR (tipo = 'merce' AND merce_esito IN ('accettato', 'respinto') AND prodotto IS NOT NULL
                    AND fornitore IS NOT NULL AND durata_min IS NULL AND eseguito IS NULL AND olio_azione IS NULL)
                OR (tipo = 'olio' AND olio_azione IN ('controllo', 'sostituzione') AND durata_min IS NULL
                    AND eseguito IS NULL AND merce_esito IS NULL AND prodotto IS NULL AND fornitore IS NULL
                    AND lotto IS NULL)
                OR (tipo = 'abbattimento' AND valore IS NOT NULL AND durata_min BETWEEN 1 AND 1440
                    AND prodotto IS NOT NULL AND eseguito IS NULL AND merce_esito IS NULL AND olio_azione IS NULL
                    AND fornitore IS NULL)),
        DROP CONSTRAINT haccp_registrazione_inizio_ck,
        DROP CONSTRAINT haccp_registrazione_tempo_min_ck;
    ALTER TABLE haccp_punto
        DROP CONSTRAINT haccp_punto_tipo_ck,
        ADD CONSTRAINT haccp_punto_tipo_ck CHECK (tipo IN ('frigo', 'freezer', 'abbattitore', 'banco_caldo',
                                                           'friggitrice', 'sanificazione', 'ricevimento_merci')),
        DROP CONSTRAINT haccp_punto_misura_ck,
        ADD CONSTRAINT haccp_punto_misura_ck CHECK (
                ((soglia_origine IN ('libreria', 'riferimento_osa', 'scelta_osa')) = (misura IS NOT NULL))
                AND (misura IS NULL
                     OR (tipo IN ('frigo', 'freezer', 'ricevimento_merci') AND misura IN ('prodotto', 'aria'))
                     OR (tipo IN ('banco_caldo', 'abbattitore') AND misura IN ('prodotto', 'cuore'))
                     OR (tipo = 'friggitrice' AND misura = 'bagno'))),
        DROP CONSTRAINT haccp_punto_tempo_min_ck,
        DROP CONSTRAINT haccp_punto_cottura_ck,
        DROP CONSTRAINT haccp_punto_inizio_ck;

    -- 2) il trigger della T2, corpo copiato byte per byte da sql/haccp_t2_registri.sql
    CREATE OR REPLACE FUNCTION haccp_registrazione_controlla() RETURNS trigger
        LANGUAGE plpgsql
        SET search_path = public, pg_catalog
    AS $f$
        DECLARE
            p haccp_punto%ROWTYPE;
            o haccp_registrazione%ROWTYPE;
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM locale_membro
                            WHERE id = NEW.membro_id AND locale_id = NEW.locale_id AND stato = 'attivo'
                              AND ruolo IN ('titolare_osa', 'responsabile_haccp', 'operatore')) THEN
                RAISE EXCEPTION 'HACCP-T2: chi registra non è un membro attivo del locale con un ruolo che registra'
                    USING ERRCODE = 'check_violation', CONSTRAINT = 'haccp_registrazione_membro';
            END IF;
            -- FOR SHARE: la soglia del punto non può cambiare fra questo controllo e il COMMIT
            SELECT * INTO p FROM haccp_punto WHERE id = NEW.punto_id AND locale_id = NEW.locale_id FOR SHARE;
            IF NOT FOUND OR p.disattivato_il IS NOT NULL THEN
                RAISE EXCEPTION 'HACCP-T2: punto inesistente o disattivato'
                    USING ERRCODE = 'check_violation', CONSTRAINT = 'haccp_registrazione_punto';
            END IF;
            IF NEW.tipo IS DISTINCT FROM (CASE p.tipo WHEN 'frigo' THEN 'temperatura' WHEN 'freezer' THEN 'temperatura'
                    WHEN 'banco_caldo' THEN 'temperatura' WHEN 'abbattitore' THEN 'abbattimento'
                    WHEN 'friggitrice' THEN 'olio' WHEN 'sanificazione' THEN 'sanificazione'
                    WHEN 'ricevimento_merci' THEN 'merce' END) THEN
                RAISE EXCEPTION 'HACCP-T2: tipo di registrazione % non ammesso per un punto %', NEW.tipo, p.tipo
                    USING ERRCODE = 'check_violation', CONSTRAINT = 'haccp_registrazione_punto';
            END IF;
            IF NEW.corregge_id IS NULL THEN
                -- la soglia applicata è quella del punto in questo momento (copia congelata, mai inventata)
                IF NEW.soglia_origine IS DISTINCT FROM p.soglia_origine OR NEW.soglia_min IS DISTINCT FROM p.soglia_min
                   OR NEW.soglia_max IS DISTINCT FROM p.soglia_max OR NEW.tempo_max_min IS DISTINCT FROM p.tempo_max_min
                   OR NEW.libreria_voce IS DISTINCT FROM p.libreria_voce OR NEW.fonte_testo IS DISTINCT FROM p.fonte_testo
                   OR NEW.motivazione_osa IS DISTINCT FROM p.motivazione_osa OR NEW.misura IS DISTINCT FROM p.misura
                   OR NEW.contesto_testo IS DISTINCT FROM p.contesto_testo THEN
                    RAISE EXCEPTION 'HACCP-T2: la soglia della registrazione non è quella del punto'
                        USING ERRCODE = 'check_violation', CONSTRAINT = 'haccp_registrazione_soglia';
                END IF;
            ELSE
                -- una correzione si giudica con la soglia della riga che corregge (revisione interna
                -- #876, P2-3): un errore di battitura non cambia limite se nel frattempo il punto ha
                -- cambiato soglia
                SELECT * INTO o FROM haccp_registrazione WHERE id = NEW.corregge_id AND locale_id = NEW.locale_id;
                IF NOT FOUND OR NEW.soglia_origine IS DISTINCT FROM o.soglia_origine
                   OR NEW.soglia_min IS DISTINCT FROM o.soglia_min OR NEW.soglia_max IS DISTINCT FROM o.soglia_max
                   OR NEW.tempo_max_min IS DISTINCT FROM o.tempo_max_min OR NEW.libreria_voce IS DISTINCT FROM o.libreria_voce
                   OR NEW.fonte_testo IS DISTINCT FROM o.fonte_testo OR NEW.motivazione_osa IS DISTINCT FROM o.motivazione_osa
                   OR NEW.misura IS DISTINCT FROM o.misura OR NEW.contesto_testo IS DISTINCT FROM o.contesto_testo THEN
                    RAISE EXCEPTION 'HACCP-T2: la soglia della correzione non è quella della registrazione corretta'
                        USING ERRCODE = 'check_violation', CONSTRAINT = 'haccp_registrazione_soglia';
                END IF;
            END IF;
            RETURN NEW;
        END
        $f$;

    -- 3) colonne e funzione della T3a
    ALTER TABLE haccp_registrazione
        DROP COLUMN valore_inizio RESTRICT,
        DROP COLUMN soglia_inizio RESTRICT,
        DROP COLUMN tempo_min_min RESTRICT,
        DROP COLUMN piano_versione_id RESTRICT;
    ALTER TABLE haccp_punto
        DROP COLUMN tempo_min_min RESTRICT,
        DROP COLUMN soglia_inizio RESTRICT,
        DROP COLUMN piano_versione_id RESTRICT;
    DROP FUNCTION haccp_esito2(text, numeric, integer, boolean, numeric, numeric, integer, integer, numeric, numeric)
        RESTRICT;

    -- 4) ULTIMA ISTRUZIONE: impronta T2 esatta (FUNZIONI_T2) e nessuna haccp_esito2, altrimenti si annulla tutto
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
         WHERE n.nspname = 'public' AND p.proname = ANY(funzioni_t2)
    ) s;
    SELECT count(*) INTO quanti FROM pg_proc p JOIN pg_namespace ns ON ns.oid = p.pronamespace
     WHERE ns.nspname = 'public' AND p.proname = 'haccp_esito2';
    IF trovato <> atteso_t2 OR quanti <> 0 THEN
        RAISE EXCEPTION 'HACCP-T3a ANNULLA: dopo l''annullamento l''impronta T2 è % (attesa %) e haccp_esito2 = %: annullato tutto, nessuna modifica.',
            trovato, atteso_t2, quanti;
    END IF;
    RAISE NOTICE 'HACCP-T3a ANNULLA ok: struttura T2 esatta di nuovo (impronta %).', trovato;
END
$$;
