-- ============================================================================
-- G1 — proprietario dei menu (specifica approvata dal revisore il 16-17/12)
--
-- Cosa fa: aggiunge alla tabella `menu` la colonna `proprietario TEXT` (nullable).
--   'u:<id utente>'      = menu di un utente loggato
--   'd:<uuid dispositivo>' = menu di un dispositivo anonimo
--   NULL                 = menu orfano (creato prima di G1): la carta resta
--                          pubblica, nessuno può modificarlo. NESSUN valore viene
--                          assegnato ai menu esistenti.
--
-- ORDINE: questo comando va eseguito (dopo approvazione) PRIMA di unire la PR G1.
-- Il codice G1 non crea la colonna: se manca, le rotte dei menu rispondono 503.
--
-- Sicurezza: controllo d'impronta del database. Se il database non è quello
-- atteso (nodi totali 7418, Prodotti 1647) il comando si ferma e non tocca nulla.
-- Idempotente: rieseguirlo non cambia niente (ADD COLUMN IF NOT EXISTS).
-- Tutto in un unico blocco: o va a buon fine per intero, o non cambia nulla.
-- ============================================================================

DO $$
DECLARE
    n_nodi      bigint;
    n_prodotti  bigint;
    n_menu      bigint;
    n_assegnati bigint;
BEGIN
    -- 1) impronta del database
    SELECT count(*) INTO n_nodi FROM nodes;
    SELECT count(*) INTO n_prodotti FROM nodes WHERE type = 'Prodotto';
    IF n_nodi <> 7418 OR n_prodotti <> 1647 THEN
        RAISE EXCEPTION 'G1: impronta inattesa (nodi=%, Prodotti=%; attesi 7418 e 1647). Nessuna modifica.',
            n_nodi, n_prodotti;
    END IF;

    -- 2) la tabella menu deve esistere
    IF to_regclass('public.menu') IS NULL THEN
        RAISE EXCEPTION 'G1: la tabella menu non esiste. Nessuna modifica.';
    END IF;

    -- 3) la colonna (nessun valore assegnato: i menu esistenti restano orfani)
    ALTER TABLE menu ADD COLUMN IF NOT EXISTS proprietario TEXT;

    -- 4) verifica finale
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.columns
         WHERE table_schema = 'public' AND table_name = 'menu'
           AND column_name = 'proprietario' AND data_type = 'text'
           AND is_nullable = 'YES'
    ) THEN
        RAISE EXCEPTION 'G1: verifica fallita, la colonna menu.proprietario non risulta TEXT nullable.';
    END IF;
    SELECT count(*), count(proprietario) INTO n_menu, n_assegnati FROM menu;
    RAISE NOTICE 'G1 ok: colonna menu.proprietario presente. Menu totali=%, con proprietario=% (orfani=%).',
        n_menu, n_assegnati, n_menu - n_assegnati;
END
$$;

-- Controllo a vista dopo l'esecuzione (sola lettura):
SELECT column_name, data_type, is_nullable
  FROM information_schema.columns
 WHERE table_schema = 'public' AND table_name = 'menu' AND column_name = 'proprietario';
