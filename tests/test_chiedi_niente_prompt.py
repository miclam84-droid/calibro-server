"""/chiedi e /nodo non restituiscono più il prompt interno (A-3, collaudo 22/12).

Prima la risposta JSON conteneva «prompt_costruito»: il prompt intero (regole, contesto del
grafo, memoria dell'utente), circa 11.500 caratteri, a chiunque, anche anonimo. Nessuna pagina
lo leggeva. Ora non c'è più: né il campo né il suo testo.

Nessun Postgres, nessuna rete, nessuna AI vera: tutto finto (mock). Il prompt finto contiene un
marcatore riconoscibile; si controlla che non compaia da nessuna parte nella risposta."""
import copy
import json
import os
import re

import flask
import pytest

import routes.chat as chat
from js_funzioni import RADICE

SEGRETO = "REGOLE-INTERNE-SEGRETE-7f3a"
PROMPT_FINTO = SEGRETO + " istruzioni di sistema\n\nCONTESTO DAL GRAFO:\nfenomeno finto " + SEGRETO


class _Ris:
    def __init__(self, uno=None):
        self._uno = uno

    def fetchone(self):
        return self._uno

    def fetchall(self):
        return []


class GrafoFinto:
    def __init__(self, nodi):
        self.nodi = nodi

    def execute(self, sql, params=()):
        s = sql.strip()
        if s.startswith("SELECT * FROM nodes WHERE id="):
            return _Ris(copy.deepcopy(self.nodi.get(params[0])))
        return _Ris()


NODO = {"id": "fen-maillard", "name": "Maillard", "type": "Fenomeno",
        "data": {"risposta_cache_it": "Scheda in italiano."}}
NODO_SENZA_CACHE = {"id": "fen-emulsione", "name": "Emulsione", "type": "Fenomeno", "data": {}}


def _contesto_finto(*a, **k):
    return {"fenomeni": [{"id": "fen-x", "name": "Fenomeno finto", "data": {"target": "65-70°C"},
                          "collegamenti": []}]}


@pytest.fixture
def client(monkeypatch):
    stato = {"ai": 0}
    grafo = GrafoFinto({"fen-maillard": NODO, "fen-emulsione": NODO_SENZA_CACHE})

    def ai(*a, **k):
        stato["ai"] += 1
        return "Risposta finta di Matter."

    monkeypatch.setattr(chat, "carica_grafo", lambda: grafo)
    monkeypatch.setattr(chat, "chiedi_mistral", ai)
    monkeypatch.setattr(chat, "costruisci_prompt", lambda *a, **k: PROMPT_FINTO)
    monkeypatch.setattr(chat, "cerca_contesto", _contesto_finto)
    monkeypatch.setattr(chat, "cerca_fuzzy", _contesto_finto)
    monkeypatch.setattr(chat, "estrai_entita", lambda *a, **k: [])
    monkeypatch.setattr(chat, "log_evento", lambda *a, **k: 1)
    monkeypatch.setattr(chat, "_check_rate_limit", lambda *a, **k: True)
    monkeypatch.setattr(chat, "_check_rate_limit_ai", lambda *a, **k: True)
    monkeypatch.setattr(chat, "_gate_trial_chat", lambda *a, **k: (None, None, {"piano": "free"}))
    for nome in ("_contesto_ricette_abbinamenti", "_contesto_memoria_utente",
                 "_contesto_knowledge_module", "_contesto_manifest"):
        monkeypatch.setattr(chat, nome, lambda *a, **k: "")
    import utils
    monkeypatch.setattr(utils, "limite_ai_rotta", lambda *a, **k: None)
    app = flask.Flask(__name__)
    app.register_blueprint(chat.bp)
    stato["c"] = app.test_client()
    return stato


def _senza_prompt(r):
    assert r.status_code == 200, r.get_data(as_text=True)[:300]
    d = r.get_json()
    testo = r.get_data(as_text=True)
    assert "prompt_costruito" not in d, "il prompt interno è ancora nella risposta pubblica"
    assert SEGRETO not in testo, "un pezzo del prompt interno è ancora nella risposta pubblica"
    assert "CONTESTO DAL GRAFO" not in testo
    return d


def test_chiedi_non_restituisce_il_prompt(client):
    r = client["c"].post("/chiedi", json={"domanda": "Perché la maionese impazzisce a 30 gradi?", "lang": "it"},
                         headers={"X-Device-Id": "11111111-1111-4111-8111-111111111111"})
    d = _senza_prompt(r)
    assert client["ai"] == 1
    assert d["risposta"] == "Risposta finta di Matter."     # il resto della risposta resta uguale
    assert d["trovato"] == ["Fenomeno finto"]


def test_nodo_dalla_cache_non_restituisce_il_prompt(client):
    d = _senza_prompt(client["c"].post("/nodo", json={"id": "fen-maillard"}))
    assert d["risposta"] == "Scheda in italiano." and client["ai"] == 0


def test_nodo_con_ai_non_restituisce_il_prompt(client):
    d = _senza_prompt(client["c"].post("/nodo", json={"id": "fen-emulsione"}))
    assert d["risposta"] == "Risposta finta di Matter." and client["ai"] == 1


def test_nessuna_rotta_pubblica_ha_il_campo_nel_codice():
    """Nessun jsonify del codice di produzione espone più «prompt_costruito»."""
    for cartella in ("routes",):
        for nome in os.listdir(os.path.join(RADICE, cartella)):
            if nome.endswith(".py"):
                with open(os.path.join(RADICE, cartella, nome), encoding="utf-8") as f:
                    assert "prompt_costruito" not in f.read(), nome


def test_nessuna_pagina_leggeva_il_campo():
    """Togliere il campo non rompe nessuna pagina: nessun template o JS lo legge."""
    trovati = []
    for cartella in ("templates", "static"):
        for radice, _d, files in os.walk(os.path.join(RADICE, cartella)):
            for nome in files:
                if nome.endswith((".html", ".js")):
                    with open(os.path.join(radice, nome), encoding="utf-8", errors="ignore") as f:
                        if re.search(r"prompt_costruito", f.read()):
                            trovati.append(nome)
    assert trovati == []
