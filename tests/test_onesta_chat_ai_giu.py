"""PR onesta-utente, difetto 2 (audit FE-04, 27/12): con il servizio AI che non risponde la chat
mostrava una frase finta troncata sui due punti («Intanto, ecco da dove partire:» e poi niente),
nessun errore, e la domanda scalava comunque dalla quota gratuita (una riga in trial_chat per lo
stream e un'altra per il ripiego /chiedi).

Atteso: errore chiaro nella lingua della pagina, nessun testo inventato, e la quota NON scala se
non è arrivata una risposta vera. Una risposta vera (anche parziale) la quota la scala come prima.

Postgres VERO usa-e-getta e API vere della chat (tests/test_chiedi_token.prepara); AI SIMULATA
(nessuna chiamata a un modello). Senza PostgreSQL i test vengono saltati."""
import json

import pytest

import ai_gateway as GW
import routes.chat as chat  # noqa: F401

from quaderno_account_ambiente import pg_q, nuovo_db  # noqa: F401
from test_chiedi_token import _h, azzera, prepara

DEV = "66666666-6666-4666-8666-666666666666"
DEV_2 = "77777777-7777-4777-8777-777777777777"
LINGUE = ["it", "en", "es"]

NON_DISPONIBILE = {"it": "Il servizio di risposta non è disponibile in questo momento",
                   "en": "The answering service is not available right now",
                   "es": "El servicio de respuesta no está disponible en este momento"}
NON_CONTEGGIATA = {"it": "La domanda non è stata conteggiata tra quelle gratuite di oggi.",
                   "en": "The question was not counted against today's free questions.",
                   "es": "La pregunta no se ha contado entre las gratuitas de hoy."}
# la frase di ripiego che prima usciva al posto della risposta
FRASE_FINTA = ("ecco da dove partire", "here's where to start", "aquí puedes empezar", "Posso aiutarti")


@pytest.fixture(scope="module")
def amb(pg_q):  # noqa: F811
    nuova, dsn = nuovo_db(pg_q)
    with pytest.MonkeyPatch.context() as mp:
        app, reg, tok = prepara(mp, nuova, dsn, "http://127.0.0.1")
        yield {"c": app.test_client(), "reg": reg, "tok": tok, "nuova": nuova}


@pytest.fixture
def a(amb):
    azzera(amb["nuova"], amb["reg"])
    return amb


def _giu(monkeypatch):
    """Servizio AI giù: lo streaming e la chiamata Anthropic falliscono, nessun ripiego GPT."""
    def stream_rotto(*a, **k):
        raise ValueError("ANTHROPIC_API_KEY non configurata")
        yield  # pragma: no cover

    def call_rotta(*a, **k):
        raise ValueError("ANTHROPIC_API_KEY non configurata")
    monkeypatch.setattr(GW, "_anthropic_stream", stream_rotto)
    monkeypatch.setattr(GW, "_anthropic_call", call_rotta)
    monkeypatch.setattr(GW, "_gpt_chat", lambda *a, **k: None)


def _righe(a):
    c = a["nuova"]()
    cur = c.cursor()
    cur.execute("SELECT COUNT(*) FROM trial_chat")
    n = cur.fetchone()[0]
    c.close()
    return n


def _stream(a, lang="it", dev=DEV, tok=None):
    r = a["c"].post(f"/chiedi/stream?lang={lang}", headers=_h(dev, tok),
                    data=json.dumps({"domanda": "Perché la carne non rosola?"}))
    eventi = [json.loads(x[5:].strip()) for x in r.get_data(as_text=True).split("\n")
              if x.startswith("data:")]
    return r.status_code, eventi


def _bloccante(a, lang="it", dev=DEV, tok=None):
    r = a["c"].post("/chiedi", headers=_h(dev, tok),
                    data=json.dumps({"domanda": "Perché la carne non rosola?", "lang": lang}))
    return r.status_code, r.get_json()


# ═════════ ripiego bloccante /chiedi ═════════

@pytest.mark.parametrize("lang", LINGUE)
def test_chiedi_ai_giu_errore_chiaro_niente_frase_finta_quota_intatta(a, monkeypatch, lang):
    _giu(monkeypatch)
    st, d = _bloccante(a, lang)
    assert st == 503
    assert d["codice"] == "ai_non_disponibile" and d["errore"] == "ai_non_disponibile"
    assert NON_DISPONIBILE[lang] in d["messaggio"] and NON_CONTEGGIATA[lang] in d["messaggio"]
    assert d["quota_rimborsata"] is True
    assert "risposta" not in d
    assert not any(f.lower() in json.dumps(d, ensure_ascii=False).lower() for f in FRASE_FINTA)
    assert _righe(a) == 0


