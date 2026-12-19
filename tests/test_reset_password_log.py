"""Reset password: niente più `except: pass` silenzioso (decisione del revisore 19/12).

La mail di reset non arrivava e non restava traccia del perché: la rotta
/v1/auth/reset-richiesta ingoiava ogni errore e _invia_email_resend restituiva solo False.

Qui si blinda che per OGNI richiesta resti UNA riga di log che dica:
  - l'esito (inviata / rifiutata / errore_provider / errore_rete / non_chiamato /
    nessun_utente / errore_interno);
  - categoria dell'errore, provider e codice tecnico quando ci sono;
  - un identificativo di correlazione casuale (non ricavato dall'utente);
e che nel log NON finiscano mai email, token, link di reset o testo del provider.
La risposta pubblica resta identica in tutti i casi (non rivela se l'email esiste).
Nessun DB e nessuna rete reali: connessione finta e urlopen finto.
"""
import io
import json
import logging
import re
import socket
import urllib.error

import pytest
from flask import Flask

import oss
import notifiche
import routes.auth_routes as auth_routes

EMAIL = "mario.rossi@example.com"
TOKEN = "TOKENSEGRETOxyz123456789"
BASE = "http://matter.locale.test"
RISPOSTA = {"ok": True, "messaggio": "Se l'email è registrata riceverai un link."}


class _CurFinto:
    def __init__(self, stato):
        self.stato = stato

    def execute(self, sql, params=None):
        self.stato["sql"].append(sql)
        if self.stato.get("db_esplode") and "SELECT id FROM utenti" in sql:
            # messaggio d'errore che contiene l'email: non deve finire nel log
            raise RuntimeError(f"errore DB su {EMAIL}")

    def fetchone(self):
        return (7,) if self.stato["utente"] else None

    def close(self):
        pass


class _ConnFinta:
    def __init__(self, stato):
        self.stato = stato

    def cursor(self):
        return _CurFinto(self.stato)

    def commit(self):
        pass


class _RispostaOk:
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _http_error(codice, corpo):
    return urllib.error.HTTPError("https://api.resend.com/emails", codice, "errore",
                                  {}, io.BytesIO(json.dumps(corpo).encode()))


@pytest.fixture
def ambiente(monkeypatch):
    stato = {"utente": True, "sql": [], "log": [], "chiamate_resend": 0, "urlopen": None}
    monkeypatch.setenv("MATTER_BASE_URL", BASE)
    monkeypatch.setenv("RESEND_API_KEY", "re_chiave_finta")
    monkeypatch.setattr(auth_routes, "DATABASE_URL", "postgres://finto", raising=False)
    monkeypatch.setattr(auth_routes, "_get_conn", lambda: _ConnFinta(stato))
    monkeypatch.setattr(auth_routes, "_release_conn", lambda c: None)
    monkeypatch.setattr("secrets.token_urlsafe", lambda n=32: TOKEN)
    monkeypatch.setattr(oss, "log_write",
                        lambda *a: stato["log"].append(dict(zip(
                            ("level", "endpoint", "user_id", "message", "stack", "duration_ms"), a))))

    def _urlopen(req, timeout=None):
        stato["chiamate_resend"] += 1
        azione = stato["urlopen"]
        if isinstance(azione, BaseException):
            raise azione
        return _RispostaOk()

    monkeypatch.setattr("urllib.request.urlopen", _urlopen)
    app = Flask(__name__)
    app.register_blueprint(auth_routes.bp)
    app.config["TESTING"] = True
    return app.test_client(), stato


def _chiedi(client, caplog, ip="10.9.0.1"):
    with caplog.at_level(logging.INFO, logger="routes.auth_routes"):
        r = client.post("/v1/auth/reset-richiesta", json={"email": EMAIL},
                        headers={"X-Forwarded-For": ip})
    return r


def _controlla_riga(stato, caplog, livello, pezzi):
    assert len(stato["log"]) == 1, f"attesa 1 riga in app_logs, trovate {stato['log']}"
    riga = stato["log"][0]
    assert riga["level"] == livello
    assert riga["endpoint"] == "/v1/auth/reset-richiesta"
    assert riga["user_id"] is None          # niente id utente: non riconducibile
    assert riga["stack"] is None
    msg = riga["message"]
    for p in pezzi:
        assert p in msg, f"manca {p!r} in {msg!r}"
    assert re.search(r"\brid=[0-9a-f]{12}\b", msg), msg
    # stessa riga anche nel log del processo (Railway), con lo stesso rid
    testi_py = [rec.getMessage() for rec in caplog.records if rec.name == "routes.auth_routes"]
    assert any(msg in t for t in testi_py), testi_py
    # nessun dato personale o segreto, né in app_logs né nel log del processo
    for testo in [msg] + testi_py:
        basso = testo.lower()
        assert EMAIL not in basso and "mario" not in basso and "example.com" not in basso
        assert TOKEN.lower() not in basso
        assert "reset=" not in basso and BASE not in basso and "http://" not in basso and "https://" not in basso
        assert "own email" not in basso      # testo libero del provider
    return msg


