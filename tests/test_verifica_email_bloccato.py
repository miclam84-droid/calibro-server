"""Il link di verifica email non riattiva un account bloccato (decisione del revisore 19/12).

Prima: /v1/auth/verifica-email faceva `UPDATE utenti SET attivo=TRUE WHERE email=%s` e creava
una sessione per chiunque presentasse un link valido. Ma attivo=FALSE vuol dire sia «email non
ancora verificata» sia «account bloccato»: un account disattivato per sicurezza tornava attivo.

Dopo (con sql/B1_utenti_bloccato.sql applicato):
  - colonna utenti.bloccato_il (NULL = non bloccato) + vincolo
    CHECK (bloccato_il IS NULL OR attivo IS NOT TRUE): un account bloccato non può tornare attivo;
  - la verifica attiva solo `... AND bloccato_il IS NULL`; account bloccato → 400 con lo stesso
    messaggio di un link non valido, nessuna sessione, il link viene consumato;
  - se la colonna non c'è ancora (SQL non eseguito) → 503, nessun account attivato, il link resta
    valido (si potrà usare dopo l'SQL).

Gruppi di test:
1. Postgres VERO locale e usa-e-getta (initdb in una cartella temporanea, spento alla fine;
   nessun database del progetto; schema come in produzione). Saltati solo se sulla macchina
   non c'è PostgreSQL (i runner ubuntu di GitHub lo hanno).
2. SQL B1: comando, dry-run, impronta sbagliata, idempotenza (stesso Postgres usa-e-getta).
3. Senza database (girano sempre): il dry-run è lo stesso blocco del comando; colonna mancante → 503.
Password e token: tutti finti.
"""
import glob
import itertools
import os
import pathlib
import re
import shutil
import socket
import subprocess
import tempfile
import time

import flask
import pytest

import auth
import cifra_utils
import routes.auth_routes as auth_routes

RADICE = pathlib.Path(__file__).resolve().parent.parent
SQL_B1 = RADICE / "sql" / "B1_utenti_bloccato.sql"
SQL_B1_DRY = RADICE / "sql" / "B1_utenti_bloccato_DRYRUN.sql"

PW_FINTA = "password-finta-123"
MSG_LINK_NON_VALIDO = "Link non valido o scaduto. Registrati di nuovo."


# ═════════════════════════════ Postgres usa-e-getta ═════════════════════════════

def _bin_postgres():
    candidati = sorted(glob.glob("/usr/lib/postgresql/*/bin/initdb"))
    if candidati:
        return os.path.dirname(candidati[-1])
    initdb = shutil.which("initdb")
    return os.path.dirname(initdb) if initdb else None


@pytest.fixture(scope="module")
def cluster():
    psycopg2 = pytest.importorskip("psycopg2")
    bindir = _bin_postgres()
    if not bindir:
        pytest.skip("PostgreSQL non installato su questa macchina")
    prefisso = []
    cartella = tempfile.mkdtemp(prefix="pg-verifica-")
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
        yield base
    finally:
        subprocess.run(prefisso + [f"{bindir}/pg_ctl", "-D", dati, "-m", "immediate", "stop"],
                       capture_output=True)
        shutil.rmtree(cartella, ignore_errors=True)


_numeri = itertools.count(1)


