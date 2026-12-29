"""Ambiente comune dei test HACCP T1: Postgres VERO usa e getta, schema dal file di migrazione vero
(sql/haccp_t1_locale.sql), applicazione vera (`from app import app`).

Versione di Postgres: quella installata (/usr/lib/postgresql/*), oppure un'altra indicata con
MATTER_TEST_PG_BIN (cartella bin) e MATTER_TEST_PG_LIB (sue librerie), come in
tests/test_eredita_composti_bloccata.py. Senza Postgres i test si saltano.
Dati sintetici, email example.com, segreti finti messi con monkeypatch.
"""
import glob
import os
import shutil
import socket
import subprocess
import tempfile
import time

import pytest

RADICE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SQL_COMANDO = os.path.join(RADICE, "sql", "haccp_t1_locale.sql")
SQL_DRYRUN = os.path.join(RADICE, "sql", "haccp_t1_locale_DRYRUN.sql")
SQL_ANNULLA = os.path.join(RADICE, "sql", "haccp_t1_locale_ANNULLA.sql")
TABELLE = ("locale", "locale_invito", "locale_membro", "locale_limiti")


def bin_postgres():
    if os.environ.get("MATTER_TEST_PG_BIN"):
        return os.environ["MATTER_TEST_PG_BIN"]
    candidati = sorted(glob.glob("/usr/lib/postgresql/*/bin/initdb"))
    if candidati:
        return os.path.dirname(candidati[-1])
    initdb = shutil.which("initdb")
    return os.path.dirname(initdb) if initdb else None


@pytest.fixture(scope="module")
def pg_haccp():
    psycopg2 = pytest.importorskip("psycopg2")
    bindir = bin_postgres()
    if not bindir:
        pytest.skip("PostgreSQL non installato su questa macchina")
    prefisso = []
    cartella = tempfile.mkdtemp(prefix="pg-haccp-t1-")
    if os.geteuid() == 0:   # initdb non parte da root
        if not shutil.which("runuser"):
            pytest.skip("root senza runuser")
        prefisso = ["runuser", "-u", "postgres", "--"]
        shutil.chown(cartella, "postgres")
        os.chmod(cartella, 0o700)
    if os.environ.get("MATTER_TEST_PG_LIB"):
        prefisso += ["env", "LD_LIBRARY_PATH=" + os.environ["MATTER_TEST_PG_LIB"]]
    dati = os.path.join(cartella, "dati")
    s = socket.socket(); s.bind(("127.0.0.1", 0)); porta = s.getsockname()[1]; s.close()
    subprocess.run(prefisso + [f"{bindir}/initdb", "-D", dati, "-U", "postgres", "-A", "trust",
                               "-E", "UTF8", "--locale=C.UTF-8"], check=True, capture_output=True)
    subprocess.run(prefisso + [f"{bindir}/pg_ctl", "-D", dati, "-w", "-l", os.path.join(cartella, "log"),
                               "-o", f"-p {porta} -k {cartella} -c listen_addresses=127.0.0.1 -c fsync=off",
                               "start"], check=True, capture_output=True)
    info = {"host": "127.0.0.1", "port": porta, "user": "postgres", "n": 0, "psycopg2": psycopg2}
    try:
        for _ in range(50):
            try:
                psycopg2.connect(dbname="postgres", host="127.0.0.1", port=porta, user="postgres").close()
                break
            except Exception:
                time.sleep(0.1)
        c = psycopg2.connect(dbname="postgres", host="127.0.0.1", port=porta, user="postgres")
        cur = c.cursor()
        cur.execute("SHOW server_version_num")
        info["versione"] = int(cur.fetchone()[0])
        c.close()
        yield info
    finally:
        subprocess.run(prefisso + [f"{bindir}/pg_ctl", "-D", dati, "-m", "immediate", "stop"], capture_output=True)
        shutil.rmtree(cartella, ignore_errors=True)


def nuovo_db(pg, prefisso="haccp"):
    """Crea un database vuoto con l'impronta della produzione (nodes 7418 / Prodotti 1647) e le
    tabelle account come in produzione (utenti, sessioni). Restituisce la funzione che apre una
    connessione (con eventuali opzioni di sessione)."""
    psycopg2 = pg["psycopg2"]
    pg["n"] += 1
    nome = "%s%d" % (prefisso, pg["n"])
    par = {k: pg[k] for k in ("host", "port", "user")}
    adm = psycopg2.connect(dbname="postgres", **par)
    adm.autocommit = True
    adm.cursor().execute("CREATE DATABASE %s" % nome)
    adm.close()

    def nuova(**opzioni):
        return psycopg2.connect(dbname=nome, **par, **opzioni)
    c = nuova()
    c.cursor().execute(
        "CREATE TABLE nodes (id TEXT PRIMARY KEY, type TEXT, data JSONB);"
        "INSERT INTO nodes SELECT 'n' || g, CASE WHEN g <= 1647 THEN 'Prodotto' ELSE 'Ingrediente' END, '{}' "
        "FROM generate_series(1, 7418) g;"
        "CREATE TABLE utenti (id SERIAL PRIMARY KEY, ts TIMESTAMPTZ DEFAULT NOW(), email TEXT UNIQUE NOT NULL, "
        "password_h TEXT NOT NULL, piano TEXT DEFAULT 'free', attivo BOOLEAN DEFAULT TRUE, bloccato_il TIMESTAMPTZ);"
        "CREATE TABLE sessioni (token TEXT PRIMARY KEY, user_id INTEGER REFERENCES utenti(id), "
        "ts TIMESTAMPTZ DEFAULT NOW(), scade TIMESTAMPTZ DEFAULT NOW() + INTERVAL '30 days');")
    c.commit()
    c.close()
    return nuova


