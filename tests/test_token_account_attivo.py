"""Un token di sessione vale solo se l'account esiste ed è attivo (decisione del revisore 19/12).

Prima: `auth._utente_da_token` guardava solo `sessioni` (token giusto e non scaduto), quindi un
account con utenti.attivo=FALSE, o una riga utenti che non c'è più, continuava a usare i token
già emessi. Dopo: una sola query con JOIN su `utenti` e `attivo = TRUE`.

Due gruppi di test:
1. Postgres VERO locale e usa-e-getta (initdb in una cartella temporanea, spento alla fine;
   nessun database del progetto; stesso schema che crea auth._crea_tabelle_account).
   Saltati solo se sulla macchina non c'è PostgreSQL (i runner ubuntu di GitHub lo hanno).
2. Connessioni finte (girano sempre): «database giù» → None come prima, nessuna eccezione.
"""
import glob
import os
import shutil
import socket
import subprocess
import tempfile
import time

import flask
import pytest

import auth

TOK_ATTIVO = "tok-utente-attivo"
TOK_DISATTIVATO = "tok-utente-disattivato"
TOK_CANCELLATO = "tok-utente-cancellato"
TOK_SCADUTO = "tok-utente-attivo-scaduto"
TOK_ATTIVO_NULL = "tok-utente-attivo-null"


# ═════════════════════════════ 1. Postgres vero, usa-e-getta ═════════════════════════════

def _bin_postgres():
    candidati = sorted(glob.glob("/usr/lib/postgresql/*/bin/initdb"))
    if candidati:
        return os.path.dirname(candidati[-1])
    initdb = shutil.which("initdb")
    return os.path.dirname(initdb) if initdb else None


@pytest.fixture(scope="module")
def pg():
    psycopg2 = pytest.importorskip("psycopg2")
    bindir = _bin_postgres()
    if not bindir:
        pytest.skip("PostgreSQL non installato su questa macchina")
    prefisso = []
    cartella = tempfile.mkdtemp(prefix="pg-token-")
    if os.geteuid() == 0:   # initdb non parte da root: si usa l'utente di sistema postgres
        if not shutil.which("runuser"):
            pytest.skip("root senza runuser")
        prefisso = ["runuser", "-u", "postgres", "--"]
        shutil.chown(cartella, "postgres")
        os.chmod(cartella, 0o700)
    dati = os.path.join(cartella, "dati")
    s = socket.socket(); s.bind(("127.0.0.1", 0)); porta = s.getsockname()[1]; s.close()
    subprocess.run(prefisso + [f"{bindir}/initdb", "-D", dati, "-U", "postgres", "-A", "trust"],
                   check=True, capture_output=True)
    subprocess.run(prefisso + [f"{bindir}/pg_ctl", "-D", dati, "-w", "-l", os.path.join(cartella, "log"),
                               "-o", f"-p {porta} -k {cartella} -c listen_addresses=127.0.0.1 -c fsync=off",
                               "start"], check=True, capture_output=True)
    try:
        base = {"host": "127.0.0.1", "port": porta, "user": "postgres"}
        for _ in range(50):
            try:
                psycopg2.connect(dbname="postgres", **base).close()
                break
            except Exception:
                time.sleep(0.1)
        conn = psycopg2.connect(dbname="postgres", **base)
        cur = conn.cursor()
        # Stesse tabelle di auth._crea_tabelle_account (utenti + sessioni con vincolo).
        cur.execute("""CREATE TABLE utenti (
            id SERIAL PRIMARY KEY, ts TIMESTAMPTZ DEFAULT NOW(), email TEXT UNIQUE NOT NULL,
            password_h TEXT NOT NULL, piano TEXT DEFAULT 'free', attivo BOOLEAN DEFAULT TRUE)""")
        cur.execute("""CREATE TABLE sessioni (
            token TEXT PRIMARY KEY, user_id INTEGER REFERENCES utenti(id),
            ts TIMESTAMPTZ DEFAULT NOW(), scade TIMESTAMPTZ DEFAULT NOW() + INTERVAL '30 days')""")
        cur.execute("INSERT INTO utenti (id, email, password_h, attivo) VALUES "
                    "(1, 'attivo@example.com', 'x', TRUE), "
                    "(2, 'disattivato@example.com', 'x', FALSE), "
                    "(3, 'cancellato@example.com', 'x', TRUE), "
                    "(4, 'null@example.com', 'x', NULL)")
        cur.execute("INSERT INTO sessioni (token, user_id) VALUES (%s, 1), (%s, 2), (%s, 3), (%s, 4)",
                    (TOK_ATTIVO, TOK_DISATTIVATO, TOK_CANCELLATO, TOK_ATTIVO_NULL))
        cur.execute("INSERT INTO sessioni (token, user_id, scade) VALUES (%s, 1, NOW() - INTERVAL '1 minute')",
                    (TOK_SCADUTO,))
        # Utente cancellato con una sessione rimasta orfana: possibile solo dove il vincolo
        # sessioni.user_id → utenti(id) manca; qui lo si toglie apposta per simularlo.
        cur.execute("ALTER TABLE sessioni DROP CONSTRAINT sessioni_user_id_fkey")
        cur.execute("DELETE FROM utenti WHERE id = 3")
        conn.commit()
        yield conn
        conn.close()
    finally:
        subprocess.run(prefisso + [f"{bindir}/pg_ctl", "-D", dati, "-m", "immediate", "stop"],
                       capture_output=True)
        shutil.rmtree(cartella, ignore_errors=True)


