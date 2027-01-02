"""Ambiente comune dei test HACCP T3a: Postgres VERO usa e getta (stesso avvio di T1 e T2), schema dai file
di migrazione veri (T1, T2, poi sql/haccp_t3a_estende_t2.sql), dati T2 sintetici come in produzione.

PG16 di sistema (CI) oppure PG18 con MATTER_TEST_PG_BIN e MATTER_TEST_PG_LIB (come T1 e T2).
"""
import os

from haccp_t1_ambiente import RADICE, esegui_file, nuovo_db, pg_haccp, psql, sql  # noqa: F401
from haccp_t2_ambiente import SQL_COMANDO as SQL_T2, SQL_DRYRUN as SQL_T2_DRYRUN, db_t2  # noqa: F401

SQL_COMANDO = os.path.join(RADICE, "sql", "haccp_t3a_estende_t2.sql")
SQL_DRYRUN = os.path.join(RADICE, "sql", "haccp_t3a_estende_t2_DRYRUN.sql")
SQL_ANNULLA = os.path.join(RADICE, "sql", "haccp_t3a_estende_t2_ANNULLA.sql")
IMPRONTA_T2 = "ddbdc8b90d60d7f584a936787b866e34"
IMPRONTA_T3A = "b7164e02bc3cf671fa3fb3cb449abec6"
TABELLE_T2 = ("haccp_punto", "haccp_registrazione", "haccp_nc", "haccp_nc_chiusura", "haccp_controfirma",
              "haccp_nc_verifica")
FUNZIONI_T2 = ("haccp_esito", "haccp_solo_aggiunta", "haccp_registrazione_controlla", "haccp_membro_controlla",
               "haccp_nc_apri")
FUNZIONI_T3A = FUNZIONI_T2 + ("haccp_esito2",)
COLONNE_T3A = (("haccp_punto", "tempo_min_min"), ("haccp_punto", "soglia_inizio"), ("haccp_punto", "piano_versione_id"),
               ("haccp_registrazione", "valore_inizio"), ("haccp_registrazione", "soglia_inizio"),
               ("haccp_registrazione", "tempo_min_min"), ("haccp_registrazione", "piano_versione_id"))

_IMPRONTA_SQL = """
SELECT md5(coalesce(string_agg(riga, E'\\n' ORDER BY riga), '')) FROM (
    SELECT 'colonna ' || table_name || '.' || column_name || ' ' || data_type
           || ' (' || coalesce(numeric_precision::text, '-') || ',' || coalesce(numeric_scale::text, '-') || ')'
           || ' null=' || is_nullable || ' default=' || coalesce(column_default, '-')
           || ' generata=' || coalesce(generation_expression, '-') AS riga
      FROM information_schema.columns WHERE table_schema = 'public' AND table_name = ANY(%(t)s)
    UNION ALL
    SELECT 'vincolo ' || t.relname || ' ' || k.conname || ' ' || k.contype::text || ' ' || pg_get_constraintdef(k.oid)
      FROM pg_constraint k JOIN pg_class t ON t.oid = k.conrelid JOIN pg_namespace n ON n.oid = t.relnamespace
     WHERE n.nspname = 'public' AND t.relname = ANY(%(t)s) AND k.contype <> 'n'
    UNION ALL
    SELECT 'indice ' || t.relname || ' ' || i.relname || ' ' || pg_get_indexdef(i.oid)
      FROM pg_index x JOIN pg_class i ON i.oid = x.indexrelid JOIN pg_class t ON t.oid = x.indrelid
           JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = 'public' AND t.relname = ANY(%(t)s)
    UNION ALL
    SELECT 'trigger ' || t.relname || ' ' || g.tgname || ' abilitato=' || g.tgenabled::text || ' ' || pg_get_triggerdef(g.oid)
      FROM pg_trigger g JOIN pg_class t ON t.oid = g.tgrelid JOIN pg_namespace n ON n.oid = t.relnamespace
     WHERE n.nspname = 'public' AND t.relname = ANY(%(t)s) AND NOT g.tgisinternal
    UNION ALL
    SELECT 'rls ' || t.relname || ' attiva=' || t.relrowsecurity::text || ' forzata=' || t.relforcerowsecurity::text
      FROM pg_class t JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = 'public' AND t.relname = ANY(%(t)s)
    UNION ALL
    SELECT 'policy ' || t.relname || ' ' || p.polname || ' ' || p.polcmd::text || ' ' || p.polpermissive::text
           || ' ' || p.polroles::text || ' ' || coalesce(pg_get_expr(p.polqual, p.polrelid), '-')
           || ' ' || coalesce(pg_get_expr(p.polwithcheck, p.polrelid), '-')
      FROM pg_policy p JOIN pg_class t ON t.oid = p.polrelid JOIN pg_namespace n ON n.oid = t.relnamespace
     WHERE n.nspname = 'public' AND t.relname = ANY(%(t)s)
    UNION ALL
    SELECT 'regola ' || t.relname || ' ' || w.rulename || ' ' || pg_get_ruledef(w.oid)
      FROM pg_rewrite w JOIN pg_class t ON t.oid = w.ev_class JOIN pg_namespace n ON n.oid = t.relnamespace
     WHERE n.nspname = 'public' AND t.relname = ANY(%(t)s)
    UNION ALL
    SELECT 'funzione ' || p.proname || ' ' || pg_get_functiondef(p.oid)
      FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'public' AND p.proname = ANY(%(f)s)
) s"""


