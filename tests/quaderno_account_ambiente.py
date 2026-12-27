"""Ambiente comune ai test «Quaderno sull'account» (PR quaderno-account). Non è un test.

Postgres VERO, locale e usa-e-getta: un cluster nuovo (initdb) acceso per il modulo di test e
spento alla fine, con la cartella cancellata. Mai la DATABASE_URL del progetto.
  - cartella e porta: MATTER_PG_TEST_DIR e MATTER_PG_TEST_PORT se impostate (in questa PR:
    /home/claude/pg-quaderno, porta 5513), altrimenti una cartella temporanea e una porta libera;
  - senza PostgreSQL (o senza psycopg2) i test vengono saltati, come gli altri del repo.

Riusa tests/salvataggi_ambiente.py (PR #834): stesso schema minimo (utenti, sessioni, nodes,
esperimenti_pratici), stessa email simulata, nessuna chiave AI. In più:
  - tabella `ricette` per il Planner (dati INVENTATI, marcati «PROVA»);
  - pagine e API di Planner, Menu, Componi, Lab, Analizza, misure sensoriali, food cost;
  - i prezzi del grafo (nodi) sono vuoti: il food cost usa il listino dell'utente e la tabella
    ISMEA statica del codice (routes/api.py, _PREZZI_FC).
"""
import glob
import json
import os
import shutil
import socket
import subprocess
import tempfile
import time

import pytest

from salvataggi_ambiente import nuovo_db as _nuovo_db_salvataggi, collega as _collega_salvataggi

DEV_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
DEV_A2 = "abababab-abab-4bab-8bab-abababababab"   # secondo telefono di A
DEV_B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"

# Ricette INVENTATE per il Planner (una per portata): grammature vere nel formato del motore.
RICETTE_PROVA = [
    ("prova-primo", "PROVA Risotto al burro", "primo",
     [{"nome": "riso", "quantita": 320, "unita": "g"}, {"nome": "burro", "quantita": 40, "unita": "g"}], 4),
    ("prova-secondo", "PROVA Pollo al forno", "secondo",
     [{"nome": "pollo", "quantita": 800, "unita": "g"}, {"nome": "patate", "quantita": 400, "unita": "g"}], 4),
    ("prova-contorno", "PROVA Spinaci al burro", "contorno",
     [{"nome": "spinaci", "quantita": 500, "unita": "g"}, {"nome": "burro", "quantita": 30, "unita": "g"}], 4),
]


def _bin_postgres():
    candidati = sorted(glob.glob("/usr/lib/postgresql/*/bin/initdb"))
    if candidati:
        return os.path.dirname(candidati[-1])
    initdb = shutil.which("initdb")
    return os.path.dirname(initdb) if initdb else None


