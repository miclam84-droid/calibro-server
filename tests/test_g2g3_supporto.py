"""G2+G3 (controllo 16/12, approvati dal revisore 17/12): supporto e pannello assistenza.

- /v1/supporto: salvataggio anonimo (user_id NULL) e da loggato; se il salvataggio fallisce
  l'errore finisce in app_logs (oss.log_write) e all'utente NON si dice «registrato».
- Email di notifica all'amministratore: testo utente escapato.
- Pannello /admin/assistenza: pagina senza dati e senza chiave negli URL; endpoint JSON
  solo con header X-Admin-Secret (403 senza, ?s= non accettato); le API mandano dati (non HTML),
  la pagina li mette nel DOM con textContent (revisore 17/12).
Nessun Postgres: connessioni finte."""
import os

import flask
import pytest

import oss
import routes.admin as admin
import routes.misc as misc

SEGRETO = "segreto-test"
OSTILE = "<img src=x onerror=alert(document.cookie)>"
OSTILE_ESC = "&lt;img src=x onerror=alert(document.cookie)&gt;"
TEMPLATES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates")


# ── connessioni finte ──────────────────────────────────────────────────────

class CursoreFinto:
    def __init__(self, conn):
        self.conn = conn
        self._ultimo = None

    def execute(self, sql, params=None):
        self.conn.eseguite.append((sql, params))
        if self.conn.errore_insert and sql.strip().upper().startswith("INSERT"):
            raise Exception('column "user_id" of relation "log_domande" does not exist')
        self._ultimo = sql

    def _risposta(self):
        sql = self._ultimo or ""
        for chiave, righe in self.conn.risposte:
            if chiave in sql:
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
    def __init__(self, errore_insert=False, risposte=None):
        self.errore_insert = errore_insert
        # auth.blocca_account (revisore 19/12 sera): l'account di prova esiste
        self.risposte = (risposte or []) + [("FOR KEY SHARE", [(1,)])]
        self.eseguite = []
        self.commit_fatti = 0
        self.rollback_fatti = 0

    def cursor(self):
        return CursoreFinto(self)

    def commit(self):
        self.commit_fatti += 1

    def rollback(self):
        self.rollback_fatti += 1


# ── /v1/supporto ───────────────────────────────────────────────────────────

@pytest.fixture
def supporto(monkeypatch):
    stato = {"conn": ConnFinta(), "log": [], "email": [], "utente": None}
    monkeypatch.setattr(misc, "DATABASE_URL", "postgres://finto")
    monkeypatch.setattr(misc, "_get_conn", lambda: stato["conn"])
    monkeypatch.setattr(misc, "_release_conn", lambda c: None)
    monkeypatch.setattr(misc, "_utente_da_token", lambda tok: stato["utente"])
    monkeypatch.setattr(misc, "_haiku_raw", lambda *a, **k: "Risposta di prova.")
    monkeypatch.setattr(misc, "_invia_email_resend", lambda **k: stato["email"].append(k) or True)
    monkeypatch.setattr(oss, "log_write", lambda *a, **k: stato["log"].append(a))
    app = flask.Flask(__name__)
    app.register_blueprint(misc.bp)
    stato["client"] = app.test_client()
    return stato


def _insert(conn):
    return [p for (sql, p) in conn.eseguite if sql.strip().upper().startswith("INSERT")]


def test_salvataggio_anonimo_user_id_null(supporto):
    r = supporto["client"].post("/v1/supporto", json={"testo": "non trovo il quaderno"})
    assert r.status_code == 200
    d = r.get_json()
    assert d["salvato"] is True
    assert "è stato registrato" in d["risposta"]
    assert "non abbiamo un tuo indirizzo email" in d["risposta"]   # anonimo: nessuna promessa di email
    assert "risponderemo" not in d["risposta"]
    ins = _insert(supporto["conn"])
    assert len(ins) == 1 and ins[0][0] == "supporto" and ins[0][3] is None
    assert supporto["conn"].commit_fatti == 1
    assert supporto["log"] == []


