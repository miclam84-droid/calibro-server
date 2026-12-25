"""/chiedi/stream ripiega come /chiedi quando il grafo non trova fenomeni (verdetto revisore 25/12).

Difetto: con cerca_contesto che restituisce None, /chiedi/stream passava None a costruisci_prompt
e lo stream finiva in {"tipo":"error","messaggio":"'NoneType' object is not subscriptable"};
/chiedi invece ripiega su un contesto vuoto ma valido. Ora i due percorsi usano lo stesso.

Il test riproduce il caso su ENTRAMBI i percorsi: retrieval senza fenomeni, cerca_contesto -> None
(e cerca_fuzzy -> None per /chiedi), costruisci_prompt VERO (è lui che cadeva). Nessun Postgres,
nessuna rete, nessuna AI vera: il modello è finto (chiedi_mistral e ai_gateway._anthropic_stream).
Controlla che nessuno dei due vada in errore, che costruisci_prompt riceva lo stesso contesto e
produca lo stesso prompt, e che al modello arrivi lo stesso testo (lo stream lo divide solo in
blocco di sistema + messaggio per il prompt caching)."""
import json

import flask
import pytest

import ai
import ai_gateway
import grounding_bar_bakery
import retrieval
import routes.chat as chat

DOMANDA = "Perché la schiuma di albume crolla dopo pochi minuti?"
CONTESTO_VUOTO = {"fenomeni": [], "errori": [], "prodotti_fisici": []}
TESTO_FINTO = "Risposta finta del modello."


class _Ris:
    def fetchone(self):
        return None

    def fetchall(self):
        return []


class GrafoVuoto:
    """Grafo senza nodi: ogni query non trova niente."""
    def execute(self, sql, params=()):
        return _Ris()


@pytest.fixture
def banco(monkeypatch):
    st = {"cerca": [], "prompt": [], "mistral": [], "stream": []}

    def cerca_none(*a, **k):
        st["cerca"].append(a[1:])
        return None

    vero = ai.costruisci_prompt

    def costruisci_spia(domanda, contesto, lang="it"):
        st["prompt"].append({"domanda": domanda, "contesto": contesto, "lang": lang})
        out = vero(domanda, contesto, lang=lang)          # quello VERO: su master cade qui
        st["prompt"][-1]["testo"] = out
        return out

    def mistral_finto(prompt, history=None, **k):
        st["mistral"].append(prompt)
        return TESTO_FINTO

    def stream_finto(model, messages, max_tokens=1500, temperature=0, tools=None, system=None,
                     riporta_modello=False):
        st["stream"].append({"messages": messages, "system": system})
        yield {"tipo": "testo", "delta": TESTO_FINTO}
        yield {"tipo": "stop", "stop_reason": "end_turn"}

    monkeypatch.delenv("MATTER_ORCHESTRATORE_PAGINA", raising=False)
    monkeypatch.delenv("MATTER_ORCHESTRATORE_PAGINA_DEVICE", raising=False)
    monkeypatch.setattr(chat, "carica_grafo", lambda: GrafoVuoto())
    monkeypatch.setattr(retrieval, "retrieval_ranked", lambda *a, **k: {"fenomeni": []})
    monkeypatch.setattr(chat, "cerca_contesto", cerca_none)
    monkeypatch.setattr(chat, "cerca_fuzzy", lambda *a, **k: None)
    monkeypatch.setattr(chat, "fenomeni_suggeriti", lambda *a, **k: [])
    monkeypatch.setattr(chat, "costruisci_prompt", costruisci_spia)
    monkeypatch.setattr(chat, "estrai_entita", lambda *a, **k: [])
    monkeypatch.setattr(chat, "chiedi_mistral", mistral_finto)
    monkeypatch.setattr(ai_gateway, "_anthropic_stream", stream_finto)
    monkeypatch.setattr(chat, "log_evento", lambda *a, **k: 1)
    monkeypatch.setattr(chat, "_check_rate_limit", lambda *a, **k: True)
    monkeypatch.setattr(chat, "_check_rate_limit_ai", lambda *a, **k: True)
    monkeypatch.setattr(chat, "_gate_trial_chat", lambda *a, **k: (None, None, {"piano": "free"}))
    monkeypatch.setattr(grounding_bar_bakery, "grounding_per_richiesta", lambda *a, **k: [])
    for nome in ("_contesto_ricette_abbinamenti", "_contesto_memoria_utente",
                 "_contesto_knowledge_module", "_contesto_manifest"):
        monkeypatch.setattr(chat, nome, lambda *a, **k: "")
    app = flask.Flask(__name__)
    app.register_blueprint(chat.bp)
    st["c"] = app.test_client()
    return st


