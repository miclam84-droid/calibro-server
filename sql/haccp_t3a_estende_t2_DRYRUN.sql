-- NON LANCIARE senza autorizzazione (LOTTO-1: ogni passo si autorizza a parte). SOLA LETTURA.
-- ============================================================================
-- HACCP T3a — DRY-RUN di sql/haccp_t3a_estende_t2.sql (progetto T3 v2.1, §5.1)
--
-- UNA SOLA SELECT (per la console di Railway): nessun BEGIN, nessun SET, nessun blocco DO, nessun DDL,
-- nessuna funzione che scrive. Si può racchiudere in BEGIN TRANSACTION READ ONLY; … ROLLBACK;
-- La STESSA SELECT si analizza e gira PRIMA e DOPO la T3a: le 7 colonne nuove si leggono come
-- to_jsonb(riga) ->> 'nome' (se la colonna non esiste il valore è NULL). Richiede la T2 (le 6 tabelle).
--
-- Righe (controllo, ok, dettaglio); l'ultima, «esito», dice che cosa farebbe il comando:
--   ok = true  e «crea»             → stato «prima» esatto: il comando aggiunge la T3a;
--   ok = true  e «nessuna modifica» → stato «dopo» esatto: la T3a c'è già;
--   ok = false                      → il comando si fermerebbe (vedi le righe con ok = false).
-- Riga informativa «uso_t3a» (ok sempre true, si legge prima e dopo): quante righe usano già la T3a
-- (punti cottura, punti con tempo minimo, partenza o versione del piano, registrazioni cottura o con i
-- campi nuovi), con lo STESSO conteggio dell'ANNULLA. Decide il ritorno (R5):
--   uso_t3a = 0 → prima del primo uso: ritorno = ritiro del deploy della PR-A, POI l'ANNULLA;
--   uso_t3a > 0 → dopo il primo uso: ritorno SOLO IN AVANTI (correzione con una nuova PR sul codice della
--                 PR-A, HACCP_T3A_SPENTO=1 nasconde le funzioni nuove); MAI ritirare il deploy.
-- Impronte (R1: ogni funzione creata da una migrazione entra nell'impronta «dopo»):
--   T1                  ef540076ab0c53fbd138992d2232d5fd
--   T2     (FUNZIONI_T2,  5 funzioni)                 ddbdc8b90d60d7f584a936787b866e34  = stato «prima»
--   T2+T3a (FUNZIONI_T3A, 5 funzioni + haccp_esito2) b7164e02bc3cf671fa3fb3cb449abec6  = stato «dopo»
-- ============================================================================

WITH
par AS (
    SELECT ARRAY['haccp_punto', 'haccp_registrazione', 'haccp_nc', 'haccp_nc_chiusura',
                 'haccp_controfirma', 'haccp_nc_verifica']::text[] AS tabelle,
           ARRAY['haccp_esito', 'haccp_solo_aggiunta', 'haccp_registrazione_controlla',
                 'haccp_membro_controlla', 'haccp_nc_apri']::text[] AS funzioni_t2,
           ARRAY['haccp_esito', 'haccp_solo_aggiunta', 'haccp_registrazione_controlla',
                 'haccp_membro_controlla', 'haccp_nc_apri', 'haccp_esito2']::text[] AS funzioni_t3a,
           ARRAY['locale', 'locale_invito', 'locale_membro', 'locale_limiti']::text[] AS t1,
           'ef540076ab0c53fbd138992d2232d5fd'::text AS atteso_t1,
           'ddbdc8b90d60d7f584a936787b866e34'::text AS atteso_t2,
           'b7164e02bc3cf671fa3fb3cb449abec6'::text AS atteso_t3a
),
impronta AS (
    SELECT (SELECT count(*) FROM public.nodes) AS nodi,
           (SELECT count(*) FROM public.nodes WHERE type = 'Prodotto') AS prodotti
),
struttura_t1 AS (
    SELECT md5(coalesce(string_agg(riga, E'\n' ORDER BY riga), '')) AS trovato FROM (
            SELECT 'colonna ' || table_name || '.' || column_name || ' ' || data_type || ' null=' || is_nullable
                   || ' default=' || coalesce(column_default, '-') AS riga
              FROM information_schema.columns, par
             WHERE table_schema = 'public' AND table_name = ANY(par.t1)
            UNION ALL
            SELECT 'vincolo ' || t.relname || ' ' || k.conname || ' ' || k.contype::text || ' ' || pg_get_constraintdef(k.oid)
              FROM pg_constraint k JOIN pg_class t ON t.oid = k.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace, par
             WHERE n.nspname = 'public' AND t.relname = ANY(par.t1) AND k.contype <> 'n'
            UNION ALL
            SELECT 'indice ' || t.relname || ' ' || i.relname || ' ' || pg_get_indexdef(i.oid)
              FROM pg_index x JOIN pg_class i ON i.oid = x.indexrelid JOIN pg_class t ON t.oid = x.indrelid
                   JOIN pg_namespace n ON n.oid = t.relnamespace, par
             WHERE n.nspname = 'public' AND t.relname = ANY(par.t1)
            UNION ALL
            SELECT 'trigger ' || t.relname || ' ' || g.tgname || ' abilitato=' || g.tgenabled::text || ' '
                   || pg_get_triggerdef(g.oid)
              FROM pg_trigger g JOIN pg_class t ON t.oid = g.tgrelid JOIN pg_namespace n ON n.oid = t.relnamespace, par
             WHERE n.nspname = 'public' AND t.relname = ANY(par.t1) AND NOT g.tgisinternal
            UNION ALL
            SELECT 'rls ' || t.relname || ' attiva=' || t.relrowsecurity::text || ' forzata=' || t.relforcerowsecurity::text
              FROM pg_class t JOIN pg_namespace n ON n.oid = t.relnamespace, par
             WHERE n.nspname = 'public' AND t.relname = ANY(par.t1)
            UNION ALL
            SELECT 'policy ' || t.relname || ' ' || p.polname || ' ' || p.polcmd::text || ' ' || p.polpermissive::text
                   || ' ' || p.polroles::text || ' ' || coalesce(pg_get_expr(p.polqual, p.polrelid), '-')
                   || ' ' || coalesce(pg_get_expr(p.polwithcheck, p.polrelid), '-')
              FROM pg_policy p JOIN pg_class t ON t.oid = p.polrelid JOIN pg_namespace n ON n.oid = t.relnamespace, par
             WHERE n.nspname = 'public' AND t.relname = ANY(par.t1)
            UNION ALL
            SELECT 'regola ' || t.relname || ' ' || w.rulename || ' ' || pg_get_ruledef(w.oid)
              FROM pg_rewrite w JOIN pg_class t ON t.oid = w.ev_class JOIN pg_namespace n ON n.oid = t.relnamespace, par
             WHERE n.nspname = 'public' AND t.relname = ANY(par.t1)
            UNION ALL
            SELECT 'funzione ' || p.proname || ' ' || pg_get_functiondef(p.oid)
              FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace, par
             WHERE n.nspname = 'public' AND p.proname = 'locale_almeno_un_titolare'
    ) s
),
righe_t2 AS (
            SELECT 'colonna ' || table_name || '.' || column_name || ' ' || data_type
                   || ' (' || coalesce(numeric_precision::text, '-') || ',' || coalesce(numeric_scale::text, '-') || ')'
                   || ' null=' || is_nullable || ' default=' || coalesce(column_default, '-')
                   || ' generata=' || coalesce(generation_expression, '-') AS riga, false AS funzione, NULL::name AS nome
              FROM information_schema.columns, par
             WHERE table_schema = 'public' AND table_name = ANY(par.tabelle)
            UNION ALL
            SELECT 'vincolo ' || t.relname || ' ' || k.conname || ' ' || k.contype::text || ' ' || pg_get_constraintdef(k.oid), false AS funzione, NULL::name AS nome
              FROM pg_constraint k JOIN pg_class t ON t.oid = k.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace, par
             WHERE n.nspname = 'public' AND t.relname = ANY(par.tabelle)
               AND k.contype <> 'n'  -- PG18 mette anche i NOT NULL in pg_constraint: già coperti dalle colonne
            UNION ALL
            SELECT 'indice ' || t.relname || ' ' || i.relname || ' ' || pg_get_indexdef(i.oid), false AS funzione, NULL::name AS nome
              FROM pg_index x JOIN pg_class i ON i.oid = x.indexrelid JOIN pg_class t ON t.oid = x.indrelid
                   JOIN pg_namespace n ON n.oid = t.relnamespace, par
             WHERE n.nspname = 'public' AND t.relname = ANY(par.tabelle)
            UNION ALL
            SELECT 'trigger ' || t.relname || ' ' || g.tgname || ' abilitato=' || g.tgenabled::text || ' '
                   || pg_get_triggerdef(g.oid), false AS funzione, NULL::name AS nome
              FROM pg_trigger g JOIN pg_class t ON t.oid = g.tgrelid JOIN pg_namespace n ON n.oid = t.relnamespace, par
             WHERE n.nspname = 'public' AND t.relname = ANY(par.tabelle) AND NOT g.tgisinternal
            UNION ALL
            SELECT 'rls ' || t.relname || ' attiva=' || t.relrowsecurity::text || ' forzata=' || t.relforcerowsecurity::text, false AS funzione, NULL::name AS nome
              FROM pg_class t JOIN pg_namespace n ON n.oid = t.relnamespace, par
             WHERE n.nspname = 'public' AND t.relname = ANY(par.tabelle)
            UNION ALL
            SELECT 'policy ' || t.relname || ' ' || p.polname || ' ' || p.polcmd::text || ' ' || p.polpermissive::text
                   || ' ' || p.polroles::text || ' ' || coalesce(pg_get_expr(p.polqual, p.polrelid), '-')
                   || ' ' || coalesce(pg_get_expr(p.polwithcheck, p.polrelid), '-'), false AS funzione, NULL::name AS nome
              FROM pg_policy p JOIN pg_class t ON t.oid = p.polrelid JOIN pg_namespace n ON n.oid = t.relnamespace, par
             WHERE n.nspname = 'public' AND t.relname = ANY(par.tabelle)
            UNION ALL
            SELECT 'regola ' || t.relname || ' ' || w.rulename || ' ' || pg_get_ruledef(w.oid), false AS funzione, NULL::name AS nome
              FROM pg_rewrite w JOIN pg_class t ON t.oid = w.ev_class JOIN pg_namespace n ON n.oid = t.relnamespace, par
             WHERE n.nspname = 'public' AND t.relname = ANY(par.tabelle)
            UNION ALL
            SELECT 'funzione ' || p.proname || ' ' || pg_get_functiondef(p.oid), true, p.proname
              FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace, par
             WHERE n.nspname = 'public' AND p.proname = ANY(par.funzioni_t3a)
),
struttura_t2 AS (
    SELECT md5(coalesce(string_agg(riga, E'\n' ORDER BY riga), '')) AS trovato FROM (
        SELECT riga FROM righe_t2 WHERE NOT funzione
        UNION ALL
        SELECT riga FROM righe_t2, par WHERE funzione AND nome = ANY(par.funzioni_t2)
    ) s
),
struttura_t3a AS (
    SELECT md5(coalesce(string_agg(riga, E'\n' ORDER BY riga), '')) AS trovato FROM (
        SELECT riga FROM righe_t2 WHERE NOT funzione
        UNION ALL
        SELECT riga FROM righe_t2, par WHERE funzione AND nome = ANY(par.funzioni_t3a)
    ) s
),
esito2 AS (
    SELECT count(*) AS n FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
     WHERE n.nspname = 'public' AND p.proname = 'haccp_esito2'
),
t3b AS (
    SELECT coalesce(string_agg(c.relname, ', ' ORDER BY c.relname), '') AS nomi
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = 'public' AND c.relname IN ('haccp_piano', 'haccp_piano_versione')
),
stato AS (
    SELECT CASE WHEN (SELECT trovato FROM struttura_t3a) = (SELECT atteso_t3a FROM par) THEN 'dopo'
                WHEN (SELECT trovato FROM struttura_t2) = (SELECT atteso_t2 FROM par)
                     AND (SELECT n FROM esito2) = 0 THEN 'prima'
                ELSE 'stop' END AS s
),
pu AS (SELECT to_jsonb(x) AS j, x.* FROM public.haccp_punto x),
re AS (SELECT to_jsonb(y) AS j, y.* FROM public.haccp_registrazione y),
-- vincoli di haccp_punto DOPO la T3a, scritti in linea (semantica di CHECK: NULL = passa)
v_punto AS (
    SELECT count(*) FILTER (WHERE NOT (
               tipo IN ('frigo', 'freezer', 'abbattitore', 'banco_caldo', 'friggitrice', 'sanificazione',
                        'ricevimento_merci', 'cottura'))) AS tipo_ck,
           count(*) FILTER (WHERE NOT (
               ((soglia_origine IN ('libreria', 'riferimento_osa', 'scelta_osa')) = (misura IS NOT NULL))
               AND (misura IS NULL
                    OR (tipo IN ('frigo', 'freezer', 'ricevimento_merci') AND misura IN ('prodotto', 'aria'))
                    OR (tipo IN ('banco_caldo', 'abbattitore') AND misura IN ('prodotto', 'cuore'))
                    OR (tipo = 'friggitrice' AND misura = 'bagno')
                    OR (tipo = 'cottura' AND misura = 'cuore')))) AS misura_ck,
           count(*) FILTER (WHERE NOT ((j->>'tempo_min_min') IS NULL
               OR ((j->>'tempo_min_min')::int BETWEEN 1 AND 1440 AND tipo = 'cottura'
                   AND soglia_origine = 'scelta_osa'))) AS tempo_min_ck,
           count(*) FILTER (WHERE NOT (tipo <> 'cottura' OR soglia_origine = 'da_stabilire'
               OR (soglia_origine = 'scelta_osa' AND soglia_min IS NOT NULL AND soglia_max IS NULL
                   AND tempo_max_min IS NULL))) AS cottura_ck,
           count(*) FILTER (WHERE NOT ((j->>'soglia_inizio') IS NULL
               OR (tipo = 'abbattitore' AND soglia_origine = 'scelta_osa' AND misura = 'cuore'
                   AND soglia_max IS NOT NULL AND (j->>'soglia_inizio')::numeric BETWEEN -60 AND 300
                   AND (j->>'soglia_inizio')::numeric > soglia_max))) AS inizio_ck,
           count(*) AS righe
      FROM pu
),
-- vincoli di haccp_registrazione DOPO la T3a, scritti in linea
v_reg AS (
    SELECT count(*) FILTER (WHERE NOT (tipo IN ('temperatura', 'sanificazione', 'merce', 'olio', 'abbattimento',
                                                'cottura'))) AS tipo_ck,
           count(*) FILTER (WHERE NOT (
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
                   AND fornitore IS NULL)
               OR (tipo = 'cottura' AND valore IS NOT NULL AND prodotto IS NOT NULL
                   AND (durata_min IS NULL OR durata_min BETWEEN 1 AND 1440)
                   AND eseguito IS NULL AND merce_esito IS NULL AND olio_azione IS NULL AND fornitore IS NULL)))
               AS campi_ck,
           count(*) FILTER (WHERE NOT (
               ((j->>'valore_inizio') IS NULL OR tipo = 'abbattimento')
               AND ((j->>'valore_inizio') IS NULL OR (j->>'valore_inizio')::numeric BETWEEN -60 AND 300)
               AND ((j->>'soglia_inizio') IS NULL OR (tipo = 'abbattimento' AND (j->>'valore_inizio') IS NOT NULL))))
               AS inizio_ck,
           count(*) FILTER (WHERE NOT ((j->>'tempo_min_min') IS NULL
               OR (tipo = 'cottura' AND (j->>'tempo_min_min')::int BETWEEN 1 AND 1440 AND durata_min IS NOT NULL)))
               AS tempo_min_ck,
           -- parità: l'esito salvato contro il corpo di haccp_esito2 copiato qui (la funzione può non esistere)
           count(*) FILTER (WHERE esito IS DISTINCT FROM (
               WITH a AS (SELECT tipo AS p_tipo, valore AS p_valore, durata_min AS p_durata, eseguito AS p_eseguito,
                                 soglia_min AS p_min, soglia_max AS p_max, tempo_max_min AS p_tempo_max,
                                 (j->>'tempo_min_min')::int AS p_tempo_min, (j->>'valore_inizio')::numeric AS p_inizio,
                                 (j->>'soglia_inizio')::numeric AS p_soglia_inizio)
               SELECT CASE
                   WHEN p_tipo = 'sanificazione' THEN
                       CASE WHEN p_eseguito IS TRUE THEN 'entro_limite'
                            WHEN p_eseguito IS FALSE THEN 'fuori_limite'
                            ELSE 'non_valutabile' END
                   WHEN p_valore IS NULL THEN 'non_valutabile'
                   WHEN (p_min IS NOT NULL AND p_valore < p_min) OR (p_max IS NOT NULL AND p_valore > p_max)
                        OR (p_tipo = 'abbattimento' AND p_tempo_max IS NOT NULL
                            AND (p_durata IS NULL OR p_durata > p_tempo_max))
                        OR (p_tipo = 'cottura' AND p_tempo_min IS NOT NULL AND p_durata IS NOT NULL
                            AND p_durata < p_tempo_min) THEN 'fuori_limite'
                   WHEN p_tipo = 'abbattimento' AND (p_max IS NULL OR p_tempo_max IS NULL OR p_durata IS NULL)
                        THEN 'non_valutabile'
                   WHEN p_tipo = 'abbattimento' AND p_soglia_inizio IS NOT NULL
                        AND (p_inizio IS NULL OR p_inizio < p_soglia_inizio) THEN 'non_valutabile'
                   WHEN p_tipo = 'cottura' AND (p_min IS NULL OR (p_tempo_min IS NOT NULL AND p_durata IS NULL))
                        THEN 'non_valutabile'
                   WHEN p_min IS NULL AND p_max IS NULL THEN 'non_valutabile'
                   ELSE 'entro_limite'
               END FROM a)) AS esito2_parita,
           count(*) AS righe
      FROM re
),
-- uso della T3a: stesso criterio del conteggio dell'ANNULLA (0 nello stato «prima»)
uso AS (
    SELECT (SELECT count(*) FROM pu WHERE tipo = 'cottura' OR (j->>'tempo_min_min') IS NOT NULL
                OR (j->>'soglia_inizio') IS NOT NULL OR (j->>'piano_versione_id') IS NOT NULL) AS punti,
           (SELECT count(*) FROM pu WHERE tipo = 'cottura') AS punti_cottura,
           (SELECT count(*) FROM pu WHERE (j->>'tempo_min_min') IS NOT NULL) AS punti_tempo_min,
           (SELECT count(*) FROM pu WHERE (j->>'soglia_inizio') IS NOT NULL) AS punti_partenza,
           (SELECT count(*) FROM pu WHERE (j->>'piano_versione_id') IS NOT NULL) AS punti_piano,
           (SELECT count(*) FROM re WHERE tipo = 'cottura' OR (j->>'valore_inizio') IS NOT NULL
                OR (j->>'soglia_inizio') IS NOT NULL OR (j->>'tempo_min_min') IS NOT NULL
                OR (j->>'piano_versione_id') IS NOT NULL) AS registrazioni
),
blocchi AS (
    SELECT count(DISTINCT l.pid) AS n
      FROM pg_locks l JOIN pg_class c ON c.oid = l.relation JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = 'public' AND c.relname IN ('haccp_punto', 'haccp_registrazione')
       AND l.database = (SELECT oid FROM pg_database WHERE datname = current_database())
       AND l.pid <> pg_backend_pid()
),
controlli AS (
    SELECT 1 AS ord, 'database' AS controllo, true AS ok,
           current_database() || ' / schema ' || coalesce(current_schema(), '-') || ' / search_path '
               || current_setting('search_path') || ' / sola lettura ' || current_setting('transaction_read_only')
               || ' / PostgreSQL ' || current_setting('server_version_num') AS dettaglio
    UNION ALL
    SELECT 2, 'search_path', 'public' = ANY(current_schemas(false)),
           'lo schema public deve essere nel search_path (le impronte strutturali si calcolano così)'
    UNION ALL
    SELECT 3, 'impronta', (nodi = 7418 AND prodotti = 1647),
           'nodi=' || nodi || ' Prodotti=' || prodotti || ' (attesi 7418 e 1647)' FROM impronta
    UNION ALL
    SELECT 4, 't1_struttura', trovato = (SELECT atteso_t1 FROM par),
           'impronta T1 trovata ' || trovato || ' / attesa ' || (SELECT atteso_t1 FROM par) FROM struttura_t1
    UNION ALL
    SELECT 5, 't2_impronta', true,
           'impronta T2 (FUNZIONI_T2, 5 funzioni) trovata ' || trovato || ' / attesa nello stato «prima» '
               || (SELECT atteso_t2 FROM par) FROM struttura_t2
    UNION ALL
    SELECT 6, 't2_t3a_impronta', true,
           'impronta T2+T3a (FUNZIONI_T3A, con haccp_esito2) trovata ' || trovato || ' / attesa nello stato «dopo» '
               || (SELECT atteso_t3a FROM par) FROM struttura_t3a
    UNION ALL
    SELECT 7, 'stato', s <> 'stop',
           CASE s WHEN 'prima' THEN 'prima: struttura T2 esatta, T3a assente'
                  WHEN 'dopo' THEN 'dopo: struttura T2 + T3a esatta'
                  ELSE 'STOP: né T2 esatta né T2 + T3a esatta (installazione parziale o modifiche a mano)' END
      FROM stato
    UNION ALL
    SELECT 8, 'esito2_omonimo', ((SELECT s FROM stato) = 'dopo' OR n = 0),
           'funzioni haccp_esito2 presenti: ' || n || ' (attese 0 nello stato «prima», 1 nello stato «dopo»)' FROM esito2
    UNION ALL
    SELECT 9, 't3b_assente', nomi = '',
           CASE WHEN nomi = '' THEN 'haccp_piano e haccp_piano_versione assenti (ordine: T3a prima della T3b)'
                ELSE 'presenti: ' || nomi END FROM t3b
    UNION ALL
    SELECT 10, 'punto_vincoli_nuovi', (tipo_ck + misura_ck + tempo_min_ck + cottura_ck + inizio_ck) = 0,
           'righe di haccp_punto (' || righe || ') che violerebbero: tipo ' || tipo_ck || ', misura ' || misura_ck
               || ', tempo minimo ' || tempo_min_ck || ', cottura ' || cottura_ck || ', partenza ' || inizio_ck
               || ' (atteso 0)' FROM v_punto
    UNION ALL
    SELECT 11, 'registrazione_vincoli_nuovi', (tipo_ck + campi_ck + inizio_ck + tempo_min_ck) = 0,
           'righe di haccp_registrazione (' || righe || ') che violerebbero: tipo ' || tipo_ck || ', campi ' || campi_ck
               || ', partenza ' || inizio_ck || ', tempo minimo ' || tempo_min_ck || ' (atteso 0)' FROM v_reg
    UNION ALL
    SELECT 12, 'esito2_parita', esito2_parita = 0,
           'registrazioni con esito diverso da haccp_esito2 (corpo copiato qui): ' || esito2_parita || ' (atteso 0)'
      FROM v_reg
    UNION ALL
    SELECT 13, 'blocchi_in_corso', true,
           'altre sessioni con lock su haccp_punto o haccp_registrazione: ' || n
               || ' (solo informativo: il comando ha lock_timeout 5 s)' FROM blocchi
    UNION ALL
    SELECT 14, 'uso_t3a', true,
           'uso_t3a = ' || (punti + registrazioni) || ' (punti ' || punti || ': cottura ' || punti_cottura
               || ', tempo minimo ' || punti_tempo_min || ', partenza ' || punti_partenza || ', versione del piano '
               || punti_piano || ' / registrazioni con la T3a ' || registrazioni || ') - '
               || CASE WHEN punti + registrazioni = 0
                       THEN 'prima del primo uso: ritorno = ritiro del deploy della PR-A, POI l''ANNULLA'
                       ELSE 'dopo il primo uso: ritorno SOLO IN AVANTI (correzione con una nuova PR sul codice '
                            || 'della PR-A), MAI ritirare il deploy, l''ANNULLA si fermerebbe' END
      FROM uso
)
SELECT controllo, ok, dettaglio FROM (
    SELECT ord, controllo, ok, dettaglio FROM controlli
    UNION ALL
    SELECT 99, 'esito', bool_and(ok),
           CASE WHEN NOT bool_and(ok) THEN 'il comando si fermerebbe: vedi le righe con ok = false'
                WHEN (SELECT s FROM stato) = 'dopo' THEN 'nessuna modifica (la T3a c''è già con la struttura attesa)'
                ELSE 'crea (stato «prima» esatto: il comando aggiunge la T3a)' END
      FROM controlli
) z ORDER BY ord;
