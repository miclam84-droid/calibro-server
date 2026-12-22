-- ============================================================================
-- MATTER — CONSERVAZIONE 90 GIORNI — DRY-RUN IN SOLA LETTURA (22/12/2026)
--
-- COSA FA: conta, tabella per tabella, quante righe VERREBBERO cancellate o
-- anonimizzate dalla regola dei 90 giorni. NON cambia niente.
--   - È UNA SOLA istruzione SELECT: niente INSERT, UPDATE, DELETE, CREATE, ALTER.
--   - Le tabelle o colonne che non esistono non danno errore: la riga dice MANCA
--     e quel passo non viene contato (le query interne partono solo se la
--     tabella e le colonne ci sono, tramite query_to_xml, che esegue SELECT).
--
-- COME SI LANCIA: Railway → servizio Postgres (Postgres-Wh3S) → Data → Query.
--   Incollare TUTTO il file, eseguire, esportare il risultato (JSON o CSV) e
--   mandarlo al revisore. Si può rilanciare quante volte si vuole.
--
-- COME SI LEGGE (colonne del risultato):
--   n            numero del passo (0 = intestazione, 99 = riga da copiare).
--                Nella riga 0, righe_totali = quanti passi sono MANCA (deve essere 0 o 1:
--                l'unico MANCA atteso è la riga 21 se conversazioni non esiste ancora).
--   oggetto      tabella e gruppo di righe
--   azione       CANCELLA / ANONIMIZZA (quali colonne) / SOLO INFORMAZIONE
--   stato        ok  oppure  MANCA (tabella o colonna assente: quel passo non conta)
--   righe_totali righe del gruppo oggi
--   da_toccare   righe che la regola toccherebbe OGGI
--   piu_vecchia  data della riga più vecchia del gruppo
--
-- LIMITE: mezzanotte (ora di Roma) di 90 giorni fa. È fisso per tutta la
-- giornata: lanciato due volte lo stesso giorno dà gli stessi numeri (salvo
-- righe nuove o cancellate nel frattempo). app_logs: 30 giorni (regola già nel codice).
--
-- PRIMA CANCELLAZIONE REALE: NON è in questo file. Richiede l'approvazione
-- scritta del revisore E di Michele sui numeri di questo dry-run.
-- ============================================================================
WITH p AS (
    SELECT l                                        AS lim,      -- timestamptz: 90 giorni fa, mezzanotte Roma
           l + interval '60 days'                   AS lim30,    -- 30 giorni fa (solo app_logs)
           (l AT TIME ZONE 'UTC')                   AS lim_utc,  -- per le colonne TIMESTAMP senza fuso (scritte in UTC)
           (l AT TIME ZONE 'Europe/Rome')::date     AS lim_g     -- per le colonne DATE / testo AAAA-MM-GG
      FROM (SELECT (date_trunc('day', now() AT TIME ZONE 'Europe/Rome') - interval '90 days')
                   AT TIME ZONE 'Europe/Rome' AS l) x
),
-- colonne presenti nello schema corrente (una lettura del catalogo)
col AS (
    SELECT table_name::text AS t, array_agg(column_name::text) AS c
      FROM information_schema.columns
     WHERE table_schema = current_schema()
     GROUP BY table_name
),
-- utenti.bloccato_il esiste? (script B1). Se sì, gli account bloccati non si toccano mai.
b AS (
    SELECT EXISTS (SELECT 1 FROM col WHERE t = 'utenti' AND 'bloccato_il' = ANY(c)) AS ha_bloccato
),
-- I passi: tabella, colonne che devono esistere, e i tre testi SELECT (totale, da toccare, più vecchia).
passi AS (
  SELECT * FROM (VALUES
  (1, 'log_domande — tipo supporto', 'CANCELLA riga', 'log_domande', ARRAY['ts','tipo'],
      $q$SELECT count(*) AS v FROM log_domande WHERE tipo = 'supporto'$q$,
      format($q$SELECT count(*) AS v FROM log_domande WHERE tipo = 'supporto' AND ts < %L$q$, (SELECT lim FROM p)),
      $q$SELECT min(ts)::text AS v FROM log_domande WHERE tipo = 'supporto'$q$),
  (2, 'log_domande — chat (risposta, fallback e ogni altro tipo con testo)', 'ANONIMIZZA: domanda, feedback_nota, user_id = NULL',
      'log_domande', ARRAY['ts','tipo','domanda','feedback_nota','user_id'],
      $q$SELECT count(*) AS v FROM log_domande WHERE tipo IS NULL OR tipo NOT IN ('supporto','nodo','calcolo')$q$,
      format($q$SELECT count(*) AS v FROM log_domande WHERE (tipo IS NULL OR tipo NOT IN ('supporto','nodo','calcolo')) AND ts < %L AND (domanda IS NOT NULL OR feedback_nota IS NOT NULL OR user_id IS NOT NULL)$q$, (SELECT lim FROM p)),
      $q$SELECT min(ts)::text AS v FROM log_domande WHERE tipo IS NULL OR tipo NOT IN ('supporto','nodo','calcolo')$q$),
  (3, 'log_domande — nodo e calcolo (domanda = nome dal catalogo, resta)', 'ANONIMIZZA: feedback_nota, user_id = NULL',
      'log_domande', ARRAY['ts','tipo','feedback_nota','user_id'],
      $q$SELECT count(*) AS v FROM log_domande WHERE tipo IN ('nodo','calcolo')$q$,
      format($q$SELECT count(*) AS v FROM log_domande WHERE tipo IN ('nodo','calcolo') AND ts < %L AND (feedback_nota IS NOT NULL OR user_id IS NOT NULL)$q$, (SELECT lim FROM p)),
      $q$SELECT min(ts)::text AS v FROM log_domande WHERE tipo IN ('nodo','calcolo')$q$),
  (4, 'funnel_eventi', 'ANONIMIZZA: email, user_id, meta = NULL (restano evento, data, utm)',
      'funnel_eventi', ARRAY['ts','email','user_id','meta'],
      $q$SELECT count(*) AS v FROM funnel_eventi$q$,
      format($q$SELECT count(*) AS v FROM funnel_eventi WHERE ts < %L AND (email IS NOT NULL OR user_id IS NOT NULL OR meta IS NOT NULL)$q$, (SELECT lim FROM p)),
      $q$SELECT min(ts)::text AS v FROM funnel_eventi$q$),
  (5, 'trial_chat', 'CANCELLA riga', 'trial_chat', ARRAY['ts'],
      $q$SELECT count(*) AS v FROM trial_chat$q$,
      format($q$SELECT count(*) AS v FROM trial_chat WHERE ts < %L$q$, (SELECT lim FROM p)),
      $q$SELECT min(ts)::text AS v FROM trial_chat$q$),
  (6, 'trial_uso', 'CANCELLA riga', 'trial_uso', ARRAY['ts'],
      $q$SELECT count(*) AS v FROM trial_uso$q$,
      format($q$SELECT count(*) AS v FROM trial_uso WHERE ts < %L$q$, (SELECT lim FROM p)),
      $q$SELECT min(ts)::text AS v FROM trial_uso$q$),
  (7, 'gen_cap', 'CANCELLA riga', 'gen_cap', ARRAY['giorno'],
      $q$SELECT count(*) AS v FROM gen_cap$q$,
      format($q$SELECT count(*) AS v FROM gen_cap WHERE giorno < %L::date$q$, (SELECT lim_g FROM p)),
      $q$SELECT min(giorno)::text AS v FROM gen_cap$q$),
  (8, 'assistente_uso (giorno nel formato AAAA-MM-GG)', 'CANCELLA riga', 'assistente_uso', ARRAY['giorno'],
      $q$SELECT count(*) AS v FROM assistente_uso$q$,
      format($q$SELECT count(*) AS v FROM assistente_uso WHERE giorno ~ '^\d{4}-\d{2}-\d{2}$' AND giorno < %L$q$, to_char((SELECT lim_g FROM p), 'YYYY-MM-DD')),
      $q$SELECT min(giorno) AS v FROM assistente_uso$q$),
  (9, 'assistente_uso — giorno in formato strano (NON toccate)', 'SOLO INFORMAZIONE: da guardare a mano', 'assistente_uso', ARRAY['giorno'],
      $q$SELECT count(*) AS v FROM assistente_uso WHERE giorno IS NULL OR giorno !~ '^\d{4}-\d{2}-\d{2}$'$q$,
      $q$SELECT 0 AS v$q$,
      $q$SELECT NULL::text AS v$q$),
  (10, 'quota_account', 'CANCELLA riga', 'quota_account', ARRAY['giorno'],
      $q$SELECT count(*) AS v FROM quota_account$q$,
      format($q$SELECT count(*) AS v FROM quota_account WHERE giorno < %L::date$q$, (SELECT lim_g FROM p)),
      $q$SELECT min(giorno)::text AS v FROM quota_account$q$),
  (11, 'quota_turni', 'CANCELLA riga', 'quota_turni', ARRAY['giorno'],
      $q$SELECT count(*) AS v FROM quota_turni$q$,
      format($q$SELECT count(*) AS v FROM quota_turni WHERE giorno < %L::date$q$, (SELECT lim_g FROM p)),
      $q$SELECT min(giorno)::text AS v FROM quota_turni$q$),
  (12, 'app_logs (30 giorni, regola già nel codice)', 'CANCELLA riga', 'app_logs', ARRAY['ts'],
      $q$SELECT count(*) AS v FROM app_logs$q$,
      format($q$SELECT count(*) AS v FROM app_logs WHERE ts < %L$q$, (SELECT lim30 FROM p)),
      $q$SELECT min(ts)::text AS v FROM app_logs$q$),
  (13, 'sessioni scadute da più di 90 giorni', 'CANCELLA riga', 'sessioni', ARRAY['scade','ts'],
      $q$SELECT count(*) AS v FROM sessioni$q$,
      format($q$SELECT count(*) AS v FROM sessioni WHERE scade < %L$q$, (SELECT lim FROM p)),
      $q$SELECT min(ts)::text AS v FROM sessioni$q$),
  (14, 'verifica_email', 'CANCELLA riga', 'verifica_email', ARRAY['ts'],
      $q$SELECT count(*) AS v FROM verifica_email$q$,
      format($q$SELECT count(*) AS v FROM verifica_email WHERE ts < %L$q$, (SELECT lim FROM p)),
      $q$SELECT min(ts)::text AS v FROM verifica_email$q$),
  (15, 'reset_token', 'CANCELLA riga', 'reset_token', ARRAY['ts'],
      $q$SELECT count(*) AS v FROM reset_token$q$,
      format($q$SELECT count(*) AS v FROM reset_token WHERE ts < %L$q$, (SELECT lim FROM p)),
      $q$SELECT min(ts)::text AS v FROM reset_token$q$),
  (16, 'sso_tokens', 'CANCELLA riga', 'sso_tokens', ARRAY['created_at'],
      $q$SELECT count(*) AS v FROM sso_tokens$q$,
      format($q$SELECT count(*) AS v FROM sso_tokens WHERE created_at < %L::timestamp$q$, (SELECT lim_utc FROM p)),
      $q$SELECT min(created_at)::text AS v FROM sso_tokens$q$),
  (17, 'utenti MAI verificati (attivo=false, non bloccati, non segnaposto DELETED, senza sessioni rimaste)', 'CANCELLA riga',
      'utenti', ARRAY['id','ts','attivo','password_h'],
      $q$SELECT count(*) AS v FROM utenti WHERE attivo = FALSE AND password_h <> 'DELETED'$q$
          || CASE WHEN (SELECT ha_bloccato FROM b) THEN ' AND bloccato_il IS NULL' ELSE '' END,
      format($q$SELECT count(*) AS v FROM utenti u WHERE u.attivo = FALSE AND u.password_h <> 'DELETED' AND u.ts < %L AND NOT EXISTS (SELECT 1 FROM sessioni s WHERE s.user_id = u.id AND s.scade >= %L)$q$,
             (SELECT lim FROM p), (SELECT lim FROM p))
          || CASE WHEN (SELECT ha_bloccato FROM b) THEN ' AND u.bloccato_il IS NULL' ELSE '' END,
      $q$SELECT min(ts)::text AS v FROM utenti WHERE attivo = FALSE AND password_h <> 'DELETED'$q$),
  (18, 'jobs_ricette (rete di sicurezza: il codice pulisce già a 30 minuti)', 'CANCELLA riga', 'jobs_ricette', ARRAY['creato_il'],
      $q$SELECT count(*) AS v FROM jobs_ricette$q$,
      format($q$SELECT count(*) AS v FROM jobs_ricette WHERE creato_il < %L::timestamp$q$, (SELECT lim_utc FROM p)),
      $q$SELECT min(creato_il)::text AS v FROM jobs_ricette$q$),
  (19, 'file_temporanei (rete di sicurezza: il codice pulisce già a 24 ore)', 'CANCELLA riga', 'file_temporanei', ARRAY['creato_il'],
      $q$SELECT count(*) AS v FROM file_temporanei$q$,
      format($q$SELECT count(*) AS v FROM file_temporanei WHERE creato_il < %L$q$, (SELECT lim FROM p)),
      $q$SELECT min(creato_il)::text AS v FROM file_temporanei$q$),
  -- ---- righe di sola informazione: NESSUNA azione proposta, servono al revisore ----
  (21, 'INFO conversazioni (storico chat degli utenti con account) non aggiornate da 90 giorni', 'SOLO INFORMAZIONE: proposta TIENI',
      'conversazioni', ARRAY['aggiornato_il'],
      $q$SELECT count(*) AS v FROM conversazioni$q$,
      format($q$SELECT count(*) AS v FROM conversazioni WHERE aggiornato_il < %L$q$, (SELECT lim FROM p)),
      $q$SELECT min(aggiornato_il)::text AS v FROM conversazioni$q$),
  (22, 'INFO chat_salvate (salvate col pulsante, senza account) più vecchie di 90 giorni', 'SOLO INFORMAZIONE: proposta TIENI',
      'chat_salvate', ARRAY['creato_il'],
      $q$SELECT count(*) AS v FROM chat_salvate$q$,
      format($q$SELECT count(*) AS v FROM chat_salvate WHERE creato_il < %L::timestamp$q$, (SELECT lim_utc FROM p)),
      $q$SELECT min(creato_il)::text AS v FROM chat_salvate$q$),
  (23, 'INFO ai_usage_log righe con user_id valorizzato (atteso 0: il codice non lo scrive)', 'SOLO INFORMAZIONE: sentinella',
      'ai_usage_log', ARRAY['user_id'],
      $q$SELECT count(*) AS v FROM ai_usage_log$q$,
      $q$SELECT count(*) AS v FROM ai_usage_log WHERE user_id IS NOT NULL$q$,
      $q$SELECT min(ts)::text AS v FROM ai_usage_log$q$),
  (24, 'INFO utenti segnaposto della vecchia cancellazione (password_h = DELETED)', 'SOLO INFORMAZIONE: fuori da questa regola',
      'utenti', ARRAY['password_h'],
      $q$SELECT count(*) AS v FROM utenti WHERE password_h = 'DELETED'$q$,
      $q$SELECT 0 AS v$q$,
      $q$SELECT NULL::text AS v$q$)
  ) AS v(n, oggetto, azione, tabella, colonne, q_totale, q_da_toccare, q_piu_vecchia)
),
-- presenza di tabella e colonne per ogni passo
st AS (
  SELECT ps.*,
         (to_regclass(current_schema() || '.' || ps.tabella) IS NOT NULL
          AND ps.colonne <@ COALESCE((SELECT c FROM col WHERE col.t = ps.tabella), ARRAY[]::text[])) AS presente
    FROM passi ps
),
-- conteggi: le query interne partono SOLO se tabella e colonne ci sono
conti AS (
  SELECT n, oggetto, azione,
         CASE WHEN presente THEN 'ok' ELSE 'MANCA' END AS stato,
         CASE WHEN presente THEN ((xpath('/row/v/text()', query_to_xml(q_totale,     false, true, '')))[1])::text::bigint END AS righe_totali,
         CASE WHEN presente THEN ((xpath('/row/v/text()', query_to_xml(q_da_toccare, false, true, '')))[1])::text::bigint END AS da_toccare,
         CASE WHEN presente THEN ((xpath('/row/v/text()', query_to_xml(q_piu_vecchia, false, true, '')))[1])::text END       AS piu_vecchia
    FROM st
)
SELECT 0 AS n,
       'database: ' || current_database() || ' · ora: ' || to_char(now() AT TIME ZONE 'Europe/Rome', 'YYYY-MM-DD HH24:MI') || ' (Roma)' AS oggetto,
       'limite 90 giorni: ' || to_char((SELECT lim FROM p) AT TIME ZONE 'Europe/Rome', 'YYYY-MM-DD HH24:MI')
         || ' · limite 30 giorni (app_logs): ' || to_char((SELECT lim30 FROM p) AT TIME ZONE 'Europe/Rome', 'YYYY-MM-DD HH24:MI') AS azione,
       CASE WHEN (SELECT ha_bloccato FROM b) THEN 'utenti.bloccato_il presente' ELSE 'utenti.bloccato_il ASSENTE' END AS stato,
       (SELECT count(*) FROM conti WHERE stato = 'MANCA') AS righe_totali,   -- quanti passi MANCA
       NULL::bigint AS da_toccare,
       NULL::text AS piu_vecchia
UNION ALL
SELECT n, oggetto, azione, stato, righe_totali, da_toccare, piu_vecchia FROM conti
UNION ALL
SELECT 99, '>>> RIGA DA COPIARE NEL MESSAGGIO AL REVISORE (passi 1-19)', 'attesi =', NULL, NULL, NULL,
       string_agg(n::text || ':' || COALESCE(da_toccare::text, 'MANCA'), ' ' ORDER BY n)
  FROM conti WHERE n <= 19
ORDER BY n;