class Db:
    """Un database nuovo per ogni test, con lo schema di produzione (schema_prod.json)."""

    def __init__(self, base):
        import psycopg2
        self.psycopg2 = psycopg2
        self.base = base
        self.nome = f"t_verifica_{next(_numeri)}"
        amm = psycopg2.connect(dbname="postgres", **base); amm.autocommit = True
        amm.cursor().execute(f"CREATE DATABASE {self.nome}")
        amm.close()
        self.aperte = []
        self.c = self.nuova(); self.c.autocommit = True
        k = self.c.cursor()
        k.execute("""
            CREATE TABLE nodes (id text PRIMARY KEY, type text);
            CREATE TABLE utenti (id SERIAL PRIMARY KEY, ts TIMESTAMPTZ DEFAULT NOW(),
              email TEXT UNIQUE NOT NULL, password_h TEXT NOT NULL, piano TEXT DEFAULT 'free',
              attivo BOOLEAN DEFAULT TRUE, profilo_sensoriale jsonb);
            CREATE TABLE sessioni (token TEXT PRIMARY KEY, user_id INTEGER REFERENCES utenti(id),
              ts TIMESTAMPTZ DEFAULT NOW(), scade TIMESTAMPTZ DEFAULT NOW() + INTERVAL '30 days');
            CREATE TABLE verifica_email (token TEXT PRIMARY KEY, email TEXT NOT NULL,
              ts TIMESTAMPTZ DEFAULT NOW(), scade TIMESTAMPTZ DEFAULT NOW() + INTERVAL '24 hours',
              usato BOOLEAN DEFAULT FALSE);
            CREATE TABLE reset_token (token TEXT PRIMARY KEY, email TEXT NOT NULL,
              ts TIMESTAMPTZ DEFAULT NOW(), scade TIMESTAMPTZ DEFAULT NOW() + INTERVAL '1 hour',
              usato BOOLEAN DEFAULT FALSE);
        """)
        # impronta del database di produzione: 7418 nodi, 1647 Prodotti
        k.execute("INSERT INTO nodes SELECT 'n'||g, CASE WHEN g<=1647 THEN 'Prodotto' ELSE 'Fenomeno' END "
                  "FROM generate_series(1,7418) g")
        h = auth._hash_pw(PW_FINTA)
        k.execute("INSERT INTO utenti (id, email, password_h, attivo) VALUES "
                  "(1, 'verificato@example.com', %s, TRUE), "
                  "(2, 'nuovo@example.com', %s, FALSE), "
                  "(3, 'bloccato@example.com', %s, FALSE)", (h, h, h))
        k.execute("SELECT setval('utenti_id_seq', 3)")
        # link aperti: quello del nuovo iscritto e uno rimasto aperto sull'account disattivato
        k.execute("INSERT INTO verifica_email (token, email) VALUES "
                  "('VER-NUOVO', 'nuovo@example.com'), ('VER-BLOCCATO', 'bloccato@example.com'), "
                  "('VER-SENZA-ACCOUNT', 'cancellato@example.com')")

    def nuova(self):
        c = self.psycopg2.connect(dbname=self.nome, **self.base)
        self.aperte.append(c)
        return c

    def q(self, sql, params=None):
        k = self.c.cursor(); k.execute(sql, params)
        return k.fetchall() if k.description else None

    def uno(self, sql, params=None):
        return self.q(sql, params)[0][0]

    def esegui_file(self, percorso):
        """Esegue un file .sql come farebbe psql in autocommit; restituisce i NOTICE."""
        self.c.notices.clear()
        self.c.cursor().execute(percorso.read_text(encoding="utf-8"))
        return list(self.c.notices)

    def applica_b1(self):
        return self.esegui_file(SQL_B1)

    def blocca(self, uid=3):
        """Come dovrebbe fare il passo 3 del blocco dopo B1 (proposta nel corpo della PR)."""
        self.q("UPDATE utenti SET attivo=FALSE, bloccato_il=NOW(), bloccato_motivo='prova' WHERE id=%s", (uid,))

    def chiudi(self):
        for c in self.aperte:
            try:
                c.close()
            except Exception:
                pass
        amm = self.psycopg2.connect(dbname="postgres", **self.base); amm.autocommit = True
        amm.cursor().execute(f"DROP DATABASE IF EXISTS {self.nome} WITH (FORCE)")
        amm.close()


@pytest.fixture
def db(cluster, monkeypatch):
    d = Db(cluster)

    def _rilascia(c):
        try:
            c.rollback()
        finally:
            c.close()
    for mod in (auth_routes, cifra_utils, auth):
        monkeypatch.setattr(mod, "DATABASE_URL", "postgres://test-locale")
        monkeypatch.setattr(mod, "_get_conn", d.nuova)
        monkeypatch.setattr(mod, "_release_conn", _rilascia)
    yield d
    d.chiudi()


