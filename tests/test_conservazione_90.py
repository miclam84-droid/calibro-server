"""Conservazione 90 giorni (spec 22/12, BOZZA non ancora approvata): conservazione.py e
POST /cron/conservazione.

Due gruppi di test (come tests/test_cancella_account.py):
1. Connessioni finte (girano sempre): modo spento / assente / sconosciuto = nessuna scrittura
   (ogni execute intercettato), segreto solo nell'intestazione, GET 405, con_attesi senza
   attesi, «già in corso», database giù, ogni istruzione nomina solo le tabelle dell'elenco.
2. Postgres VERO locale e usa-e-getta (initdb in una cartella temporanea; saltati solo se
   PostgreSQL non c'è): righe appena prima / appena dopo il limite, anonimizzazione,
   idempotenza, tabelle escluse intatte, dry-run = modo spento, READ ONLY imposto da
   Postgres, con_attesi, tetto, lotti e tempo, errore a metà, tabelle/colonne mancanti,
   utenti mai verificati, ordine sessioni → utenti, log senza dati personali.
"""
import datetime
import glob
import json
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

import conservazione as cons
import routes.cron as rc

RADICE = pathlib.Path(__file__).resolve().parent.parent
SEGRETO = "segreto-di-prova-conservazione"


# ═════════════════════════════ 1. connessioni finte ═════════════════════════════

class CursoreFinto:
    def __init__(self, conn):
        self.conn = conn
        self._ultimo = ""
        self.rowcount = 0

    def execute(self, sql, params=None):
        self.conn.eseguite.append((sql, params))
        self._ultimo = sql
        self.rowcount = 0
        if sql.lstrip().upper().startswith(("DELETE", "UPDATE")):
            self.rowcount = self.conn.righe_per_lotto

    def fetchone(self):
        s = self._ultimo
        if "pg_try_advisory_lock" in s:
            return (self.conn.lucchetto_libero,)
        if "pg_advisory_unlock" in s:
            return (True,)
        if "date_trunc" in s:
            lim = datetime.datetime(2026, 9, 23, 22, 0, tzinfo=datetime.timezone.utc)
            return (lim, lim + datetime.timedelta(days=60), lim.replace(tzinfo=None), datetime.date(2026, 9, 24))
        if "count(*)" in s:
            return (self.conn.conteggio,)
        return None

    def fetchall(self):
        if "information_schema.columns" in self._ultimo:
            return [(p.tabella, c) for p in cons.PASSI for c in p.colonne] + [("sessioni", "user_id")]
        if "pg_constraint" in self._ultimo:
            return [("sessioni",)]
        return []

    def close(self):
        pass


class ConnFinta:
    def __init__(self, conteggio=3, lucchetto_libero=True):
        self.conteggio = conteggio
        self.lucchetto_libero = lucchetto_libero
        self.righe_per_lotto = 0
        self.eseguite = []
        self.commit_fatti = 0
        self.rollback_fatti = 0

    def cursor(self):
        return CursoreFinto(self)

    def commit(self):
        self.eseguite.append(("<COMMIT>", None))
        self.commit_fatti += 1

    def rollback(self):
        self.eseguite.append(("<ROLLBACK>", None))
        self.rollback_fatti += 1

    def close(self):
        pass


def _scritture(conn):
    return [s for s, _ in conn.eseguite
            if re.search(r"\b(DELETE|UPDATE|INSERT|CREATE|ALTER|DROP|TRUNCATE)\b", s, re.I)]


@pytest.fixture
def finto(monkeypatch):
    import config
    import db
    stato = {"conn": ConnFinta(), "prese": 0, "registro": []}

    def prendi():
        stato["prese"] += 1
        return stato["conn"]

    monkeypatch.setattr(config, "DATABASE_URL", "postgres://finto")
    monkeypatch.setattr(db, "_get_conn", prendi)
    monkeypatch.setattr(db, "_release_conn", lambda c: None)
    import oss
    monkeypatch.setattr(oss, "log_write", lambda *a, **k: stato["registro"].append(a))
    monkeypatch.setenv("ADMIN_SECRET", SEGRETO)
    monkeypatch.delenv("CONSERVAZIONE_MODO", raising=False)
    monkeypatch.delenv("CONSERVAZIONE_MAX_RIGHE", raising=False)
    app = flask.Flask(__name__)
    app.register_blueprint(rc.bp_cron)
    stato["client"] = app.test_client()
    return stato


def _post(finto, **kw):
    kw.setdefault("headers", {"X-Admin-Secret": SEGRETO})
    return finto["client"].post("/cron/conservazione", **kw)


@pytest.mark.parametrize("modo", [None, "", "spento", "SPENTO", " spento ", "automatic", "boh", "con-attesi"])
def test_modo_spento_assente_o_sconosciuto_nessuna_scrittura(finto, monkeypatch, modo):
    if modo is not None:
        monkeypatch.setenv("CONSERVAZIONE_MODO", modo)
    r = _post(finto)
    assert r.status_code == 200, r.get_json()
    corpo = r.get_json()
    assert corpo["modo"] == "spento"
    conn = finto["conn"]
    assert _scritture(conn) == [], "in modo spento nessuna scrittura"
    assert conn.commit_fatti == 0
    # ogni transazione comincia con SET TRANSACTION READ ONLY (Postgres rifiuta ogni scrittura)
    nuova = True
    for sql, _ in conn.eseguite:
        if sql in ("<COMMIT>", "<ROLLBACK>"):
            nuova = True
            continue
        if nuova:
            assert sql == "SET TRANSACTION READ ONLY", sql
            nuova = False
    # i conteggi ci sono: 19 passi, nessuno toccato
    assert [p["n"] for p in corpo["passi"]] == list(range(1, 20))
    assert all(p["toccate"] == 0 for p in corpo["passi"])
    assert corpo["riga_attesi"].startswith("1:3 2:3 3:3")
    assert finto["registro"] == [], "in modo spento nessuna riga in app_logs"
    if modo and modo.strip().lower() not in ("", "spento"):
        assert corpo.get("modo_sconosciuto") is True


