-- P1 (PR planner-portate, giro in produzione del 23/12, difetto A): ELENCO, SOLA LETTURA.
-- Ricette con la PORTATA sbagliata nella colonna ricette.portata. Nessun UPDATE, nessun DELETE:
-- serve a preparare un lotto separato, con il suo dry-run e l'approvazione del revisore.
-- Da eseguire, se approvato, in una transazione READ ONLY. Il codice della PR non lo esegue mai:
-- il Planner corregge già quando legge (portate_planner.py), questo elenco serve a pulire il dato.
--
-- Causa del dato sbagliato: /admin/categorizza-portate assegnava la portata con parole nel nome,
-- controllate nell'ordine primo -> secondo -> contorno -> dolce -> antipasto -> base (la prima che
-- compare vince: «zuppa» e «pasta» davano «primo» a Zuppa Inglese, Baklava con pasta fillo, Pasta
-- Frolla, Pâte à choux); le ricette senza parola utile sono passate da /admin/categorizza-ai (AI).
--
-- Gli ID sotto vengono dal dump delle ricette del 19/12 (docs sprint5, ricette_v1.json, 1027 ricette,
-- SENZA la colonna portata): sono le ricette che la regola di portate_planner.py manda in «base» o
-- in «dolce». Quali hanno davvero la portata sbagliata lo dice la query, non questo file.
-- Visti in produzione il 23/12 (nomi dal giro, senza ID nel report): Zuppa Inglese al Caffè e al
-- Pistacchio, Baklava, Pasta Frolla Sablée alle Nocciole, Pâte à choux, Pesto alla Genovese tra i
-- primi; Salsa Mornay e Salsa Mustarda tra i contorni. Copie di produzione del 20-22/12 (lotti 05-10):
-- ric-fig-zuppa-inglese-al-caff- e ric-fig-zuppa-inglese-ai-frutti-di-bosco = 'primo';
-- ric-fondo-vitello = 'secondo'.
BEGIN TRANSACTION READ ONLY;
SET LOCAL statement_timeout = '15s';

-- 1. Dolci fuori posto: ricette di pasticceria/gelateria tra antipasti, primi, secondi o contorni.
--    Proposta per il lotto: portata = 'dolce'.
SELECT id, nome, disciplina, portata AS portata_attuale, 'dolce' AS portata_proposta
  FROM ricette
 WHERE lower(coalesce(disciplina, '')) IN ('pasticceria', 'gelateria', 'dolce', 'gelato')
   AND portata IN ('antipasto', 'primo', 'secondo', 'contorno')
 ORDER BY portata, id;

-- 2. Dolci riconosciuti dal nome con un'altra disciplina (dump 19/12).
SELECT r.id, r.nome, r.disciplina, r.portata AS portata_attuale, 'dolce' AS portata_proposta
  FROM ricette r JOIN (VALUES
  ('ric-gen-panna-cotta-al-limone-con-sineresi-contr'),  -- Panna cotta al limone con sineresi controllata
  ('ric-gen-sorbetto-al-limone-stabilizzato')   -- Sorbetto al limone stabilizzato
  ) AS v(id) ON v.id = r.id
 WHERE r.portata IN ('antipasto', 'primo', 'secondo', 'contorno');

