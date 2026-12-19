-- ============================================================================
-- B1 — DRY-RUN (prova a secco) di sql/B1_utenti_bloccato.sql
--
-- Esegue ESATTAMENTE lo stesso blocco del comando (controllo d'impronta, colonne,
-- vincolo, verifiche) e alla fine lo ANNULLA di proposito con un errore.
-- Non salva niente, qualunque sia lo strumento con cui lo si esegue (anche una
-- console web che fa "commit automatico"): un blocco DO che finisce in errore
-- viene annullato per intero da Postgres.
--
-- Esito atteso: un ERRORE che comincia con
--     B1 DRY-RUN riuscito, NIENTE salvato (annullato di proposito): ...
-- = tutto ok, il comando vero andrebbe a buon fine. Qualunque altro errore
-- (es. "B1: impronta inattesa") = il comando vero si fermerebbe allo stesso punto.
-- Dopo il dry-run la query in fondo deve restituire 0 righe (nessuna colonna creata).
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

    RAISE EXCEPTION 'B1 DRY-RUN riuscito, NIENTE salvato (annullato di proposito): colonne bloccato_il e bloccato_motivo presenti, vincolo utenti_bloccato_mai_attivo attivo. Utenti=% (attivi=%, bloccati=%), righe invariate.', n_utenti, n_attivi, n_bloccati;
END
$$;

-- Dopo il dry-run: deve restituire 0 righe (prima di aver eseguito il comando vero).
SELECT column_name
  FROM information_schema.columns
 WHERE table_schema = 'public' AND table_name = 'utenti'
   AND column_name IN ('bloccato_il', 'bloccato_motivo');