@pytest.fixture
def client(db, monkeypatch):
    email_inviate = []
    monkeypatch.setenv("MATTER_BASE_URL", "http://matter.locale.test")
    monkeypatch.setattr(auth_routes, "_check_rate_limit", lambda ip: True)
    monkeypatch.setattr(auth_routes, "_invia_email_resend",
                        lambda **kw: email_inviate.append(kw.get("to")) or True)
    monkeypatch.setattr(auth_routes, "_invia_email_resend_esito",
                        lambda **kw: email_inviate.append(kw.get("to")) or {"esito": "inviata"})
    monkeypatch.setattr(auth_routes, "_registra_esito_reset", lambda esito: None)
    import oss
    monkeypatch.setattr(oss, "funnel_write", lambda *a, **k: None, raising=False)

    app = flask.Flask(__name__)
    app.register_blueprint(auth_routes.bp)

    @app.route("/prova/cifra")
    def _prova_cifra():
        return flask.jsonify({"user_id": cifra_utils._auth_cifra()})

    c = app.test_client()
    c.email_inviate = email_inviate
    return c


def _verifica(client, tok):
    return client.post("/v1/auth/verifica-email", json={"token": tok})


def _stato(db, uid):
    return db.q("SELECT attivo, (SELECT count(*) FROM sessioni WHERE user_id=%s) FROM utenti WHERE id=%s",
                (uid, uid))[0]


def _usato(db, tok):
    return db.uno("SELECT usato FROM verifica_email WHERE token=%s", (tok,))


# ═════════════════ 1a. SQL B1 NON ancora eseguito (schema di oggi) ═════════════════

def test_senza_b1_link_su_account_disattivato_non_riattiva(db, client):
    """Il caso del revisore, sullo schema di oggi: account disattivato con un link rimasto aperto.
    Su master: 200 + token e attivo torna TRUE. Ora: 503, nessuna attivazione, nessuna sessione."""
    r = _verifica(client, "VER-BLOCCATO")
    assert r.status_code == 503
    assert "token" not in (r.get_json() or {})
    assert _stato(db, 3) == (False, 0)
    assert client.email_inviate == []          # niente email di benvenuto


def test_senza_b1_verifica_normale_aspetta_e_il_link_resta_buono(db, client):
    """Finché l'SQL non è eseguito nessun account viene attivato (503) e il link NON si consuma:
    dopo B1 lo stesso link funziona."""
    r = _verifica(client, "VER-NUOVO")
    assert r.status_code == 503
    assert _stato(db, 2) == (False, 0)
    assert _usato(db, "VER-NUOVO") is False
    db.applica_b1()
    r2 = _verifica(client, "VER-NUOVO")
    assert r2.status_code == 200 and r2.get_json().get("token")
    assert _stato(db, 2) == (True, 1)


# ═════════════════ 1b. SQL B1 eseguito ═════════════════

def test_link_valido_su_account_bloccato_nessuna_riattivazione_nessuna_sessione(db, client):
    db.applica_b1()
    db.blocca(3)
    prima = db.q("SELECT attivo, bloccato_il, bloccato_motivo, password_h FROM utenti WHERE id=3")
    r = _verifica(client, "VER-BLOCCATO")
    assert r.status_code == 400
    j = r.get_json()
    assert "token" not in j
    assert j["errore"] == MSG_LINK_NON_VALIDO       # non rivela che l'account è bloccato
    assert db.q("SELECT attivo, bloccato_il, bloccato_motivo, password_h FROM utenti WHERE id=3") == prima
    assert _stato(db, 3) == (False, 0)
    assert _usato(db, "VER-BLOCCATO") is True       # link consumato: non servirà neanche dopo uno sblocco
    assert client.email_inviate == []
    # e riprovarlo dà lo stesso 400
    assert _verifica(client, "VER-BLOCCATO").status_code == 400
    assert _stato(db, 3) == (False, 0)


def test_account_non_verificato_normale_la_verifica_funziona(db, client):
    db.applica_b1()
    db.blocca(3)
    r = _verifica(client, "VER-NUOVO")
    assert r.status_code == 200
    j = r.get_json()
    assert j["ok"] is True and j["token"] and j["piano"] == "free"
    assert _stato(db, 2) == (True, 1)
    assert _usato(db, "VER-NUOVO") is True
    assert auth._utente_da_token(j["token"]) == 2          # la sessione funziona
    assert client.email_inviate == ["nuovo@example.com"]   # email di benvenuto
    # gli altri account non cambiano
    assert _stato(db, 3) == (False, 0)
    assert db.uno("SELECT attivo FROM utenti WHERE id=1") is True


