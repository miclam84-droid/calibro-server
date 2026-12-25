"""Supporto: nessuna promessa di tempi di risposta (decisione del revisore 19/12).

- Prompt di sistema del supporto: niente tempi, niente risposta via email promessa dall'AI.
- Conferma da loggato: «Ti risponderemo all'indirizzo email del tuo account appena possibile.»
- Conferma da anonimo: non abbiamo un suo indirizzo email; può scriverlo nel messaggio o accedere.
  Nessuna promessa di risposta via email.
- Finestra «Hai bisogno di aiuto?» (index.html + matter.js IT/EN/ES): niente tempi.
- Se il salvataggio fallisce resta «NON è stato registrato» (coperto da test_g2g3_supporto.py).
Nessun Postgres, nessuna AI vera: tutto finto."""
import os
import re

import flask
import pytest

import oss
import routes.misc as misc

RADICE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFERMA_LOGGATO = ("Il tuo messaggio è stato registrato. Ti risponderemo all'indirizzo email "
                    "del tuo account appena possibile.")

# parole che indicano una promessa di tempi (IT/EN/ES)
TEMPI = re.compile(r"\b24\b|\bore\b|\bentro\b|\bsubito\b|giorni|enseguida|\bhours?\b|within|"
                   r"\bdays?\b|immediately|right away|\bhoras?\b|d[ií]as|pronto|inmediat",
                   re.IGNORECASE)


class _Cur:
    def execute(self, *a, **k):
        pass

    def fetchone(self):
        # auth.blocca_account (revisore 19/12 sera): l'account di prova esiste
        return (1,)

    def close(self):
        pass


class _Conn:
    def cursor(self):
        return _Cur()

    def commit(self):
        pass

    def rollback(self):
        pass


@pytest.fixture
def supporto(monkeypatch):
    stato = {"utente": None, "prompt": [], "ai": "Risposta di prova."}
    monkeypatch.setattr(misc, "DATABASE_URL", "postgres://finto")
    monkeypatch.setattr(misc, "_get_conn", lambda: _Conn())
    monkeypatch.setattr(misc, "_release_conn", lambda c: None)
    monkeypatch.setattr(misc, "_utente_da_token", lambda tok: stato["utente"])

    def _haiku(prompt, *a, **k):
        stato["prompt"].append(prompt)
        return stato["ai"]
    monkeypatch.setattr(misc, "_haiku_raw", _haiku)
    monkeypatch.setattr(misc, "_invia_email_resend", lambda **k: True)
    monkeypatch.setattr(oss, "log_write", lambda *a, **k: None)
    app = flask.Flask(__name__)
    app.register_blueprint(misc.bp)
    stato["client"] = app.test_client()
    return stato


def _chiedi(stato):
    r = stato["client"].post("/v1/supporto", json={"testo": "non riesco ad accedere"},
                             headers={"Authorization": "Bearer tok"})
    assert r.status_code == 200
    return r.get_json()


# ── 1. prompt di sistema ───────────────────────────────────────────────────

@pytest.mark.parametrize("utente", [None, 42], ids=["anonimo", "loggato"])
def test_prompt_senza_tempi_ne_email_promessa(supporto, utente):
    supporto["utente"] = utente
    _chiedi(supporto)
    prompt = supporto["prompt"][0]
    sistema = prompt.split("\n\nUtente:")[0]
    assert "24 ore" not in sistema
    assert "risponde via email" not in sistema
    assert "Non promettere tempi di risposta" in sistema
    assert "non promettere risposte via email" in sistema


# ── 2. conferma da loggato ─────────────────────────────────────────────────

@pytest.mark.parametrize("ai", ["Risposta di prova.", None], ids=["con_ai", "senza_ai"])
def test_conferma_loggato_senza_tempi(supporto, ai):
    supporto["utente"] = 42
    supporto["ai"] = ai
    d = _chiedi(supporto)
    assert d["salvato"] is True
    assert CONFERMA_LOGGATO in d["risposta"]
    assert "24 ore" not in d["risposta"]
    assert not TEMPI.search(d["risposta"].replace("Risposta di prova.", ""))


# ── 3. conferma da anonimo ─────────────────────────────────────────────────

@pytest.mark.parametrize("ai", ["Risposta di prova.", None], ids=["con_ai", "senza_ai"])
def test_conferma_anonimo_spiega_email_senza_promesse(supporto, ai):
    supporto["utente"] = None
    supporto["ai"] = ai
    d = _chiedi(supporto)
    assert d["salvato"] is True
    risp = d["risposta"]
    assert "è stato registrato" in risp
    assert "non abbiamo un tuo indirizzo email" in risp
    assert "scriverlo in un nuovo messaggio" in risp
    assert "accedere al tuo account" in risp
    assert "risponderemo" not in risp.lower()
    assert not TEMPI.search(risp.replace("Risposta di prova.", ""))


# ── 4. finestra «Hai bisogno di aiuto?» ────────────────────────────────────

def _leggi(*parti):
    with open(os.path.join(RADICE, *parti), encoding="utf-8") as f:
        return f.read()


SUB_IT = ("Descrivi il problema. Se hai effettuato l'accesso ti risponderemo all'indirizzo email "
          "del tuo account. Se non hai effettuato l'accesso non abbiamo un tuo indirizzo email: "
          "puoi scriverlo nel messaggio.")
SUB_EN = ("Describe the problem. If you're signed in, we'll reply to your account email address. "
          "If you're not signed in, we don't have your email address: you can include it in "
          "your message.")
SUB_ES = ("Describe el problema. Si has iniciado sesión, te responderemos a la dirección de email "
          "de tu cuenta. Si no has iniciado sesión, no tenemos tu dirección de email: puedes "
          "escribirla en tu mensaje.")


def _js(testo):
    """Il testo come appare in matter.js (stringa tra apici singoli)."""
    return "sup_sub:'" + testo.replace("'", "\\'") + "',"


def _sup_sub_js():
    return re.findall(r"sup_sub:'((?:[^'\\]|\\.)*)'", _leggi("static", "matter.js"))


def test_finestra_index_html_it():
    html = _leggi("templates", "index.html")
    riga = re.search(r'<p id="sup-sub">(.*?)</p>', html).group(1)
    assert riga == SUB_IT
    assert not TEMPI.search(riga)


@pytest.mark.parametrize("lingua,testo,quante", [("it", SUB_IT, 1), ("en", SUB_EN, 1),
                                                 ("es", SUB_ES, 2)],
                         ids=["it", "en", "es"])
def test_finestra_matter_js_per_lingua(lingua, testo, quante):
    js = _leggi("static", "matter.js")
    assert js.count(_js(testo)) == quante, lingua
    assert not TEMPI.search(testo)


def test_finestra_nessun_sup_sub_con_tempi():
    testi = _sup_sub_js()
    assert len(testi) == 4
    for t in testi:
        assert not TEMPI.search(t), t


def test_ripiego_js_senza_promessa_email():
    js = _leggi("static", "matter.js")
    assert "d.risposta||'Richiesta inviata.'" in js
    assert "Ti risponderemo via email" not in js
