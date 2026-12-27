"""Shelf life mancante non è mai «verde» (difetto trovato il 23/12).

/v1/cifra/ingrediente/<id> (dati operativi per food cost + HACCP, consumato da Cifra) metteva
shelf_life_giorni = 999 quando il dato mancava, e il semaforo_haccp usciva «verde».
Regola: un dato mancante non diventa mai «sicuro».
  - dato mancante/non valido -> shelf_life_giorni null, semaforo «non_valutabile», motivo it/en/es;
  - dato presente e valido   -> comportamento invariato (soglie 2/7 giorni);
  - stessa forma della risposta: tutti i campi di prima restano, se ne aggiungono solo di nuovi.
Niente DB reale: il grafo è un sqlite in memoria passato con monkeypatch.
"""
import json
import math
import sqlite3
from aiuto_decoratore_finto import ponte_finto  # D0 M3

import pytest
from flask import Flask

import db
from routes.misc import bp as bp_misc

CAMPI_DI_PRIMA = {"nome", "yield_perc", "scarto_perc", "moltiplicatore_costo_reale", "allergeni",
                  "shelf_life_giorni", "conservazione", "semaforo_haccp", "stagione"}


def _grafo(nodi):
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.execute("CREATE TABLE nodes (id TEXT, name TEXT, type TEXT, data TEXT)")
    for nid, nome, data in nodi:
        con.execute("INSERT INTO nodes VALUES (?,?,?,?)",
                    (nid, nome, "Ingrediente", data if isinstance(data, str) else json.dumps(data)))
    return con


@pytest.fixture
def chiedi(monkeypatch):
    app = Flask(__name__)
    app.register_blueprint(bp_misc)
    app.config["TESTING"] = True
    client = app.test_client()
    monkeypatch.setenv("MATTER_SERVICE_KEY", "chiave-solo-test")   # D0 M0: rotta con credenziali
    ponte_finto(monkeypatch)   # D0 M3: corpo della rotta, autorizzazione senza database

    def _chiedi(data):
        monkeypatch.setattr(db, "carica_grafo", lambda: _grafo([("ing-x", "Ingrediente X", data)]))
        r = client.get("/v1/cifra/ingrediente/ing-x",
                       headers={"Authorization": "Bearer chiave-solo-test"})
        assert r.status_code == 200, r.get_data(as_text=True)
        return r.get_json()
    return _chiedi


def _motivo_ok(m):
    assert isinstance(m, dict) and set(m) == {"it", "en", "es"}
    assert all(isinstance(v, str) and len(v) > 20 for v in m.values())


# ── dato mancante -> mai verde ────────────────────────────────────────────────

@pytest.mark.parametrize("data", [
    {"operativo": {"yield": 90, "allergeni": ["latte"]}},          # manca solo la shelf life
    {"operativo": {"yield": 90, "shelf_life_giorni": None}},       # null esplicito
    {"operativo": {}},                                              # operativo vuoto
    {"operativo": None},                                            # operativo null
    {"categoria": "formaggio"},                                     # nessun operativo
    {},                                                             # nodo senza dati
], ids=["manca_shelf", "shelf_null", "op_vuoto", "op_null", "senza_operativo", "senza_dati"])
def test_shelf_life_mancante_non_valutabile_mai_verde(chiedi, data):
    j = chiedi(data)
    assert j["semaforo_haccp"] == "non_valutabile"
    assert j["semaforo_haccp"] != "verde"
    assert j["shelf_life_giorni"] is None
    _motivo_ok(j["shelf_life_motivo"])
    assert "non valutabile" in j["shelf_life_motivo"]["it"].lower()
    assert CAMPI_DI_PRIMA <= set(j)


@pytest.mark.parametrize("valore", ["10", "", True, -3, "molti", [5], {"giorni": 5}],
                         ids=["stringa_num", "stringa_vuota", "bool", "negativo", "testo", "lista", "dict"])
def test_shelf_life_non_valida_non_valutabile(chiedi, valore):
    j = chiedi({"operativo": {"shelf_life_giorni": valore}})
    assert j["semaforo_haccp"] == "non_valutabile"
    assert j["shelf_life_giorni"] is None
    _motivo_ok(j["shelf_life_motivo"])