# ═════════ streaming ═════════

@pytest.mark.parametrize("lang", LINGUE)
def test_stream_ai_giu_evento_errore_chiaro_quota_intatta(a, monkeypatch, lang):
    _giu(monkeypatch)
    st, ev = _stream(a, lang)
    assert st == 200
    errori = [e for e in ev if e.get("tipo") == "error"]
    assert len(errori) == 1 and errori[0]["codice"] == "ai_non_disponibile"
    assert NON_DISPONIBILE[lang] in errori[0]["messaggio"]
    assert not any(e.get("tipo") in ("token", "done", "widget") for e in ev)
    assert _righe(a) == 0


def test_stream_modello_muto_non_e_una_risposta(a, monkeypatch):
    def muto(*a, **k):
        yield {"tipo": "stop"}
    monkeypatch.setattr(GW, "_anthropic_stream", muto)
    _st, ev = _stream(a)
    # collaudo C1 (29/12): un modello che risponde senza testo è una risposta vuota, non un servizio giù:
    # un secondo tentativo, poi errore «risposta_vuota» con codice di riferimento (tests/test_chat_correzioni_c1.py)
    assert [e.get("codice") for e in ev if e.get("tipo") == "error"] == ["risposta_vuota"]
    assert not any(e.get("tipo") == "done" for e in ev)
    assert _righe(a) == 0


def test_flusso_della_pagina_stream_e_ripiego_giu_nessuna_domanda_scalata(a, monkeypatch):
    """Come fa chat-nuovo.html: lo stream fallisce, la pagina ripiega su /chiedi, fallisce
    anche quello. Cinque tentativi: nessuna riga di quota, nessun paywall."""
    _giu(monkeypatch)
    for _ in range(5):
        _stream(a)
        st, d = _bloccante(a)
        assert st == 503 and d["codice"] == "ai_non_disponibile"
    assert _righe(a) == 0


# ═════════ una risposta vera scala la quota come prima ═════════

def test_risposta_vera_scala_la_quota(a):
    st, ev = _stream(a)
    assert st == 200 and any(e.get("tipo") == "token" for e in ev) and ev[-1]["tipo"] == "done"
    st2, d = _bloccante(a)
    assert st2 == 200 and d["risposta"]
    assert _righe(a) == 2


def test_risposta_parziale_poi_errore_scala_la_quota(a, monkeypatch):
    def a_meta(*a, **k):
        yield {"tipo": "testo", "delta": "La reazione di Maillard"}
        raise RuntimeError("connessione chiusa")
    monkeypatch.setattr(GW, "_anthropic_stream", a_meta)
    _st, ev = _stream(a)
    assert any(e.get("tipo") == "token" for e in ev)
    err = [e for e in ev if e.get("tipo") == "error"]
    assert err and "codice" not in err[0]          # non è «nessuna risposta»: è arrivato del testo
    assert _righe(a) == 1


def test_pro_ai_giu_errore_senza_frase_sulla_quota(a, monkeypatch):
    _giu(monkeypatch)
    st, d = _bloccante(a, tok=a["tok"]["pro"])
    assert st == 503 and d["codice"] == "ai_non_disponibile"
    assert NON_CONTEGGIATA["it"] not in d["messaggio"]       # il Pro non ha quota: non si dice
    assert _righe(a) == 0


def test_dopo_tre_errori_le_tre_domande_restano(a, monkeypatch):
    with monkeypatch.context() as m:
        _giu(m)
        for _ in range(3):
            _stream(a, dev=DEV_2)
            _bloccante(a, dev=DEV_2)
    for _ in range(3):
        st, d = _bloccante(a, dev=DEV_2)
        assert st == 200 and d["risposta"]
    assert _bloccante(a, dev=DEV_2)[0] == 402


# ═════════ frase-guida: mai sui due punti senza niente dopo ═════════

def test_risposta_corta_senza_collegamenti_navigabili_resta_la_risposta_vera(a, monkeypatch):
    """La frase «Intanto, ecco da dove partire:» ha senso solo se sotto compaiono dei collegamenti:
    la pagina mostra solo quelli navigabili. Senza, resta la risposta vera del modello."""
    monkeypatch.setattr(chat, "_marca_navigabili",
                        lambda c: [{"id": "fen-x", "nome": "Fenomeno finto", "navigabile": False}])
    st, d = _bloccante(a)
    assert st == 200 and d["risposta"] == "Risposta simulata."
    monkeypatch.setattr(chat, "_marca_navigabili",
                        lambda c: [{"id": "fen-x", "nome": "Fenomeno finto", "navigabile": True}])
    st, d = _bloccante(a)
    assert st == 200 and "ecco da dove partire" in d["risposta"]   # con collegamenti: invariato