def test_modo_automatico_scrive_solo_sulle_tabelle_dell_elenco(finto, monkeypatch):
    monkeypatch.setenv("CONSERVAZIONE_MODO", "automatico")
    finto["conn"].righe_per_lotto = 3
    r = _post(finto)
    assert r.status_code == 200, r.get_json()
    corpo = r.get_json()
    assert _scritture(finto["conn"]), "in automatico qualcosa si scrive"
    ammesse = set(cons.TABELLE) | {"information_schema.columns", "pg_constraint", "sessioni"}
    for sql, _ in finto["conn"].eseguite:
        for t in re.findall(r"\b(?:FROM|UPDATE|JOIN|INTO|TABLE)\s+([A-Za-z_][\w\.]*)", sql):
            assert t in ammesse, (t, sql)
    # il passo 9 (informazione) non si tocca mai
    assert not any("assistente_uso" in s and "!~" in s for s in _scritture(finto["conn"]))
    assert finto["registro"], "fuori dal modo spento una riga va in app_logs"
    assert corpo["toccate_totali"] == 3 * 18


def test_codice_senza_ddl():
    for f in ("conservazione.py",):
        testo = (RADICE / f).read_text()
        codice = "\n".join(r for r in testo.splitlines() if not r.lstrip().startswith("#"))
        assert not re.search(r"\b(CREATE|ALTER|DROP|TRUNCATE|INSERT)\b", codice, re.I)


@pytest.mark.parametrize("intestazioni,indirizzo", [
    ({}, "/cron/conservazione"),
    ({"X-Admin-Secret": "sbagliato"}, "/cron/conservazione"),
    ({"X-Admin-Secret": ""}, "/cron/conservazione"),
    ({}, f"/cron/conservazione?s={SEGRETO}"),
    ({"Authorization": f"Bearer {SEGRETO}"}, "/cron/conservazione"),
])
def test_segreto_assente_o_sbagliato_403_senza_conteggi(finto, intestazioni, indirizzo):
    r = finto["client"].post(indirizzo, headers=intestazioni)
    assert r.status_code == 403
    assert "passi" not in (r.get_json() or {})
    assert finto["prese"] == 0 and finto["conn"].eseguite == []


def test_admin_secret_vuoto_sul_server_403(finto, monkeypatch):
    monkeypatch.setenv("ADMIN_SECRET", "")
    r = finto["client"].post("/cron/conservazione", headers={"X-Admin-Secret": ""})
    assert r.status_code == 403
    assert finto["prese"] == 0


def test_get_405(finto):
    r = finto["client"].get("/cron/conservazione", headers={"X-Admin-Secret": SEGRETO})
    assert r.status_code == 405
    assert finto["prese"] == 0


@pytest.mark.parametrize("corpo", [None, {}, {"attesi": ""}, {"attesi": "niente"}, {"attesi": "1:0 1:5"}])
def test_con_attesi_senza_attesi_niente(finto, monkeypatch, corpo):
    monkeypatch.setenv("CONSERVAZIONE_MODO", "con_attesi")
    r = _post(finto, json=corpo) if corpo is not None else _post(finto)
    assert r.status_code == 400
    assert finto["prese"] == 0 and finto["conn"].eseguite == []


def test_gia_in_corso_409_e_niente(finto, monkeypatch):
    monkeypatch.setenv("CONSERVAZIONE_MODO", "automatico")
    finto["conn"].lucchetto_libero = False
    r = _post(finto)
    assert r.status_code == 409
    assert r.get_json()["esito"] == "gia_in_corso"
    assert not any("count(*)" in s for s, _ in finto["conn"].eseguite)
    assert _scritture(finto["conn"]) == []


def test_database_giu_503(finto, monkeypatch):
    import db

    def rotto():
        raise RuntimeError("Pool non disponibile: host=db.segreto password=xyz")

    monkeypatch.setattr(db, "_get_conn", rotto)
    r = _post(finto)
    assert r.status_code == 503
    assert "segreto" not in r.get_data(as_text=True)


def test_leggi_attesi_e_modi():
    assert cons.leggi_attesi("1:0 2:660 3:MANCA 19:4") == {1: 0, 2: 660, 3: None, 19: 4}
    assert cons.leggi_attesi("") is None and cons.leggi_attesi(None) is None
    assert cons.leggi_modo(None) == ("spento", False)
    assert cons.leggi_modo("automatico") == ("automatico", False)
    assert cons.leggi_modo("AUTO") == ("spento", True)
    assert cons.leggi_tetto(None) == 5000 and cons.leggi_tetto("-3") == 5000 and cons.leggi_tetto("50") == 50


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
    cartella = tempfile.mkdtemp(prefix="pg-conservazione-")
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


