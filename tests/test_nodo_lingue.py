"""/nodo: solo le lingue it, en, es (revisore 19/12 notte: «accetto la whitelist it, en, es come
correzione separata»). Qualunque altro ?lang= vale it.

Perché: la scheda AI di un nodo è salvata nel nodo con la chiave risposta_cache_<lang>, con lang
preso così com'è dall'indirizzo. Un ?lang= sempre diverso era sempre «senza cache»: una chiamata
AI e una scrittura nel nodo a ogni richiesta.

Nessun Postgres, nessuna rete, nessuna AI vera: tutto finto (mock)."""
import copy
import json

import flask
import pytest

import routes.chat as chat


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
        self.scritture = []

    def execute(self, sql, params=()):
        s = sql.strip()
        if s.startswith("SELECT * FROM nodes WHERE id="):
            return _Ris(copy.deepcopy(self.nodi.get(params[0])))
        if s.startswith("UPDATE nodes SET data="):
            self.scritture.append(json.loads(params[0]))
        return _Ris()


NODO = {"id": "fen-maillard", "name": "Maillard", "type": "Fenomeno",
        "data": {"risposta_cache_it": "Scheda in italiano.",
                 "risposta_cache_en": "Card in English.",
                 "risposta_cache_es": "Ficha en español."}}
NODO_VUOTO = {"id": "fen-emulsione", "name": "Emulsione", "type": "Fenomeno", "data": {}}


@pytest.fixture
def nodo(monkeypatch):
    stato = {"ai": 0, "lang_prompt": []}
    grafo = GrafoFinto({"fen-maillard": NODO, "fen-emulsione": NODO_VUOTO})

    def ai(*a, **k):
        stato["ai"] += 1
        return "risposta AI"

    def prompt(domanda, contesto, lang="it"):
        stato["lang_prompt"].append(lang)
        return "prompt"

    monkeypatch.setattr(chat, "carica_grafo", lambda: grafo)
    monkeypatch.setattr(chat, "chiedi_mistral", ai)
    monkeypatch.setattr(chat, "cerca_contesto", lambda d, t: {"fenomeni": [
        {"id": "fen-x", "name": t, "data": {}, "collegamenti": []}]})
    monkeypatch.setattr(chat, "costruisci_prompt", prompt)
    monkeypatch.setattr(chat, "log_evento", lambda *a, **k: None)
    app = flask.Flask(__name__)
    app.register_blueprint(chat.bp)
    stato["client"] = app.test_client()
    stato["grafo"] = grafo
    return stato


@pytest.mark.parametrize("lang,attesa", [
    ("it", "Scheda in italiano."), ("en", "Card in English."), ("es", "Ficha en español."),
])
def test_lingue_ammesse_usano_la_loro_cache(nodo, lang, attesa):
    r = nodo["client"].post(f"/nodo?lang={lang}", json={"id": "fen-maillard"})
    assert r.status_code == 200
    assert r.get_json()["risposta"] == attesa
    assert nodo["ai"] == 0 and nodo["grafo"].scritture == []


@pytest.mark.parametrize("lang", ["zz", "fr", "it-x", "xx" * 40, "../it", ""])
def test_lingua_non_ammessa_vale_it(nodo, lang):
    r = nodo["client"].post(f"/nodo?lang={lang}", json={"id": "fen-maillard"})
    assert r.status_code == 200
    assert r.get_json()["risposta"] == "Scheda in italiano."
    assert nodo["ai"] == 0                       # niente AI per una lingua inventata
    assert nodo["grafo"].scritture == []         # niente chiave di cache nuova nel nodo


def test_senza_lang_vale_it(nodo):
    r = nodo["client"].post("/nodo", json={"id": "fen-maillard"})
    assert r.get_json()["risposta"] == "Scheda in italiano."


def test_maiuscole_accettate(nodo):
    r = nodo["client"].post("/nodo?lang=EN", json={"id": "fen-maillard"})
    assert r.get_json()["risposta"] == "Card in English."


def test_molte_lingue_inventate_una_sola_chiave_di_cache(nodo):
    # nodo senza cache: la prima richiesta genera e salva risposta_cache_it, le altre la riusano
    for i in range(20):
        nodo["client"].post(f"/nodo?lang=l{i}", json={"id": "fen-emulsione"})
    assert nodo["lang_prompt"] and set(nodo["lang_prompt"]) == {"it"}
    chiavi = {k for s in nodo["grafo"].scritture for k in s if k.startswith("risposta_cache_")}
    assert chiavi == {"risposta_cache_it"}