def test_registrazione_ripetuta_con_email_bloccata_non_sblocca(db, client):
    db.applica_b1()
    db.blocca(3)
    prima = db.q("SELECT id, email, attivo, bloccato_il, bloccato_motivo, password_h FROM utenti ORDER BY id")
    link_prima = db.uno("SELECT count(*) FROM verifica_email")
    for email in ("bloccato@example.com", "  Bloccato@Example.COM "):
        r = client.post("/v1/auth/registra", json={"email": email, "password": "altra-password-finta"})
        assert r.status_code == 409
    assert db.q("SELECT id, email, attivo, bloccato_il, bloccato_motivo, password_h FROM utenti ORDER BY id") == prima
    assert db.uno("SELECT count(*) FROM verifica_email") == link_prima   # nessun link nuovo
    assert client.email_inviate == []


def test_account_bloccato_login_reset_cifra_restano_chiusi(db, client, monkeypatch):
    """Regressione: con B1 l'account bloccato resta fuori da login, reset e Cifra (via attivo=FALSE)."""
    db.applica_b1()
    db.blocca(3)
    r = client.post("/v1/auth/login", json={"email": "bloccato@example.com", "password": PW_FINTA})
    assert r.status_code == 401
    r = client.post("/v1/auth/reset-richiesta", json={"email": "bloccato@example.com"})
    assert r.status_code == 200
    assert db.uno("SELECT count(*) FROM reset_token") == 0 and client.email_inviate == []
    monkeypatch.setenv("MATTER_SERVICE_KEY", "chiave-servizio-finta")
    # ponte email chiuso (25/12): l'email deve essere in elenco perché si arrivi al database;
    # qui si verifica che anche in elenco l'account bloccato resti fuori (attivo=FALSE)
    monkeypatch.setenv("MATTER_CIFRA_EMAIL_CONSENTITE", "bloccato@example.com")
    r = client.get("/prova/cifra", headers={"Authorization": "Bearer chiave-servizio-finta",
                                            "X-User-Email": "bloccato@example.com"})
    assert r.get_json()["user_id"] is None
    # controprova: l'account verificato normale entra
    r = client.post("/v1/auth/login", json={"email": "verificato@example.com", "password": PW_FINTA})
    assert r.status_code == 200 and r.get_json()["token"]


def test_vincolo_impedisce_di_riattivare_un_bloccato_da_qualsiasi_strada(db):
    """Anche un UPDATE scritto a mano (o il codice vecchio di master) non può riattivare un bloccato.
    Lo sblocco autorizzato toglie bloccato_il e rimette attivo nello stesso comando."""
    db.applica_b1()
    db.blocca(3)
    with pytest.raises(db.psycopg2.errors.CheckViolation):
        db.q("UPDATE utenti SET attivo=TRUE WHERE email='bloccato@example.com'")
    assert db.uno("SELECT attivo FROM utenti WHERE id=3") is False
    with pytest.raises(db.psycopg2.errors.CheckViolation):
        db.q("UPDATE utenti SET bloccato_il=NOW() WHERE id=1")   # attivo e bloccato insieme: no
    db.q("UPDATE utenti SET attivo=TRUE, bloccato_il=NULL, bloccato_motivo=NULL WHERE id=3")
    assert db.uno("SELECT attivo FROM utenti WHERE id=3") is True


def test_link_di_un_account_che_non_esiste_piu_400_non_500(db, client):
    """Link rimasto per un'email senza account (es. account cancellato e anonimizzato):
    su master 500 (fetchone None); ora 400 come un link non valido, nessuna sessione."""
    db.applica_b1()
    sess_prima = db.uno("SELECT count(*) FROM sessioni")
    r = _verifica(client, "VER-SENZA-ACCOUNT")
    assert r.status_code == 400
    assert r.get_json()["errore"] == MSG_LINK_NON_VALIDO
    assert db.uno("SELECT count(*) FROM sessioni") == sess_prima


