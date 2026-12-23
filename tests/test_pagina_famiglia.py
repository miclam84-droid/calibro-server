# -*- coding: utf-8 -*-
"""/famiglie e /v1/famiglie per CATEGORIA DI CUCINA (PR famiglie-cucina, 22-12).

Prima (master): raggruppava per data.tassonomia.famiglia (vuota ovunque -> tutto
«Non classificato»), contava anche i 309 nodi tecnici solo_motore e contava i nodi
mentre l'elenco deduplicava i nomi (conteggi ≠ elenchi).
Dopo: categorie di cucina da categorie_cucina.py, solo_motore esclusi, un ingrediente
conta una volta, conteggio = lunghezza dell'elenco, ogni ingrediente apre /lab/<nome>.
Nodi finti, niente DB."""
import json
import os

import pytest

from routes import pagina_famiglia as pf
from categorie_cucina import ALTRO

RADICE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _grafo():
    return [
        ("pomodoro", {"categoria": "ortaggio", "nome_i18n": {"en": "tomato", "es": "tomate"}}),
        ("Pomodoro", {"categoria": "ortaggio"}),                       # doppione (Ingrediente+Prodotto)
        ("zucchina", json.dumps({"categoria": "ortaggi"})),            # data come stringa JSON
        ("whisky", {"categoria": "alcoholic beverage"}),
        ("Caffè Bolivia", {"categoria": "cereali"}),
        ("Miele millefiori", {"categoria": "cereali"}),
        ("farro", {"categoria": "cereali"}),
        ("pecorino", {}),                                              # vuoto -> eccezione per nome
        ("bell_pepper", {"categoria": "vegetable", "solo_motore": True}),   # tecnico: fuori
        ("black_pepper", {"categoria": "spice", "solo_motore": False}),    # valorizzato anche false: fuori
        ("feces", {"categoria": "animal product"}),                    # non alimento: fuori
        ("spike", {"categoria": "plant"}),                             # ambiguo -> Altro (regola 3, 23-12)
        ("", {"categoria": "ortaggio"}),                               # senza nome: fuori
    ]


def test_solo_motore_e_non_alimenti_esclusi():
    nomi = {r["nome"] for r in pf._righe_ingredienti(_grafo()).values()}
    assert "bell_pepper" not in nomi and "black_pepper" not in nomi
    assert "feces" not in nomi
    assert "spike" in nomi


def test_conteggi_tornano_con_gli_elenchi():
    cats = pf._aggrega_categorie(_grafo())
    per = {c["slug"]: c["conteggio"] for c in cats}
    assert per == {"ortaggi": 2, "bevande_alcoliche": 1, "caffe_te": 1, "zuccheri": 1,
                   "cereali": 1, "latte_formaggi": 1, ALTRO: 1}
    for c in cats:
        assert c["conteggio"] == len(pf._ingredienti_di_categoria(_grafo(), c["slug"])), c["slug"]
    totale = sum(per.values())
    assert totale == len(pf._righe_ingredienti(_grafo())) == 8


def test_caffe_e_miele_non_in_cereali():
    cereali = [i["nome"] for i in pf._ingredienti_di_categoria(_grafo(), "cereali")]
    assert cereali == ["farro"]


def test_ordine_fisso_altro_in_fondo_e_nomi_in_tre_lingue():
    cats = pf._aggrega_categorie(_grafo())
    assert cats[0]["slug"] == "ortaggi"
    assert cats[-1]["slug"] == ALTRO
    assert cats[0]["nome"] == {"it": "Ortaggi", "en": "Vegetables", "es": "Hortalizas"}


def test_nomi_tradotti_ma_link_col_nome_italiano():
    it = pf._ingredienti_di_categoria(_grafo(), "ortaggi", "it")
    en = pf._ingredienti_di_categoria(_grafo(), "ortaggi", "en")
    assert [i["mostra"] for i in it] == ["pomodoro", "zucchina"]
    assert {"nome": "pomodoro", "mostra": "tomato"} in en


def test_etichette_non_in_tabella():
    nodi = _grafo() + [("x", {"categoria": "etichetta nuova"}), ("y", {"categoria": "etichetta nuova"})]
    assert pf._etichette_non_in_tabella(nodi) == [{"etichetta": "etichetta nuova", "ingredienti": 2}]


# ── endpoint (Flask, lettura finta) ──────────────────────────────────────────────

@pytest.fixture
def client(monkeypatch):
    import flask
    monkeypatch.setattr(pf, "_leggi_nodi_ingrediente", lambda: _grafo())
    app = flask.Flask("famiglie_prova", root_path=RADICE, template_folder="templates")
    app.register_blueprint(pf.bp_famiglia)
    return app.test_client()


def test_v1_famiglie(client):
    d = client.get("/v1/famiglie").get_json()
    assert d["totale_ingredienti"] == 8
    assert d["totale_categorie"] == 6
    assert d["in_altro"] == 1
    assert sum(c["conteggio"] for c in d["categorie"]) == d["totale_ingredienti"]
    nomi = json.dumps([c["nome"] for c in d["categorie"]]).lower()
    for grezza in ("alcoholic beverage", "plant", "cereali", "animal product"):
        assert '"%s"' % grezza not in nomi
    assert "famiglie" not in d                       # niente più chiave botanica


def test_v1_famiglia_dettaglio_e_lingua(client):
    d = client.get("/v1/famiglia/ortaggi?lang=es").get_json()
    assert d["titolo"] == "Hortalizas" and d["conteggio"] == 2
    assert {"nome": "pomodoro", "mostra": "tomate"} in d["ingredienti"]
    assert client.get("/v1/famiglia/solanaceae").status_code == 404


def test_db_assente(monkeypatch, client):
    monkeypatch.setattr(pf, "_leggi_nodi_ingrediente", lambda: None)
    assert client.get("/v1/famiglie").get_json()["categorie"] == []


def test_sql_esclude_solo_motore(monkeypatch):
    """La SELECT vera porta la stessa clausola di /v1/copertura-stato."""
    import routes.criteri as criteri
    eseguite = []

    class Cur:
        def execute(self, sql, params=()):
            eseguite.append(sql)
        def fetchall(self):
            return [("pomodoro", {"categoria": "ortaggio"})]
        def close(self):
            pass

    class Conn:
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def cursor(self):
            return Cur()

    monkeypatch.setattr(criteri, "DATABASE_URL", "postgres://finto")
    monkeypatch.setattr(pf, "connessione", lambda: Conn())
    assert pf._leggi_nodi_ingrediente() == [("pomodoro", {"categoria": "ortaggio"})]
    assert "(data->>'solo_motore') IS NULL" in eseguite[0]
    assert eseguite[0].lstrip().upper().startswith("SELECT")


# ── pagina ──────────────────────────────────────────────────────────────────────

def test_pagina_nel_design_attuale_senza_gergo(client):
    r = client.get("/famiglie")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "/static/matter3.css" in html and "matter2.css" not in html
    assert "/static/i18n-nuovo.js" in html
    assert 'name="robots"' not in html
    assert """href="/lab/'+encodeURIComponent(i.nome)""" in html
    basso = html.lower()
    for gergo in ("botanica", "wikidata", "tassonomia", "solo_motore", "endpoint", "grafo", "/ingrediente/"):
        assert gergo not in basso, gergo
    for lingua in ("en:", "es:"):
        assert lingua in html