# Colonne come le crea il codice (auth.py, ai.py, routes/chat.py, utils.py, routes/api.py, quota.py,
# oss.py, routes/auth_routes.py, routes/cifra.py, routes/genera_file.py) + G2 + B1 (bloccato_il).
SCHEMA = {
    "utenti": "id SERIAL PRIMARY KEY, ts TIMESTAMPTZ DEFAULT NOW(), email TEXT UNIQUE NOT NULL, "
              "password_h TEXT NOT NULL, piano TEXT DEFAULT 'free', attivo BOOLEAN DEFAULT TRUE, "
              "bloccato_il TIMESTAMPTZ NULL",
    "sessioni": "token TEXT PRIMARY KEY, user_id INTEGER REFERENCES utenti(id), ts TIMESTAMPTZ DEFAULT NOW(), "
                "scade TIMESTAMPTZ DEFAULT NOW() + INTERVAL '30 days'",
    "log_domande": "id SERIAL PRIMARY KEY, ts TIMESTAMPTZ DEFAULT NOW(), tipo TEXT, domanda TEXT, "
                   "fenomeni_trovati TEXT, esito TEXT, modello TEXT, feedback INTEGER, feedback_nota TEXT, "
                   "user_id TEXT",
    "funnel_eventi": "id SERIAL PRIMARY KEY, ts TIMESTAMPTZ DEFAULT NOW(), evento TEXT NOT NULL, user_id TEXT, "
                     "email TEXT, meta JSONB, utm_source TEXT, utm_medium TEXT, utm_campaign TEXT, utm_content TEXT",
    "trial_chat": "id SERIAL PRIMARY KEY, ip TEXT, user_id INTEGER, ts TIMESTAMPTZ DEFAULT NOW(), device_id TEXT",
    "trial_uso": "id SERIAL PRIMARY KEY, user_id TEXT, ip TEXT, tipo TEXT, ts TIMESTAMPTZ DEFAULT NOW()",
    "gen_cap": "device_id TEXT, giorno DATE DEFAULT CURRENT_DATE, n INTEGER DEFAULT 0, PRIMARY KEY (device_id, giorno)",
    "assistente_uso": "account TEXT, giorno TEXT, token_usati INT DEFAULT 0, PRIMARY KEY(account, giorno)",
    "quota_account": "account TEXT, giorno DATE, messaggi_usati INT DEFAULT 0, PRIMARY KEY(account, giorno)",
    "quota_turni": "turn_id TEXT PRIMARY KEY, account TEXT, giorno DATE, stato TEXT DEFAULT 'prenotato'",
    "app_logs": "id SERIAL PRIMARY KEY, ts TIMESTAMPTZ DEFAULT NOW(), level VARCHAR(10), endpoint VARCHAR(200), "
                "user_id INTEGER, message TEXT, stack_trace TEXT, duration_ms INTEGER",
    "verifica_email": "token TEXT PRIMARY KEY, email TEXT NOT NULL, ts TIMESTAMPTZ DEFAULT NOW()",
    "reset_token": "token TEXT PRIMARY KEY, email TEXT NOT NULL, ts TIMESTAMPTZ DEFAULT NOW()",
    "sso_tokens": "token TEXT PRIMARY KEY, email TEXT NOT NULL, created_at TIMESTAMP DEFAULT NOW()",
    "jobs_ricette": "job_id TEXT PRIMARY KEY, stato TEXT, risultato JSONB, creato_il TIMESTAMP DEFAULT NOW()",
    "file_temporanei": "id TEXT PRIMARY KEY, nome TEXT, mime TEXT, dati BYTEA, creato_il TIMESTAMPTZ DEFAULT now()",
    # ── tabelle che la regola NON tocca (spec §3) ──
    "conversazioni": "id TEXT PRIMARY KEY, user_id TEXT NOT NULL, titolo TEXT, messaggi JSONB NOT NULL DEFAULT '[]', "
                     "creato_il TIMESTAMPTZ DEFAULT NOW(), aggiornato_il TIMESTAMPTZ DEFAULT NOW()",
    "chat_salvate": "id SERIAL PRIMARY KEY, device_id TEXT, titolo TEXT, creato_il TIMESTAMP DEFAULT NOW()",
    "quaderno_record": "id TEXT PRIMARY KEY, chiave_tipo TEXT, chiave TEXT, titolo TEXT, ts TIMESTAMPTZ",
    "menu": "id TEXT PRIMARY KEY, titolo TEXT, proprietario TEXT, creato_il TIMESTAMPTZ",
    "stripe_events": "event_id TEXT PRIMARY KEY, event_type TEXT, user_id TEXT, ts TIMESTAMPTZ",
    "ai_usage_log": "id BIGSERIAL PRIMARY KEY, ts TIMESTAMPTZ DEFAULT NOW(), user_id TEXT, provider TEXT",
    "nodes": "id TEXT PRIMARY KEY, nome TEXT, ts TIMESTAMPTZ",
}
ESCLUSE = ("conversazioni", "chat_salvate", "quaderno_record", "menu", "stripe_events", "ai_usage_log", "nodes")

# Valori riconoscibili: non devono mai comparire nella risposta né nei log.
SEGNI = ("@example.com", "tok-", "VECCHIO", "NUOVO", "dev-", "10.0.")


def _limiti(conn):
    cur = conn.cursor()
    cur.execute(cons._SQL_LIMITI)
    lim, lim30, lim_utc, lim_g = cur.fetchone()
    conn.rollback()
    return {"lim": lim, "lim30": lim30, "lim_utc": lim_utc, "lim_g": lim_g}


