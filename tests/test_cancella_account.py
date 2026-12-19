"""«Cancella account» deve cancellare davvero (spec docs/sprint3/SPEC-CONSERVAZIONE-90-GIORNI.md, §5 punto 8).

Due gruppi di test:
1. Connessioni finte (girano sempre): rotta solo con token valido, password controllata,
   mai un id passato dal client, errore → annulla tutto e messaggio generico.
2. Postgres VERO locale e usa-e-getta (initdb in una cartella temporanea, spento alla fine;
   nessun database del progetto). Saltati solo se sulla macchina non c'è PostgreSQL
   (i runner ubuntu di GitHub lo hanno già installato):
   - A cancella → nessuna riga di A resta (email, token, testi di A non compaiono in nessuna
     tabella), le righe anonimizzate restano senza identificativi, i dati di B identici;
   - tabelle/colonne che in produzione non ci sono (conversazioni, menu.proprietario,
     log_domande.user_id) → nessun errore;
   - un passo fallisce a metà → rollback completo: il database è identico a prima;
   - un vincolo verso `utenti` che il codice non conosce → si annulla tutto, prima di cancellare.

Decisioni del revisore 19/12 notte: la riga in `utenti` si CANCELLA (non più segnaposto),
log_domande ANONIMIZZATA (nessuna associazione all'utente), stripe_events.user_id = NULL.
Il messaggio dice cosa viene cancellato e cosa NO (abbonamento Stripe, dati del dispositivo
senza account), in italiano, inglese e spagnolo.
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
import routes.auth_routes as ar

PW = "password-giusta-123"


# ═════════════════════════════ 1. connessioni finte ═════════════════════════════

class CursoreFinto:
    def __init__(self, conn):
        self.conn = conn
        self._ultimo = ""
        self.rowcount = 0

    def execute(self, sql, params=None):
        self.conn.eseguite.append((sql, params))
        self._ultimo = sql
        self.rowcount = 1
        if self.conn.esplodi_su and self.conn.esplodi_su in sql:
            raise RuntimeError("errore interno con dettagli: host=db.segreto password=xyz")

    def _risposta(self):
        for chiave, righe in self.conn.risposte:
            if chiave in self._ultimo:
                return righe
        return []

    def fetchall(self):
        return list(self._risposta())

    def fetchone(self):
        r = self._risposta()
        return r[0] if r else None

    def close(self):
        pass


class ConnFinta:
    def __init__(self, esplodi_su=None):
        self.esplodi_su = esplodi_su
        self.eseguite = []
        self.commit_fatti = 0
        self.rollback_fatti = 0
        colonne = [("utenti", c) for c in ("id", "email", "password_h", "attivo", "profilo_sensoriale")]
        colonne += [("sessioni", "token"), ("sessioni", "user_id"),
                    ("quaderno_record", "chiave_tipo"), ("quaderno_record", "chiave"),
                    ("menu", "proprietario"), ("log_domande", "user_id"), ("log_domande", "tipo"),
                    ("misure_salvate", "device_id")]
        self.risposte = [
            ("SELECT password_h", [(auth._hash_pw(PW),)]),
            ("information_schema.columns", colonne),
            ("SELECT email", [("a@example.com",)]),
            ("SELECT token", [("token-sessione-di-sette",)]),
        ]

    def cursor(self):
        return CursoreFinto(self)

    def commit(self):
        self.commit_fatti += 1

    def rollback(self):
        self.rollback_fatti += 1


@pytest.fixture
def finto(monkeypatch):
    stato = {"conn": ConnFinta()}
    monkeypatch.setattr(ar, "DATABASE_URL", "postgres://finto")
    monkeypatch.setattr(ar, "_get_conn", lambda: stato["conn"])
    monkeypatch.setattr(ar, "_release_conn", lambda c: None)
    monkeypatch.setattr(ar, "_utente_da_token", lambda t: 7 if t == "tok-sette" else None)
    app = flask.Flask(__name__)
    app.register_blueprint(ar.bp)
    stato["client"] = app.test_client()
    return stato


def _scritture(conn):
    return [(s, p) for s, p in conn.eseguite
            if s.lstrip().upper().startswith(("DELETE", "UPDATE", "INSERT"))]


def test_senza_token_401_e_nessuna_scrittura(finto):
    r = finto["client"].delete("/v1/auth/cancella-account", json={"password": PW, "user_id": 7})
    assert r.status_code == 401
    assert _scritture(finto["conn"]) == []


def test_password_sbagliata_nessuna_scrittura(finto):
    r = finto["client"].delete("/v1/auth/cancella-account", json={"password": "sbagliata"},
                               headers={"Authorization": "Bearer tok-sette"})
    assert r.status_code == 401
    assert _scritture(finto["conn"]) == []
    assert finto["conn"].commit_fatti == 0


def test_id_mandato_dal_client_ignorato(finto):
    """Il corpo dice user_id 8 / id 8 / email di un altro: si usa solo l'utente del token (7)."""
    r = finto["client"].delete(
        "/v1/auth/cancella-account",
        json={"password": PW, "user_id": 8, "id": 8, "email": "b@example.com", "device_id": "dev-b"},
        headers={"Authorization": "Bearer tok-sette", "X-Device-Id": "11111111-1111-4111-8111-111111111111"})
    assert r.status_code == 200, r.get_json()
    scritture = _scritture(finto["conn"])
    assert scritture, "nessuna cancellazione eseguita"
    for sql, params in finto["conn"].eseguite:
        testo = repr(params)
        for estraneo in ("8", "u:8", "b@example.com", "dev-b", "11111111-1111-4111-8111-111111111111"):
            assert repr(estraneo) not in testo, (sql, params)
    assert finto["conn"].commit_fatti == 1


def test_errore_a_meta_rollback_e_messaggio_generico(finto):
    finto["conn"].esplodi_su = "DELETE FROM quaderno_record"
    r = finto["client"].delete("/v1/auth/cancella-account", json={"password": PW},
                               headers={"Authorization": "Bearer tok-sette"})
    assert r.status_code == 500
    corpo = r.get_json()
    assert "segreto" not in str(corpo) and "password=" not in str(corpo)
    assert "nessun dato è stato cancellato" in corpo["errore"].lower()
    assert finto["conn"].commit_fatti == 0
    assert finto["conn"].rollback_fatti >= 1