def test_invio_ok(ambiente, caplog):
    client, stato = ambiente
    r = _chiedi(client, caplog, "10.9.1.1")
    assert r.status_code == 200 and r.get_json() == RISPOSTA
    assert stato["chiamate_resend"] == 1
    _controlla_riga(stato, caplog, "INFO",
                    ["reset_richiesta", "esito=inviata", "provider=resend", "codice=200"])


def test_resend_rifiuta_4xx(ambiente, caplog):
    client, stato = ambiente
    stato["urlopen"] = _http_error(403, {
        "statusCode": 403, "name": "validation_error",
        "message": f"You can only send testing emails to your own email address ({EMAIL})."})
    r = _chiedi(client, caplog, "10.9.1.2")
    assert r.status_code == 200 and r.get_json() == RISPOSTA
    _controlla_riga(stato, caplog, "ERROR",
                    ["esito=rifiutata", "provider=resend", "codice=403",
                     "categoria=http_4xx", "errore_provider=validation_error"])


def test_resend_errore_5xx(ambiente, caplog):
    client, stato = ambiente
    stato["urlopen"] = _http_error(500, {"statusCode": 500, "name": "internal_server_error",
                                         "message": "boom"})
    r = _chiedi(client, caplog, "10.9.1.3")
    assert r.status_code == 200 and r.get_json() == RISPOSTA
    _controlla_riga(stato, caplog, "ERROR",
                    ["esito=errore_provider", "codice=500", "categoria=http_5xx"])


def test_errore_di_rete(ambiente, caplog):
    client, stato = ambiente
    stato["urlopen"] = urllib.error.URLError(socket.gaierror(-2, f"Name not known {EMAIL}"))
    r = _chiedi(client, caplog, "10.9.1.4")
    assert r.status_code == 200 and r.get_json() == RISPOSTA
    _controlla_riga(stato, caplog, "ERROR",
                    ["esito=errore_rete", "provider=resend", "categoria=URLError"])


def test_timeout_di_rete(ambiente, caplog):
    client, stato = ambiente
    stato["urlopen"] = TimeoutError("timed out")
    r = _chiedi(client, caplog, "10.9.1.5")
    assert r.status_code == 200 and r.get_json() == RISPOSTA
    _controlla_riga(stato, caplog, "ERROR", ["esito=errore_rete", "categoria=TimeoutError"])


def test_chiave_mancante(ambiente, caplog, monkeypatch):
    client, stato = ambiente
    monkeypatch.delenv("RESEND_API_KEY", raising=False)
    r = _chiedi(client, caplog, "10.9.1.6")
    assert r.status_code == 200 and r.get_json() == RISPOSTA
    assert stato["chiamate_resend"] == 0          # Resend non viene proprio chiamato
    _controlla_riga(stato, caplog, "ERROR",
                    ["esito=non_chiamato", "provider=resend", "categoria=chiave_mancante"])


def test_utente_inesistente_o_non_attivo(ambiente, caplog):
    client, stato = ambiente
    stato["utente"] = False
    r = _chiedi(client, caplog, "10.9.1.7")
    assert r.status_code == 200 and r.get_json() == RISPOSTA
    assert stato["chiamate_resend"] == 0
    assert not any("INSERT INTO reset_token" in s for s in stato["sql"])
    msg = _controlla_riga(stato, caplog, "INFO", ["esito=nessun_utente"])
    assert "provider=" not in msg and "codice=" not in msg


def test_errore_interno_db(ambiente, caplog):
    client, stato = ambiente
    stato["db_esplode"] = True
    r = _chiedi(client, caplog, "10.9.1.8")
    assert r.status_code == 200 and r.get_json() == RISPOSTA
    _controlla_riga(stato, caplog, "ERROR", ["esito=errore_interno", "categoria=RuntimeError"])


def test_rid_diverso_a_ogni_richiesta(ambiente, caplog):
    client, stato = ambiente
    _chiedi(client, caplog, "10.9.1.9")
    _chiedi(client, caplog, "10.9.1.10")
    rid = [re.search(r"rid=([0-9a-f]{12})", x["message"]).group(1) for x in stato["log"]]
    assert len(rid) == 2 and rid[0] != rid[1]


# ── _invia_email_resend (usata da altre rotte) mantiene il contratto True/False ──

def test_contratto_booleano_invariato(ambiente):
    _, stato = ambiente
    stato["urlopen"] = None
    assert notifiche._invia_email_resend(to=EMAIL, subject="s", body_html="<p>x</p>") is True
    stato["urlopen"] = _http_error(403, {"name": "validation_error"})
    assert notifiche._invia_email_resend(to=EMAIL, subject="s", body_html="<p>x</p>") is False
    stato["urlopen"] = urllib.error.URLError("giu")
    assert notifiche._invia_email_resend(to=EMAIL, subject="s", body_html="<p>x</p>") is False
