-- ============================================================================
-- C3 — DRY-RUN (prova a secco) di sql/C3_fen_temperatura_impasto.sql.
-- Esegue lo stesso blocco e alla fine lo ANNULLA di proposito con un errore: non salva niente.
-- Esito atteso: un ERRORE che comincia con «C3 DRY-RUN riuscito, NIENTE salvato».
-- Qualunque altro errore = il comando vero si fermerebbe allo stesso punto.
--
-- Cosa fa: corregge UN campo di UNA scheda, fen-temperatura-impasto -> data.numero_bersaglio.
-- Oggi dice «Q10: +2°C = +25% di fermentazione» (×1,25 ogni 2 °C): per 4 h a 24 °C portate a
-- 16 °C fa 9,8 h, mentre calcolatore, planner, sbalzo e meteo (regola unica) fanno 8,0 h.
-- Dopo: il numero viene dalla regola unica (regole_uniche.py, modello CTMI, 12-32 °C).
-- Il resto della frase resta com'è. Le copie EN/ES della scheda vanno rigenerate a parte.
--
-- Sicurezza: si ferma senza cambiare niente se il testo attuale non è ESATTAMENTE quello atteso
-- (impronta), se la riga non è una sola, o se il lucchetto non arriva entro 5 s.
-- Copia di riserva: il vecchio testo è scritto qui sotto (variabile vecchio), basta rieseguire
-- invertendo vecchio e nuovo.
-- ============================================================================
DO $$
DECLARE
    vecchio text := 'La temperatura finale governa la velocità di tutto (Q10: +2°C = +25% di fermentazione) · si centra regolando l''acqua, con la formula DDT · finestra 24-26°C, mai oltre 28°C · il potere vero è la riproducibilità';
    nuovo   text := 'La temperatura finale governa la velocità di tutto (regola unica di Matter, valida tra 12 e 32 °C: 4 h a 24 °C diventano circa 8 h a 16 °C) · si centra regolando l''acqua, con la formula DDT · finestra 24-26°C, mai oltre 28°C · il potere vero è la riproducibilità';
    attuale text;
    n_righe bigint;
BEGIN
    SET LOCAL lock_timeout = '5s';
    SELECT count(*) INTO n_righe FROM nodes WHERE id = 'fen-temperatura-impasto';
    IF n_righe <> 1 THEN
        RAISE EXCEPTION 'C3: attesa 1 riga fen-temperatura-impasto, trovate %. Nessuna modifica.', n_righe;
    END IF;
    SELECT data->>'numero_bersaglio' INTO attuale FROM nodes WHERE id = 'fen-temperatura-impasto' FOR UPDATE;
    IF attuale IS DISTINCT FROM vecchio THEN
        RAISE EXCEPTION 'C3: impronta inattesa (numero_bersaglio diverso da quello atteso). Nessuna modifica.';
    END IF;
    UPDATE nodes SET data = jsonb_set(data, '{numero_bersaglio}', to_jsonb(nuovo))
     WHERE id = 'fen-temperatura-impasto';
    GET DIAGNOSTICS n_righe = ROW_COUNT;
    IF n_righe <> 1 THEN
        RAISE EXCEPTION 'C3: aggiornate % righe invece di 1. Annullato.', n_righe;
    END IF;
    IF (SELECT data->>'numero_bersaglio' FROM nodes WHERE id = 'fen-temperatura-impasto') IS DISTINCT FROM nuovo THEN
        RAISE EXCEPTION 'C3: verifica finale fallita. Annullato.';
    END IF;
    RAISE EXCEPTION 'C3 DRY-RUN riuscito, NIENTE salvato (annullato di proposito).';
END $$;

SELECT id, data->>'numero_bersaglio' AS numero_bersaglio FROM nodes WHERE id = 'fen-temperatura-impasto';
