-- ============================================================================
-- B1 — stato "bloccato" esplicito sugli account (revisore 19/12: il link di
--      verifica email non deve poter riattivare un account disattivato)
--
-- PERCHÉ: oggi utenti.attivo = FALSE vuol dire DUE cose diverse:
--   - "email non ancora verificata" (la registrazione crea l'account non attivo);
--   - "account bloccato" (da un amministratore o per sicurezza).
--   Il link di verifica fa `UPDATE utenti SET attivo=TRUE` e non può distinguerle.
--
-- COSA FA (solo struttura, NESSUNA riga viene modificata):
--   1. utenti.bloccato_il     TIMESTAMPTZ NULL  (quando è stato bloccato; NULL = non bloccato)
--   2. utenti.bloccato_motivo TEXT        NULL  (perché; testo libero, facoltativo)
--   3. vincolo utenti_bloccato_mai_attivo:
--        CHECK (bloccato_il IS NULL OR attivo IS NOT TRUE)
--      = un account bloccato non può tornare attivo, da NESSUNA strada
--        (link di verifica, codice vecchio, comando scritto a mano). Per sbloccarlo
--        bisogna togliere bloccato_il e rimettere attivo=TRUE nello stesso comando.
--   Gli account esistenti restano tutti "non bloccati" (bloccato_il = NULL): il vincolo
--   è soddisfatto da subito, nessun account cambia comportamento.
--
-- ORDINE: 1) B1_utenti_bloccato_DRYRUN.sql (prova, non salva niente)
--         2) questo file
--         3) solo dopo: unire la PR "verifica email non riattiva".
--         Il codice della PR non crea la colonna: se manca, la verifica email
--         risponde 503 e NON attiva nessun account.
--
-- SICUREZZA: controllo d'impronta (nodi 7418 / Prodotti 1647) o si ferma.
--   Fotografia md5 delle colonne id, email, piano, attivo e password_h (come impronta)
--   di tutte le righe di utenti, prima e dopo, nello stesso blocco: se cambia, annulla
--   tutto. NON copre le altre colonne (ts, profilo_sensoriale). Un solo blocco: o va per
--   intero o non cambia niente. lock_timeout 5 s: se utenti è occupata, si ferma.
-- Idempotente: rieseguirlo non cambia niente (colonne e vincolo già presenti).
-- ============================================================================

DO $$
DECLARE
    n_nodi       bigint;
    n_prodotti   bigint;
    n_utenti     bigint;
    n_attivi     bigint;
    n_bloccati   bigint;
    imp_pre      text;
    imp_post     text;
    c_bloccato   boolean;
    c_motivo     boolean;
    v_ok         boolean;
BEGIN
    -- 0) se il lucchetto su utenti non arriva entro 5 secondi, si ferma senza cambiare niente
    --    (revisore 19/12). Vale solo dentro questa transazione.
    SET LOCAL lock_timeout = '5s';

    -- 1) impronta del database
    SELECT count(*) INTO n_nodi FROM nodes;
    SELECT count(*) INTO n_prodotti FROM nodes WHERE type = 'Prodotto';
    IF n_nodi <> 7418 OR n_prodotti <> 1647 THEN
        RAISE EXCEPTION 'B1: impronta inattesa (nodi=%, Prodotti=%; attesi 7418 e 1647). Nessuna modifica.',
            n_nodi, n_prodotti;
    END IF;

    -- 2) la tabella utenti deve esistere
    IF to_regclass('public.utenti') IS NULL THEN
        RAISE EXCEPTION 'B1: la tabella utenti non esiste. Nessuna modifica.';
    END IF;

    -- 3) fotografia PRIMA: id, email, piano, attivo, md5(password_h) di tutte le righe
    SELECT md5(coalesce(string_agg(id::text || '|' || email || '|' || coalesce(piano,'') || '|' ||
                                   coalesce(attivo::text,'') || '|' || md5(coalesce(password_h,'')),
                                   ',' ORDER BY id), ''))
      INTO imp_pre FROM utenti;

    -- 4) le due colonne (nullable, nessun valore assegnato)
    ALTER TABLE utenti ADD COLUMN IF NOT EXISTS bloccato_il TIMESTAMPTZ;
    ALTER TABLE utenti ADD COLUMN IF NOT EXISTS bloccato_motivo TEXT;

    -- 5) il vincolo: bloccato => mai attivo
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                    WHERE conrelid = 'public.utenti'::regclass
                      AND conname = 'utenti_bloccato_mai_attivo') THEN
        ALTER TABLE utenti ADD CONSTRAINT utenti_bloccato_mai_attivo
            CHECK (bloccato_il IS NULL OR attivo IS NOT TRUE);
    END IF;

    -- 6) verifica finale (se fallisce: annulla tutto il blocco)
    SELECT EXISTS (SELECT 1 FROM information_schema.columns
                    WHERE table_schema = 'public' AND table_name = 'utenti'
                      AND column_name = 'bloccato_il'
                      AND data_type = 'timestamp with time zone' AND is_nullable = 'YES')
      INTO c_bloccato;
    SELECT EXISTS (SELECT 1 FROM information_schema.columns
                    WHERE table_schema = 'public' AND table_name = 'utenti'
                      AND column_name = 'bloccato_motivo'
                      AND data_type = 'text' AND is_nullable = 'YES')
      INTO c_motivo;
    IF NOT c_bloccato OR NOT c_motivo THEN
        RAISE EXCEPTION 'B1: verifica fallita, colonne bloccato_il (timestamptz) / bloccato_motivo (text) non corrette. Annullato.';
    END IF;
    SELECT EXISTS (SELECT 1 FROM pg_constraint
                    WHERE conrelid = 'public.utenti'::regclass
                      AND conname = 'utenti_bloccato_mai_attivo'
                      AND contype = 'c' AND convalidated
                      AND pg_get_constraintdef(oid) ILIKE '%bloccato_il IS NULL%attivo IS NOT TRUE%')
      INTO v_ok;
    IF NOT v_ok THEN
        RAISE EXCEPTION 'B1: verifica fallita, vincolo utenti_bloccato_mai_attivo assente o diverso. Annullato.';
    END IF;
    SELECT md5(coalesce(string_agg(id::text || '|' || email || '|' || coalesce(piano,'') || '|' ||
                                   coalesce(attivo::text,'') || '|' || md5(coalesce(password_h,'')),
                                   ',' ORDER BY id), ''))
      INTO imp_post FROM utenti;
    IF imp_pre <> imp_post THEN
        RAISE EXCEPTION 'B1: verifica fallita, una riga di utenti è cambiata. Annullato.';
    END IF;
    SELECT count(*), count(*) FILTER (WHERE attivo IS TRUE), count(bloccato_il)
      INTO n_utenti, n_attivi, n_bloccati FROM utenti;

    RAISE NOTICE 'B1 ok: colonne bloccato_il e bloccato_motivo presenti, vincolo utenti_bloccato_mai_attivo attivo. Utenti=% (attivi=%, bloccati=%), righe invariate.', n_utenti, n_attivi, n_bloccati;
END
$$;

-- Controllo a vista dopo l'esecuzione (sola lettura):
SELECT column_name, data_type, is_nullable
  FROM information_schema.columns
 WHERE table_schema = 'public' AND table_name = 'utenti'
   AND column_name IN ('bloccato_il', 'bloccato_motivo');