def _eventi(r):
    out = []
    for riga in r.get_data(as_text=True).splitlines():
        if riga.startswith("data: "):
            out.append(json.loads(riga[6:]))
    return out


def _chiedi(b):
    return b["c"].post("/chiedi", json={"domanda": DOMANDA, "lang": "it"})


def _stream(b):
    return b["c"].post("/chiedi/stream?lang=it", json={"domanda": DOMANDA})


def test_la_domanda_non_scatta_guida_ne_meta():
    """Precondizione: la domanda arriva davvero al retrieval su entrambi i percorsi."""
    assert not chat._guida_risposta(DOMANDA, "it")[0]


def test_chiedi_ripiega_su_contesto_vuoto(banco):
    r = _chiedi(banco)
    assert r.status_code == 200, r.get_data(as_text=True)[:300]
    assert r.get_json()["risposta"] == TESTO_FINTO
    assert banco["cerca"], "cerca_contesto non è stato chiamato: il caso non è riprodotto"
    assert len(banco["prompt"]) == 1 and banco["prompt"][0]["contesto"] == CONTESTO_VUOTO


def test_stream_ripiega_su_contesto_vuoto_senza_errore(banco):
    r = _stream(banco)
    assert r.status_code == 200
    ev = _eventi(r)
    errori = [e for e in ev if e.get("tipo") == "error"]
    assert errori == [], f"/chiedi/stream va in errore: {errori}"
    assert ev[-1] == {"tipo": "done"}
    assert "".join(e["delta"] for e in ev if e.get("tipo") == "token") == TESTO_FINTO
    assert banco["cerca"], "cerca_contesto non è stato chiamato: il caso non è riprodotto"
    assert len(banco["prompt"]) == 1 and banco["prompt"][0]["contesto"] == CONTESTO_VUOTO
    assert not any(e.get("tipo") == "widget" for e in ev)    # nessun fenomeno -> nessuna card


def test_stesso_contesto_e_stesso_prompt_sui_due_percorsi(banco):
    assert _chiedi(banco).status_code == 200
    r = _stream(banco)
    assert not [e for e in _eventi(r) if e.get("tipo") == "error"]
    p_chiedi, p_stream = banco["prompt"]
    assert p_chiedi["contesto"] == p_stream["contesto"] == CONTESTO_VUOTO
    assert p_chiedi["contesto"] is not p_stream["contesto"]       # oggetti nuovi, mai condivisi
    assert (p_chiedi["domanda"], p_chiedi["lang"]) == (p_stream["domanda"], p_stream["lang"])
    assert p_chiedi["testo"] == p_stream["testo"]                 # stesso prompt costruito


def test_al_modello_arriva_lo_stesso_testo(banco):
    """Unica differenza voluta: lo stream divide il prompt al separatore «CONTESTO DAL GRAFO»
    (regole statiche nel blocco system con cache, il resto nel messaggio). Riunito, è identico
    a quello che /chiedi passa al modello."""
    assert _chiedi(banco).status_code == 200
    assert not [e for e in _eventi(_stream(banco)) if e.get("tipo") == "error"]   # consuma lo stream
    (testo_chiedi,) = banco["mistral"]
    (chiamata,) = banco["stream"]
    msg = chiamata["messages"][-1]["content"]
    assert chiamata["system"] and msg.startswith("CONTESTO DAL GRAFO:\n")
    assert chiamata["system"] + "\n\n" + msg == testo_chiedi