def test_riga_utenti_cancellata_dopo_le_sessioni(finto):
    r = finto["client"].delete("/v1/auth/cancella-account", json={"password": PW},
                               headers={"Authorization": "Bearer tok-sette"})
    assert r.status_code == 200, r.get_json()
    sql = [s.strip() for s, _ in _scritture(finto["conn"])]
    i_sess = next(i for i, s in enumerate(sql) if s.startswith("DELETE FROM sessioni"))
    i_ute = next(i for i, s in enumerate(sql) if s.startswith("DELETE FROM utenti"))
    assert i_sess < i_ute == len(sql) - 1            # l'account per ultimo
    assert not any(s.startswith("UPDATE utenti") for s in sql)


TESTI_ATTESI = {
    "it": ("Account cancellato", "NON abbiamo cancellato", "Stripe", "senza account", "privacy@matterlab.app", "90 giorni"),
    "en": ("Account deleted", "We have NOT deleted", "Stripe", "without an account", "privacy@matterlab.app", "90 days"),
    "es": ("Cuenta eliminada", "NO hemos eliminado", "Stripe", "sin cuenta", "privacy@matterlab.app", "90 días"),
}


@pytest.mark.parametrize("lang,attesa", [("it", "it"), ("en", "en"), ("es", "es"), ("EN", "en"),
                                         ("fr", "it"), (None, "it")])
def test_messaggio_dice_cosa_si_cancella_e_cosa_no(finto, lang, attesa):
    corpo = {"password": PW}
    if lang is not None:
        corpo["lang"] = lang
    r = finto["client"].delete("/v1/auth/cancella-account", json=corpo,
                               headers={"Authorization": "Bearer tok-sette"})
    assert r.status_code == 200, r.get_json()
    msg = r.get_json()["messaggio"]
    for pezzo in TESTI_ATTESI[attesa]:
        assert pezzo in msg, (attesa, pezzo)
    # non si presenta come cancellazione completa
    assert "tutti i tuoi dati" not in msg.lower() and "dati sono stati rimossi" not in msg.lower()


DATI_ESTERNI = {
    "it": ("non arriva dappertutto", "copie di sicurezza", "90 giorni", "non c'è una data fissa",
           "Stripe", "Cifra", "Resend", "Railway", "obblighi di legge"),
    "en": ("does not reach everywhere", "backups", "90 days", "no fixed date",
           "Stripe", "Cifra", "Resend", "Railway", "legal obligations"),
    "es": ("no llega a todas partes", "copias de seguridad", "90 días", "no hay una fecha fija",
           "Stripe", "Cifra", "Resend", "Railway", "obligaciones legales"),
}


@pytest.mark.parametrize("lang", ["it", "en", "es"])
def test_messaggio_dice_cosa_resta_presso_terzi_e_nei_backup(finto, lang):
    """Revisore 19/12 sera: la cancellazione dell'app non è universale. Il testo nomina le
    copie di sicurezza (90 giorni solo per quelle cifrate, le altre senza data fissa) e i
    servizi esterni, senza promettere che lì i dati spariscono."""
    r = finto["client"].delete("/v1/auth/cancella-account", json={"password": PW, "lang": lang},
                               headers={"Authorization": "Bearer tok-sette"})
    msg = r.get_json()["messaggio"]
    for pezzo in DATI_ESTERNI[lang]:
        assert pezzo in msg, (lang, pezzo)
    # prima diceva che TUTTE le copie si cancellano entro 90 giorni: non è vero per i dump sul volume
    assert "Le copie di sicurezza cifrate si cancellano da sole entro 90 giorni." not in msg


def test_errore_in_inglese_se_richiesto(finto):
    finto["conn"].esplodi_su = "DELETE FROM quaderno_record"
    r = finto["client"].delete("/v1/auth/cancella-account", json={"password": PW, "lang": "en"},
                               headers={"Authorization": "Bearer tok-sette"})
    assert r.status_code == 500
    assert "no data has been deleted" in r.get_json()["errore"].lower()


def test_nessun_ddl_nel_codice_della_cancellazione():
    import pathlib, re
    radice = pathlib.Path(__file__).resolve().parent.parent
    testo = (radice / "cancellazione_account.py").read_text()
    codice = "\n".join(r for r in testo.splitlines() if not r.lstrip().startswith("#"))
    assert not re.search(r"\b(CREATE|ALTER|DROP|TRUNCATE)\b", codice, re.I)


# ═════════════════════════════ 2. Postgres vero, usa-e-getta ═════════════════════════════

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
    cartella = tempfile.mkdtemp(prefix="pg-cancella-")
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