def test_salvataggio_da_loggato(supporto):
    supporto["utente"] = 42
    r = supporto["client"].post("/v1/supporto", json={"testo": "problema col piano"},
                                headers={"Authorization": "Bearer tok"})
    d = r.get_json()
    assert d["salvato"] is True
    assert "registrato. Ti risponderemo all'indirizzo email del tuo account" in d["risposta"]
    ins = _insert(supporto["conn"])
    assert ins[0][3] == "42"


def test_errore_di_salvataggio_visibile_e_registrato(supporto):
    supporto["conn"] = ConnFinta(errore_insert=True)
    supporto["utente"] = 7
    r = supporto["client"].post("/v1/supporto", json={"testo": "aiuto"})
    d = r.get_json()
    assert d["salvato"] is False
    assert "NON è stato registrato" in d["risposta"]
    assert "è stato registrato —" not in d["risposta"]
    assert supporto["conn"].rollback_fatti == 1
    assert len(supporto["log"]) == 1
    livello, endpoint, uid, messaggio = supporto["log"][0][:4]
    assert livello == "ERROR" and endpoint == "/v1/supporto" and uid == 7
    assert "user_id" in messaggio


def test_errore_di_salvataggio_senza_ai_non_dice_registrato(supporto, monkeypatch):
    supporto["conn"] = ConnFinta(errore_insert=True)
    monkeypatch.setattr(misc, "_haiku_raw", lambda *a, **k: None)
    d = supporto["client"].post("/v1/supporto", json={"testo": "aiuto"}).get_json()
    assert d["salvato"] is False
    assert "NON è stato registrato" in d["risposta"]
    assert "ti risponderemo" not in d["risposta"]


def test_email_admin_escapata(supporto):
    supporto["client"].post("/v1/supporto", json={"testo": OSTILE})
    assert len(supporto["email"]) == 1
    corpo = supporto["email"][0]["body_html"]
    assert OSTILE not in corpo
    assert OSTILE_ESC in corpo


# ── pannello /admin/assistenza ─────────────────────────────────────────────

RISPOSTE_PANNELLO = [
    ("tipo='supporto' AND l.ts", [("42", OSTILE, "2026-12-17 10:00:00", "evil@x.it" + OSTILE, "free"),
                                  (None, "domanda anonima " + OSTILE, "2026-12-17 09:00:00", "—", "free")]),
    ("tipo IN ('risposta','fallback')", [(OSTILE, "2026-12-17 08:00:00", "ok")]),
    ("FROM utenti WHERE", [("mario@example.it", "pro")]),
    ("tipo='supporto' AND user_id", [(OSTILE, "2026-12-17 10:00:00", "ricevuto")]),
]


@pytest.fixture
def pannello(monkeypatch):
    stato = {"conn": ConnFinta(risposte=RISPOSTE_PANNELLO), "email": []}
    monkeypatch.setenv("ADMIN_SECRET", SEGRETO)
    monkeypatch.setattr(admin, "DATABASE_URL", "postgres://finto", raising=False)
    monkeypatch.setattr(admin, "_get_conn", lambda: stato["conn"])
    monkeypatch.setattr(admin, "_release_conn", lambda c: None)
    monkeypatch.setattr(admin, "_invia_email_resend", lambda **k: stato["email"].append(k) or True)
    app = flask.Flask(__name__, template_folder=TEMPLATES)
    app.register_blueprint(admin.bp)
    stato["client"] = app.test_client()
    return stato


H = {"X-Admin-Secret": SEGRETO}
ENDPOINT_GET = ["/admin/assistenza/api/elenco", "/admin/assistenza/api/utente/42"]
ENDPOINT_POST = ["/admin/assistenza/api/utente/42/genera", "/admin/assistenza/api/utente/42/invia"]