def _popola(cur, schema, L):
    """Per ogni passo una riga appena prima del limite (VECCHIO, da toccare) e una appena dopo
    (NUOVO, intatta). Le tabelle escluse hanno righe vecchissime: non si toccano."""
    s1 = datetime.timedelta(seconds=1)
    d1 = datetime.timedelta(days=1)
    V, N = L["lim"] - s1, L["lim"] + s1
    VU, NU = L["lim_utc"] - s1, L["lim_utc"] + s1
    VG, NG = L["lim_g"] - d1, L["lim_g"]
    V30, N30 = L["lim30"] - s1, L["lim30"] + s1
    MOLTO = L["lim"] - datetime.timedelta(days=400)

    def x(t, sql, p=None):
        if t in schema:
            cur.execute(sql, p)

    if "user_id" in schema.get("log_domande", ""):
        for segno, ts in (("VECCHIO", V), ("NUOVO", N)):
            x("log_domande", "INSERT INTO log_domande (ts, tipo, domanda, fenomeni_trovati, esito, modello, feedback, "
              "feedback_nota, user_id) VALUES "
              "(%(ts)s, 'supporto', %(s)s || '-supporto', NULL, 'ok', NULL, NULL, NULL, '1'), "
              "(%(ts)s, 'risposta', %(s)s || '-domanda', 'maillard', 'ok', 'm1', 1, %(s)s || '-nota', '1'), "
              "(%(ts)s, 'fallback', %(s)s || '-fallback', NULL, 'vuoto', 'm1', NULL, NULL, NULL), "
              "(%(ts)s, NULL, %(s)s || '-senzatipo', NULL, 'ok', NULL, NULL, NULL, NULL), "
              "(%(ts)s, 'nodo', 'Reazione di Maillard', NULL, 'ok', NULL, -1, %(s)s || '-nota-nodo', '1'), "
              "(%(ts)s, 'calcolo', 'Calcolatore idratazione', NULL, 'ok', NULL, NULL, NULL, '2')",
              {"ts": ts, "s": segno})
        # riga vecchia già anonimizzata: nessun passo la conta
        x("log_domande", "INSERT INTO log_domande (ts, tipo, domanda, esito) VALUES (%s, 'risposta', NULL, 'ok')", (V,))
    else:
        for segno, ts in (("VECCHIO", V), ("NUOVO", N)):
            x("log_domande", "INSERT INTO log_domande (ts, tipo, domanda, esito) VALUES "
              "(%(ts)s, 'supporto', %(s)s, 'ok'), (%(ts)s, 'risposta', %(s)s, 'ok')", {"ts": ts, "s": segno})
    for segno, ts in (("VECCHIO", V), ("NUOVO", N)):
        x("funnel_eventi", "INSERT INTO funnel_eventi (ts, evento, user_id, email, meta, utm_source, utm_medium, "
          "utm_campaign, utm_content) VALUES (%s, 'signup', '1', %s, %s, 'ig', 'social', 'lancio', 'post1')",
          (ts, f"{segno.lower()}@example.com", json.dumps({"x": segno})))
        x("trial_chat", "INSERT INTO trial_chat (ts, ip, user_id, device_id) VALUES (%s, %s, 1, %s)",
          (ts, f"10.0.0.{segno}", f"dev-{segno}"))
        x("trial_uso", "INSERT INTO trial_uso (ts, user_id, ip, tipo) VALUES (%s, '1', %s, 'chat')",
          (ts, f"10.0.1.{segno}"))
        x("verifica_email", "INSERT INTO verifica_email (token, email, ts) VALUES (%s, %s, %s)",
          (f"tok-ver-{segno}", f"v-{segno.lower()}@example.com", ts))
        x("reset_token", "INSERT INTO reset_token (token, email, ts) VALUES (%s, %s, %s)",
          (f"tok-res-{segno}", f"r-{segno.lower()}@example.com", ts))
        x("file_temporanei", "INSERT INTO file_temporanei (id, nome, creato_il) VALUES (%s, %s, %s)",
          (f"f-{segno}", segno, ts))
    for segno, g in (("VECCHIO", VG), ("NUOVO", NG)):
        x("gen_cap", "INSERT INTO gen_cap (device_id, giorno, n) VALUES (%s, %s, 3)", (f"dev-{segno}", g))
        x("assistente_uso", "INSERT INTO assistente_uso (account, giorno, token_usati) VALUES (%s, %s, 9)",
          (f"dev-{segno}", g.strftime("%Y-%m-%d")))
        x("quota_account", "INSERT INTO quota_account (account, giorno, messaggi_usati) VALUES (%s, %s, 2)",
          (f"dev-{segno}", g))
        x("quota_turni", "INSERT INTO quota_turni (turn_id, account, giorno) VALUES (%s, %s, %s)",
          (f"turno-{segno}", f"dev-{segno}", g))
    # assistente_uso con giorno strano: mai toccato (passo 9)
    x("assistente_uso", "INSERT INTO assistente_uso (account, giorno, token_usati) VALUES ('dev-strano', '19/12/2020', 1)")
    for segno, ts in (("VECCHIO", VU), ("NUOVO", NU)):
        x("sso_tokens", "INSERT INTO sso_tokens (token, email, created_at) VALUES (%s, %s, %s)",
          (f"tok-sso-{segno}", f"s-{segno.lower()}@example.com", ts))
        x("jobs_ricette", "INSERT INTO jobs_ricette (job_id, stato, creato_il) VALUES (%s, 'fatto', %s)",
          (f"job-{segno}", ts))
    for segno, ts in (("VECCHIO", V30), ("NUOVO", N30)):
        x("app_logs", "INSERT INTO app_logs (ts, level, endpoint, user_id, message) VALUES (%s, 'ERROR', '/x', 1, %s)",
          (ts, f"errore {segno}"))
    # utenti
    if "utenti" in schema:
        blocco = "bloccato_il" in schema["utenti"]
        righe = [  # email, attivo, password_h, ts, bloccato
            ("mai-vecchio@example.com", False, "h", V, False),              # 17: CANCELLA
            ("mai-vecchio-sess@example.com", False, "h", V, False),         # 13 poi 17: CANCELLA
            ("bloccato@example.com", False, "h", V, True),                  # resta (B1)
            ("deleted@example.com", False, "DELETED", V, False),            # resta (segnaposto)
            ("mai-recente@example.com", False, "h", N, False),              # resta (recente)
            ("mai-vecchio-valida@example.com", False, "h", V, False),       # resta (sessione valida)
            ("attivo@example.com", True, "h", MOLTO, False),                # resta (attivo)
        ]
        for email, attivo, ph, ts, bl in righe:
            if blocco:
                cur.execute("INSERT INTO utenti (email, attivo, password_h, ts, bloccato_il) VALUES (%s,%s,%s,%s,%s)",
                            (email, attivo, ph, ts, MOLTO if bl else None))
            elif not bl:
                cur.execute("INSERT INTO utenti (email, attivo, password_h, ts) VALUES (%s,%s,%s,%s)",
                            (email, attivo, ph, ts))

        def uid(email):
            cur.execute("SELECT id FROM utenti WHERE email = %s", (email,))
            return cur.fetchone()[0]

        x("sessioni", "INSERT INTO sessioni (token, user_id, ts, scade) VALUES "
          "('tok-mai-vecchio-sess', %s, %s, %s), ('tok-valida', %s, %s, NOW() + INTERVAL '1 day'), "
          "('tok-attivo-vecchia', %s, %s, %s), ('tok-attivo-recente', %s, %s, %s)",
          (uid("mai-vecchio-sess@example.com"), MOLTO, L["lim"] - datetime.timedelta(days=10),
           uid("mai-vecchio-valida@example.com"), V,
           uid("attivo@example.com"), MOLTO, V,
           uid("attivo@example.com"), MOLTO, N))
    # tabelle escluse: righe vecchissime con dati personali (si tengono, spec §3)
    x("conversazioni", "INSERT INTO conversazioni (id, user_id, titolo, creato_il, aggiornato_il) "
      "VALUES ('c1', '1', 'chat VECCHIO', %s, %s)", (MOLTO, MOLTO))
    x("chat_salvate", "INSERT INTO chat_salvate (device_id, titolo, creato_il) VALUES ('dev-x', 'VECCHIO', %s)",
      (L["lim_utc"] - datetime.timedelta(days=400),))
    x("quaderno_record", "INSERT INTO quaderno_record VALUES ('q1', 'user', '1', 'VECCHIO', %s)", (MOLTO,))
    x("menu", "INSERT INTO menu VALUES ('m1', 'carta VECCHIO', 'u:1', %s)", (MOLTO,))
    x("stripe_events", "INSERT INTO stripe_events VALUES ('evt1', 'checkout', '1', %s)", (MOLTO,))
    x("ai_usage_log", "INSERT INTO ai_usage_log (ts, user_id, provider) VALUES (%s, NULL, 'anthropic')", (MOLTO,))
    x("nodes", "INSERT INTO nodes VALUES ('n1', 'Maillard', %s)", (MOLTO,))