@pytest.mark.parametrize("testo", ['{"operativo": {"shelf_life_giorni": NaN}}',
                                   '{"operativo": {"shelf_life_giorni": Infinity}}'],
                         ids=["nan", "infinito"])
def test_shelf_life_non_finita_non_valutabile(chiedi, testo):
    # json di Python accetta NaN/Infinity: NaN fa fallire ogni confronto e cadeva su «verde».
    j = chiedi(testo)
    assert j["semaforo_haccp"] == "non_valutabile"
    assert j["shelf_life_giorni"] is None


# ── dato presente -> comportamento invariato ─────────────────────────────────

@pytest.mark.parametrize("giorni,atteso", [(0, "rosso"), (1, "rosso"), (2, "rosso"), (2.5, "giallo"),
                                           (3, "giallo"), (7, "giallo"), (8, "verde"), (365, "verde")])
def test_shelf_life_presente_soglie_invariate(chiedi, giorni, atteso):
    j = chiedi({"operativo": {"yield": 80, "scarto_perc": 20, "shelf_life_giorni": giorni,
                              "conservazione": "0-4°C", "allergeni": ["pesce"], "stagione": "anno"}})
    assert j["semaforo_haccp"] == atteso
    assert j["shelf_life_giorni"] == giorni
    assert j.get("shelf_life_motivo") is None   # .get: guardia valida anche sul codice di prima


def test_dato_presente_risposta_identica_a_prima(chiedi):
    j = chiedi({"operativo": {"yield": 80, "scarto_perc": 20, "shelf_life_giorni": 4,
                              "conservazione": "0-4°C", "allergeni": ["pesce"], "stagione": "anno"}})
    prima = {"nome": "Ingrediente X", "yield_perc": 80, "scarto_perc": 20,
             "moltiplicatore_costo_reale": 1.25, "allergeni": ["pesce"], "shelf_life_giorni": 4,
             "conservazione": "0-4°C", "semaforo_haccp": "giallo", "stagione": "anno"}
    assert {k: j[k] for k in CAMPI_DI_PRIMA} == prima


def test_dato_presente_solo_campi_additivi_nuovi(chiedi):
    j = chiedi({"operativo": {"yield": 80, "shelf_life_giorni": 4, "allergeni": ["pesce"]}})
    assert set(j) - CAMPI_DI_PRIMA == {"shelf_life_motivo", "allergeni_stato", "allergeni_motivo"}
    assert j["allergeni_stato"] == "da_grafo" and j["allergeni_motivo"] is None


# ── allergeni: [] per dato mancante non vuol dire «senza allergeni» ──────────

def test_allergeni_mancanti_segnati_non_verificati(chiedi):
    j = chiedi({"operativo": {"shelf_life_giorni": 4}})
    assert j["allergeni"] == []                       # stessa forma di prima
    assert j["allergeni_stato"] == "non_verificati"
    _motivo_ok(j["allergeni_motivo"])


def test_allergeni_lista_vuota_dichiarata_resta_da_grafo(chiedi):
    j = chiedi({"operativo": {"shelf_life_giorni": 4, "allergeni": []}})
    assert j["allergeni"] == [] and j["allergeni_stato"] == "da_grafo"


def test_knowledge_bus_allergeni_mancanti_non_verificati():
    from knowledge_bus import knowledge_bus
    out = knowledge_bus("Ingrediente X", {}, layers=["products"])["knowledge_layers"]["products"]
    assert out["allergeni"] == [] and out["allergeni_stato"] == "non_verificati"
    out = knowledge_bus("X", {"operativo": {"allergeni": ["latte"]}}, layers=["products"])
    assert out["knowledge_layers"]["products"]["allergeni_stato"] == "da_grafo"


# ── funzione pura ─────────────────────────────────────────────────────────────

def test_funzione_pura_mai_verde_senza_dato():
    from semaforo_haccp import valuta_shelf_life
    for op in (None, {}, {"shelf_life_giorni": None}, {"shelf_life_giorni": math.nan},
               {"shelf_life_giorni": math.inf}, {"shelf_life_giorni": -1}, "testo"):
        sl, sem, mot = valuta_shelf_life(op)
        assert sl is None and sem == "non_valutabile" and mot is not None