def test_pagina_senza_chiave_negli_url(pannello):
    r = pannello["client"].get("/admin/assistenza?s=" + SEGRETO)
    assert r.status_code == 200
    pagina = r.get_data(as_text=True)
    assert 'id="sec"' in pagina and 'type="password"' in pagina
    assert SEGRETO not in pagina
    assert "?s=" not in pagina and "&s=" not in pagina
    assert "X-Admin-Secret" in pagina
    # la pagina non contiene dati degli utenti
    assert pannello["conn"].eseguite == []


@pytest.mark.parametrize("url", ENDPOINT_GET)
def test_get_403_senza_header(pannello, url):
    assert pannello["client"].get(url).status_code == 403


@pytest.mark.parametrize("url", ENDPOINT_POST)
def test_post_403_senza_header(pannello, url):
    assert pannello["client"].post(url, json={"testo": "x"}).status_code == 403


@pytest.mark.parametrize("url", ENDPOINT_GET)
def test_get_query_s_non_accettato(pannello, url):
    assert pannello["client"].get(url + "?s=" + SEGRETO).status_code == 403
    assert pannello["conn"].eseguite == []


@pytest.mark.parametrize("url", ENDPOINT_POST)
def test_post_query_s_non_accettato(pannello, url):
    assert pannello["client"].post(url + "?s=" + SEGRETO, json={"testo": "x"}).status_code == 403


def test_elenco_solo_dati_e_senza_chiave(pannello):
    # Revisore 17/12: l'API manda dati, non HTML; la pagina li inserisce con textContent
    # (XSS: vedi tests/test_g2g3_revisione_1712.py, anche la prova con Chromium).
    r = pannello["client"].get("/admin/assistenza/api/elenco", headers=H)
    assert r.status_code == 200
    d = r.get_json()
    assert "supporti_html" not in d and "chat_html" not in d
    assert d["supporti"][0]["domanda"] == OSTILE and d["chat"][0]["domanda"] == OSTILE
    assert SEGRETO not in r.get_data(as_text=True)
    assert "?s=" not in r.get_data(as_text=True)


def test_elenco_email_solo_accanto_al_supporto(pannello):
    d = pannello["client"].get("/admin/assistenza/api/elenco", headers=H).get_json()
    assert d["supporti"][0]["email"].startswith("evil@x.it")
    assert all(set(c) == {"domanda", "ts", "esito"} for c in d["chat"])
    sql_chat = [s for (s, _) in pannello["conn"].eseguite if "'risposta','fallback'" in s][0]
    assert "email" not in sql_chat and "utenti" not in sql_chat


def test_scheda_utente_solo_dati(pannello):
    r = pannello["client"].get("/admin/assistenza/api/utente/42", headers=H)
    assert r.status_code == 200
    d = r.get_json()
    assert d["ha_richieste"] is True
    assert "richieste_html" not in d and "account_html" not in d
    assert d["richieste"][0]["testo"] == OSTILE
    assert d["email"] == "mario@example.it"
    assert SEGRETO not in r.get_data(as_text=True)


def test_invia_escapato_e_email_dal_db(pannello):
    r = pannello["client"].post("/admin/assistenza/api/utente/42/invia", headers=H,
                                json={"testo": OSTILE, "email": "altro@attaccante.it"})
    assert r.status_code == 200 and r.get_json()["ok"] is True
    em = pannello["email"][0]
    assert em["to"] == "mario@example.it"
    assert OSTILE not in em["body_html"] and OSTILE_ESC in em["body_html"]


def test_vecchie_rotte_con_chiave_in_url_non_esistono_piu(pannello):
    c = pannello["client"]
    assert c.get("/admin/assistenza/42?s=" + SEGRETO).status_code == 404
    assert c.post("/admin/assistenza/42/invia?s=" + SEGRETO).status_code == 404


@pytest.fixture(autouse=True)
def _pannello_acceso_per_questi_test(monkeypatch):
    # Revisore 19/12: in produzione il pannello è spento di default. Questi test verificano
    # il suo comportamento quando verrà riacceso (ASSISTENZA_PANNELLO_ATTIVO=1).
    monkeypatch.setenv("ASSISTENZA_PANNELLO_ATTIVO", "1")