def _nuovo_db(pg, schema=SCHEMA, popola=True, extra_sql=()):
    psycopg2 = pg["psycopg2"]
    pg["n"] += 1
    nome = f"c{pg['n']}"
    base = {k: pg[k] for k in ("host", "port", "user")}
    adm = psycopg2.connect(dbname="postgres", **base)
    adm.autocommit = True
    adm.cursor().execute(f"CREATE DATABASE {nome}")
    adm.close()
    conn = psycopg2.connect(dbname=nome, **base)
    limiti = _limiti(conn)
    cur = conn.cursor()
    for t, colonne in schema.items():
        cur.execute(f"CREATE TABLE {t} ({colonne})")
    if popola:
        _popola(cur, schema, limiti)
    for s in extra_sql:
        cur.execute(s)
    conn.commit()
    pg["ultimo"] = (nome, base)
    return conn


def _impronte(conn, tabelle=None):
    cur = conn.cursor()
    cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='public' ORDER BY 1")
    out = {}
    for (t,) in cur.fetchall():
        if tabelle is None or t in tabelle:
            cur.execute(f"SELECT count(*), md5(coalesce(string_agg(x::text, '|' ORDER BY x::text), '')) FROM {t} x")
            out[t] = cur.fetchone()
    conn.rollback()
    return out


def _uno(conn, sql, p=None):
    cur = conn.cursor()
    cur.execute(sql, p)
    r = cur.fetchall()
    conn.rollback()
    return r


def _passo(report, n):
    return next(p for p in report["passi"] if p["n"] == n)


def _dryrun(conn):
    sql = (RADICE / "sql" / "CONSERVAZIONE_90_DRYRUN_sola_lettura.sql").read_text()
    cur = conn.cursor()
    cur.execute("SET TRANSACTION READ ONLY")
    cur.execute(sql)
    righe = cur.fetchall()
    conn.rollback()
    return {r[0]: r for r in righe}