@pytest.fixture
def db_locale(pg, monkeypatch):
    """auth._utente_da_token lavora sul Postgres locale (la funzione vera, la query vera)."""
    rilasciate = []
    monkeypatch.setattr(auth, "DATABASE_URL", "postgres://test-locale")
    monkeypatch.setattr(auth, "_get_conn", lambda: pg)

    def _rilascia(c):
        rilasciate.append(c)
        c.rollback()
    monkeypatch.setattr(auth, "_release_conn", _rilascia)
    return rilasciate


def test_token_utente_attivo_accettato(db_locale):
    assert auth._utente_da_token(TOK_ATTIVO) == 1
    assert len(db_locale) == 1   # connessione restituita al pool


def test_token_utente_disattivato_rifiutato(db_locale):
    assert auth._utente_da_token(TOK_DISATTIVATO) is None


def test_token_utente_cancellato_rifiutato(db_locale):
    assert auth._utente_da_token(TOK_CANCELLATO) is None


def test_token_scaduto_rifiutato(db_locale):
    assert auth._utente_da_token(TOK_SCADUTO) is None


def test_token_inesistente_e_vuoto_rifiutati(db_locale):
    assert auth._utente_da_token("tok-che-non-esiste") is None
    assert auth._utente_da_token("") is None


def test_attivo_null_rifiutato_come_al_login(db_locale):
    """attivo NULL = non attivo, come già fa il login (`... AND attivo=TRUE`)."""
    assert auth._utente_da_token(TOK_ATTIVO_NULL) is None


def test_rotta_protetta_risponde_401_non_500(db_locale, monkeypatch):
    """Una rotta che usa _utente_da_token: utente disattivato → 401 «autenticazione richiesta».
    Utente attivo passa il controllo (qui si ferma dopo, a «pagamenti non configurati»)."""
    import routes.misc as misc
    monkeypatch.delenv("STRIPE_SECRET_KEY", raising=False)
    app = flask.Flask(__name__)
    app.register_blueprint(misc.bp)
    c = app.test_client()
    r_dis = c.post("/v1/stripe/checkout", headers={"Authorization": "Bearer " + TOK_DISATTIVATO})
    r_can = c.post("/v1/stripe/checkout", headers={"Authorization": "Bearer " + TOK_CANCELLATO})
    r_att = c.post("/v1/stripe/checkout", headers={"Authorization": "Bearer " + TOK_ATTIVO})
    assert r_dis.status_code == 401
    assert r_can.status_code == 401
    assert r_att.status_code == 503


# ═════════════════════════════ 2. connessioni finte ═════════════════════════════

def test_database_giu_resta_none(monkeypatch):
    """Database irraggiungibile: None (= non autenticato), nessuna eccezione. Come prima."""
    def _esplodi():
        raise RuntimeError("connessione rifiutata")
    monkeypatch.setattr(auth, "DATABASE_URL", "postgres://finto")
    monkeypatch.setattr(auth, "_get_conn", _esplodi)
    assert auth._utente_da_token(TOK_ATTIVO) is None


def test_senza_database_url_resta_none(monkeypatch):
    monkeypatch.setattr(auth, "DATABASE_URL", "")
    assert auth._utente_da_token(TOK_ATTIVO) is None


def test_una_sola_query(monkeypatch):
    """Una sola query, solo lettura, che guarda sia la sessione sia l'account."""
    eseguite = []

    class Cur:
        def execute(self, sql, params=None):
            eseguite.append((sql, params))

        def fetchone(self):
            return None

        def close(self):
            pass

    class Conn:
        def cursor(self):
            return Cur()

    monkeypatch.setattr(auth, "DATABASE_URL", "postgres://finto")
    monkeypatch.setattr(auth, "_get_conn", lambda: Conn())
    monkeypatch.setattr(auth, "_release_conn", lambda c: None)
    assert auth._utente_da_token("qualsiasi") is None
    assert len(eseguite) == 1
    sql, params = eseguite[0]
    assert sql.lstrip().upper().startswith("SELECT")
    assert "utenti" in sql and "attivo" in sql
    assert params == ("qualsiasi",)
