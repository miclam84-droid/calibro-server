-- NON LANCIARE — file non autorizzato (LOTTO-1, LOTTO-2, LOTTO-3). Si lancia solo dopo PASSO 0, DRY-RUN
-- (sql/haccp_t2_registri_DRYRUN.sql), ANNULLAMENTO approvato (sql/haccp_t2_registri_ANNULLA.sql) e
-- autorizzazione del titolare legata all'md5 di questo file. Mai da migrate_postgres.py.
-- ============================================================================
-- HACCP T2 — registri base (direzione HACCP v2, §2 righe 1, 3-7, 14, 15, 25; §6 tappa T2)
--
-- COSA FA (solo struttura, SOLO ADDITIVA: nessuna tabella esistente cambia, nessuna riga esistente
-- viene modificata; si leggono soltanto il conteggio dei nodi per l'impronta e il catalogo):
--   1. haccp_punto          — punti di controllo del locale (frigo, freezer, abbattitore, banco caldo,
--                             friggitrice, sanificazione, ricevimento merci) con la soglia e la sua
--                             origine: voce della libreria T0 (con il testo della fonte), scelta
--                             dichiarata dall'OSA (con la motivazione), «da stabilire» o «non si
--                             applica» (sanificazione). È configurazione: si aggiorna, non si cancella.
--   2. haccp_registrazione  — registrazioni (temperatura, sanificazione, merce in entrata, olio di
--                             frittura, abbattimento): chi (membro del locale), quando (UTC; giorno di
--                             calendario in Europe/Rome come colonna generata), valore, soglia
--                             applicata (copia congelata), esito. SOLO IN AGGIUNTA: una correzione è
--                             una riga nuova che rimanda alla precedente (corregge_id, R12).
--   3. haccp_nc             — non conformità: le apre il DATABASE, nella stessa transazione, per ogni
--                             registrazione fuori limite o merce respinta (A5). Solo in aggiunta.
--   4. haccp_nc_chiusura    — chiusura della non conformità: azione correttiva, decisione sul
--                             prodotto, quantità, chi e quando. Una sola per caso. Solo in aggiunta.
--   5. haccp_controfirma    — controfirma di un giorno di registro (verificatore o titolare), con
--                             l'impronta di ciò che ha visto. Solo in aggiunta.
--   6. funzioni: haccp_esito() (esito rispetto alla soglia, la stessa regola del codice Python),
--      haccp_solo_aggiunta() (rifiuta UPDATE, DELETE e TRUNCATE sui registri),
--      haccp_registrazione_controlla() (membro attivo del locale con un ruolo che registra, punto
--      attivo del tipo giusto, soglia uguale a quella del punto, esito ricalcolato),
--      haccp_membro_controlla() (membro attivo con il ruolo giusto per chiusure e controfirme),
--      haccp_nc_apri() (apre la non conformità).
--
-- CONSERVAZIONE (M8): tutto è legato al locale (chiavi esterne ON DELETE RESTRICT verso locale e
-- locale_membro). NESSUNA chiave esterna verso utenti: chi ha registrato è il membro (locale_membro,
-- che la cancellazione dell'account anonimizza ma non cancella), quindi il registro resta al locale.
--
-- PREREQUISITO: le tabelle della T1 (sql/haccp_t1_locale.sql) con la loro struttura esatta
-- (impronta strutturale ef540076ab0c53fbd138992d2232d5fd), altrimenti STOP.
--
-- SICUREZZA (stesso schema della T1):
--   - impronta del database (nodi 7418 / Prodotti 1647, LOTTO-6) o si ferma;
--   - schema public e search_path fissati dentro la transazione; lock_timeout 5 s;
--   - installazione parziale (alcune delle 5 tabelle sì, altre no) → STOP;
--   - omonimi (tabelle, sequenze, indici, tipi o funzioni con gli stessi nomi) → STOP;
--   - tabelle già presenti con struttura diversa (impronta strutturale: colonne anche generate,
--     vincoli, indici, trigger con il loro stato, RLS, policy, regole, funzioni) → STOP;
--   - un solo blocco DO: o va per intero o non cambia niente.
-- IDEMPOTENTE: se le 5 tabelle ci sono già con la struttura attesa, si ferma con un NOTICE e non
-- cambia niente.
-- LIMITE DICHIARATO: il proprietario delle tabelle può disattivare i trigger (ALTER TABLE … DISABLE
-- TRIGGER) o usare session_replication_role: il «solo in aggiunta» vale per chi scrive con
-- INSERT/UPDATE/DELETE/TRUNCATE, non contro chi amministra il database.
-- ============================================================================

DO $$
DECLARE
    tabelle     text[] := ARRAY['haccp_punto', 'haccp_registrazione', 'haccp_nc', 'haccp_nc_chiusura',
                                'haccp_controfirma'];
    funzioni    text[] := ARRAY['haccp_esito', 'haccp_solo_aggiunta', 'haccp_registrazione_controlla',
                                'haccp_membro_controlla', 'haccp_nc_apri'];
    relazioni   text[] := ARRAY['haccp_punto', 'haccp_registrazione', 'haccp_nc', 'haccp_nc_chiusura',
                                'haccp_controfirma',
                                'haccp_punto_id_seq', 'haccp_registrazione_id_seq', 'haccp_nc_id_seq',
                                'haccp_nc_chiusura_id_seq', 'haccp_controfirma_id_seq',
                                'haccp_punto_pkey', 'haccp_punto_id_locale_uq', 'haccp_punto_locale_ix',
                                'haccp_registrazione_pkey', 'haccp_registrazione_id_locale_uq',
                                'haccp_registrazione_id_locale_punto_uq', 'haccp_registrazione_chiave_uq',
                                'haccp_registrazione_corregge_uq', 'haccp_registrazione_giorno_ix',
                                'haccp_nc_pkey', 'haccp_nc_id_locale_uq', 'haccp_nc_registrazione_uq',
                                'haccp_nc_locale_ix',
                                'haccp_nc_chiusura_pkey', 'haccp_nc_chiusura_nc_uq',
                                'haccp_controfirma_pkey', 'haccp_controfirma_uq'];
    atteso_t1   text := 'ef540076ab0c53fbd138992d2232d5fd';
    atteso      text := 'db03a9772fd7bbd20b8c12b76018250e';
    t1          text[] := ARRAY['locale', 'locale_invito', 'locale_membro', 'locale_limiti'];
    n_nodi      bigint;
    n_prodotti  bigint;
    n_presenti  int;
    n_omonimi   int;
    n_righe     bigint;
    trovato     text;
BEGIN
    SET LOCAL lock_timeout = '5s';
    SET LOCAL search_path = public, pg_catalog;

    -- 1) impronta del database
    SELECT count(*) INTO n_nodi FROM nodes;
    SELECT count(*) INTO n_prodotti FROM nodes WHERE type = 'Prodotto';
    IF n_nodi <> 7418 OR n_prodotti <> 1647 THEN
        RAISE EXCEPTION 'HACCP-T2: impronta inattesa (nodi=%, Prodotti=%; attesi 7418 e 1647). Nessuna modifica.',
            n_nodi, n_prodotti;
    END IF;

    -- 2) prerequisito: la T1 c'è, con la sua struttura esatta (stessa query del suo comando)
    SELECT count(*) INTO n_presenti
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = 'public' AND c.relname = ANY(t1) AND c.relkind = 'r';
    IF n_presenti <> 4 THEN
        RAISE EXCEPTION 'HACCP-T2: mancano le tabelle della T1 (% su 4): prima sql/haccp_t1_locale.sql. Nessuna modifica.',
            n_presenti;
    END IF;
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
        RAISE EXCEPTION 'HACCP-T2: struttura della T1 diversa da quella attesa (impronta %, attesa %). Nessuna modifica.',
            trovato, atteso_t1;
    END IF;

    -- 3) stato attuale delle 5 tabelle: nessuna (si crea) oppure tutte (si verifica e ci si ferma)
    SELECT count(*) INTO n_presenti
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = 'public' AND c.relname = ANY(tabelle);
    IF n_presenti NOT IN (0, 5) THEN
        RAISE EXCEPTION 'HACCP-T2: installazione parziale (% tabelle su 5 presenti). Nessuna modifica: serve una decisione a mano.',
            n_presenti;
    END IF;

    IF n_presenti = 0 THEN
        -- 4) omonimi: nessuna delle relazioni, dei tipi o delle funzioni da creare deve esistere già
        SELECT count(*) INTO n_omonimi
          FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
         WHERE n.nspname = 'public' AND c.relname = ANY(relazioni);
        SELECT n_omonimi + count(*) INTO n_omonimi
          FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace
         WHERE n.nspname = 'public' AND t.typname = ANY(tabelle);
        SELECT n_omonimi + count(*) INTO n_omonimi
          FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
         WHERE n.nspname = 'public' AND p.proname = ANY(funzioni);
        IF n_omonimi > 0 THEN
            RAISE EXCEPTION 'HACCP-T2: % oggetti omonimi già presenti nello schema public. Nessuna modifica.', n_omonimi;
        END IF;

        -- 5) esito rispetto alla soglia: UNA regola, la stessa di registri_haccp.esito() (TEST-9).
        --    sanificazione: fatta → entro_limite, non fatta → fuori_limite;
        --    valore mancante (merce, olio) → non_valutabile;
        --    una soglia presente superata (valore < min, valore > max, durata > tempo massimo) → fuori_limite;
        --    nessuna soglia superata: entro_limite solo se ci sono TUTTE le soglie del tipo
        --    (abbattimento: temperatura finale massima E tempo massimo; gli altri: almeno min o max),
        --    altrimenti non_valutabile (V9: un dato mancante non è mai verde). Bordi compresi:
        --    valore = soglia è entro il limite.
        CREATE FUNCTION haccp_esito(p_tipo text, p_valore numeric, p_durata integer, p_eseguito boolean,
                                    p_min numeric, p_max numeric, p_tempo_max integer) RETURNS text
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
                         AND (p_durata IS NULL OR p_durata > p_tempo_max)) THEN 'fuori_limite'
                WHEN p_tipo = 'abbattimento' AND (p_max IS NULL OR p_tempo_max IS NULL OR p_durata IS NULL)
                     THEN 'non_valutabile'
                WHEN p_min IS NULL AND p_max IS NULL THEN 'non_valutabile'
                ELSE 'entro_limite'
            END
        $f$;

        -- 6) le tabelle
        CREATE TABLE haccp_punto (
            id              BIGSERIAL,
            locale_id       BIGINT NOT NULL,
            tipo            TEXT NOT NULL,
            nome            TEXT NOT NULL,
            frequenza       TEXT NOT NULL,
            soglia_origine  TEXT NOT NULL,
            soglia_min      NUMERIC(5,1),
            soglia_max      NUMERIC(5,1),
            tempo_max_min   INTEGER,
            libreria_voce   TEXT,
            fonte_testo     TEXT,
            motivazione_osa TEXT,
            soglia_da       BIGINT,
            soglia_il       TIMESTAMPTZ,
            creato_da       BIGINT NOT NULL,
            creato_il       TIMESTAMPTZ NOT NULL DEFAULT now(),
            disattivato_il  TIMESTAMPTZ,
            disattivato_da  BIGINT,
            CONSTRAINT haccp_punto_pkey PRIMARY KEY (id),
            CONSTRAINT haccp_punto_id_locale_uq UNIQUE (id, locale_id),
            CONSTRAINT haccp_punto_locale_fk FOREIGN KEY (locale_id) REFERENCES locale (id) ON DELETE RESTRICT,
            CONSTRAINT haccp_punto_creato_fk FOREIGN KEY (creato_da) REFERENCES locale_membro (id) ON DELETE RESTRICT,
            CONSTRAINT haccp_punto_soglia_da_fk FOREIGN KEY (soglia_da) REFERENCES locale_membro (id) ON DELETE RESTRICT,
            CONSTRAINT haccp_punto_disattivato_fk FOREIGN KEY (disattivato_da) REFERENCES locale_membro (id)
                ON DELETE RESTRICT,
            CONSTRAINT haccp_punto_tipo_ck CHECK (tipo IN ('frigo', 'freezer', 'abbattitore', 'banco_caldo',
                                                           'friggitrice', 'sanificazione', 'ricevimento_merci')),
            CONSTRAINT haccp_punto_nome_ck CHECK (char_length(btrim(nome)) BETWEEN 1 AND 80 AND char_length(nome) <= 80),
            CONSTRAINT haccp_punto_frequenza_ck CHECK (frequenza IN ('ogni_giorno', 'al_bisogno')),
            CONSTRAINT haccp_punto_origine_ck CHECK (soglia_origine IN ('libreria', 'scelta_osa', 'da_stabilire',
                                                                        'non_applicabile')),
            -- V1: nessuna soglia senza fonte. Libreria: voce + testo della fonte. Scelta dell'OSA:
            -- motivazione dichiarata. «Da stabilire» e «non si applica»: nessun numero.
            CONSTRAINT haccp_punto_soglia_ck CHECK (
                (soglia_origine IN ('da_stabilire', 'non_applicabile')
                    AND soglia_min IS NULL AND soglia_max IS NULL AND tempo_max_min IS NULL
                    AND libreria_voce IS NULL AND fonte_testo IS NULL AND motivazione_osa IS NULL)
                OR (soglia_origine = 'libreria'
                    AND libreria_voce ~ '^[A-Z]{2}-[0-9]{2}$'
                    AND fonte_testo IS NOT NULL AND char_length(fonte_testo) BETWEEN 10 AND 600
                    AND motivazione_osa IS NULL AND tempo_max_min IS NULL
                    AND (soglia_min IS NOT NULL OR soglia_max IS NOT NULL)
                    AND soglia_da IS NOT NULL AND soglia_il IS NOT NULL)
                OR (soglia_origine = 'scelta_osa'
                    AND libreria_voce IS NULL AND fonte_testo IS NULL
                    AND motivazione_osa IS NOT NULL AND char_length(btrim(motivazione_osa)) BETWEEN 3 AND 300
                    AND char_length(motivazione_osa) <= 300
                    AND (soglia_min IS NOT NULL OR soglia_max IS NOT NULL OR tempo_max_min IS NOT NULL)
                    AND soglia_da IS NOT NULL AND soglia_il IS NOT NULL)),
            CONSTRAINT haccp_punto_sanificazione_ck CHECK ((tipo = 'sanificazione') = (soglia_origine = 'non_applicabile')),
            CONSTRAINT haccp_punto_minmax_ck CHECK (soglia_min IS NULL OR soglia_max IS NULL OR soglia_min <= soglia_max),
            CONSTRAINT haccp_punto_scala_ck CHECK ((soglia_min IS NULL OR soglia_min BETWEEN -60 AND 300)
                                                   AND (soglia_max IS NULL OR soglia_max BETWEEN -60 AND 300)),
            CONSTRAINT haccp_punto_tempo_ck CHECK (tempo_max_min IS NULL
                                                   OR (tempo_max_min BETWEEN 1 AND 1440 AND tipo = 'abbattitore')),
            CONSTRAINT haccp_punto_disattivato_ck CHECK ((disattivato_il IS NULL) = (disattivato_da IS NULL))
        );
        CREATE INDEX haccp_punto_locale_ix ON haccp_punto (locale_id) WHERE disattivato_il IS NULL;

        CREATE TABLE haccp_registrazione (
            id                BIGSERIAL,
            locale_id         BIGINT NOT NULL,
            punto_id          BIGINT NOT NULL,
            membro_id         BIGINT NOT NULL,
            tipo              TEXT NOT NULL,
            registrata_il     TIMESTAMPTZ NOT NULL DEFAULT now(),
            giorno            DATE GENERATED ALWAYS AS ((registrata_il AT TIME ZONE 'Europe/Rome')::date) STORED,
            valore            NUMERIC(5,1),
            durata_min        INTEGER,
            eseguito          BOOLEAN,
            merce_esito       TEXT,
            olio_azione       TEXT,
            prodotto          TEXT,
            fornitore         TEXT,
            lotto             TEXT,
            nota              TEXT,
            soglia_origine    TEXT NOT NULL,
            soglia_min        NUMERIC(5,1),
            soglia_max        NUMERIC(5,1),
            tempo_max_min     INTEGER,
            libreria_voce     TEXT,
            fonte_testo       TEXT,
            motivazione_osa   TEXT,
            esito             TEXT NOT NULL,
            corregge_id       BIGINT,
            motivo_correzione TEXT,
            chiave            TEXT NOT NULL,
            CONSTRAINT haccp_registrazione_pkey PRIMARY KEY (id),
            CONSTRAINT haccp_registrazione_id_locale_uq UNIQUE (id, locale_id),
            CONSTRAINT haccp_registrazione_id_locale_punto_uq UNIQUE (id, locale_id, punto_id),
            CONSTRAINT haccp_registrazione_chiave_uq UNIQUE (locale_id, chiave),
            CONSTRAINT haccp_registrazione_corregge_uq UNIQUE (corregge_id),
            CONSTRAINT haccp_registrazione_locale_fk FOREIGN KEY (locale_id) REFERENCES locale (id) ON DELETE RESTRICT,
            CONSTRAINT haccp_registrazione_punto_fk FOREIGN KEY (punto_id, locale_id)
                REFERENCES haccp_punto (id, locale_id) ON DELETE RESTRICT,
            CONSTRAINT haccp_registrazione_membro_fk FOREIGN KEY (membro_id) REFERENCES locale_membro (id)
                ON DELETE RESTRICT,
            CONSTRAINT haccp_registrazione_corregge_fk FOREIGN KEY (corregge_id, locale_id, punto_id)
                REFERENCES haccp_registrazione (id, locale_id, punto_id) ON DELETE RESTRICT,
            CONSTRAINT haccp_registrazione_tipo_ck CHECK (tipo IN ('temperatura', 'sanificazione', 'merce', 'olio',
                                                                   'abbattimento')),
            CONSTRAINT haccp_registrazione_esito_ck CHECK (esito IN ('entro_limite', 'fuori_limite', 'non_valutabile')),
            CONSTRAINT haccp_registrazione_esito_calcolato_ck CHECK (
                esito = haccp_esito(tipo, valore, durata_min, eseguito, soglia_min, soglia_max, tempo_max_min)),
            CONSTRAINT haccp_registrazione_chiave_ck CHECK (chiave ~ '^[A-Za-z0-9_-]{16,64}$'),
            CONSTRAINT haccp_registrazione_correzione_ck CHECK ((corregge_id IS NULL) = (motivo_correzione IS NULL)
                AND (motivo_correzione IS NULL OR (char_length(btrim(motivo_correzione)) BETWEEN 3 AND 300
                                                   AND char_length(motivo_correzione) <= 300))
                AND (corregge_id IS NULL OR corregge_id <> id)),
            CONSTRAINT haccp_registrazione_campi_ck CHECK (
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
            CONSTRAINT haccp_registrazione_testi_ck CHECK (
                (prodotto IS NULL OR (char_length(btrim(prodotto)) BETWEEN 1 AND 120 AND char_length(prodotto) <= 120))
                AND (fornitore IS NULL OR (char_length(btrim(fornitore)) BETWEEN 1 AND 120
                                           AND char_length(fornitore) <= 120))
                AND (lotto IS NULL OR (char_length(btrim(lotto)) BETWEEN 1 AND 60 AND char_length(lotto) <= 60))
                AND (nota IS NULL OR (char_length(btrim(nota)) BETWEEN 1 AND 500 AND char_length(nota) <= 500))),
            CONSTRAINT haccp_registrazione_scala_ck CHECK (valore IS NULL OR valore BETWEEN -60 AND 300)
        );
        CREATE INDEX haccp_registrazione_giorno_ix ON haccp_registrazione (locale_id, giorno);

        CREATE TABLE haccp_nc (
            id               BIGSERIAL,
            locale_id        BIGINT NOT NULL,
            registrazione_id BIGINT NOT NULL,
            aperta_il        TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT haccp_nc_pkey PRIMARY KEY (id),
            CONSTRAINT haccp_nc_id_locale_uq UNIQUE (id, locale_id),
            CONSTRAINT haccp_nc_registrazione_uq UNIQUE (registrazione_id),
            CONSTRAINT haccp_nc_locale_fk FOREIGN KEY (locale_id) REFERENCES locale (id) ON DELETE RESTRICT,
            CONSTRAINT haccp_nc_registrazione_fk FOREIGN KEY (registrazione_id, locale_id)
                REFERENCES haccp_registrazione (id, locale_id) ON DELETE RESTRICT
        );
        CREATE INDEX haccp_nc_locale_ix ON haccp_nc (locale_id);

        CREATE TABLE haccp_nc_chiusura (
            id                 BIGSERIAL,
            locale_id          BIGINT NOT NULL,
            nc_id              BIGINT NOT NULL,
            membro_id          BIGINT NOT NULL,
            chiusa_il          TIMESTAMPTZ NOT NULL DEFAULT now(),
            azione_correttiva  TEXT NOT NULL,
            decisione_prodotto TEXT NOT NULL,
            quantita           TEXT,
            CONSTRAINT haccp_nc_chiusura_pkey PRIMARY KEY (id),
            CONSTRAINT haccp_nc_chiusura_nc_uq UNIQUE (nc_id),
            CONSTRAINT haccp_nc_chiusura_locale_fk FOREIGN KEY (locale_id) REFERENCES locale (id) ON DELETE RESTRICT,
            CONSTRAINT haccp_nc_chiusura_nc_fk FOREIGN KEY (nc_id, locale_id) REFERENCES haccp_nc (id, locale_id)
                ON DELETE RESTRICT,
            CONSTRAINT haccp_nc_chiusura_membro_fk FOREIGN KEY (membro_id) REFERENCES locale_membro (id)
                ON DELETE RESTRICT,
            CONSTRAINT haccp_nc_chiusura_azione_ck CHECK (char_length(btrim(azione_correttiva)) BETWEEN 3 AND 500
                                                          AND char_length(azione_correttiva) <= 500),
            CONSTRAINT haccp_nc_chiusura_decisione_ck CHECK (decisione_prodotto IN (
                'nessun_prodotto', 'bloccato', 'smaltito', 'rilavorato', 'reso_al_fornitore',
                'rilasciato_dopo_valutazione')),
            -- HACCP-7: prodotto bloccato, smaltito, rilavorato, reso o rilasciato → con la quantità
            CONSTRAINT haccp_nc_chiusura_quantita_ck CHECK (
                (decisione_prodotto = 'nessun_prodotto' AND quantita IS NULL)
                OR (decisione_prodotto <> 'nessun_prodotto' AND quantita IS NOT NULL
                    AND char_length(btrim(quantita)) BETWEEN 1 AND 60 AND char_length(quantita) <= 60))
        );

        CREATE TABLE haccp_controfirma (
            id              BIGSERIAL,
            locale_id       BIGINT NOT NULL,
            giorno          DATE NOT NULL,
            membro_id       BIGINT NOT NULL,
            firmata_il      TIMESTAMPTZ NOT NULL DEFAULT now(),
            impronta        TEXT NOT NULL,
            n_registrazioni INTEGER NOT NULL,
            n_nc            INTEGER NOT NULL,
            CONSTRAINT haccp_controfirma_pkey PRIMARY KEY (id),
            CONSTRAINT haccp_controfirma_uq UNIQUE (locale_id, giorno, membro_id, impronta),
            CONSTRAINT haccp_controfirma_locale_fk FOREIGN KEY (locale_id) REFERENCES locale (id) ON DELETE RESTRICT,
            CONSTRAINT haccp_controfirma_membro_fk FOREIGN KEY (membro_id) REFERENCES locale_membro (id)
                ON DELETE RESTRICT,
            CONSTRAINT haccp_controfirma_impronta_ck CHECK (impronta ~ '^[0-9a-f]{64}$'),
            CONSTRAINT haccp_controfirma_conteggi_ck CHECK (n_registrazioni >= 0 AND n_nc >= 0)
        );

        -- 7) solo in aggiunta (A6, R12): nessuna modifica né cancellazione, anche in SQL diretto
        CREATE FUNCTION haccp_solo_aggiunta() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path = public, pg_catalog
        AS $f$
        BEGIN
            RAISE EXCEPTION 'HACCP-T2: % su % rifiutato: il registro è solo in aggiunta (una correzione è una riga nuova)',
                TG_OP, TG_TABLE_NAME
                USING ERRCODE = 'restrict_violation', CONSTRAINT = 'haccp_solo_aggiunta';
        END
        $f$;

        -- 8) controlli all'inserimento di una registrazione (seconda difesa: le rotte fanno gli
        --    stessi controlli prima, con 403/404/409 puliti)
        CREATE FUNCTION haccp_registrazione_controlla() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path = public, pg_catalog
        AS $f$
        DECLARE
            p haccp_punto%ROWTYPE;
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
            -- la soglia applicata è quella del punto in questo momento (copia congelata, mai inventata)
            IF NEW.soglia_origine IS DISTINCT FROM p.soglia_origine OR NEW.soglia_min IS DISTINCT FROM p.soglia_min
               OR NEW.soglia_max IS DISTINCT FROM p.soglia_max OR NEW.tempo_max_min IS DISTINCT FROM p.tempo_max_min
               OR NEW.libreria_voce IS DISTINCT FROM p.libreria_voce OR NEW.fonte_testo IS DISTINCT FROM p.fonte_testo
               OR NEW.motivazione_osa IS DISTINCT FROM p.motivazione_osa THEN
                RAISE EXCEPTION 'HACCP-T2: la soglia della registrazione non è quella del punto'
                    USING ERRCODE = 'check_violation', CONSTRAINT = 'haccp_registrazione_soglia';
            END IF;
            RETURN NEW;
        END
        $f$;

        -- 9) chiusure e controfirme: membro attivo del locale con il ruolo giusto
        CREATE FUNCTION haccp_membro_controlla() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path = public, pg_catalog
        AS $f$
        DECLARE
            ammessi text[];
        BEGIN
            ammessi := CASE TG_TABLE_NAME
                WHEN 'haccp_nc_chiusura' THEN ARRAY['titolare_osa', 'responsabile_haccp', 'operatore']
                WHEN 'haccp_controfirma' THEN ARRAY['titolare_osa', 'verificatore'] END;
            IF ammessi IS NULL OR NOT EXISTS (
                    SELECT 1 FROM locale_membro WHERE id = NEW.membro_id AND locale_id = NEW.locale_id
                       AND stato = 'attivo' AND ruolo = ANY(ammessi)) THEN
                RAISE EXCEPTION 'HACCP-T2: % rifiutata: non è un membro attivo del locale con il ruolo richiesto', TG_TABLE_NAME
                    USING ERRCODE = 'check_violation', CONSTRAINT = 'haccp_membro';
            END IF;
            RETURN NEW;
        END
        $f$;

        -- 10) A5: ogni registrazione fuori limite (o merce respinta) apre la sua non conformità
        CREATE FUNCTION haccp_nc_apri() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path = public, pg_catalog
        AS $f$
        BEGIN
            IF NEW.esito = 'fuori_limite' OR NEW.merce_esito = 'respinto' THEN
                INSERT INTO haccp_nc (locale_id, registrazione_id, aperta_il)
                VALUES (NEW.locale_id, NEW.id, NEW.registrata_il);
            END IF;
            RETURN NULL;
        END
        $f$;

        CREATE TRIGGER haccp_registrazione_controlla_tg BEFORE INSERT ON haccp_registrazione
            FOR EACH ROW EXECUTE FUNCTION haccp_registrazione_controlla();
        CREATE TRIGGER haccp_registrazione_nc_tg AFTER INSERT ON haccp_registrazione
            FOR EACH ROW EXECUTE FUNCTION haccp_nc_apri();
        CREATE TRIGGER haccp_registrazione_solo_aggiunta_tg BEFORE UPDATE OR DELETE ON haccp_registrazione
            FOR EACH ROW EXECUTE FUNCTION haccp_solo_aggiunta();
        CREATE TRIGGER haccp_registrazione_no_truncate_tg BEFORE TRUNCATE ON haccp_registrazione
            FOR EACH STATEMENT EXECUTE FUNCTION haccp_solo_aggiunta();
        CREATE TRIGGER haccp_nc_solo_aggiunta_tg BEFORE UPDATE OR DELETE ON haccp_nc
            FOR EACH ROW EXECUTE FUNCTION haccp_solo_aggiunta();
        CREATE TRIGGER haccp_nc_no_truncate_tg BEFORE TRUNCATE ON haccp_nc
            FOR EACH STATEMENT EXECUTE FUNCTION haccp_solo_aggiunta();
        CREATE TRIGGER haccp_nc_chiusura_controlla_tg BEFORE INSERT ON haccp_nc_chiusura
            FOR EACH ROW EXECUTE FUNCTION haccp_membro_controlla();
        CREATE TRIGGER haccp_nc_chiusura_solo_aggiunta_tg BEFORE UPDATE OR DELETE ON haccp_nc_chiusura
            FOR EACH ROW EXECUTE FUNCTION haccp_solo_aggiunta();
        CREATE TRIGGER haccp_nc_chiusura_no_truncate_tg BEFORE TRUNCATE ON haccp_nc_chiusura
            FOR EACH STATEMENT EXECUTE FUNCTION haccp_solo_aggiunta();
        CREATE TRIGGER haccp_controfirma_controlla_tg BEFORE INSERT ON haccp_controfirma
            FOR EACH ROW EXECUTE FUNCTION haccp_membro_controlla();
        CREATE TRIGGER haccp_controfirma_solo_aggiunta_tg BEFORE UPDATE OR DELETE ON haccp_controfirma
            FOR EACH ROW EXECUTE FUNCTION haccp_solo_aggiunta();
        CREATE TRIGGER haccp_controfirma_no_truncate_tg BEFORE TRUNCATE ON haccp_controfirma
            FOR EACH STATEMENT EXECUTE FUNCTION haccp_solo_aggiunta();
    ELSE
        -- già presenti: devono essere tabelle vere (relkind 'r')
        SELECT string_agg(c.relname || '=' || c.relkind::text, ', ') INTO trovato
          FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
         WHERE n.nspname = 'public' AND c.relname = ANY(tabelle) AND c.relkind <> 'r';
        IF trovato IS NOT NULL THEN
            RAISE EXCEPTION 'HACCP-T2: oggetti omonimi che non sono tabelle (%). Nessuna modifica.', trovato;
        END IF;
    END IF;

    -- 11) verifica strutturale (LOTTO-15): colonne (anche generate), vincoli, indici, trigger con il
    --     loro stato, RLS, policy, regole e definizione delle 5 funzioni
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
        RAISE EXCEPTION 'HACCP-T2: struttura diversa da quella attesa (impronta %, attesa %). Annullato, nessuna modifica.',
            trovato, atteso;
    END IF;

    IF n_presenti = 5 THEN
        RAISE NOTICE 'HACCP-T2 GIÀ PRESENTE: le 5 tabelle (con trigger e funzioni attesi) esistono con la struttura attesa. Nessuna modifica.';
        RETURN;
    END IF;

    -- 12) tabelle appena create: vuote
    SELECT (SELECT count(*) FROM haccp_punto) + (SELECT count(*) FROM haccp_registrazione)
         + (SELECT count(*) FROM haccp_nc) + (SELECT count(*) FROM haccp_nc_chiusura)
         + (SELECT count(*) FROM haccp_controfirma) INTO n_righe;
    IF n_righe <> 0 THEN
        RAISE EXCEPTION 'HACCP-T2: verifica fallita, righe inattese (%) nelle tabelle nuove. Annullato.', n_righe;
    END IF;

    RAISE NOTICE 'HACCP-T2 ok: create haccp_punto, haccp_registrazione, haccp_nc, haccp_nc_chiusura, haccp_controfirma (vuote), 5 funzioni e i loro trigger (struttura %).', trovato;
END
$$;

-- Controllo a vista dopo l'esecuzione (sola lettura):
SELECT table_name, count(*) AS colonne
  FROM information_schema.columns
 WHERE table_schema = 'public'
   AND table_name IN ('haccp_punto', 'haccp_registrazione', 'haccp_nc', 'haccp_nc_chiusura', 'haccp_controfirma')
 GROUP BY table_name ORDER BY table_name;