# Colonne come in docs/audit/controllo/schema_prod.json (16/12) + G1 (menu.proprietario)
# + G2 (log_domande.user_id TEXT) + conversazioni e stripe_events come le crea il codice.
SCHEMA = {
    "utenti": "id SERIAL PRIMARY KEY, ts TIMESTAMPTZ DEFAULT NOW(), email TEXT UNIQUE, password_h TEXT, "
              "piano TEXT DEFAULT 'free', attivo BOOLEAN DEFAULT TRUE, profilo_sensoriale JSONB",
    "sessioni": "token TEXT PRIMARY KEY, user_id INTEGER REFERENCES utenti(id), ts TIMESTAMPTZ DEFAULT NOW(), "
                "scade TIMESTAMPTZ DEFAULT NOW() + INTERVAL '30 days'",
    "log_domande": "id SERIAL PRIMARY KEY, ts TIMESTAMPTZ DEFAULT NOW(), tipo TEXT, domanda TEXT, "
                   "fenomeni_trovati TEXT, esito TEXT, modello TEXT, feedback INTEGER, feedback_nota TEXT, user_id TEXT",
    "conversazioni": "id TEXT PRIMARY KEY, user_id TEXT NOT NULL, titolo TEXT, messaggi JSONB NOT NULL DEFAULT '[]', "
                     "creato_il TIMESTAMPTZ DEFAULT NOW(), aggiornato_il TIMESTAMPTZ DEFAULT NOW()",
    "esperimenti": "id SERIAL PRIMARY KEY, ts TIMESTAMPTZ DEFAULT NOW(), nome TEXT, note TEXT, user_id TEXT",
    "quaderno_record": "id TEXT PRIMARY KEY, chiave_tipo TEXT, chiave TEXT, titolo TEXT, note_lab TEXT",
    "stato_fenomeni": "id SERIAL PRIMARY KEY, chiave_tipo TEXT, chiave TEXT, fenomeno TEXT, grezzo TEXT",
    "misure_banco": "id SERIAL PRIMARY KEY, chiave_tipo TEXT, chiave TEXT, fenomeno TEXT, ricetta TEXT",
    "verifiche_proprieta": "id BIGSERIAL PRIMARY KEY, chiave_tipo TEXT, chiave TEXT, nodo_id TEXT, condizioni TEXT",
    "menu": "id TEXT PRIMARY KEY, titolo TEXT, locale TEXT, note TEXT, proprietario TEXT",
    "trial_chat": "id SERIAL PRIMARY KEY, ip TEXT, user_id INTEGER, ts TIMESTAMPTZ DEFAULT NOW(), device_id TEXT",
    "trial_uso": "id SERIAL PRIMARY KEY, user_id TEXT, ip TEXT, tipo TEXT, ts TIMESTAMPTZ DEFAULT NOW()",
    "app_logs": "id SERIAL PRIMARY KEY, ts TIMESTAMPTZ DEFAULT NOW(), level VARCHAR(10), endpoint VARCHAR(200), "
                "user_id INTEGER, message TEXT, stack_trace TEXT, duration_ms INTEGER",
    "funnel_eventi": "id SERIAL PRIMARY KEY, ts TIMESTAMPTZ DEFAULT NOW(), evento TEXT, user_id TEXT, email TEXT, "
                     "meta JSONB, utm_source TEXT, utm_medium TEXT, utm_campaign TEXT, utm_content TEXT",
    "ai_usage_log": "id BIGSERIAL PRIMARY KEY, ts TIMESTAMPTZ DEFAULT NOW(), user_id TEXT, provider TEXT, "
                    "tokens_in INTEGER, cost_usd NUMERIC(12,8)",
    "verifica_email": "token TEXT PRIMARY KEY, email TEXT NOT NULL, ts TIMESTAMPTZ DEFAULT NOW()",
    "reset_token": "token TEXT PRIMARY KEY, email TEXT NOT NULL, ts TIMESTAMPTZ DEFAULT NOW()",
    "sso_tokens": "token TEXT PRIMARY KEY, email TEXT, created_at TIMESTAMP DEFAULT NOW()",
    "misure_salvate": "id SERIAL PRIMARY KEY, device_id TEXT, fenomeno TEXT, nota TEXT",
    "ricette_salvate": "id SERIAL PRIMARY KEY, device_id TEXT, nome TEXT",
    "chat_salvate": "id SERIAL PRIMARY KEY, device_id TEXT, titolo TEXT",
    "esperimenti_completati": "id SERIAL PRIMARY KEY, device_id TEXT, nota TEXT",
    "esperimenti_utente": "id TEXT PRIMARY KEY, device_id TEXT, note TEXT",
    "utente_quiz": "id SERIAL PRIMARY KEY, device_id TEXT, quiz_id INTEGER",
    "profili": "device_id TEXT PRIMARY KEY, nome TEXT, contatto_valore TEXT",
    "ricette_pubbliche": "id SERIAL PRIMARY KEY, device_id TEXT, autore_nome TEXT, nome TEXT",
    "gen_cap": "device_id TEXT, giorno DATE, n INTEGER",
    "_backup_mig_misure": "id INTEGER, device_id TEXT, nota TEXT",
    "assistente_uso": "account TEXT, giorno TEXT, token_usati INTEGER, PRIMARY KEY(account, giorno)",
    "quota_account": "account TEXT, giorno DATE, messaggi_usati INTEGER DEFAULT 0, PRIMARY KEY(account, giorno)",
    "quota_turni": "turn_id TEXT PRIMARY KEY, account TEXT, giorno DATE, stato TEXT",
    "stripe_events": "event_id TEXT PRIMARY KEY, event_type TEXT, user_id TEXT",
}

TOK_A = "tokA_" + "a" * 38     # token di sessione (43 caratteri come token_urlsafe(32))
TOK_A2 = "tokA2_" + "c" * 37   # seconda sessione di A, già scaduta
TOK_B = "tokB_" + "b" * 38
DEV_ANONIMO = "22222222-2222-4222-8222-222222222222"