def esegui_file(nuova, percorso, autocommit=False):
    """Esegue un file SQL intero. (risultato dell'ultima SELECT o None, NOTICE)."""
    c = nuova()
    c.autocommit = autocommit
    cur = c.cursor()
    try:
        cur.execute(open(percorso, encoding="utf-8").read())
        righe = cur.fetchall() if cur.description else None
        if not autocommit:
            c.commit()
        return righe, list(c.notices)
    finally:
        c.close()


def psql(nuova, percorso):
    """Esegue un file con psql (come una console: tutti i comandi, anche BEGIN/ROLLBACK, nell'ordine).
    Righe dell'ultima SELECT, colonne separate da «|»."""
    c = nuova()
    cur = c.cursor()
    cur.execute("SELECT current_database()")
    nome = cur.fetchone()[0]
    par = c.get_dsn_parameters()
    c.close()
    env = dict(os.environ)
    if os.environ.get("MATTER_TEST_PG_LIB"):
        env["LD_LIBRARY_PATH"] = os.environ["MATTER_TEST_PG_LIB"]
    p = subprocess.run([os.path.join(bin_postgres(), "psql"), "-X", "-q", "-A", "-t", "-F", "|", "-v", "ON_ERROR_STOP=1",
                        "-h", par["host"], "-p", str(par["port"]), "-U", "postgres", "-d", nome, "-f", percorso],
                       capture_output=True, text=True, env=env)
    if p.returncode != 0:
        raise RuntimeError("psql: " + p.stderr)
    return [r.split("|", 2) for r in p.stdout.splitlines() if r.strip()]


def sql(nuova, testo, par=()):
    c = nuova()
    cur = c.cursor()
    cur.execute(testo, par or None)
    righe = cur.fetchall() if cur.description else None
    c.commit()
    c.close()
    return righe


def catalogo(nuova):
    """Fotografia dello schema public: relazioni, colonne, vincoli, indici, più l'md5 del contenuto
    delle tabelle che esistevano prima (nodes, utenti, sessioni)."""
    c = nuova()
    cur = c.cursor()
    cur.execute("""
        SELECT 'rel ' || c.relname || ' ' || c.relkind::text FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
         WHERE n.nspname = 'public'
        UNION ALL
        SELECT 'col ' || c.relname || '.' || a.attname || ' ' || format_type(a.atttypid, a.atttypmod) || ' ' || a.attnotnull::text
          FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace
         WHERE n.nspname = 'public' AND a.attnum > 0 AND NOT a.attisdropped
        UNION ALL
        SELECT 'con ' || conname || ' ' || pg_get_constraintdef(k.oid) FROM pg_constraint k
          JOIN pg_namespace n ON n.oid = k.connamespace WHERE n.nspname = 'public'
        UNION ALL
        SELECT 'typ ' || t.typname FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace WHERE n.nspname = 'public'
        UNION ALL
        SELECT 'fun ' || p.proname || ' ' || md5(pg_get_functiondef(p.oid)) FROM pg_proc p
          JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'public'
        UNION ALL
        SELECT 'trg ' || c.relname || ' ' || g.tgname || ' ' || g.tgenabled::text FROM pg_trigger g
          JOIN pg_class c ON c.oid = g.tgrelid JOIN pg_namespace n ON n.oid = c.relnamespace
         WHERE n.nspname = 'public' AND NOT g.tgisinternal
        UNION ALL
        SELECT 'rls ' || c.relname || ' ' || c.relrowsecurity::text || ' ' || c.relforcerowsecurity::text FROM pg_class c
          JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relkind = 'r'
    """)
    voci = sorted(r[0] for r in cur.fetchall())
    contenuto = {}
    for t in ("nodes", "utenti", "sessioni"):
        cur.execute("SELECT md5(coalesce(string_agg(x::text, ',' ORDER BY x::text), '')) FROM %s x" % t)
        contenuto[t] = cur.fetchone()[0]
    c.close()
    return voci, contenuto
