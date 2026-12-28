-- NON LANCIARE — file non autorizzato (LOTTO-1, LOTTO-2, LOTTO-3). Si lancia solo dopo PASSO 0, DRY-RUN
-- (sql/haccp_t1_locale_DRYRUN.sql), ANNULLAMENTO approvato (sql/haccp_t1_locale_ANNULLA.sql) e
-- autorizzazione del revisore e del titolare legata all'md5 di questo file. Mai da migrate_postgres.py.
-- ============================================================================
-- HACCP T1 — locale, membri con ruolo, inviti (direzione HACCP v2, §5 e §6 tappa T1)
--
-- COSA FA (solo struttura, SOLO ADDITIVA: nessuna tabella esistente viene toccata, nessuna riga
-- esistente viene letta o modificata a parte il conteggio dei nodi per l'impronta):
--   1. locale         — il locale (nome, indirizzo facoltativo, tipo di attività, chi l'ha creato, quando)
--   2. locale_invito  — inviti monouso con scadenza; nel DB solo lo SHA-256 del token, mai il token;
--                       dell'email solo un HMAC (per riconoscere chi accetta) e la forma mascherata,
--                       svuotati entrambi quando l'invito si usa o si revoca
--   3. locale_membro  — appartenenza a periodi: (locale, account, ruolo, dal, al, stato). Un cambio
--                       di ruolo chiude la riga e ne apre un'altra: lo storico resta
--   4. locale_limiti  — contatori dei limiti (UPSERT atomico con il limite dentro, SEC-9)
--   5. locale_almeno_un_titolare() + trigger di vincolo locale_membro_titolare_tg (seconda difesa,
--      revisione interna #873 P1): DEFERRABLE INITIALLY DEFERRED, al COMMIT rifiuta una transazione
--      che lascia un locale aperto (chiuso_il IS NULL) senza titolare attivo. Prima di contare prende
--      il lucchetto sulla riga del locale (lo stesso delle rotte) con una SCRITTURA SENZA EFFETTI
--      (UPDATE locale SET id = id), non con un semplice SELECT … FOR UPDATE (verifica interna #873,
--      P3-b): in READ COMMITTED si comporta come FOR UPDATE (aspetta chi tiene la riga, poi il
--      conteggio vede i suoi cambi); in REPEATABLE READ e SERIALIZABLE, se un'altra transazione
--      confermata dopo la nostra fotografia ha già tolto un titolare dello stesso locale, il suo
--      trigger ha scritto la riga del locale e il nostro fallisce con 40001. Un FOR UPDATE da solo
--      non basta: Postgres dà 40001 solo se l'altra transazione ha MODIFICATO la riga, non se l'ha
--      soltanto bloccata, e la fotografia vedrebbe ancora attivo il titolare uscito (provato: zero
--      titolari). La scrittura non cambia nessun valore. Non copre TRUNCATE (salta i trigger di
--      riga; serve il proprietario della tabella).
--
-- NESSUNA chiave esterna verso utenti(id), di proposito: cancellazione_account.py annulla tutto se
-- trova vincoli verso utenti che non conosce, e la decisione M8 vuole che il locale e i suoi registri
-- restino quando una persona cancella l'account. La cancellazione dell'account svuota user_id /
-- creato_da / usato_da / chiuso_da (vedi cancellazione_account.py, passo 7-bis).
-- Le chiavi esterne interne (membro → locale, invito → locale, membro → invito) sono ON DELETE
-- RESTRICT: un locale con membri o inviti non si cancella per sbaglio.
--
-- SICUREZZA:
--   - impronta del database (nodi 7418 / Prodotti 1647, LOTTO-6) o si ferma;
--   - schema public e search_path fissati dentro la transazione;
--   - installazione parziale (alcune delle 4 tabelle sì, altre no) → STOP;
--   - tabelle già presenti con struttura diversa (impronta strutturale, LOTTO-15) → STOP;
--   - omonimi (sequenze o indici con gli stessi nomi su altre tabelle) → STOP;
--   - un solo blocco DO: o va per intero o non cambia niente; lock_timeout 5 s.
--   - impronta strutturale estesa (revisione interna #873 P2): anche trigger (con lo stato
--     abilitato/disabilitato), sicurezza di riga (RLS, FORCE, policy), regole e definizione della
--     funzione del trigger; un trigger estraneo o la RLS accesa → STOP.
-- IDEMPOTENTE: se le 4 tabelle ci sono già, con la struttura attesa, si ferma con un NOTICE e non
-- cambia niente.
-- ============================================================================

DO $$
DECLARE
    tabelle     text[] := ARRAY['locale', 'locale_invito', 'locale_membro', 'locale_limiti'];
    -- tutte le relazioni che questo file crea (tabelle, sequenze, indici)
    relazioni   text[] := ARRAY['locale', 'locale_invito', 'locale_membro', 'locale_limiti',
                                'locale_id_seq', 'locale_invito_id_seq', 'locale_membro_id_seq',
                                'locale_pkey', 'locale_invito_pkey', 'locale_invito_token_uq',
                                'locale_invito_aperti_ix', 'locale_membro_pkey', 'locale_membro_attivo_uq',
                                'locale_membro_utente_ix', 'locale_limiti_pkey'];
    atteso      text := 'ef540076ab0c53fbd138992d2232d5fd';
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
        RAISE EXCEPTION 'HACCP-T1: impronta inattesa (nodi=%, Prodotti=%; attesi 7418 e 1647). Nessuna modifica.',
            n_nodi, n_prodotti;
    END IF;

    -- 2) stato attuale delle 4 tabelle: nessuna (si crea) oppure tutte (si verifica e ci si ferma)
    SELECT count(*) INTO n_presenti
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = 'public' AND c.relname = ANY(tabelle);
    IF n_presenti NOT IN (0, 4) THEN
        RAISE EXCEPTION 'HACCP-T1: installazione parziale (% tabelle su 4 presenti). Nessuna modifica: serve una decisione a mano.',
            n_presenti;
    END IF;

    IF n_presenti = 0 THEN
        -- 3) omonimi: nessuna delle relazioni da creare deve esistere già (sequenze, indici, tipi)
        SELECT count(*) INTO n_omonimi
          FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
         WHERE n.nspname = 'public' AND c.relname = ANY(relazioni);
        SELECT n_omonimi + count(*) INTO n_omonimi
          FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace
         WHERE n.nspname = 'public' AND t.typname = ANY(tabelle);
        SELECT n_omonimi + count(*) INTO n_omonimi
          FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
         WHERE n.nspname = 'public' AND p.proname = 'locale_almeno_un_titolare';
        IF n_omonimi > 0 THEN
            RAISE EXCEPTION 'HACCP-T1: % oggetti omonimi già presenti nello schema public. Nessuna modifica.', n_omonimi;
        END IF;

        -- 4) le tabelle
        CREATE TABLE IF NOT EXISTS locale (
            id            BIGSERIAL,
            nome          TEXT NOT NULL,
            indirizzo     TEXT,
            tipo_attivita TEXT NOT NULL,
            creato_da     INTEGER,
            creato_il     TIMESTAMPTZ NOT NULL DEFAULT now(),
            chiuso_il     TIMESTAMPTZ,
            chiuso_da     INTEGER,
            CONSTRAINT locale_pkey PRIMARY KEY (id),
            CONSTRAINT locale_chiusura_ck CHECK (chiuso_da IS NULL OR chiuso_il IS NOT NULL),
            CONSTRAINT locale_nome_ck CHECK (char_length(btrim(nome)) BETWEEN 1 AND 120
                                             AND char_length(nome) <= 120),
            CONSTRAINT locale_indirizzo_ck CHECK (indirizzo IS NULL
                                                  OR (char_length(btrim(indirizzo)) BETWEEN 1 AND 300
                                                      AND char_length(indirizzo) <= 300)),
            CONSTRAINT locale_tipo_ck CHECK (tipo_attivita IN ('bar', 'ristorante', 'pizzeria',
                                             'panificio_pasticceria', 'gelateria', 'gastronomia', 'altro'))
        );

        CREATE TABLE IF NOT EXISTS locale_invito (
            id               BIGSERIAL,
            locale_id        BIGINT NOT NULL,
            token_sha256     TEXT NOT NULL,
            ruolo            TEXT NOT NULL,
            email_hmac       TEXT,
            email_mascherata TEXT,
            creato_da        INTEGER,
            creato_il        TIMESTAMPTZ NOT NULL DEFAULT now(),
            scade_il         TIMESTAMPTZ NOT NULL,
            usato_il         TIMESTAMPTZ,
            usato_da         INTEGER,
            revocato_il      TIMESTAMPTZ,
            CONSTRAINT locale_invito_pkey PRIMARY KEY (id),
            CONSTRAINT locale_invito_locale_fk FOREIGN KEY (locale_id) REFERENCES locale (id) ON DELETE RESTRICT,
            CONSTRAINT locale_invito_token_uq UNIQUE (token_sha256),
            CONSTRAINT locale_invito_token_ck CHECK (token_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT locale_invito_ruolo_ck CHECK (ruolo IN ('titolare_osa', 'responsabile_haccp', 'operatore',
                                                               'verificatore', 'consulente_lettura')),
            CONSTRAINT locale_invito_email_ck CHECK (email_hmac IS NULL OR email_hmac ~ '^[0-9a-f]{64}$'),
            CONSTRAINT locale_invito_mascherata_ck CHECK (email_mascherata IS NULL
                                                          OR char_length(email_mascherata) BETWEEN 3 AND 120),
            CONSTRAINT locale_invito_aperto_ck CHECK (usato_il IS NOT NULL OR revocato_il IS NOT NULL
                                                      OR (email_hmac IS NOT NULL AND email_mascherata IS NOT NULL)),
            CONSTRAINT locale_invito_chiuso_ck CHECK (usato_il IS NULL OR revocato_il IS NULL),
            CONSTRAINT locale_invito_scadenza_ck CHECK (scade_il > creato_il
                                                        AND scade_il <= creato_il + INTERVAL '30 days')
        );
        CREATE INDEX IF NOT EXISTS locale_invito_aperti_ix ON locale_invito (locale_id)
            WHERE usato_il IS NULL AND revocato_il IS NULL;

        CREATE TABLE IF NOT EXISTS locale_membro (
            id         BIGSERIAL,
            locale_id  BIGINT NOT NULL,
            user_id    INTEGER,
            ruolo      TEXT NOT NULL,
            stato      TEXT NOT NULL DEFAULT 'attivo',
            invito_id  BIGINT,
            dal        TIMESTAMPTZ NOT NULL DEFAULT now(),
            al         TIMESTAMPTZ,
            chiuso_da  INTEGER,
            CONSTRAINT locale_membro_pkey PRIMARY KEY (id),
            CONSTRAINT locale_membro_locale_fk FOREIGN KEY (locale_id) REFERENCES locale (id) ON DELETE RESTRICT,
            CONSTRAINT locale_membro_invito_fk FOREIGN KEY (invito_id) REFERENCES locale_invito (id)
                ON DELETE RESTRICT,
            CONSTRAINT locale_membro_ruolo_ck CHECK (ruolo IN ('titolare_osa', 'responsabile_haccp', 'operatore',
                                                               'verificatore', 'consulente_lettura')),
            CONSTRAINT locale_membro_stato_ck CHECK (stato IN ('attivo', 'ruolo_cambiato', 'uscito', 'rimosso',
                                                               'account_cancellato', 'locale_chiuso')),
            CONSTRAINT locale_membro_periodo_ck CHECK ((stato = 'attivo') = (al IS NULL)
                                                       AND (al IS NULL OR al >= dal)),
            CONSTRAINT locale_membro_account_ck CHECK (stato <> 'attivo' OR user_id IS NOT NULL)
        );
        CREATE UNIQUE INDEX IF NOT EXISTS locale_membro_attivo_uq ON locale_membro (locale_id, user_id)
            WHERE stato = 'attivo';
        CREATE INDEX IF NOT EXISTS locale_membro_utente_ix ON locale_membro (user_id) WHERE stato = 'attivo';

        CREATE TABLE IF NOT EXISTS locale_limiti (
            chiave    TEXT NOT NULL,
            finestra  TIMESTAMPTZ NOT NULL,
            conteggio INTEGER NOT NULL,
            CONSTRAINT locale_limiti_pkey PRIMARY KEY (chiave, finestra),
            CONSTRAINT locale_limiti_chiave_ck CHECK (chiave ~ '^[a-z]{1,12}:[0-9]{1,19}$'),
            CONSTRAINT locale_limiti_conteggio_ck CHECK (conteggio >= 0)
        );

        -- seconda difesa dell'invariante «almeno un titolare» (le rotte e cancellazione_account lo
        -- controllano già, sotto lo stesso lucchetto): al COMMIT, per ogni riga che era un titolare
        -- attivo, lucchetto sul locale con una scrittura senza effetti (in REPEATABLE READ e
        -- SERIALIZABLE: 40001 se un'altra transazione confermata l'ha già scritta, vedi punto 5) e
        -- conteggio (in READ COMMITTED con una fotografia nuova)
        CREATE FUNCTION locale_almeno_un_titolare() RETURNS trigger
            LANGUAGE plpgsql
            SET search_path = public, pg_catalog
        AS $f$
        BEGIN
            IF OLD.stato <> 'attivo' OR OLD.ruolo <> 'titolare_osa' THEN
                RETURN NULL;
            END IF;
            UPDATE locale SET id = id WHERE id = OLD.locale_id AND chiuso_il IS NULL;
            IF NOT FOUND THEN
                RETURN NULL;
            END IF;
            IF NOT EXISTS (SELECT 1 FROM locale_membro
                            WHERE locale_id = OLD.locale_id AND stato = 'attivo' AND ruolo = 'titolare_osa') THEN
                RAISE EXCEPTION 'HACCP-T1: il locale % resterebbe senza titolare', OLD.locale_id
                    USING ERRCODE = 'check_violation', CONSTRAINT = 'locale_almeno_un_titolare';
            END IF;
            RETURN NULL;
        END
        $f$;
        CREATE CONSTRAINT TRIGGER locale_membro_titolare_tg
            AFTER UPDATE OR DELETE ON locale_membro
            DEFERRABLE INITIALLY DEFERRED
            FOR EACH ROW EXECUTE FUNCTION locale_almeno_un_titolare();
    ELSE
        -- già presenti: devono essere tabelle vere (relkind 'r')
        SELECT string_agg(c.relname || '=' || c.relkind::text, ', ') INTO trovato
          FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
         WHERE n.nspname = 'public' AND c.relname = ANY(tabelle) AND c.relkind <> 'r';
        IF trovato IS NOT NULL THEN
            RAISE EXCEPTION 'HACCP-T1: oggetti omonimi che non sono tabelle (%). Nessuna modifica.', trovato;
        END IF;
    END IF;

    -- 5) verifica strutturale (colonne, tipi, nullabilità, default, vincoli con la loro definizione,
    --    indici con la loro definizione): CREATE ... IF NOT EXISTS da solo non basta (LOTTO-15)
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
         WHERE n.nspname = 'public' AND p.proname = 'locale_almeno_un_titolare'
    ) s;
    IF trovato <> atteso THEN
        RAISE EXCEPTION 'HACCP-T1: struttura diversa da quella attesa (impronta %, attesa %). Annullato, nessuna modifica.',
            trovato, atteso;
    END IF;

    IF n_presenti = 4 THEN
        RAISE NOTICE 'HACCP-T1 GIÀ PRESENTE: le 4 tabelle (con trigger, funzione e RLS attesi) esistono con la struttura attesa. Nessuna modifica.';
        RETURN;
    END IF;

    -- 6) tabelle appena create: vuote
    SELECT (SELECT count(*) FROM locale) + (SELECT count(*) FROM locale_invito)
         + (SELECT count(*) FROM locale_membro) + (SELECT count(*) FROM locale_limiti) INTO n_righe;
    IF n_righe <> 0 THEN
        RAISE EXCEPTION 'HACCP-T1: verifica fallita, righe inattese (%) nelle tabelle nuove. Annullato.', n_righe;
    END IF;

    RAISE NOTICE 'HACCP-T1 ok: create locale, locale_invito, locale_membro, locale_limiti (vuote) e il vincolo locale_membro_titolare_tg (struttura %).', trovato;
END
$$;

-- Controllo a vista dopo l'esecuzione (sola lettura):
SELECT table_name, count(*) AS colonne
  FROM information_schema.columns
 WHERE table_schema = 'public' AND table_name IN ('locale', 'locale_invito', 'locale_membro', 'locale_limiti')
 GROUP BY table_name ORDER BY table_name;