# ═════════════════ 2. SQL B1: comando e dry-run ═════════════════

def _colonne_b1(db):
    return db.q("SELECT column_name, data_type, is_nullable FROM information_schema.columns "
                "WHERE table_name='utenti' AND column_name IN ('bloccato_il','bloccato_motivo') "
                "ORDER BY column_name")


def _impronta_utenti(db):
    return db.q("SELECT id, email, piano, attivo, password_h, ts FROM utenti ORDER BY id")


def test_b1_dry_run_non_salva_niente(db):
    prima = _impronta_utenti(db)
    with pytest.raises(db.psycopg2.Error) as e:
        db.esegui_file(SQL_B1_DRY)
    assert "B1 DRY-RUN riuscito, NIENTE salvato" in str(e.value)
    assert "Utenti=3 (attivi=1, bloccati=0)" in str(e.value)
    assert _colonne_b1(db) == []
    assert db.q("SELECT 1 FROM pg_constraint WHERE conname='utenti_bloccato_mai_attivo'") == []
    assert _impronta_utenti(db) == prima


def test_b1_comando_aggiunge_colonne_e_vincolo_senza_toccare_righe(db):
    prima = _impronta_utenti(db)
    avvisi = db.applica_b1()
    assert any("B1 ok" in a and "Utenti=3 (attivi=1, bloccati=0)" in a for a in avvisi)
    assert _colonne_b1(db) == [("bloccato_il", "timestamp with time zone", "YES"),
                               ("bloccato_motivo", "text", "YES")]
    assert db.uno("SELECT count(*) FROM utenti WHERE bloccato_il IS NOT NULL") == 0
    assert _impronta_utenti(db) == prima
    # idempotente: la seconda volta va a buon fine e non cambia niente
    avvisi2 = db.applica_b1()
    assert any("B1 ok" in a for a in avvisi2)
    assert db.uno("SELECT count(*) FROM pg_constraint WHERE conname='utenti_bloccato_mai_attivo'") == 1
    assert _impronta_utenti(db) == prima


def test_b1_impronta_sbagliata_si_ferma(db):
    db.q("DELETE FROM nodes WHERE id='n7418'")
    for f in (SQL_B1, SQL_B1_DRY):
        with pytest.raises(db.psycopg2.Error) as e:
            db.esegui_file(f)
        assert "B1: impronta inattesa (nodi=7417" in str(e.value)
    assert _colonne_b1(db) == []


# ═════════════════ 3. senza database (girano sempre) ═════════════════

def _blocco_do(testo):
    i = testo.index("DO $$")
    return testo[i:testo.index("$$;", i) + 3]


def test_dry_run_e_comando_sono_lo_stesso_blocco():
    """Il dry-run prova davvero il comando: stesso blocco DO, cambia solo l'ultima riga
    (NOTICE di successo → EXCEPTION che annulla)."""
    cmd = _blocco_do(SQL_B1.read_text(encoding="utf-8"))
    dry = _blocco_do(SQL_B1_DRY.read_text(encoding="utf-8"))
    cmd_norm = cmd.replace("RAISE NOTICE 'B1 ok: colonne",
                           "RAISE EXCEPTION 'B1 DRY-RUN riuscito, NIENTE salvato (annullato di proposito): colonne")
    assert cmd != dry and cmd_norm == dry
    assert re.search(r"\bCOMMIT\b", dry) is None


class _ErrColonna(Exception):
    pgcode = "42703"


