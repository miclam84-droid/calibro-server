-- C3, seconda parte (PR calcolatori-cal09-18): ELENCO, SOLA LETTURA.
-- Dati nel database che contraddicono le regole uniche (regole_uniche.py). Nessun UPDATE, nessun
-- DELETE: serve a preparare un lotto separato, con il suo dry-run e l'approvazione del revisore.
-- Da eseguire, se approvato, in una transazione READ ONLY. Il codice della PR non lo esegue mai.
BEGIN TRANSACTION READ ONLY;
SET LOCAL statement_timeout = '15s';

-- 1. Ricette con una diluizione «di categoria» nei numeri (CAL07: «20-25%» contro la tabella unica
--    mescolato 22 / shakerato 38 / lanciato 30 / costruito 15, orientativa). Chiavi viste: diluizione,
--    diluzione (refuso). Lo snapshot del 19/12 mostra solo la PRIMA chiave dei numeri: qui tutte.
SELECT id, nome, 'numeri' AS colonna, numeri::text AS valore
  FROM ricette
 WHERE numeri::text ~* '"dilu[iz]+ione"\s*:' ORDER BY id;

-- 2. Quiz e cache dei quiz di fen-diluizione (shakerato «25-28%» come risposta giusta).
SELECT id, fenomeno_id, 'domanda/opzioni/spiegazione' AS colonna, domanda
  FROM quiz WHERE fenomeno_id = 'fen-diluizione';
SELECT node_id, lang, 'quiz_json' AS colonna, quiz_json::text
  FROM quiz_cache WHERE node_id = 'fen-diluizione';

-- 3. Esperimento pratico di fen-diluizione («La diluizione (circa 25-30%)…»).
SELECT fenomeno_id, 'testo' AS colonna, testo
  FROM esperimenti_pratici WHERE fenomeno_id = 'fen-diluizione';

-- 4. Nodi (protocolli, tecniche, fenomeni) con percentuali di diluizione nel testo:
--    prot/ric-iba-* («diluizione ~20–25% (dal motore cocktail)», da data/bersagli_bar.json),
--    tec-shake («diluizione 20-28%»), tec-stir («15-22%»), fen-batch-cocktail («20-25%»).
SELECT id, type, 'data' AS colonna, substring(data::text from '[^"]{0,60}dilu[^"]{0,80}') AS estratto
  FROM nodes
 WHERE data::text ~* 'dilu[a-z]*[^"]{0,40}[0-9]+\s*[-–]\s*[0-9]+\s*%'
 ORDER BY type, id;

-- 5. Pizza napoletana (CAL12): parametri diversi dal disciplinare STG (Reg. UE 97/2010:
--    55,6% di acqua, W 220-380, impasto a 25 °C). L'audit del 14/12 cita un protocollo a 28 °C e 65%.
SELECT id, type, 'data' AS colonna, data::text
  FROM nodes
 WHERE (id ILIKE '%napolet%' OR name ILIKE '%pizza napolet%')
   AND data::text ~ '(28\s*°?C|65\s*%|62\s*%|W\s*260)';
SELECT id, nome, 'numeri' AS colonna, numeri::text
  FROM ricette WHERE id ILIKE '%pizza-napolet%' OR nome ILIKE 'pizza napoletana%';

-- 6. Brix → grado potenziale (fattore 0,59 o finestra 10-14 «nella norma» senza fonte) nei testi.
SELECT id, type, 'data' AS colonna, substring(data::text from '[^"]{0,60}0[.,]59[^"]{0,60}') AS estratto
  FROM nodes WHERE data::text ~ 'Brix[^"]{0,80}0[.,]59|0[.,]59[^"]{0,80}Brix';

ROLLBACK;