def test_righe_vecchie_toccate_nuove_intatte(pg):
    conn = _nuovo_db(pg)
    rep = cons.esegui_giro(conn, modo="automatico")
    assert not cons.da_segnalare(rep), rep
    assert all(p["stato"] == "ok" for p in rep["passi"]), rep
    # 1) supporto vecchio cancellato, nuovo intatto
    assert _uno(conn, "SELECT domanda FROM log_domande WHERE tipo='supporto' ORDER BY 1") == [("NUOVO-supporto",)]
    # 2) chat vecchia anonimizzata: restano ts, tipo, esito, fenomeni, modello, voto
    vecchie = _uno(conn, "SELECT tipo, domanda, feedback_nota, user_id, esito, fenomeni_trovati, modello, feedback "
                         "FROM log_domande WHERE ts < %s AND tipo IS DISTINCT FROM 'nodo' "
                         "AND tipo IS DISTINCT FROM 'calcolo' ORDER BY 1 NULLS FIRST, 5", (_limiti(conn)["lim"],))
    assert vecchie == [(None, None, None, None, "ok", None, None, None),
                       ("fallback", None, None, None, "vuoto", None, "m1", None),
                       ("risposta", None, None, None, "ok", None, None, None),
                       ("risposta", None, None, None, "ok", "maillard", "m1", 1)]
    assert _uno(conn, "SELECT count(*) FROM log_domande WHERE domanda LIKE 'NUOVO-%%' "
                      "AND tipo IS DISTINCT FROM 'supporto'") == [(3,)]
    assert _uno(conn, "SELECT count(*) FROM log_domande WHERE feedback_nota = 'NUOVO-nota'") == [(1,)]
    # 3) nodo/calcolo: la domanda (nome dal catalogo) resta, nota e utente no
    assert _uno(conn, "SELECT domanda, feedback_nota, user_id, feedback FROM log_domande "
                      "WHERE tipo='nodo' AND ts < %s", (_limiti(conn)["lim"],)) == [("Reazione di Maillard", None, None, -1)]
    assert _uno(conn, "SELECT feedback_nota FROM log_domande WHERE tipo='nodo' AND ts > %s",
                (_limiti(conn)["lim"],)) == [("NUOVO-nota-nodo",)]
    # 4) funnel: restano evento, data, utm
    assert _uno(conn, "SELECT evento, email, user_id, meta, utm_source, utm_medium, utm_campaign, utm_content "
                      "FROM funnel_eventi ORDER BY ts") == [
        ("signup", None, None, None, "ig", "social", "lancio", "post1"),
        ("signup", "nuovo@example.com", "1", {"x": "NUOVO"}, "ig", "social", "lancio", "post1")]
    # 5-19) CANCELLA: resta solo la riga NUOVO (DATE, testo AAAA-MM-GG, TIMESTAMP senza fuso compresi)
    attese = {
        "SELECT device_id FROM trial_chat": [("dev-NUOVO",)],
        "SELECT ip FROM trial_uso": [("10.0.1.NUOVO",)],
        "SELECT device_id FROM gen_cap": [("dev-NUOVO",)],
        "SELECT account FROM assistente_uso ORDER BY 1": [("dev-NUOVO",), ("dev-strano",)],
        "SELECT account FROM quota_account": [("dev-NUOVO",)],
        "SELECT turn_id FROM quota_turni": [("turno-NUOVO",)],
        "SELECT message FROM app_logs": [("errore NUOVO",)],
        "SELECT token FROM verifica_email": [("tok-ver-NUOVO",)],
        "SELECT token FROM reset_token": [("tok-res-NUOVO",)],
        "SELECT token FROM sso_tokens": [("tok-sso-NUOVO",)],
        "SELECT job_id FROM jobs_ricette": [("job-NUOVO",)],
        "SELECT id FROM file_temporanei": [("f-NUOVO",)],
        "SELECT token FROM sessioni ORDER BY 1": [("tok-attivo-recente",), ("tok-valida",)],
    }
    for sql, atteso in attese.items():
        assert _uno(conn, sql) == atteso, sql
    conn.close()


def test_utenti_mai_verificati_e_ordine_sessioni(pg):
    conn = _nuovo_db(pg)
    prima = _dryrun(conn)
    assert prima[17][5] == 2 and prima[13][5] == 2
    rep = cons.esegui_giro(conn, modo="automatico")
    assert _passo(rep, 13)["toccate"] == 2 and _passo(rep, 17)["toccate"] == 2
    # numeri uguali al dry-run
    for n in range(1, 20):
        assert _passo(rep, n)["da_toccare_prima"] == prima[n][5], n
    assert sorted(r[0] for r in _uno(conn, "SELECT email FROM utenti")) == sorted([
        "bloccato@example.com", "deleted@example.com", "mai-recente@example.com",
        "mai-vecchio-valida@example.com", "attivo@example.com"])
    conn.close()


def test_vincolo_sconosciuto_verso_utenti_salta_il_passo_17(pg):
    conn = _nuovo_db(pg, extra_sql=["CREATE TABLE estranea (id SERIAL, uid INTEGER REFERENCES utenti(id))"])
    prima = _impronte(conn, {"utenti"})
    rep = cons.esegui_giro(conn, modo="automatico")
    p17 = _passo(rep, 17)
    assert p17["stato"] == "saltato" and p17["motivo"] == "vincoli_verso_utenti" and p17["toccate"] == 0
    assert _impronte(conn, {"utenti"}) == prima
    assert cons.da_segnalare(rep)
    assert _passo(rep, 13)["stato"] == "ok"
    conn.close()


def test_idempotenza_secondo_giro_zero(pg):
    conn = _nuovo_db(pg)
    cons.esegui_giro(conn, modo="automatico")
    dopo1 = _impronte(conn)
    rep2 = cons.esegui_giro(conn, modo="automatico")
    assert all(p["toccate"] == 0 for p in rep2["passi"]), rep2
    assert all((p["da_toccare_prima"] or 0) == 0 for p in rep2["passi"])
    assert _impronte(conn) == dopo1
    conn.close()


def test_tabelle_escluse_e_utenti_protetti_intatti(pg):
    conn = _nuovo_db(pg)
    prima = _impronte(conn, set(ESCLUSE))
    protetti = ("SELECT u::text FROM utenti u WHERE email IN ('bloccato@example.com', 'deleted@example.com', "
                "'mai-recente@example.com', 'mai-vecchio-valida@example.com', 'attivo@example.com') ORDER BY 1")
    utenti_prima = _uno(conn, protetti)
    cons.esegui_giro(conn, modo="automatico")
    assert _impronte(conn, set(ESCLUSE)) == prima
    assert _uno(conn, protetti) == utenti_prima
    assert len(utenti_prima) == 5
    conn.close()


def test_dryrun_uguale_al_modo_spento_e_zero_dopo(pg):
    conn = _nuovo_db(pg)
    dr = _dryrun(conn)
    assert dr[0][4] == 0, "nessun passo MANCA nel dry-run"
    prima = _impronte(conn)
    rep = cons.esegui_giro(conn, modo="spento")
    assert _impronte(conn) == prima, "modo spento: database identico"
    for n in range(1, 20):
        p = _passo(rep, n)
        assert (p["righe_totali_prima"], p["da_toccare_prima"]) == (dr[n][4], dr[n][5]), n
        assert p["toccate"] == 0
    assert rep["riga_attesi"] == dr[99][6]
    cons.esegui_giro(conn, modo="automatico")
    dopo = _dryrun(conn)
    assert all(dopo[n][5] == 0 for n in range(1, 20)), {n: dopo[n][5] for n in range(1, 20)}
    conn.close()