def test_colonna_mancante_503_senza_attivare(monkeypatch):
    """Connessione finta: l'UPDATE con bloccato_il fallisce come in Postgres senza B1 → 503,
    nessun INSERT in sessioni, rollback, connessione restituita."""
    eseguite, rilasciate, rollback = [], [], []

    class Cur:
        def __init__(self):
            self.ultimo = None

        def execute(self, sql, params=None):
            eseguite.append(sql)
            if "bloccato_il" in sql:
                raise _ErrColonna('column "bloccato_il" does not exist')
            self.ultimo = sql

        def fetchone(self):
            return ("nuovo@example.com",) if "verifica_email" in (self.ultimo or "") else None

        def close(self):
            pass

    class Conn:
        def cursor(self):
            return Cur()

        def rollback(self):
            rollback.append(1)

        def commit(self):
            raise AssertionError("non deve salvare niente")

    monkeypatch.setattr(auth_routes, "DATABASE_URL", "postgres://finto")
    monkeypatch.setattr(auth_routes, "_get_conn", lambda: Conn())
    monkeypatch.setattr(auth_routes, "_release_conn", lambda c: rilasciate.append(c))
    app = flask.Flask(__name__)
    app.register_blueprint(auth_routes.bp)
    r = app.test_client().post("/v1/auth/verifica-email", json={"token": "QUALSIASI", "lang": "en"})
    assert r.status_code == 503
    assert "token" not in r.get_json()
    assert not any("INSERT INTO sessioni" in s for s in eseguite)
    assert rollback and len(rilasciate) == 1


# ═════════════════ 4. Concorrenza (revisore 19/12: consumo atomico del link) ═════════════════

def _verifica_in_thread(client, tok):
    import threading
    esito = {}
    t = threading.Thread(target=lambda: esito.update(r=_verifica(client, tok)))
    t.start()
    return t, esito


def test_link_consumato_in_modo_atomico_nessun_doppio_uso(db, client):
    """Due richieste con lo stesso link: la seconda non deve creare un'altra sessione.
    Qui la «prima» è una transazione aperta che ha già consumato il link e non ha ancora fatto
    commit. Su 25e3471 (SELECT e poi UPDATE separati) la richiesta legge il link come ancora
    valido, attiva l'account e crea una sessione: 200. Ora il link si consuma con un solo
    UPDATE ... WHERE usato=FALSE RETURNING: la richiesta aspetta, vede il link usato, 400."""
    import time as _t
    db.applica_b1()
    a = db.nuova()
    a.cursor().execute("UPDATE verifica_email SET usato=TRUE WHERE token='VER-NUOVO'")
    t, esito = _verifica_in_thread(client, "VER-NUOVO")
    _t.sleep(1.0)
    a.commit()
    t.join(15)
    assert not t.is_alive()
    r = esito["r"]
    assert r.status_code == 400, r.get_json()
    assert r.get_json()["errore"] == MSG_LINK_NON_VALIDO
    assert _stato(db, 2) == (False, 0)


def test_blocco_in_corso_durante_la_verifica_nessuna_attivazione(db, client):
    """Blocco e verifica nello stesso momento: il blocco tiene la riga utenti (come il passo 3),
    la verifica aspetta e poi ricontrolla bloccato_il IS NULL sulla riga aggiornata: niente
    attivazione, niente sessione."""
    import time as _t
    db.applica_b1()
    a = db.nuova()
    a.cursor().execute("UPDATE utenti SET attivo=FALSE, bloccato_il=NOW(), bloccato_motivo='prova' WHERE id=2")
    t, esito = _verifica_in_thread(client, "VER-NUOVO")
    _t.sleep(1.0)
    a.commit()
    t.join(15)
    assert not t.is_alive()
    r = esito["r"]
    assert r.status_code == 400, r.get_json()
    assert _stato(db, 2) == (False, 0)
    assert client.email_inviate == []


def test_b1_lucchetto_occupato_si_ferma_dopo_5_secondi_senza_modifiche(db):
    """Revisore 19/12: lock_timeout 5 s dentro B1. Una transazione dell'app tiene aperta una
    lettura su utenti: B1 non aspetta all'infinito, si ferma con errore e non crea niente."""
    import time as _t
    a = db.nuova()
    a.cursor().execute("SELECT count(*) FROM utenti")      # transazione aperta, lucchetto in lettura
    t0 = _t.monotonic()
    with pytest.raises(Exception) as e:
        db.applica_b1()
    durata = _t.monotonic() - t0
    a.rollback()
    assert "lock timeout" in str(e.value).lower() or "lock_timeout" in str(e.value).lower()
    assert 4 <= durata < 15
    assert db.uno("SELECT count(*) FROM information_schema.columns WHERE table_name='utenti' "
                  "AND column_name IN ('bloccato_il','bloccato_motivo')") == 0