def _popola(cur, schema):
    """Due utenti: A (id 1, segni 'SEGRETO-A') e B (id 2, segni 'DATO-B')."""
    def x(tabella, sql, params=None):
        if tabella in schema:
            cur.execute(sql, params)

    pw_a = auth._hash_pw(PW)
    x('utenti', "INSERT INTO utenti (email, password_h, attivo, profilo_sensoriale) VALUES "
                "('a@example.com', %s, TRUE, '{\"dolce\": \"SEGRETO-A\"}'), "
                "('b@example.com', %s, TRUE, '{\"dolce\": \"DATO-B\"}')", (pw_a, auth._hash_pw("altra-password")))
    x('sessioni', "INSERT INTO sessioni (token, user_id) VALUES (%s, 1), (%s, 2)", (TOK_A, TOK_B))
    x('sessioni', "INSERT INTO sessioni (token, user_id, scade) VALUES (%s, 1, NOW() - INTERVAL '1 day')", (TOK_A2,))
    for uid, segno, tok in ((1, "SEGRETO-A", TOK_A), (2, "DATO-B", TOK_B)):
        ch = str(uid)
        if "user_id" in schema["log_domande"]:
            x('log_domande', "INSERT INTO log_domande (tipo, domanda, feedback_nota, user_id, esito) VALUES "
                        "('supporto', %s, NULL, %s, 'ok'), ('risposta', %s, %s, %s, 'ok'), "
                        "('nodo', 'Reazione di Maillard', %s, %s, 'ok')",
                        (f"aiuto {segno}", ch, f"domanda {segno}", f"nota {segno}", ch, f"nota2 {segno}", ch))
        if "conversazioni" in schema:
            x('conversazioni', "INSERT INTO conversazioni (id, user_id, titolo) VALUES (%s, %s, %s)",
                        (f"c{uid}", ch, f"chat {segno}"))
        x('esperimenti', "INSERT INTO esperimenti (nome, note, user_id) VALUES (%s, %s, %s)", (segno, segno, ch))
        for t, extra in (("quaderno_record", "note_lab"), ("stato_fenomeni", "grezzo"),
                         ("misure_banco", "ricetta"), ("verifiche_proprieta", "condizioni")):
            if t == "quaderno_record":
                x('quaderno_record', "INSERT INTO quaderno_record (id, chiave_tipo, chiave, titolo, note_lab) "
                            "VALUES (%s, 'user', %s, %s, %s)", (f"q{uid}", ch, segno, segno))
            else:
                x(t, f"INSERT INTO {t} (chiave_tipo, chiave, {extra}) VALUES ('user', %s, %s)", (ch, segno))
        if "proprietario" in schema["menu"]:
            x('menu', "INSERT INTO menu (id, titolo, proprietario) VALUES (%s, %s, %s)",
                        (f"m{uid}", f"carta {segno}", f"u:{uid}"))
        x('trial_chat', "INSERT INTO trial_chat (ip, user_id, device_id) VALUES (%s, %s, NULL), (%s, NULL, %s)",
                    (f"10.0.0.{uid}", uid, f"10.0.1.{uid}", tok))
        x('trial_uso', "INSERT INTO trial_uso (user_id, ip) VALUES (%s, %s)", (ch, f"10.0.2.{uid}"))
        x('app_logs', "INSERT INTO app_logs (level, user_id, message) VALUES ('ERROR', %s, %s)", (uid, f"errore {segno}"))
        email = "a@example.com" if uid == 1 else "b@example.com"
        x('funnel_eventi', "INSERT INTO funnel_eventi (evento, user_id, email, meta, utm_source) VALUES "
                    "('signup', %s, %s, %s, 'ig'), ('pagina', NULL, %s, NULL, 'ig')",
                    (ch, email, '{"x": "%s"}' % segno, email.upper()))
        x('ai_usage_log', "INSERT INTO ai_usage_log (user_id, provider, tokens_in) VALUES (%s, 'anthropic', 10)", (ch,))
        x('verifica_email', "INSERT INTO verifica_email (token, email) VALUES (%s, %s)", (f"v{uid}", email))
        x('reset_token', "INSERT INTO reset_token (token, email) VALUES (%s, %s)", (f"r{uid}", email))
        x('sso_tokens', "INSERT INTO sso_tokens (token, email) VALUES (%s, %s)", (f"s{uid}", email))
        for t, c in (("misure_salvate", "nota"), ("ricette_salvate", "nome"), ("chat_salvate", "titolo"),
                     ("esperimenti_completati", "nota"), ("ricette_pubbliche", "autore_nome"),
                     ("_backup_mig_misure", "nota")):
            x(t, f"INSERT INTO {t} (device_id, {c}) VALUES (%s, %s)", (tok, segno))
        x('esperimenti_utente', "INSERT INTO esperimenti_utente (id, device_id, note) VALUES (%s, %s, %s)", (f"e{uid}", tok, segno))
        x('utente_quiz', "INSERT INTO utente_quiz (device_id, quiz_id) VALUES (%s, 1)", (tok,))
        x('profili', "INSERT INTO profili (device_id, nome, contatto_valore) VALUES (%s, %s, %s)", (tok, segno, segno))
        x('gen_cap', "INSERT INTO gen_cap (device_id, giorno, n) VALUES (%s, CURRENT_DATE, 1)", (tok,))
        x('assistente_uso', "INSERT INTO assistente_uso (account, giorno, token_usati) VALUES (%s, '2026-12-19', 5)", (tok,))
        x('quota_account', "INSERT INTO quota_account (account, giorno) VALUES (%s, CURRENT_DATE)", (tok,))
        x('quota_turni', "INSERT INTO quota_turni (turn_id, account, giorno) VALUES (%s, %s, CURRENT_DATE)", (f"t{uid}", tok))
        x('stripe_events', "INSERT INTO stripe_events (event_id, event_type, user_id) VALUES (%s, 'checkout', %s)",
                    (f"evt{uid}", ch))
    # riga di un dispositivo anonimo (UUID): non collegabile all'account, deve restare
    x('misure_salvate', "INSERT INTO misure_salvate (device_id, nota) VALUES (%s, 'anonimo')", (DEV_ANONIMO,))
    x('menu', "INSERT INTO menu (id, titolo) VALUES ('orfano', 'menu orfano')")


def _nuovo_db(pg, schema, trigger_errore=None):
    psycopg2 = pg["psycopg2"]
    pg["n"] += 1
    nome = f"t{pg['n']}"
    base = {k: pg[k] for k in ("host", "port", "user")}
    adm = psycopg2.connect(dbname="postgres", **base)
    adm.autocommit = True
    adm.cursor().execute(f"CREATE DATABASE {nome}")
    adm.close()
    conn = psycopg2.connect(dbname=nome, **base)
    cur = conn.cursor()
    for t, colonne in schema.items():
        cur.execute(f"CREATE TABLE {t} ({colonne})")
    _popola(cur, schema)
    if trigger_errore:
        cur.execute("CREATE FUNCTION boom() RETURNS trigger LANGUAGE plpgsql AS "
                    "$$ BEGIN RAISE EXCEPTION 'guasto simulato'; END $$")
        cur.execute(f"CREATE TRIGGER boom BEFORE DELETE ON {trigger_errore} FOR EACH ROW EXECUTE FUNCTION boom()")
    conn.commit()
    return conn