def impronta(nuova, funzioni):
    """Impronta strutturale delle 6 tabelle T2 con l'elenco di funzioni dato (la CTE dei file SQL)."""
    c = nuova()
    try:
        cur = c.cursor()
        cur.execute("SET search_path = public, pg_catalog")
        cur.execute(_IMPRONTA_SQL, {"t": list(TABELLE_T2), "f": list(funzioni)})
        return cur.fetchone()[0]
    finally:
        c.close()


def impronta_dati(nuova):
    """md5 di tutte le righe delle 6 tabelle T2 (per provare che annullamento e comando non le toccano)."""
    out = []
    for t in TABELLE_T2:
        out.append(sql(nuova, "SELECT md5(coalesce(string_agg(x::text, ',' ORDER BY x.id), '')) FROM %s x" % t)[0][0])
    return tuple(out)


def popola_t2(nuova):
    """Dati T2 sintetici, come in un locale vero: punti di ogni tipo con soglie, registrazioni (anche una
    correzione e una non conformità aperta dal DB)."""
    sql(nuova, "INSERT INTO utenti (email, password_h) VALUES ('t3a-1@example.com', 'x'), ('t3a-2@example.com', 'x')")
    sql(nuova, "INSERT INTO locale (nome, tipo_attivita, creato_da) VALUES ('Forno di prova', 'panificio_pasticceria', 1)")
    sql(nuova, "INSERT INTO locale_membro (locale_id, user_id, ruolo) VALUES (1, 1, 'titolare_osa'), (1, 2, 'operatore')")
    mot = "valore di prova dei test, da convalidare"
    for tipo, freq, orig, smin, smax, tmax, misura in [
            ("frigo", "ogni_giorno", "scelta_osa", None, 4.0, None, "prodotto"),
            ("abbattitore", "al_bisogno", "scelta_osa", None, 10.0, 90, "cuore"),
            ("sanificazione", "ogni_giorno", "non_applicabile", None, None, None, None),
            ("banco_caldo", "ogni_giorno", "scelta_osa", 65.0, None, None, "prodotto"),
            ("ricevimento_merci", "al_bisogno", "da_stabilire", None, None, None, None)]:
        con = orig == "scelta_osa"
        sql(nuova, "INSERT INTO haccp_punto (locale_id, tipo, nome, frequenza, soglia_origine, soglia_min, soglia_max, "
                   "tempo_max_min, motivazione_osa, misura, soglia_da, soglia_il, creato_da) VALUES "
                   "(1, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 1)",
            (tipo, "Punto " + tipo, freq, orig, smin, smax, tmax, mot if con else None, misura,
             1 if con else None, "2026-12-30T10:00:00Z" if con else None))
    righe = [(1, "temperatura", 3.0, None, None, "entro_limite"), (1, "temperatura", 9.0, None, None, "fuori_limite"),
             (2, "abbattimento", 8.0, 60, None, "entro_limite"), (2, "abbattimento", 12.0, 80, None, "fuori_limite"),
             (3, "sanificazione", None, None, True, "entro_limite"), (4, "temperatura", 70.0, None, None, "entro_limite")]
    for i, (pid, tipo, valore, durata, eseguito, esito) in enumerate(righe, 1):
        sql(nuova, "INSERT INTO haccp_registrazione (locale_id, punto_id, membro_id, tipo, valore, durata_min, eseguito, "
                   "prodotto, soglia_origine, soglia_min, soglia_max, tempo_max_min, libreria_voce, fonte_testo, "
                   "motivazione_osa, misura, contesto_testo, esito, chiave) SELECT 1, p.id, 2, %s, %s, %s, %s, %s, "
                   "p.soglia_origine, p.soglia_min, p.soglia_max, p.tempo_max_min, p.libreria_voce, p.fonte_testo, "
                   "p.motivazione_osa, p.misura, p.contesto_testo, %s, %s FROM haccp_punto p WHERE p.id = %s",
            (tipo, valore, durata, eseguito, "teglia" if tipo == "abbattimento" else None, esito,
             "chiave-t3a-prova-%04d" % i, pid))
    # correzione della n. 2 (errore di battitura): riga nuova, soglia della riga corretta
    sql(nuova, "INSERT INTO haccp_registrazione (locale_id, punto_id, membro_id, tipo, valore, soglia_origine, soglia_min, "
               "soglia_max, tempo_max_min, libreria_voce, fonte_testo, motivazione_osa, misura, contesto_testo, esito, "
               "corregge_id, motivo_correzione, chiave) SELECT 1, punto_id, 2, tipo, 3.5, soglia_origine, soglia_min, "
               "soglia_max, tempo_max_min, libreria_voce, fonte_testo, motivazione_osa, misura, contesto_testo, "
               "'entro_limite', id, 'errore di battitura', 'chiave-t3a-prova-corr' FROM haccp_registrazione WHERE id = 2")


def db_t2_con_dati(pg, prefisso="t3a"):
    nuova = db_t2(pg, prefisso)
    popola_t2(nuova)
    return nuova


def db_t3a(pg, prefisso="t3a"):
    """T1 + T2 + T3a (come sarà in produzione dopo il comando)."""
    nuova = db_t2(pg, prefisso)
    esegui_file(nuova, SQL_COMANDO)
    return nuova
