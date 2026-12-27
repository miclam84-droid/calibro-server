# -*- coding: utf-8 -*-
"""Anomalie che c'erano GIÀ su master b51ce06, trovate dalla revisione interna della #867 (27/12),
stessa area e di sicurezza. Niente DB.
  - «pasta al huevo», «egg», «yolk», «yema», «clara»: uova in inglese/spagnolo non riconosciute;
  - pasta ripiena senza Glutine («cappelletti in brodo» senza glutine: sì) e senza Uova possibili
    (la sfoglia della pasta ripiena è spesso all'uovo);
  - «crema pasticciera» (con la i) senza Latte → «senza lattosio: sì»;
  - «gnocchi» vegani (gli gnocchi di patate spesso contengono uovo).
(«Scotch egg» senza allergeni: vedi tests/test_allergeni_revisione_interna_867.py, D2.)"""
import pytest

from routes.allergeni import analizza_allergeni, analizza_dieta


def _certi(nome):
    return set(analizza_allergeni([nome])["allergeni"])


def _presenti(nome):
    r = analizza_allergeni([nome])
    return set(r["allergeni"]) | {p["id"] for p in r["possibili"]}


def _stato(nome):
    return analizza_dieta([nome])["stato"]


# ── uova in inglese e spagnolo ────────────────────────────────────────────────────────────
@pytest.mark.parametrize("nome", ["egg", "eggs", "Egg", "egg yolk", "egg white", "fried egg",
                                  "Egg, whole, raw, fresh", "huevo", "huevos", "huevos rotos", "yolk",
                                  "yolks", "yema", "yemas de huevo", "clara de huevo", "claras de huevo",
                                  "pasta al huevo"])
def test_uova_in_inglese_e_spagnolo(nome):
    assert 3 in _certi(nome), nome
    assert _stato(nome)["vegano"] == "no", nome


@pytest.mark.parametrize("nome", ["egg noodles", "fideos al huevo", "huevos rotos", "milk bread", "fried egg"])
def test_parola_straniera_non_rende_riconosciuto_il_resto(nome):
    # l'allergene c'è, ma il resto del nome resta da verificare: nessun bollino «sì» per sbaglio
    st = _stato(nome)
    assert analizza_allergeni([nome])["informazione_insufficiente"], nome
    assert "si" not in (st["vegetariano"], st["senza_glutine"], st["senza_lattosio"]), (nome, st)


def test_clara_da_sola_resta_da_verificare():
    # «clara» in Spagna è anche birra con limonata: da sola non è un uovo né un ingrediente noto
    assert analizza_allergeni(["clara"])["informazione_insufficiente"]
    assert _stato("clara")["senza_glutine"] != "si"


@pytest.mark.parametrize("nome", ["eggplant", "eggplants"])
def test_eggplant_non_e_uovo(nome):
    assert 3 not in _certi(nome), nome


# ── pasta ripiena: Glutine certo, Uova possibili ──────────────────────────────────────────
@pytest.mark.parametrize("nome", ["tortellini", "tortellini in brodo", "cappelletti", "cappelletti in brodo",
                                  "agnolotti", "anolini", "cappellacci di zucca", "ravioli", "tortelli",
                                  "tortelloni", "mezzelune", "casoncelli", "pansoti", "culurgiones"])
def test_pasta_ripiena_glutine_certo(nome):
    assert 1 in _certi(nome), nome
    assert _stato(nome)["senza_glutine"] == "no", nome


@pytest.mark.parametrize("nome", ["tortellini", "tortellini in brodo", "cappelletti in brodo", "agnolotti",
                                  "anolini", "cappellacci di zucca", "ravioli", "tortelli di zucca",
                                  "tortelloni ricotta e spinaci", "mezzelune", "casoncelli", "pansoti"])
def test_pasta_ripiena_uova_almeno_possibili(nome):
    assert 3 in _presenti(nome), nome


# ── crema pasticciera e varianti ──────────────────────────────────────────────────────────
@pytest.mark.parametrize("nome", ["crema pasticcera", "crema pasticciera", "crema pasticera",
                                  "crema pasticiera", "crema pasticciera in polvere"])
def test_crema_pasticcera_uova_e_latte(nome):
    assert {3, 7} <= _certi(nome), nome
    assert _stato(nome)["senza_lattosio"] == "no", nome
    assert 1 in _presenti(nome), nome          # farina o amido: Glutine possibile, come prima


# ── gnocchi ───────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("nome", ["gnocchi", "gnocchi di patate", "gnocchi alla romana", "gnocchi di zucca",
                                  "gnocchetti"])
def test_gnocchi_non_vegani(nome):
    assert _stato(nome)["vegano"] != "si", nome
    assert 3 in _presenti(nome), nome


def test_gnocchi_alla_romana_latte_almeno_possibile():
    assert 7 in _presenti("gnocchi alla romana")