def test_modo_spento_read_only_imposto_da_postgres(pg, monkeypatch):
    """Anche se per un errore di codice partisse un DELETE in modo spento, Postgres lo rifiuta."""
    conn = _nuovo_db(pg)
    prima = _impronte(conn)
    vero = cons._conta

    def conta_con_sbaglio(cur, sql, params):
        if "FROM trial_chat" in sql:
            cur.execute("DELETE FROM trial_chat")
        return vero(cur, sql, params)

    monkeypatch.setattr(cons, "_conta", conta_con_sbaglio)
    rep = cons.esegui_giro(conn, modo="spento")
    p5 = _passo(rep, 5)
    assert p5["stato"] == "errore" and p5["errore"] == "ReadOnlySqlTransaction"
    assert _impronte(conn) == prima
    conn.close()


def test_rotta_spento_su_postgres_vero(pg, monkeypatch, capsys):
    import config
    import db
    import oss
    conn = _nuovo_db(pg)
    dr = _dryrun(conn)
    prima = _impronte(conn)
    registro = []
    monkeypatch.setattr(config, "DATABASE_URL", "postgres://locale")
    monkeypatch.setattr(db, "_get_conn", lambda: conn)
    monkeypatch.setattr(db, "_release_conn", lambda c: None)
    monkeypatch.setattr(oss, "log_write", lambda *a, **k: registro.append(a))
    monkeypatch.setenv("ADMIN_SECRET", SEGRETO)
    monkeypatch.delenv("CONSERVAZIONE_MODO", raising=False)
    app = flask.Flask(__name__)
    app.register_blueprint(rc.bp_cron)
    r = app.test_client().post("/cron/conservazione", headers={"X-Admin-Secret": SEGRETO})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["riga_attesi"] == dr[99][6]
    assert _impronte(conn) == prima and registro == []
    uscita = capsys.readouterr().out
    assert "MATTER_CONSERVAZIONE {" in uscita
    for segno in SEGNI:
        assert segno not in r.get_data(as_text=True) and segno not in uscita, segno
    conn.close()


def test_log_senza_dati_personali_in_automatico(pg, monkeypatch, capsys):
    import config
    import db
    import oss
    conn = _nuovo_db(pg)
    registro = []
    monkeypatch.setattr(config, "DATABASE_URL", "postgres://locale")
    monkeypatch.setattr(db, "_get_conn", lambda: conn)
    monkeypatch.setattr(db, "_release_conn", lambda c: None)
    monkeypatch.setattr(oss, "log_write", lambda *a, **k: registro.append(a))
    monkeypatch.setenv("ADMIN_SECRET", SEGRETO)
    monkeypatch.setenv("CONSERVAZIONE_MODO", "automatico")
    app = flask.Flask(__name__)
    app.register_blueprint(rc.bp_cron)
    r = app.test_client().post("/cron/conservazione", headers={"X-Admin-Secret": SEGRETO})
    assert r.status_code == 200, r.get_json()
    assert len(registro) == 1
    livello, endpoint, uid, messaggio = registro[0][:4]
    assert (livello, endpoint, uid) == ("INFO", "/cron/conservazione", None)
    uscita = capsys.readouterr().out
    for testo in (r.get_data(as_text=True), uscita, messaggio):
        for segno in SEGNI:
            assert segno not in testo, segno
    conn.close()


def test_con_attesi(pg):
    conn = _nuovo_db(pg)
    dr = _dryrun(conn)
    attesi = cons.leggi_attesi(dr[99][6])
    attesi[5] = 0            # passo 5: attesi più bassi del conteggio → saltato
    del attesi[6]            # passo 6: assente → saltato (prudenza)
    rep = cons.esegui_giro(conn, modo="con_attesi", attesi=attesi)
    assert _passo(rep, 5)["stato"] == "saltato_attesi" and _passo(rep, 5)["toccate"] == 0
    assert _passo(rep, 6)["stato"] == "saltato_attesi"
    assert _passo(rep, 14)["stato"] == "ok" and _passo(rep, 14)["toccate"] == 1
    assert _uno(conn, "SELECT count(*) FROM trial_chat") == [(2,)]
    assert _uno(conn, "SELECT count(*) FROM verifica_email") == [(1,)]
    conn.close()


def test_tetto_per_passo_e_per_chiamata(pg):
    conn = _nuovo_db(pg)
    prima = _impronte(conn, {"log_domande"})
    rep = cons.esegui_giro(conn, modo="automatico", tetto=2)
    p2 = _passo(rep, 2)            # 4 righe da anonimizzare > tetto 2
    assert p2["stato"] == "sopra_tetto" and p2["motivo"] == "passo" and p2["toccate"] == 0
    assert cons.da_segnalare(rep)
    assert rep["toccate_totali"] <= 2
    assert any(p["stato"] == "sopra_tetto" and p.get("motivo") == "chiamata" for p in rep["passi"])
    # passo 1 (1 riga) fatto; passo 2 (4) sopra il tetto del passo; passo 3 (2) non ci sta più nel
    # tetto della chiamata (resta 1); passo 4 (1) fatto; poi il tetto della chiamata è finito.
    assert _passo(rep, 1)["toccate"] == 1 and _passo(rep, 4)["toccate"] == 1
    p3 = _passo(rep, 3)
    assert (p3["stato"], p3["motivo"], p3["toccate"]) == ("sopra_tetto", "chiamata", 0)
    assert rep["toccate_totali"] == 2
    assert _impronte(conn, {"log_domande"}) != prima
    conn.close()


