"""/chiedi/stream ripiega come /chiedi quando cerca_contesto restituisce None (revisore 25/12).
Caso riprodotto su entrambi i percorsi: retrieval senza fenomeni, cerca_contesto e cerca_fuzzy
-> None, costruisci_prompt VERO. Modello finto, niente rete, niente Postgres."""
import json

import flask
import pytest

import ai
import ai_gateway
import grounding_bar_bakery
import retrieval
import routes.chat as chat

DOMANDA = "Perché la schiuma di albume crolla dopo pochi minuti?"
VUOTO = {"fenomeni": [], "errori": [], "prodotti_fisici": []}
FINTO = "Risposta finta del modello."


class _Grafo:  # grafo senza nodi: ogni query non trova niente
    def execute(self, *a):
        return self

    def fetchone(self):
        return None

    def fetchall(self):
        return []


@pytest.fixture
def b(monkeypatch):
    st = {"cerca": 0, "prompt": [], "mistral": [], "stream": []}

    def cerca_none(*a, **k):
        st["cerca"] += 1

    def spia(domanda, contesto, lang="it"):
        st["prompt"].append((domanda, lang, contesto, ai.costruisci_prompt(domanda, contesto, lang=lang)))
        return st["prompt"][-1][3]

    def mistral(prompt, history=None, **k):
        st["mistral"].append(prompt)
        return FINTO

    def stream(model, messages, system=None, **k):
        st["stream"].append((system, messages[-1]["content"]))
        yield {"tipo": "testo", "delta": FINTO}
        yield {"tipo": "stop", "stop_reason": "end_turn"}

    m = monkeypatch.setattr
    monkeypatch.delenv("MATTER_ORCHESTRATORE_PAGINA", raising=False)
    monkeypatch.delenv("MATTER_ORCHESTRATORE_PAGINA_DEVICE", raising=False)
    m(chat, "carica_grafo", _Grafo)
    m(retrieval, "retrieval_ranked", lambda *a, **k: {"fenomeni": []})
    m(chat, "cerca_contesto", cerca_none)
    m(chat, "cerca_fuzzy", lambda *a, **k: None)
    m(chat, "fenomeni_suggeriti", lambda *a, **k: [])
    m(chat, "costruisci_prompt", spia)
    m(chat, "estrai_entita", lambda *a, **k: [])
    m(chat, "chiedi_mistral", mistral)
    m(ai_gateway, "_anthropic_stream", stream)
    m(chat, "log_evento", lambda *a, **k: 1)
    m(chat, "_check_rate_limit", lambda *a, **k: True)
    m(chat, "_check_rate_limit_ai", lambda *a, **k: True)
    m(chat, "_gate_trial_chat", lambda *a, **k: (None, None, {"piano": "free"}))
    m(grounding_bar_bakery, "grounding_per_richiesta", lambda *a, **k: [])
    for n in ("_contesto_ricette_abbinamenti", "_contesto_memoria_utente",
              "_contesto_knowledge_module", "_contesto_manifest"):
        m(chat, n, lambda *a, **k: "")
    app = flask.Flask(__name__)
    app.register_blueprint(chat.bp)
    st["c"] = app.test_client()
    return st


def _chiedi(b):
    r = b["c"].post("/chiedi", json={"domanda": DOMANDA, "lang": "it"})
    assert r.status_code == 200, r.get_data(as_text=True)[:300]
    return r.get_json()


def _stream(b):  # legge tutto lo stream (il generatore gira solo se consumato)
    r = b["c"].post("/chiedi/stream?lang=it", json={"domanda": DOMANDA})
    assert r.status_code == 200
    return [json.loads(x[6:]) for x in r.get_data(as_text=True).splitlines() if x.startswith("data: ")]


def test_precondizione_la_domanda_arriva_al_retrieval():
    assert not chat._guida_risposta(DOMANDA, "it")[0]


def test_chiedi_ripiega_su_contesto_vuoto(b):
    assert _chiedi(b)["risposta"] == FINTO
    assert b["cerca"] and b["prompt"][0][2] == VUOTO


def test_stream_ripiega_senza_errore(b):
    ev = _stream(b)
    err = [e for e in ev if e["tipo"] == "error"]
    assert err == [], f"/chiedi/stream va in errore: {err}"
    assert ev[-1] == {"tipo": "done"}
    assert "".join(e["delta"] for e in ev if e["tipo"] == "token") == FINTO
    assert not [e for e in ev if e["tipo"] == "widget"]      # nessun fenomeno, nessuna card
    assert b["cerca"] and b["prompt"][0][2] == VUOTO


def test_stesso_contesto_e_stesso_prompt(b):
    _chiedi(b)
    assert not [e for e in _stream(b) if e["tipo"] == "error"]
    (d1, l1, c1, p1), (d2, l2, c2, p2) = b["prompt"]
    assert (d1, l1, c1) == (d2, l2, c2) and c1 == VUOTO
    assert c1 is not c2          # oggetti nuovi a ogni richiesta, mai condivisi
    assert p1 == p2              # stesso prompt costruito


def test_al_modello_arriva_lo_stesso_testo(b):
    """Unica differenza voluta: lo stream divide al separatore «CONTESTO DAL GRAFO» (regole nel
    blocco system con cache, il resto nel messaggio). Riunito è il testo che passa /chiedi."""
    _chiedi(b)
    assert not [e for e in _stream(b) if e["tipo"] == "error"]
    (sistema, msg), = b["stream"]
    assert sistema and msg.startswith("CONTESTO DAL GRAFO:\n")
    assert sistema + "\n\n" + msg == b["mistral"][0]
