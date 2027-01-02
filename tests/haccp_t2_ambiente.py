"""Ambiente comune dei test HACCP T2: Postgres VERO usa e getta (stesso avvio della T1,
tests/haccp_t1_ambiente.py), schema dai file di migrazione veri (sql/haccp_t1_locale.sql poi
sql/haccp_t2_registri.sql), applicazione vera.

Versione di Postgres: quella installata (PG16 qui e in CI), oppure PG18 con MATTER_TEST_PG_BIN e
MATTER_TEST_PG_LIB (come la T1). Dati sintetici, email example.com, segreti finti con monkeypatch.
"""
import os

from haccp_t1_ambiente import (RADICE, SQL_COMANDO as SQL_T1, catalogo, esegui_file, nuovo_db,  # noqa: F401
                               pg_haccp, psql, sql)

SQL_COMANDO = os.path.join(RADICE, "sql", "haccp_t2_registri.sql")
SQL_DRYRUN = os.path.join(RADICE, "sql", "haccp_t2_registri_DRYRUN.sql")
SQL_ANNULLA = os.path.join(RADICE, "sql", "haccp_t2_registri_ANNULLA.sql")
TABELLE = ("haccp_punto", "haccp_registrazione", "haccp_nc", "haccp_nc_chiusura", "haccp_controfirma",
           "haccp_nc_verifica")
SOLO_AGGIUNTA = ("haccp_registrazione", "haccp_nc", "haccp_nc_chiusura", "haccp_controfirma", "haccp_nc_verifica")
FUNZIONI = ("haccp_esito", "haccp_solo_aggiunta", "haccp_registrazione_controlla", "haccp_membro_controlla",
            "haccp_nc_apri")


def db_t1(pg, prefisso="t2"):
    """Database con l'impronta della produzione e la T1 installata (come in produzione dal 29/12)."""
    nuova = nuovo_db(pg, prefisso)
    esegui_file(nuova, SQL_T1)
    return nuova


def db_t2(pg, prefisso="t2"):
    nuova = db_t1(pg, prefisso)
    esegui_file(nuova, SQL_COMANDO)
    # prova di compatibilità (progetto T3 v2.1, §5.1): con MATTER_TEST_HACCP_T3A=1 le suite T2 girano su un
    # database con la T3a già lanciata (così sarà la produzione fra il comando T3a e il deploy, e dopo)
    if os.environ.get("MATTER_TEST_HACCP_T3A") == "1":
        esegui_file(nuova, os.path.join(RADICE, "sql", "haccp_t3a_estende_t2.sql"))
    return nuova


def svuota(nuova):
    """Svuota TUTTO fra un test e l'altro. Il registro è solo in aggiunta (anche TRUNCATE è rifiutato
    dal trigger): solo qui, nei test, da superutente, con session_replication_role = replica, che non
    fa scattare i trigger. È esattamente il limite dichiarato nel file di migrazione."""
    c = nuova()
    cur = c.cursor()
    cur.execute("SET session_replication_role = replica")
    cur.execute("TRUNCATE haccp_nc_verifica, haccp_controfirma, haccp_nc_chiusura, haccp_nc, haccp_registrazione, haccp_punto, "
                "locale_limiti, locale_membro, locale_invito, locale, sessioni, utenti RESTART IDENTITY CASCADE")
    c.commit()
    c.close()
