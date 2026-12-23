# -*- coding: utf-8 -*-
"""Scheda ingrediente: la riga sotto il nome (lab-cat) mostra la categoria di cucina
pulita, non l'etichetta grezza di data.categoria (PR famiglie-cucina, 22-12).

Prima (master): /v1/ingrediente/whisky -> la scheda stampa «alcoholic beverage»;
il caffè di origine stampa «cereali».
Dopo: l'API aggiunge «categoria_cucina» {slug,it,en,es} (None se «Altro») e la
scheda stampa solo quella. «categoria» grezza resta per chi la usa già (fusione, ponte)."""
import re

import pytest

import db
from js_funzioni import leggi


class _R:
    def __init__(self, righe):
        self._r = righe

    def fetchall(self):
        return self._r


class _Grafo:
    def __init__(self, nodi):
        self.nodi = nodi

    def execute(self, sql, params=()):
        assert sql.lstrip().upper().startswith("SELECT"), "solo letture"
        if "id=? OR LOWER(name)=LOWER(?)" in sql:
            q = str(params[0]).lower()
            return _R([n for n in self.nodi if n[1].lower() == q][:1])
        return _R([])


@pytest.fixture
def client(monkeypatch):
    from app import app
    app.config["TESTING"] = True
    g = _Grafo([
        ("ing-whisky", "whisky", {"categoria": "alcoholic beverage"}),
        ("ing-caffe", "Caffè Bolivia", {"categoria": "cereali"}),
        ("ahn_spike", "spike", {"categoria": "plant"}),
    ])
    monkeypatch.setattr(db, "carica_grafo", lambda: g)
    return app.test_client()


def test_api_scheda_porta_la_categoria_pulita(client):
    d = client.get("/v1/ingrediente/whisky").get_json()
    assert d["categoria"] == "alcoholic beverage"          # la grezza resta, per gli altri usi
    assert d["categoria_cucina"] == {"slug": "bevande_alcoliche", "it": "Bevande alcoliche",
                                     "en": "Alcoholic drinks", "es": "Bebidas alcohólicas"}
    d = client.get("/v1/ingrediente/Caffè Bolivia").get_json()
    assert d["categoria_cucina"]["slug"] == "caffe_te"
    d = client.get("/v1/ingrediente/spike").get_json()
    assert d["categoria_cucina"] is None                   # ambiguo -> nessuna riga


def test_la_riga_lab_cat_usa_solo_la_categoria_pulita():
    t = leggi("templates/lab-esperimento.html")
    righe = [r for r in t.splitlines() if 'class="lab-cat"' in r and "renderLista" not in r]
    scheda = [r for r in righe if "categoria" in r]
    assert scheda, "riga lab-cat della scheda non trovata"
    assert all("ingr.categoria_cucina" in r for r in scheda), scheda
    assert not re.search(r"lab-cat\">'\+esc\(cat\)", t)


def test_la_categoria_grezza_resta_per_chi_la_usa():
    """La riga lab-cat usa la categoria pulita, ma il campo grezzo serve ancora:
    la scheda decide se l'ingrediente esiste anche da ingr.categoria, e la vecchia /app
    lo mostra nella testata. Se qualcuno lo togliesse dall'API, questi si romperebbero."""
    lab = leggi("templates/lab-esperimento.html")
    assert re.search(r"var reale = ingr && !ingr\.errore && \(ingr\.nome \|\| ingr\.categoria", lab)
    assert "(d.categoria?' · '+e(d.categoria):'')" in leggi("static/matter.js")