def _fotografia(conn):
    cur = conn.cursor()
    cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='public' ORDER BY 1")
    foto = {}
    for (t,) in cur.fetchall():
        cur.execute(f"SELECT {t}::text FROM {t}")
        foto[t] = sorted(r[0] for r in cur.fetchall())
    conn.rollback()
    return foto


def _client_su(monkeypatch, conn):
    def uid_da_token(tok):
        c = conn.cursor()
        c.execute("SELECT user_id FROM sessioni WHERE token=%s AND scade > NOW()", (tok,))
        r = c.fetchone()
        conn.rollback()
        return r[0] if r else None
    monkeypatch.setattr(ar, "DATABASE_URL", "postgres://test-locale")
    monkeypatch.setattr(ar, "_get_conn", lambda: conn)
    monkeypatch.setattr(ar, "_release_conn", lambda c: None)
    monkeypatch.setattr(ar, "_utente_da_token", uid_da_token)
    app = flask.Flask(__name__)
    app.register_blueprint(ar.bp)
    return app.test_client()


def _cancella_a(client):
    return client.delete("/v1/auth/cancella-account", json={"password": PW, "user_id": 2},
                         headers={"Authorization": "Bearer " + TOK_A})


SEGNI_DI_A = ("SEGRETO-A", "a@example.com", "A@EXAMPLE.COM", TOK_A, TOK_A2, "10.0.0.1", "10.0.1.1", "10.0.2.1")


def _righe_con(foto, segno):
    return {t: [r for r in righe if segno in r] for t, righe in foto.items() if any(segno in r for r in righe)}


def test_pg_a_cancella_nessuna_riga_di_a_resta_b_intatto(pg, monkeypatch):
    conn = _nuovo_db(pg, SCHEMA)
    prima = _fotografia(conn)
    r = _cancella_a(_client_su(monkeypatch, conn))
    assert r.status_code == 200, r.get_json()
    dopo = _fotografia(conn)

    # nessun dato di A (testi, email, token, IP) in nessuna tabella
    for segno in SEGNI_DI_A:
        assert _righe_con(dopo, segno) == {}, segno
    cur = conn.cursor()
    # nessun riferimento all'id di A in nessuna tabella (revisore 19/12 notte: niente segnaposto)
    for t, q in (("log_domande", "user_id = '1'"), ("conversazioni", "user_id = '1'"),
                 ("esperimenti", "user_id = '1'"), ("quaderno_record", "chiave = '1'"),
                 ("stato_fenomeni", "chiave = '1'"), ("misure_banco", "chiave = '1'"),
                 ("verifiche_proprieta", "chiave = '1'"), ("menu", "proprietario = 'u:1'"),
                 ("trial_chat", "user_id = 1"), ("trial_uso", "user_id = '1'"), ("app_logs", "user_id = 1"),
                 ("funnel_eventi", "user_id = '1'"), ("ai_usage_log", "user_id = '1'"),
                 ("sessioni", "user_id = 1"), ("stripe_events", "user_id = '1'"), ("utenti", "id = 1")):
        cur.execute(f"SELECT count(*) FROM {t} WHERE {q}")
        assert cur.fetchone()[0] == 0, t
    cur.execute("SELECT count(*) FROM utenti WHERE password_h = 'DELETED' OR email LIKE '%%matter.deleted'")
    assert cur.fetchone()[0] == 0                    # nessun segnaposto
    # stripe_events: l'evento resta (idempotenza dei pagamenti), senza id utente
    cur.execute("SELECT event_type, user_id FROM stripe_events WHERE event_id = 'evt1'")
    assert cur.fetchall() == [("checkout", None)]
    # anonimizzate: le righe restano (conteggi), senza identificativi
    cur.execute("SELECT tipo, domanda, feedback_nota FROM log_domande WHERE user_id IS NULL ORDER BY tipo")
    assert cur.fetchall() == [("nodo", "Reazione di Maillard", None), ("risposta", None, None)]
    cur.execute("SELECT count(*) FROM funnel_eventi WHERE email IS NULL AND user_id IS NULL AND meta IS NULL")
    assert cur.fetchone()[0] == 2
    cur.execute("SELECT count(*) FROM ai_usage_log WHERE user_id IS NULL")
    assert cur.fetchone()[0] == 1
    # restano: dispositivo anonimo non collegabile, menu orfano
    cur.execute("SELECT count(*) FROM misure_salvate WHERE device_id = %s", (DEV_ANONIMO,))
    assert cur.fetchone()[0] == 1
    cur.execute("SELECT count(*) FROM menu WHERE id = 'orfano'")
    assert cur.fetchone()[0] == 1
    conn.rollback()

    # B intatto: ogni riga che contiene un segno di B è identica a prima, in ogni tabella
    for segno in ("DATO-B", "b@example.com", "B@EXAMPLE.COM", TOK_B, "10.0.0.2"):
        assert _righe_con(dopo, segno) == _righe_con(prima, segno), segno
    for t, segno in (("sessioni", TOK_B), ("stripe_events", "evt2"), ("utenti", "b@example.com")):
        assert [x for x in dopo[t] if segno in x] == [x for x in prima[t] if segno in x], (t, segno)
    # la sessione di A non vale più
    r2 = _cancella_a(_client_su(monkeypatch, conn))
    assert r2.status_code == 401
    conn.close()


def test_pg_tabelle_e_colonne_mancanti_in_produzione(pg, monkeypatch):
    """Come in produzione al 16/12: niente conversazioni né stripe_events, menu senza
    proprietario (prima di G1), log_domande senza user_id (prima di G2). Nessun errore."""
    schema = dict(SCHEMA)
    for t in ("conversazioni", "stripe_events", "profili", "quota_turni"):
        schema.pop(t)
    schema["menu"] = "id TEXT PRIMARY KEY, titolo TEXT, locale TEXT, note TEXT"
    schema["log_domande"] = ("id SERIAL PRIMARY KEY, ts TIMESTAMPTZ DEFAULT NOW(), tipo TEXT, domanda TEXT, "
                             "esito TEXT, feedback INTEGER, feedback_nota TEXT")
    schema["trial_chat"] = "id SERIAL PRIMARY KEY, ip TEXT, user_id INTEGER, ts TIMESTAMPTZ DEFAULT NOW(), device_id TEXT"

    conn = _nuovo_db(pg, schema)
    r = _cancella_a(_client_su(monkeypatch, conn))
    assert r.status_code == 200, r.get_json()
    dopo = _fotografia(conn)
    for segno in SEGNI_DI_A:
        assert _righe_con(dopo, segno) == {}, segno
    conn.close()