@pytest.fixture(scope="module")
def pg_q():
    """Cluster Postgres usa-e-getta (vedi il docstring del modulo). Stessa forma della fixture
    `pg` di tests/test_cancella_account.py, così tests/salvataggi_ambiente.py la può usare."""
    psycopg2 = pytest.importorskip("psycopg2")
    bindir = _bin_postgres()
    if not bindir:
        pytest.skip("PostgreSQL non installato su questa macchina")
    cartella = os.environ.get("MATTER_PG_TEST_DIR") or tempfile.mkdtemp(prefix="pg-quaderno-")
    if os.path.exists(os.path.join(cartella, "dati")):
        pytest.skip("la cartella del Postgres di prova è già in uso: " + cartella)
    os.makedirs(cartella, exist_ok=True)
    prefisso = []
    if os.geteuid() == 0:   # initdb non parte da root: si usa l'utente di sistema postgres
        if not shutil.which("runuser"):
            pytest.skip("root senza runuser")
        prefisso = ["runuser", "-u", "postgres", "--"]
        shutil.chown(cartella, "postgres")
        os.chmod(cartella, 0o700)
    dati = os.path.join(cartella, "dati")
    porta = os.environ.get("MATTER_PG_TEST_PORT")
    if porta:
        porta = int(porta)
    else:
        s = socket.socket(); s.bind(("127.0.0.1", 0)); porta = s.getsockname()[1]; s.close()
    subprocess.run(prefisso + [f"{bindir}/initdb", "-D", dati, "-U", "postgres", "-A", "trust", "-E", "UTF8"],
                   check=True, capture_output=True)
    subprocess.run(prefisso + [f"{bindir}/pg_ctl", "-D", dati, "-w", "-l", os.path.join(cartella, "log"),
                               "-o", f"-p {porta} -k {cartella} -c listen_addresses=127.0.0.1 -c fsync=off",
                               "start"], check=True, capture_output=True)
    try:
        info = {"host": "127.0.0.1", "port": porta, "user": "postgres", "n": 0, "psycopg2": psycopg2}
        for _ in range(50):
            try:
                psycopg2.connect(dbname="postgres", **{k: info[k] for k in ("host", "port", "user")}).close()
                break
            except Exception:
                time.sleep(0.1)
        yield info
    finally:
        subprocess.run(prefisso + [f"{bindir}/pg_ctl", "-D", dati, "-m", "immediate", "stop"],
                       capture_output=True)
        shutil.rmtree(cartella, ignore_errors=True)


def nuovo_db(pg):
    """Database nuovo (schema di tests/salvataggi_ambiente.py) + `ricette` del Planner.
    Restituisce (funzione che apre una connessione, DSN del database di prova)."""
    nuova = _nuovo_db_salvataggi(pg)
    c = nuova()
    nome = c.get_dsn_parameters()["dbname"]
    cur = c.cursor()
    cur.execute("CREATE TABLE ricette (id TEXT PRIMARY KEY, nome TEXT NOT NULL, portata TEXT, "
                "ingredienti JSONB, porzioni INTEGER, disciplina TEXT)")
    for rid, nome_r, portata, ingr, porz in RICETTE_PROVA:
        cur.execute("INSERT INTO ricette VALUES (%s,%s,%s,%s,%s,%s)",
                    (rid, nome_r, portata, json.dumps(ingr), porz, "cucina"))
    c.commit()
    c.close()
    dsn = "postgresql://%s@%s:%s/%s" % (pg["user"], pg["host"], pg["port"], nome)
    return nuova, dsn


def collega(mp, nuova, dsn, base_url):
    """Come salvataggi_ambiente.collega, più le pagine e le API che usano il Quaderno."""
    import routes.api as api
    import routes.misura_sensoriale as misura_sensoriale
    from routes.analizza import bp_analizza
    from routes.componi_nuovo import bp_componi_nuovo
    from routes.lab_esperimento import bp_lab
    from routes.menu_nuovo import bp_menu_nuovo
    from routes.planner_nuovo import bp_planner_nuovo

    app, posta = _collega_salvataggi(mp, nuova, base_url)

    def chiudi(c):
        try:
            c.close()
        except Exception:
            pass
    # Planner: apre da sé la connessione con psycopg2.connect(DATABASE_URL) → il DSN di prova
    mp.setattr(api, "DATABASE_URL", dsn)
    mp.setattr(api, "_release_conn", chiudi)
    mp.setattr(api, "_carica_prezzi_cache", lambda: {})     # nessun prezzo nei nodi del grafo
    mp.setenv("DATABASE_URL", dsn)                          # routes/protocollo.py e simili
    for bp in (misura_sensoriale.bp_misura, bp_analizza, bp_componi_nuovo, bp_lab, bp_menu_nuovo,
               bp_planner_nuovo):
        app.register_blueprint(bp)
    app.add_url_rule("/v1/menu/food-cost", "food_cost_prova", api.menu_food_cost, methods=["POST"])
    app.add_url_rule("/v1/planner/genera", "planner_prova", api.planner_genera, methods=["POST"])
    return app, posta