-- 3. Preparazioni di base (salse, pesto, maionese, fondi, brodi, basi di pasticceria) con una
--    portata da menu. Proposta per il lotto: portata = 'base' (non entra nel Planner).
SELECT r.id, r.nome, r.disciplina, r.portata AS portata_attuale, 'base' AS portata_proposta
  FROM ricette r JOIN (VALUES
  ('ric-gen-sciroppo-di-mela-fermentato-malolattico-'),  -- Sciroppo di Mela Fermentato Malolattico per Cocktail
  ('ric-fig-crema-inglese-al-caff-'),  -- Crema inglese al caffè
  ('ric-fig-crema-inglese-al-cioccolato'),  -- Crema inglese al cioccolato
  ('ric-fig-crema-inglese-alla-vaniglia-bourbon'),  -- Crema inglese alla vaniglia bourbon
  ('ric-fig-crema-inglese-alla-vaniglia-di-tahiti'),  -- Crema inglese alla vaniglia di Tahiti
  ('ric-gen-crema-inglese-creme-anglaise-a-doppio-tr'),  -- Crema inglese (crème anglaise) a doppio trasferimento termico
  ('ric-gen-crema-inglese-creme-anglaise-a-viscosita'),  -- Crema inglese (crème anglaise) a viscosità controllata
  ('ric-gen-sciroppo-di-zucchero-a-saturazione-contr'),  -- Sciroppo di zucchero a saturazione controllata
  ('ric-besciamella'),  -- Besciamella (salsa madre)
  ('ric-cls-brodo-di-carne-classico'),  -- Brodo di carne
  ('ric-gen-dashi-brodo-base-giapponese'),  -- Dashi Brodo Base Giapponese
  ('ric-fondo-bruno'),  -- Fondo bruno (base delle salse)
  ('ric-fig-fondo-di-pesce-fumet-'),  -- Fondo di pesce (Fumet)
  ('ric-fig-fondo-di-pollame'),  -- Fondo di pollame
  ('ric-fig-fondo-di-pollo'),  -- Fondo di pollo
  ('ric-fig-fondo-di-selvaggina'),  -- Fondo di selvaggina
  ('ric-fig-fondo-di-vitello'),  -- Fondo di vitello
  ('ric-fondo-vitello'),  -- Fondo di vitello (estrazione gelatina ottimale)
  ('ric-fig-maionese-al-curry'),  -- Maionese al curry
  ('ric-fig-maionese-al-peperoncino'),  -- Maionese al peperoncino
  ('ric-fig-maionese-al-tartufo'),  -- Maionese al tartufo
  ('ric-fig-maionese-al-wasabi'),  -- Maionese al wasabi
  ('ric-gen-maionese-classica-emulsionata'),  -- Maionese classica emulsionata
  ('ric-maionese'),  -- Maionese (emulsione olio-in-acqua)
  ('ric-gen-maionese-fatta-in-casa'),  -- Maionese fatta in casa
  ('ric-cls-pesto-alla-genovese-rivisitato'),  -- Pesto alla Genovese
  ('ric-gen-salsa-al-cioccolato-tissotropica'),  -- Salsa al cioccolato tissotropica
  ('ric-gen-salsa-hollandaise'),  -- Salsa Hollandaise
  ('ric-fig-salsa-mornay'),  -- Salsa Mornay
  ('ric-fig-salsa-mustarda'),  -- Salsa Mustarda
  ('ric-fig-salsa-soubise'),  -- Salsa Soubise
  ('ric-cls-salsa-verde-classica'),  -- Salsa Verde
  ('ric-gen-sciroppo-di-acero-maturato-in-barrique'),  -- Sciroppo di Acero Maturato in Barrique
  ('ric-cls-caramello-salato-classico'),  -- Caramello Salato
  ('ric-fig-cioccolato-temperato-al-latte'),  -- Cioccolato temperato al latte
  ('ric-fig-cioccolato-temperato-bianco'),  -- Cioccolato temperato bianco
  ('ric-fig-cioccolato-temperato-con-burro-di-cacao-'),  -- Cioccolato temperato con burro di cacao aggiunto
  ('ric-cioccolato-temperato'),  -- Cioccolato temperato (tavolette e copertura)
  ('ric-cls-confettura-di-pesche'),  -- Confettura di Pesche
  ('ric-cls-crema-diplomatica-rivisitata'),  -- Crema Diplomatica
  ('ric-fig-crema-mousseline'),  -- Crema mousseline
  ('ric-cls-crema-pasticcera-v2'),  -- Crema pasticcera
  ('ric-fig-crema-pasticcera-al-caff-'),  -- Crema pasticcera al caffè
  ('ric-fig-crema-pasticcera-al-cioccolato'),  -- Crema pasticcera al cioccolato
  ('ric-fig-cr-me-diplomat'),  -- Crème Diplomat
  ('ric-fig-cr-me-mousseline'),  -- Crème Mousseline
  ('ric-fig-cr-me-p-tissi-re-al-cioccolato'),  -- Crème Pâtissière al Cioccolato
  ('ric-creme-patissiere'),  -- Crème pâtissière (crema pasticcera perfetta)
  ('ric-cls-frolla-sablee-classica'),  -- Frolla Sablée
  ('ric-fig-frolla-sabl-e-al-cacao'),  -- Frolla Sablée al Cacao
  ('ric-fig-frolla-sabl-e-alle-nocciole'),  -- Frolla Sablée alle Nocciole
  ('ric-fig-frolla-sabl-e-al-limone'),  -- Frolla Sablée al Limone
  ('ric-fig-ganache-al-cioccolato-al-latte-e-nocciol'),  -- Ganache al cioccolato al latte e nocciola
  ('ric-fig-ganache-al-cioccolato-bianco-e-passion-f'),  -- Ganache al cioccolato bianco e passion fruit
  ('ric-fig-ganache-al-cioccolato-fondente-e-olio-ex'),  -- Ganache al cioccolato fondente e olio extravergine
  ('ric-ganache-fondente'),  -- Ganache fondente per tartufi (1:1)
  ('ric-cls-glassa-a-specchio-classica'),  -- Glassa a specchio
  ('ric-cls-pan-di-spagna-classico'),  -- Pan di Spagna
  ('ric-gen-pasta-frolla-sablee-alle-nocciole'),  -- Pasta Frolla Sablée alle Nocciole
  ('ric-cls-pasta-sfoglia-classica'),  -- Pasta Sfoglia
  ('ric-pate-choux'),  -- Pâte à choux (pasta bignè)
  ('ric-cls-pralinato-classico'),  -- Pralinato
  ('ric-gen-sciroppo-invertito-al-cioccolato')   -- Sciroppo Invertito al Cioccolato
  ) AS v(id) ON v.id = r.id
 WHERE r.portata IS DISTINCT FROM 'base'
 ORDER BY r.portata, r.id;

-- 4. Stesso criterio del punto 3, per NOME: prende anche le ricette arrivate dopo il 19/12
--    (ripete quelle del punto 3 che sono ancora fuori posto).
SELECT id, nome, disciplina, portata AS portata_attuale, 'base' AS portata_proposta
  FROM ricette
 WHERE portata IN ('antipasto', 'primo', 'secondo', 'contorno', 'dolce')
   AND nome ~* '^(salsa|salse|pesto|maionese|besciamella|fondo|fumetto|fumet|brodo|dashi|pasta frolla|frolla|pasta sfoglia|p[aâ]te [aà] choux|crema pasticcera|cr[eè]me p[aâ]tissi[eè]re|ganache|glassa|pan di spagna)( |$)'
 ORDER BY portata, id;

ROLLBACK;
