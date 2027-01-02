-- NON LANCIARE — file non autorizzato (LOTTO-1, LOTTO-2, LOTTO-3). Si lancia solo dopo il DRY-RUN
-- (sql/haccp_t3a_estende_t2_DRYRUN.sql, ultima riga «esito» = true «crea»), una copia di sicurezza nuova
-- e l'autorizzazione del titolare legata all'md5 di questo file. Mai da migrate_postgres.py.
-- ORDINE: questo comando va PRIMA del deploy della PR-A (il codice di oggi funziona uguale con la T3a
-- finché nessuno la usa: il primo punto cottura o la prima partenza su un abbattitore lo rompono).
-- ORDINE DI RITORNO (R5), deciso dalla riga «uso_t3a» del DRY-RUN:
--   uso_t3a = 0 (prima del primo uso) → ritirare il deploy della PR-A, POI sql/haccp_t3a_estende_t2_ANNULLA.sql;
--   uso_t3a > 0 (dopo il primo uso)   → SOLO IN AVANTI: correzione con una nuova PR sul codice della PR-A
--                                        (HACCP_T3A_SPENTO=1 nasconde le funzioni nuove). MAI ritirare il deploy.
-- (in generale: annullamento T3c → T3b → T3a → T2).
-- ============================================================================
-- HACCP T3a — estende i registri T2 (progetto T3 v2.1, §1.3 e §5.1)
--
-- COSA FA (solo sulle tabelle T2 haccp_punto e haccp_registrazione; nessuna riga esistente cambia):
--   1. 7 colonne nuove, tutte NULL e senza default:
--        haccp_punto.tempo_min_min, haccp_punto.soglia_inizio, haccp_punto.piano_versione_id,
--        haccp_registrazione.valore_inizio, .soglia_inizio, .tempo_min_min, .piano_versione_id;
--   2. 5 vincoli riscritti con lo stesso nome (i rami esistenti restano uguali):
--        haccp_punto_tipo_ck (+ cottura), haccp_punto_misura_ck (+ cottura al cuore),
--        haccp_registrazione_tipo_ck (+ cottura), haccp_registrazione_campi_ck (+ ramo cottura),
--        haccp_registrazione_esito_calcolato_ck (su haccp_esito2);
--   3. 5 vincoli nuovi: haccp_punto_tempo_min_ck, haccp_punto_cottura_ck, haccp_punto_inizio_ck
--        (partenza solo abbattitore, scelta dell'OSA, al cuore, sopra il massimo: R4),
--        haccp_registrazione_inizio_ck (con una partenza nel limite la temperatura di partenza è
--        obbligatoria), haccp_registrazione_tempo_min_ck (con un tempo minimo i minuti sono obbligatori: R3);
--   4. funzione nuova haccp_esito2() (haccp_esito() resta com'è: l'annullamento ci riattacca il vincolo);
--   5. haccp_registrazione_controlla() riscritta: tipo cottura, confronta anche tempo minimo e partenza,
--      ASSEGNA piano_versione_id dalla stessa riga del punto (o della riga corretta) letta FOR SHARE.
--
-- IMPRONTE (R1: ogni funzione creata da una migrazione entra nell'impronta «dopo»):
--   prima  («T2»)       funzioni = FUNZIONI_T2  (5)               → ddbdc8b90d60d7f584a936787b866e34
--   dopo   («T2 + T3a») funzioni = FUNZIONI_T3A (5 + haccp_esito2) → b7164e02bc3cf671fa3fb3cb449abec6
--   (uguale su PostgreSQL 16 e 18; stessa CTE del comando T2)
--
-- SICUREZZA: impronta del database (nodi 7418 / Prodotti 1647); T1 con la sua struttura esatta; le 6
-- tabelle T2 tutte presenti; T3b assente; stato «prima» esatto (impronta T2 e nessuna haccp_esito2) o
-- stato «dopo» esatto (NOTICE, nessuna modifica); qualunque altra cosa → STOP. Un solo blocco DO:
-- o va per intero o non cambia niente. lock_timeout 5 s. Alla fine ricalcola l'impronta «T2 + T3a»:
-- diversa → tutto annullato.
-- IDEMPOTENTE: seconda esecuzione → NOTICE «già presente», nessuna modifica.
-- ============================================================================

DO $$
DECLARE
    tabelle      text[] := ARRAY['haccp_punto', 'haccp_registrazione', 'haccp_nc', 'haccp_nc_chiusura',
                                 'haccp_controfirma', 'haccp_nc_verifica'];
    funzioni_t2  text[] := ARRAY['haccp_esito', 'haccp_solo_aggiunta', 'haccp_registrazione_controlla',
                                 'haccp_membro_controlla', 'haccp_nc_apri'];
    funzioni_t3a text[] := ARRAY['haccp_esito', 'haccp_solo_aggiunta', 'haccp_registrazione_controlla',
                                 'haccp_membro_controlla', 'haccp_nc_apri', 'haccp_esito2'];
    t1           text[] := ARRAY['locale', 'locale_invito', 'locale_membro', 'locale_limiti'];
    atteso_t1    text := 'ef540076ab0c53fbd138992d2232d5fd';
    atteso_t2    text := 'ddbdc8b90d60d7f584a936787b866e34';
    atteso_t3a   text := 'b7164e02bc3cf671fa3fb3cb449abec6';
    n_nodi       bigint;
    n_prodotti   bigint;
    quanti       int;
    imp_t2       text;
    imp_t3a      text;
    trovato      text;
BEGIN
    SET LOCAL lock_timeout = '5s';
    SET LOCAL search_path = public, pg_catalog;

    -- 1) impronta del database
    SELECT count(*) INTO n_nodi FROM nodes;
    SELECT count(*) INTO n_prodotti FROM nodes WHERE type = 'Prodotto';
    IF n_nodi <> 7418 OR n_prodotti <> 1647 THEN
        RAISE EXCEPTION 'HACCP-T3a: impronta inattesa (nodi=%, Prodotti=%; attesi 7418 e 1647). Nessuna modifica.',
            n_nodi, n_prodotti;
    END IF;

    -- 2) la T1 c'è, con la sua struttura esatta (stessa query del comando T2)
    SELECT md5(coalesce(string_agg(riga, E'\n' ORDER BY riga), '')) INTO trovato FROM (
        SELECT 'colonna ' || table_name || '.' || column_name || ' ' || data_type || ' null=' || is_nullable
               || ' default=' || coalesce(column_default, '-') AS riga
          FROM information_schema.columns
         WHERE table_schema = 'public' AND table_name = ANY(t1)
        UNION ALL
        SELECT 'vincolo ' || t.relname || ' ' || k.conname || ' ' || k.contype::text || ' ' || pg_get_constraintdef(k.oid)
          FROM pg_constraint k JOIN pg_class t ON t.oid = k.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace
         WHERE n.nspname = 'public' AND t.relname = ANY(t1) AND k.contype <> 'n'
        UNION ALL
        SELECT 'indice ' || t.relname || ' ' || i.relname || ' ' || pg_get_indexdef(i.oid)
          FROM pg_index x JOIN pg_class i ON i.oid = x.indexrelid JOIN pg_class t ON t.oid = x.indrelid
               JOIN pg_namespace n ON n.oid = t.relnamespace
         WHERE n.nspname = 'public' AND t.relname = ANY(t1)
        UNION ALL
        SELECT 'trigger ' || t.relname || ' ' || g.tgname || ' abilitato=' || g.tgenabled::text || ' '
               || pg_get_triggerdef(g.oid)
          FROM pg_trigger g JOIN pg_class t ON t.oid = g.tgrelid JOIN pg_namespace n ON n.oid = t.relnamespace
         WHERE n.nspname = 'public' AND t.relname = ANY(t1) AND NOT g.tgisinternal
        UNION ALL
        SELECT 'rls ' || t.relname || ' attiva=' || t.relrowsecurity::text || ' forzata=' || t.relforcerowsecurity::text
          FROM pg_class t JOIN pg_namespace n ON n.oid = t.relnamespace
         WHERE n.nspname = 'public' AND t.relname = ANY(t1)
        UNION ALL
        SELECT 'policy ' || t.relname || ' ' || p.polname || ' ' || p.polcmd::text || ' ' || p.polpermissive::text
               || ' ' || p.polroles::text || ' ' || coalesce(pg_get_expr(p.polqual, p.polrelid), '-')
               || ' ' || coalesce(pg_get_expr(p.polwithcheck, p.polrelid), '-')
          FROM pg_policy p JOIN pg_class t ON t.oid = p.polrelid JOIN pg_namespace n ON n.oid = t.relnamespace
         WHERE n.nspname = 'public' AND t.relname = ANY(t1)
        UNION ALL
        SELECT 'regola ' || t.relname || ' ' || w.rulename || ' ' || pg_get_ruledef(w.oid)
          FROM pg_rewrite w JOIN pg_class t ON t.oid = w.ev_class JOIN pg_namespace n ON n.oid = t.relnamespace
         WHERE n.nspname = 'public' AND t.relname = ANY(t1)
        UNION ALL
        SELECT 'funzione ' || p.proname || ' ' || pg_get_functiondef(p.oid)
          FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
         WHERE n.nspname = 'public' AND p.proname = 'locale_almeno_un_titolare'
    ) s;
    IF trovato <> atteso_t1 THEN
        RAISE EXCEPTION 'HACCP-T3a: struttura della T1 diversa da quella attesa (impronta %, attesa %). Nessuna modifica.',
            trovato, atteso_t1;
    END IF;

    -- 3) le 6 tabelle della T2 ci sono tutte, e sono tabelle vere
    SELECT count(*) INTO quanti
      FROM pg_class c JOIN pg_namespace ns ON ns.oid = c.relnamespace
     WHERE ns.nspname = 'public' AND c.relname = ANY(tabelle) AND c.relkind = 'r';
    IF quanti <> 6 THEN
        RAISE EXCEPTION 'HACCP-T3a: % tabelle della T2 su 6: prima sql/haccp_t2_registri.sql. Nessuna modifica.', quanti;
    END IF;

    -- 4) la T3b non c'è (ordine: T3a prima della T3b)
    SELECT count(*) INTO quanti
      FROM pg_class c JOIN pg_namespace ns ON ns.oid = c.relnamespace
     WHERE ns.nspname = 'public' AND c.relname IN ('haccp_piano', 'haccp_piano_versione');
    IF quanti <> 0 THEN
        RAISE EXCEPTION 'HACCP-T3a: la T3b risulta presente (haccp_piano o haccp_piano_versione). Nessuna modifica.';
    END IF;

    -- 5) stato: «dopo» esatto (NOTICE), «prima» esatto (si procede), altro → STOP.
    --    Impronta strutturale delle 6 tabelle: la CTE del comando T2, con l'elenco di funzioni dello stato.
    FOR giro IN 1..2 LOOP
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
               AND k.contype <> 'n'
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
             WHERE n.nspname = 'public' AND p.proname = ANY(CASE WHEN giro = 1 THEN funzioni_t2 ELSE funzioni_t3a END)
        ) s;
        IF giro = 1 THEN imp_t2 := trovato; ELSE imp_t3a := trovato; END IF;
    END LOOP;

    IF imp_t3a = atteso_t3a THEN
        RAISE NOTICE 'HACCP-T3a GIÀ PRESENTE: struttura «T2 + T3a» esatta (impronta %). Nessuna modifica.', imp_t3a;
        RETURN;
    END IF;
    IF imp_t2 <> atteso_t2 THEN
        RAISE EXCEPTION 'HACCP-T3a: struttura T2 diversa da quella attesa (impronta T2 %, attesa %; impronta T2+T3a %, attesa %): installazione parziale o modifiche a mano. STOP, nessuna modifica.',
            imp_t2, atteso_t2, imp_t3a, atteso_t3a;
    END IF;
    SELECT count(*) INTO quanti FROM pg_proc p JOIN pg_namespace ns ON ns.oid = p.pronamespace
     WHERE ns.nspname = 'public' AND p.proname = 'haccp_esito2';
    IF quanti <> 0 THEN
        RAISE EXCEPTION 'HACCP-T3a: esiste già una funzione omonima haccp_esito2 (% versioni). STOP, nessuna modifica.', quanti;
    END IF;

    -- 6) colonne nuove (NULL, senza default: nessuna riga esistente cambia)
    ALTER TABLE haccp_punto
        ADD COLUMN tempo_min_min INTEGER,
        ADD COLUMN soglia_inizio NUMERIC(5,1),
        ADD COLUMN piano_versione_id BIGINT;
    ALTER TABLE haccp_registrazione
        ADD COLUMN valore_inizio NUMERIC(5,1),
        ADD COLUMN soglia_inizio NUMERIC(5,1),
        ADD COLUMN tempo_min_min INTEGER,
        ADD COLUMN piano_versione_id BIGINT;

    -- 7) esito rispetto alla soglia, con la cottura (tempo minimo) e la partenza del raffreddamento.
    --    Per i tipi T2 con tempo minimo e partenza NULL passa per gli stessi rami di haccp_esito().
    --    Ordine: una soglia superata vince sempre (apre la non conformità); poi i dati che mancano (mai
    --    verde, V9); poi la partenza sotto la soglia fissata nel limite (P1-6: mai verde). Bordi compresi.
    CREATE FUNCTION haccp_esito2(p_tipo text, p_valore numeric, p_durata integer, p_eseguito boolean,
                                 p_min numeric, p_max numeric, p_tempo_max integer, p_tempo_min integer,
                                 p_inizio numeric, p_soglia_inizio numeric) RETURNS text
        LANGUAGE sql IMMUTABLE
        SET search_path = public, pg_catalog
    AS $f$
        SELECT CASE
            WHEN p_tipo = 'sanificazione' THEN
                CASE WHEN p_eseguito IS TRUE THEN 'entro_limite'
                     WHEN p_eseguito IS FALSE THEN 'fuori_limite'
                     ELSE 'non_valutabile' END
            WHEN p_valore IS NULL THEN 'non_valutabile'
            WHEN (p_min IS NOT NULL AND p_valore < p_min) OR (p_max IS NOT NULL AND p_valore > p_max)
                 OR (p_tipo = 'abbattimento' AND p_tempo_max IS NOT NULL
                     AND (p_durata IS NULL OR p_durata > p_tempo_max))
                 OR (p_tipo = 'cottura' AND p_tempo_min IS NOT NULL AND p_durata IS NOT NULL
                     AND p_durata < p_tempo_min) THEN 'fuori_limite'
            WHEN p_tipo = 'abbattimento' AND (p_max IS NULL OR p_tempo_max IS NULL OR p_durata IS NULL)
                 THEN 'non_valutabile'
            WHEN p_tipo = 'abbattimento' AND p_soglia_inizio IS NOT NULL
                 AND (p_inizio IS NULL OR p_inizio < p_soglia_inizio) THEN 'non_valutabile'
            WHEN p_tipo = 'cottura' AND (p_min IS NULL OR (p_tempo_min IS NOT NULL AND p_durata IS NULL))
                 THEN 'non_valutabile'
            WHEN p_min IS NULL AND p_max IS NULL THEN 'non_valutabile'
            ELSE 'entro_limite'
        END
    $f$;

    -- 8) vincoli di haccp_punto: 2 riscritti (stesso nome, rami esistenti uguali) e 3 nuovi
    ALTER TABLE haccp_punto
        DROP CONSTRAINT haccp_punto_tipo_ck,
        ADD CONSTRAINT haccp_punto_tipo_ck CHECK (tipo IN ('frigo', 'freezer', 'abbattitore', 'banco_caldo',
                                                           'friggitrice', 'sanificazione', 'ricevimento_merci',
                                                           'cottura')),
        DROP CONSTRAINT haccp_punto_misura_ck,
        ADD CONSTRAINT haccp_punto_misura_ck CHECK (
            ((soglia_origine IN ('libreria', 'riferimento_osa', 'scelta_osa')) = (misura IS NOT NULL))
            AND (misura IS NULL
                 OR (tipo IN ('frigo', 'freezer', 'ricevimento_merci') AND misura IN ('prodotto', 'aria'))
                 OR (tipo IN ('banco_caldo', 'abbattitore') AND misura IN ('prodotto', 'cuore'))
                 OR (tipo = 'friggitrice' AND misura = 'bagno')
                 OR (tipo = 'cottura' AND misura = 'cuore'))),
        -- tempo minimo della cottura: solo cottura, solo scelta dell'OSA (V1: nessun numero senza origine)
        ADD CONSTRAINT haccp_punto_tempo_min_ck CHECK (tempo_min_min IS NULL
            OR (tempo_min_min BETWEEN 1 AND 1440 AND tipo = 'cottura' AND soglia_origine = 'scelta_osa')),
        -- la cottura ha una temperatura minima al cuore; la T0 non ha numeri adottabili per la cottura
        ADD CONSTRAINT haccp_punto_cottura_ck CHECK (tipo <> 'cottura' OR soglia_origine = 'da_stabilire'
            OR (soglia_origine = 'scelta_osa' AND soglia_min IS NOT NULL AND soglia_max IS NULL
                AND tempo_max_min IS NULL)),
        -- partenza del raffreddamento: solo abbattitore, scelta dell'OSA, al cuore (R4), sopra il massimo
        ADD CONSTRAINT haccp_punto_inizio_ck CHECK (soglia_inizio IS NULL
            OR (tipo = 'abbattitore' AND soglia_origine = 'scelta_osa' AND misura = 'cuore'
                AND soglia_max IS NOT NULL AND soglia_inizio BETWEEN -60 AND 300 AND soglia_inizio > soglia_max));

    -- 9) vincoli di haccp_registrazione: 3 riscritti (stesso nome) e 2 nuovi
    ALTER TABLE haccp_registrazione
        DROP CONSTRAINT haccp_registrazione_tipo_ck,
        ADD CONSTRAINT haccp_registrazione_tipo_ck CHECK (tipo IN ('temperatura', 'sanificazione', 'merce', 'olio',
                                                                   'abbattimento', 'cottura')),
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
                AND fornitore IS NULL)
            OR (tipo = 'cottura' AND valore IS NOT NULL AND prodotto IS NOT NULL
                AND (durata_min IS NULL OR durata_min BETWEEN 1 AND 1440)
                AND eseguito IS NULL AND merce_esito IS NULL AND olio_azione IS NULL AND fornitore IS NULL)),
        DROP CONSTRAINT haccp_registrazione_esito_calcolato_ck,
        ADD CONSTRAINT haccp_registrazione_esito_calcolato_ck CHECK (
            esito = haccp_esito2(tipo, valore, durata_min, eseguito, soglia_min, soglia_max, tempo_max_min,
                                 tempo_min_min, valore_inizio, soglia_inizio)),
        -- con una partenza nel limite la temperatura di partenza è obbligatoria (P1-6)
        ADD CONSTRAINT haccp_registrazione_inizio_ck CHECK (
            (valore_inizio IS NULL OR tipo = 'abbattimento')
            AND (valore_inizio IS NULL OR valore_inizio BETWEEN -60 AND 300)
            AND (soglia_inizio IS NULL OR (tipo = 'abbattimento' AND valore_inizio IS NOT NULL))),
        -- con un tempo minimo nel limite i minuti sono obbligatori (R3)
        ADD CONSTRAINT haccp_registrazione_tempo_min_ck CHECK (tempo_min_min IS NULL
            OR (tipo = 'cottura' AND tempo_min_min BETWEEN 1 AND 1440 AND durata_min IS NOT NULL));

    -- 10) controlli all'inserimento di una registrazione: come in T2, più la cottura, il tempo minimo,
    --     la partenza e la versione del piano ASSEGNATA dalla stessa riga (punto o riga corretta) da cui
    --     si controlla la soglia: soglia e versione vengono dalla stessa fotografia (FOR SHARE)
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
        -- FOR SHARE: la soglia (e la versione del piano) del punto non possono cambiare fino al COMMIT
        SELECT * INTO p FROM haccp_punto WHERE id = NEW.punto_id AND locale_id = NEW.locale_id FOR SHARE;
        IF NOT FOUND OR p.disattivato_il IS NOT NULL THEN
            RAISE EXCEPTION 'HACCP-T2: punto inesistente o disattivato'
                USING ERRCODE = 'check_violation', CONSTRAINT = 'haccp_registrazione_punto';
        END IF;
        IF NEW.tipo IS DISTINCT FROM (CASE p.tipo WHEN 'frigo' THEN 'temperatura' WHEN 'freezer' THEN 'temperatura'
                WHEN 'banco_caldo' THEN 'temperatura' WHEN 'abbattitore' THEN 'abbattimento'
                WHEN 'friggitrice' THEN 'olio' WHEN 'sanificazione' THEN 'sanificazione'
                WHEN 'ricevimento_merci' THEN 'merce' WHEN 'cottura' THEN 'cottura' END) THEN
            RAISE EXCEPTION 'HACCP-T2: tipo di registrazione % non ammesso per un punto %', NEW.tipo, p.tipo
                USING ERRCODE = 'check_violation', CONSTRAINT = 'haccp_registrazione_punto';
        END IF;
        IF NEW.corregge_id IS NULL THEN
            -- la soglia applicata è quella del punto in questo momento (copia congelata, mai inventata)
            IF NEW.soglia_origine IS DISTINCT FROM p.soglia_origine OR NEW.soglia_min IS DISTINCT FROM p.soglia_min
               OR NEW.soglia_max IS DISTINCT FROM p.soglia_max OR NEW.tempo_max_min IS DISTINCT FROM p.tempo_max_min
               OR NEW.libreria_voce IS DISTINCT FROM p.libreria_voce OR NEW.fonte_testo IS DISTINCT FROM p.fonte_testo
               OR NEW.motivazione_osa IS DISTINCT FROM p.motivazione_osa OR NEW.misura IS DISTINCT FROM p.misura
               OR NEW.contesto_testo IS DISTINCT FROM p.contesto_testo
               OR NEW.tempo_min_min IS DISTINCT FROM p.tempo_min_min
               OR NEW.soglia_inizio IS DISTINCT FROM p.soglia_inizio THEN
                RAISE EXCEPTION 'HACCP-T2: la soglia della registrazione non è quella del punto'
                    USING ERRCODE = 'check_violation', CONSTRAINT = 'haccp_registrazione_soglia';
            END IF;
            -- la versione del piano la assegna il database, dalla stessa riga: quella del client non conta
            NEW.piano_versione_id := p.piano_versione_id;
        ELSE
            -- una correzione si giudica con la soglia (e la versione) della riga che corregge
            SELECT * INTO o FROM haccp_registrazione WHERE id = NEW.corregge_id AND locale_id = NEW.locale_id;
            IF NOT FOUND OR NEW.soglia_origine IS DISTINCT FROM o.soglia_origine
               OR NEW.soglia_min IS DISTINCT FROM o.soglia_min OR NEW.soglia_max IS DISTINCT FROM o.soglia_max
               OR NEW.tempo_max_min IS DISTINCT FROM o.tempo_max_min OR NEW.libreria_voce IS DISTINCT FROM o.libreria_voce
               OR NEW.fonte_testo IS DISTINCT FROM o.fonte_testo OR NEW.motivazione_osa IS DISTINCT FROM o.motivazione_osa
               OR NEW.misura IS DISTINCT FROM o.misura OR NEW.contesto_testo IS DISTINCT FROM o.contesto_testo
               OR NEW.tempo_min_min IS DISTINCT FROM o.tempo_min_min
               OR NEW.soglia_inizio IS DISTINCT FROM o.soglia_inizio THEN
                RAISE EXCEPTION 'HACCP-T2: la soglia della correzione non è quella della registrazione corretta'
                    USING ERRCODE = 'check_violation', CONSTRAINT = 'haccp_registrazione_soglia';
            END IF;
            NEW.piano_versione_id := o.piano_versione_id;
        END IF;
        RETURN NEW;
    END
    $f$;

    -- 11) verifica finale: impronta «T2 + T3a» con FUNZIONI_T3A (haccp_esito2 compresa: R1)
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
           AND k.contype <> 'n'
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
        RAISE EXCEPTION 'HACCP-T3a: struttura «T2 + T3a» diversa da quella attesa (impronta %, attesa %). Annullato, nessuna modifica.',
            trovato, atteso_t3a;
    END IF;

    RAISE NOTICE 'HACCP-T3a ok: 7 colonne, 5 vincoli riscritti, 5 vincoli nuovi, haccp_esito2 e haccp_registrazione_controlla aggiornata (struttura T2 + T3a %).', trovato;
END
$$;

-- Controllo a vista dopo l'esecuzione (sola lettura):
SELECT table_name, column_name, data_type
  FROM information_schema.columns
 WHERE table_schema = 'public' AND table_name IN ('haccp_punto', 'haccp_registrazione')
   AND column_name IN ('tempo_min_min', 'soglia_inizio', 'piano_versione_id', 'valore_inizio')
 ORDER BY table_name, column_name;