def test_pg_un_passo_fallisce_rollback_completo(pg, monkeypatch):
    """Guasto simulato alla cancellazione di quaderno_record (dopo log_domande e
    conversazioni): risposta 500 e database IDENTICO a prima, sessione di A ancora valida."""
    conn = _nuovo_db(pg, SCHEMA, trigger_errore="quaderno_record")
    prima = _fotografia(conn)
    r = _cancella_a(_client_su(monkeypatch, conn))
    assert r.status_code == 500
    assert "guasto simulato" not in str(r.get_json())
    assert _fotografia(conn) == prima
    conn.close()


def test_pg_vincolo_non_gestito_verso_utenti_annulla_tutto(pg, monkeypatch):
    """Una tabella con un vincolo verso utenti(id) che il codice non conosce: invece di
    lasciare un riferimento appeso (o cancellare a cascata senza saperlo) si annulla tutto
    PRIMA di toccare qualsiasi riga: 500 e database identico."""
    schema = dict(SCHEMA)
    schema["fatture_prova"] = "id SERIAL PRIMARY KEY, user_id INTEGER REFERENCES utenti(id) ON DELETE CASCADE, importo INTEGER"
    conn = _nuovo_db(pg, schema)
    cur = conn.cursor()
    cur.execute("INSERT INTO fatture_prova (user_id, importo) VALUES (1, 10)")
    conn.commit()
    prima = _fotografia(conn)
    r = _cancella_a(_client_su(monkeypatch, conn))
    assert r.status_code == 500
    assert "fatture_prova" not in str(r.get_json())      # il nome resta nel log del server
    assert _fotografia(conn) == prima
    conn.close()


def test_pg_email_di_nuovo_libera_dopo_la_cancellazione(pg, monkeypatch):
    conn = _nuovo_db(pg, SCHEMA)
    assert _cancella_a(_client_su(monkeypatch, conn)).status_code == 200
    cur = conn.cursor()
    cur.execute("INSERT INTO utenti (email, password_h) VALUES ('a@example.com', 'x') RETURNING id")
    assert cur.fetchone()[0] != 1                     # SERIAL: l'id di A non viene riusato
    conn.rollback()
    conn.close()


COPIA_QUADERNO = "_backup_mig_quaderno_record_20261201_120000"


def test_pg_quaderno_migrato_per_token_e_copie_del_quaderno(pg, monkeypatch):
    """Confronto con i vincoli reali (19/12). /admin/migra-quaderno copia misure_salvate,
    ricette_salvate e chat_salvate in quaderno_record con chiave_tipo='device' e chiave =
    device_id COSÌ COM'È: se quel device_id era il token di sessione (ripiego
    `matter_device_id || matter_token`), la copia nel quaderno resta dopo la cancellazione
    anche se l'originale viene cancellato. La stessa migrazione salva una copia intera di
    quaderno_record in _backup_mig_quaderno_record_<data>_<ora>: anche lì restano le righe
    di A. Dopo la correzione: nessuna riga di A in nessuna delle due, B e il dispositivo
    anonimo intatti."""
    conn = _nuovo_db(pg, SCHEMA)
    cur = conn.cursor()
    righe = []
    for uid, segno, tok in ((1, "SEGRETO-A", TOK_A), (2, "DATO-B", TOK_B)):
        righe.append((f"qr-mig-mis-{uid}", "device", tok, f"misura migrata {segno}", f"nota {segno}"))
    righe.append(("qr-mig-mis-anon", "device", DEV_ANONIMO, "misura anonima", "anonimo"))
    cur.executemany("INSERT INTO quaderno_record (id, chiave_tipo, chiave, titolo, note_lab) "
                    "VALUES (%s, %s, %s, %s, %s)", righe)
    cur.execute(f'CREATE TABLE "{COPIA_QUADERNO}" AS SELECT * FROM quaderno_record')
    conn.commit()
    cur.execute(f'SELECT count(*) FROM "{COPIA_QUADERNO}"')
    assert cur.fetchone()[0] == 5          # q1 (user A), q2 (user B), 3 migrate (A, B, anonimo)
    conn.rollback()
    prima = _fotografia(conn)

    r = _cancella_a(_client_su(monkeypatch, conn))
    assert r.status_code == 200, r.get_json()
    dopo = _fotografia(conn)
    for segno in SEGNI_DI_A:
        assert _righe_con(dopo, segno) == {}, segno
    for t in ("quaderno_record", COPIA_QUADERNO):
        cur.execute(f"""SELECT id FROM "{t}" ORDER BY id""")
        assert [x[0] for x in cur.fetchall()] == ["q2", "qr-mig-mis-2", "qr-mig-mis-anon"], t
    conn.rollback()
    for segno in ("DATO-B", TOK_B, "anonimo"):
        assert _righe_con(dopo, segno) == _righe_con(prima, segno), segno
    conn.close()


# ═════════════════════ 3. Webhook Stripe arrivato DOPO la cancellazione ═════════════════════
# Revisore 19/12 notte, secondo giro: «un webhook tardivo potrebbe riscrivere user_id».
# Regola: il webhook riconosce l'utente SOLO dall'id di una riga `utenti` che esiste ADESSO
# (stessa transazione, con il lucchetto della riga). Se la riga non c'è (account cancellato,
# id inventato, id non numerico): l'evento si registra con user_id NULL (così non si elabora
# due volte), nessun piano cambia, nessun utente nasce, niente funnel con id/email, e nel log
# del server una riga senza dati personali. Gli id SERIAL non si riusano, quindi un id
# cancellato non può mai indicare un altro utente.

import json
import sys
import threading
import types

import oss
import routes.misc as misc

