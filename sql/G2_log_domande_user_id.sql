-- ============================================================
-- G2 — log_domande.user_id (controllo del codice 16/12, approvato dal revisore 17/12)
--
-- PERCHÉ: in produzione log_domande non ha la colonna user_id. /v1/supporto la usa
-- nell'INSERT (che quindi falliva in silenzio) e il pannello /admin/assistenza la usa
-- nelle letture. Questo script aggiunge SOLO la colonna, nullable (anonimi = NULL).
--
-- CHI / QUANDO: lo esegue Michele, a mano, PRIMA del merge della PR «G2+G3».
-- Il codice dell'app non fa DDL.
--
-- SICUREZZA: controllo d'impronta prima di toccare qualcosa. Se il database non è
-- quello atteso (nodes = 7418, nodi Prodotto = 1647) lo script si ferma con un errore
-- e non cambia nulla. Tutto in una transazione: o va tutto, o niente.
-- Idempotente: rieseguirlo non fa danni (ADD COLUMN IF NOT EXISTS).
--
-- Esecuzione: psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f sql/G2_log_domande_user_id.sql
-- ============================================================
BEGIN;

DO $$
DECLARE
    n_nodes     bigint;
    n_prodotti  bigint;
    ha_colonna  boolean;
BEGIN
    -- 1. Impronta del database
    SELECT count(*) INTO n_nodes FROM nodes;
    SELECT count(*) INTO n_prodotti FROM nodes WHERE type = 'Prodotto';
    IF n_nodes <> 7418 OR n_prodotti <> 1647 THEN
        RAISE EXCEPTION 'Impronta inattesa: nodes=% (attesi 7418), Prodotto=% (attesi 1647). Nessuna modifica.',
            n_nodes, n_prodotti;
    END IF;
    RAISE NOTICE 'Impronta OK: nodes=%, Prodotto=%', n_nodes, n_prodotti;

    -- 2. La modifica (unica): colonna nullable, nessun default, nessun riempimento
    ALTER TABLE log_domande ADD COLUMN IF NOT EXISTS user_id TEXT;

    -- 3. Verifica finale
    SELECT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'log_domande'
          AND column_name = 'user_id' AND data_type = 'text' AND is_nullable = 'YES'
    ) INTO ha_colonna;
    IF NOT ha_colonna THEN
        RAISE EXCEPTION 'Verifica fallita: log_domande.user_id (text, nullable) non presente. Annullo.';
    END IF;
    RAISE NOTICE 'Verifica OK: log_domande.user_id presente (text, nullable).';
END
$$;

COMMIT;