def test_lotti_e_tempo_scaduto(pg):
    schema = {"trial_chat": SCHEMA["trial_chat"]}
    conn = _nuovo_db(pg, schema=schema, popola=False)
    lim = _limiti(conn)["lim"]
    cur = conn.cursor()
    cur.execute("INSERT INTO trial_chat (ts, ip) SELECT %s - make_interval(mins => g), 'x' "
                "FROM generate_series(1, 1234) g", (lim,))
    cur.execute("INSERT INTO trial_chat (ts, ip) VALUES (%s + interval '1 minute', 'nuova')", (lim,))
    conn.commit()
    rep = cons.esegui_giro(conn, modo="automatico", lotto=500)
    p5 = _passo(rep, 5)
    assert (p5["stato"], p5["lotti"], p5["toccate"], p5["da_toccare_dopo"]) == ("ok", 3, 1234, 0)
    assert all(p["stato"] == "manca" for p in rep["passi"] if p["n"] != 5)

    # di nuovo, con il tempo che scade dopo il primo lotto
    cur.execute("INSERT INTO trial_chat (ts, ip) SELECT %s - make_interval(mins => g), 'x' "
                "FROM generate_series(1, 1234) g", (lim,))
    conn.commit()
    ore = iter([0.0, 0.0, 0.0] + [999.0] * 100)   # inizio, passo 5, primo lotto; poi tempo scaduto
    rep = cons.esegui_giro(conn, modo="automatico", lotto=500, orologio=lambda: next(ore))
    p5 = _passo(rep, 5)
    assert (p5["stato"], p5["toccate"], p5["da_toccare_dopo"]) == ("incompleto", 500, 734)
    rep = cons.esegui_giro(conn, modo="automatico", lotto=500)
    assert _passo(rep, 5)["stato"] == "ok" and _passo(rep, 5)["toccate"] == 734
    assert _uno(conn, "SELECT ip FROM trial_chat") == [("nuova",)]
    conn.close()


def test_errore_a_meta_non_annulla_gli_altri_passi(pg):
    conn = _nuovo_db(pg, extra_sql=[
        "CREATE FUNCTION boom() RETURNS trigger LANGUAGE plpgsql AS "
        "$$ BEGIN RAISE EXCEPTION 'guasto simulato host=db.segreto'; END $$",
        "CREATE TRIGGER boom BEFORE DELETE ON trial_uso FOR EACH ROW EXECUTE FUNCTION boom()"])
    rep = cons.esegui_giro(conn, modo="automatico")
    p6 = _passo(rep, 6)
    assert p6["stato"] == "errore" and p6["errore"] == "RaiseException"
    assert "segreto" not in json.dumps(rep)
    assert _passo(rep, 5)["toccate"] == 1 and _passo(rep, 7)["toccate"] == 1
    assert _uno(conn, "SELECT count(*) FROM trial_uso") == [(2,)]
    assert cons.da_segnalare(rep)
    conn.close()


def test_tabelle_o_colonne_mancanti_passo_manca(pg):
    schema = dict(SCHEMA)
    for t in ("conversazioni", "file_temporanei", "jobs_ricette", "sso_tokens"):
        schema.pop(t)
    schema["log_domande"] = ("id SERIAL PRIMARY KEY, ts TIMESTAMPTZ DEFAULT NOW(), tipo TEXT, domanda TEXT, "
                             "fenomeni_trovati TEXT, esito TEXT, feedback INTEGER, feedback_nota TEXT")  # senza G2
    schema["utenti"] = schema["utenti"].replace(", bloccato_il TIMESTAMPTZ NULL", "")              # senza B1
    conn = _nuovo_db(pg, schema=schema)
    rep = cons.esegui_giro(conn, modo="automatico")
    stati = {p["n"]: p["stato"] for p in rep["passi"]}
    assert stati[2] == stati[3] == "manca"
    assert stati[16] == stati[18] == stati[19] == "manca"
    assert stati[1] == "ok" and stati[17] == "ok"
    assert not rep["bloccato_il_presente"]
    assert not cons.da_segnalare(rep)
    assert _passo(rep, 17)["toccate"] == 2
    conn.close()


def test_secondo_giro_insieme_gia_in_corso(pg):
    conn = _nuovo_db(pg)
    nome, base = pg["ultimo"]
    altra = pg["psycopg2"].connect(dbname=nome, **base)
    c = altra.cursor()
    c.execute("SELECT pg_try_advisory_lock(%s)", (cons.LUCCHETTO,))
    assert c.fetchone()[0] is True
    altra.commit()
    prima = _impronte(conn)
    rep = cons.esegui_giro(conn, modo="automatico")
    assert rep["esito"] == "gia_in_corso" and rep["passi"] == []
    assert _impronte(conn) == prima
    altra.close()      # il lucchetto si libera con la sessione
    rep = cons.esegui_giro(conn, modo="automatico")
    assert rep["esito"] == "fatto"
    # il lucchetto è stato rilasciato alla fine del giro
    altra = pg["psycopg2"].connect(dbname=nome, **base)
    c = altra.cursor()
    c.execute("SELECT pg_try_advisory_lock(%s)", (cons.LUCCHETTO,))
    assert c.fetchone()[0] is True
    altra.close()
    conn.close()


def test_passo_17_saltato_se_il_13_non_finisce(pg):
    """Prudenza: utenti si cancella solo se le sessioni scadute sono state tolte (passo 13 «ok»)."""
    conn = _nuovo_db(pg)
    attesi = cons.leggi_attesi(_dryrun(conn)[99][6])
    attesi[13] = 0
    rep = cons.esegui_giro(conn, modo="con_attesi", attesi=attesi)
    assert _passo(rep, 13)["stato"] == "saltato_attesi"
    p17 = _passo(rep, 17)
    assert (p17["stato"], p17["motivo"], p17["toccate"]) == ("saltato", "passo_13_non_ok", 0)
    assert _uno(conn, "SELECT count(*) FROM utenti") == [(7,)]
    conn.close()