EVENTI_TARDIVI = {
    # checkout completato con i metadati che il nostro checkout mette (user_id) + email/utm
    "checkout": {"id": "evt_tardivo_checkout", "type": "checkout.session.completed",
                 "data": {"object": {"customer": "cus_A", "customer_email": "a@example.com",
                                     "client_reference_id": "1",
                                     "metadata": {"user_id": "1", "email": "a@example.com",
                                                  "utm_campaign": "lancio"}}}},
    "abbonamento_creato": {"id": "evt_tardivo_sub", "type": "customer.subscription.created",
                           "data": {"object": {"customer": "cus_A", "metadata": {"user_id": "1"}}}},
    "rinnovo": {"id": "evt_tardivo_rinnovo", "type": "invoice.paid",
                "data": {"object": {"customer": "cus_A", "customer_email": "a@example.com",
                                    "subscription_details": {"metadata": {"user_id": "1"}},
                                    "metadata": {"user_id": "1"}}}},
    "disdetta": {"id": "evt_tardivo_disdetta", "type": "customer.subscription.deleted",
                 "data": {"object": {"customer": "cus_A", "metadata": {"user_id": "1"}}}},
}


def _stripe_finto(monkeypatch):
    """Modulo `stripe` finto: la firma vale solo se è 'firma-valida' (nessuna rete, nessuna chiave)."""
    mod = types.ModuleType("stripe")

    class Webhook:
        @staticmethod
        def construct_event(payload, sig, secret):
            if sig != "firma-valida":
                raise ValueError("firma non valida")
            return json.loads(payload)

    mod.Webhook = Webhook
    monkeypatch.setitem(sys.modules, "stripe", mod)
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_finta")
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "whsec_finto")


def _webhook_su(monkeypatch, pg, nome_db):
    """Client del blueprint misc collegato al database di prova `nome_db`: ogni richiesta apre
    la SUA connessione (come il pool in produzione). Anche oss.funnel_write scrive lì."""
    psycopg2 = pg["psycopg2"]
    base = {k: pg[k] for k in ("host", "port", "user")}

    def nuova():
        return psycopg2.connect(dbname=nome_db, **base)

    def chiudi(c):
        try:
            c.close()
        except Exception:
            pass

    _stripe_finto(monkeypatch)
    monkeypatch.setattr(misc, "DATABASE_URL", "postgres://test-locale")
    monkeypatch.setattr(misc, "_get_conn", nuova)
    monkeypatch.setattr(misc, "_release_conn", chiudi)
    monkeypatch.setattr(oss, "_get_conn", nuova)
    monkeypatch.setattr(oss, "_release_conn", chiudi)
    app = flask.Flask(__name__)
    app.register_blueprint(misc.bp)
    return app.test_client()


def _manda(client, evento):
    return client.post("/v1/stripe/webhook", data=json.dumps(evento),
                       headers={"Stripe-Signature": "firma-valida", "Content-Type": "application/json"})


def _db_con_a_cancellato(pg, monkeypatch):
    conn = _nuovo_db(pg, SCHEMA)
    nome = f"t{pg['n']}"
    assert _cancella_a(_client_su(monkeypatch, conn)).status_code == 200
    return conn, nome


def _nessuna_associazione_ad_a(conn):
    cur = conn.cursor()
    cur.execute("SELECT count(*) FROM utenti WHERE id = 1 OR lower(email) = 'a@example.com'")
    assert cur.fetchone()[0] == 0, "utente A ricreato"
    cur.execute("SELECT count(*) FROM stripe_events WHERE user_id = '1'")
    assert cur.fetchone()[0] == 0, "stripe_events di nuovo associato ad A"
    cur.execute("SELECT count(*) FROM funnel_eventi WHERE user_id = '1' OR lower(email) = 'a@example.com'")
    assert cur.fetchone()[0] == 0, "funnel di nuovo associato ad A"
    conn.rollback()
    for segno in SEGNI_DI_A:
        assert _righe_con(_fotografia(conn), segno) == {}, segno


def test_pg_webhook_checkout_dopo_cancellazione_non_riassocia(pg, monkeypatch, capsys):
    """Checkout completato e abbonamento creato arrivano DOPO la cancellazione di A."""
    conn, nome = _db_con_a_cancellato(pg, monkeypatch)
    client = _webhook_su(monkeypatch, pg, nome)
    cur = conn.cursor()
    cur.execute("SELECT id, piano FROM utenti ORDER BY id")
    utenti_prima = cur.fetchall()
    conn.rollback()
    for chiave in ("checkout", "abbonamento_creato"):
        r = _manda(client, EVENTI_TARDIVI[chiave])
        assert r.status_code == 200, (chiave, r.get_json())   # 200: Stripe non riprova all'infinito
        corpo = r.get_data(as_text=True)
        assert "attivato_pro" not in corpo and "a@example.com" not in corpo, corpo
    _nessuna_associazione_ad_a(conn)
    cur = conn.cursor()
    # l'evento resta registrato (idempotenza), ma senza nessun utente
    cur.execute("SELECT event_id, user_id FROM stripe_events WHERE event_id LIKE 'evt_tardivo%%' ORDER BY 1")
    assert cur.fetchall() == [("evt_tardivo_checkout", None), ("evt_tardivo_sub", None)]
    cur.execute("SELECT id, piano FROM utenti ORDER BY id")
    assert cur.fetchall() == utenti_prima                    # B identico, nessuna riga nuova
    conn.rollback()
    # log del server: si vede che è successo, senza dati personali
    log = capsys.readouterr().out
    assert "evento per account inesistente" in log
    assert "a@example.com" not in log and "cus_A" not in log and "user_id" not in log
    conn.close()


def test_pg_webhook_rinnovo_e_disdetta_dopo_cancellazione_non_toccano_nulla(pg, monkeypatch):
    """Rinnovo e disdetta tardivi: il webhook non li elabora (tipi ignorati) → database identico."""
    conn, nome = _db_con_a_cancellato(pg, monkeypatch)
    client = _webhook_su(monkeypatch, pg, nome)
    prima = _fotografia(conn)
    for chiave in ("rinnovo", "disdetta"):
        r = _manda(client, EVENTI_TARDIVI[chiave])
        assert r.status_code == 200, (chiave, r.get_json())
    assert _fotografia(conn) == prima
    _nessuna_associazione_ad_a(conn)
    conn.close()


def test_pg_webhook_ripetuto_di_un_evento_gia_elaborato_resta_anonimo(pg, monkeypatch):
    """Stripe rimanda evt1 (elaborato quando A esisteva, poi anonimizzato): resta senza utente."""
    conn, nome = _db_con_a_cancellato(pg, monkeypatch)
    client = _webhook_su(monkeypatch, pg, nome)
    evento = dict(EVENTI_TARDIVI["checkout"], id="evt1")
    r = _manda(client, evento)
    assert r.status_code == 200 and r.get_json().get("gia_processato") == "evt1"
    cur = conn.cursor()
    cur.execute("SELECT user_id FROM stripe_events WHERE event_id = 'evt1'")
    assert cur.fetchall() == [(None,)]
    conn.rollback()
    _nessuna_associazione_ad_a(conn)
    conn.close()


def test_pg_webhook_con_id_non_numerico_non_crea_nulla(pg, monkeypatch):
    """metadata.user_id non numerico: prima era un 500 (Stripe riprova per giorni); ora
    si tratta come account inesistente."""
    conn, nome = _db_con_a_cancellato(pg, monkeypatch)
    client = _webhook_su(monkeypatch, pg, nome)
    evento = dict(EVENTI_TARDIVI["checkout"], id="evt_tardivo_strano")
    evento["data"] = {"object": {"metadata": {"user_id": "a@example.com"}}}
    r = _manda(client, evento)
    assert r.status_code == 200, r.get_json()
    cur = conn.cursor()
    cur.execute("SELECT user_id FROM stripe_events WHERE event_id = 'evt_tardivo_strano'")
    assert cur.fetchall() == [(None,)]
    conn.rollback()
    _nessuna_associazione_ad_a(conn)
    conn.close()


def test_pg_webhook_durante_la_cancellazione_aspetta_e_non_riassocia(pg, monkeypatch):
    """Corsa: la cancellazione ha già preso il lucchetto della riga di A (SELECT ... FOR UPDATE)
    e non ha ancora fatto commit quando arriva il checkout. Il webhook aspetta; dopo il commit
    la riga non c'è più → nessuna associazione."""
    from cancellazione_account import cancella_dati_account
    conn = _nuovo_db(pg, SCHEMA)
    nome = f"t{pg['n']}"
    client = _webhook_su(monkeypatch, pg, nome)
    cur = conn.cursor()
    cancella_dati_account(cur, 1)                  # transazione aperta, lucchetto su utenti(1)
    esito = {}
    t = threading.Thread(target=lambda: esito.update(r=_manda(client, EVENTI_TARDIVI["checkout"])))
    t.start()
    t.join(1.0)
    assert t.is_alive(), "il webhook doveva aspettare il lucchetto della cancellazione"
    conn.commit()
    t.join(10)
    assert not t.is_alive()
    assert esito["r"].status_code == 200, esito["r"].get_json()
    cur = conn.cursor()
    cur.execute("SELECT user_id FROM stripe_events WHERE event_id = 'evt_tardivo_checkout'")
    assert cur.fetchall() == [(None,)]
    conn.rollback()
    _nessuna_associazione_ad_a(conn)
    conn.close()


def test_pg_webhook_per_utente_esistente_funziona_ancora(pg, monkeypatch):
    """Controllo di non regressione: per B (esiste) il checkout attiva Pro come prima."""
    conn, nome = _db_con_a_cancellato(pg, monkeypatch)
    client = _webhook_su(monkeypatch, pg, nome)
    evento = {"id": "evt_b_checkout", "type": "checkout.session.completed",
              "data": {"object": {"metadata": {"user_id": "2"}}}}
    r = _manda(client, evento)
    assert r.status_code == 200 and r.get_json().get("attivato_pro") in ("2", 2), r.get_json()
    cur = conn.cursor()
    cur.execute("SELECT piano FROM utenti WHERE id = 2")
    assert cur.fetchone()[0] == "pro"
    cur.execute("SELECT user_id FROM stripe_events WHERE event_id = 'evt_b_checkout'")
    assert cur.fetchall() == [("2",)]
    cur.execute("SELECT count(*) FROM funnel_eventi WHERE evento = 'paid' AND user_id = '2'")
    assert cur.fetchone()[0] == 1
    conn.rollback()
    conn.close()


def test_webhook_firma_non_valida_rifiutata(monkeypatch):
    _stripe_finto(monkeypatch)
    app = flask.Flask(__name__)
    app.register_blueprint(misc.bp)
    r = app.test_client().post("/v1/stripe/webhook", data=json.dumps(EVENTI_TARDIVI["checkout"]),
                               headers={"Stripe-Signature": "falsa"})
    assert r.status_code == 400


def test_pg_webhook_tardivo_quando_stripe_events_non_esiste(pg, monkeypatch):
    """Come in produzione al 19/12: la tabella stripe_events NON esiste (nessuna colonna
    stripe_events.user_id nel catalogo; il webhook la crea solo al primo evento con Stripe
    attivo). La cancellazione la salta senza errori; un checkout tardivo per A crea la
    tabella e registra l'evento con user_id NULL: nessun utente, nessun piano, nessun funnel."""
    schema = dict(SCHEMA)
    schema.pop("stripe_events")
    conn = _nuovo_db(pg, schema)
    nome = f"t{pg['n']}"
    assert _cancella_a(_client_su(monkeypatch, conn)).status_code == 200
    client = _webhook_su(monkeypatch, pg, nome)
    r = _manda(client, EVENTI_TARDIVI["checkout"])
    assert r.status_code == 200 and r.get_json().get("account_inesistente") is True, r.get_json()
    cur = conn.cursor()
    cur.execute("SELECT event_id, user_id FROM stripe_events")
    assert cur.fetchall() == [("evt_tardivo_checkout", None)]
    conn.rollback()
    _nessuna_associazione_ad_a(conn)
    conn.close()
