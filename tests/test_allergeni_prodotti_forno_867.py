# -*- coding: utf-8 -*-
"""Difetti già su master b51ce06 trovati dalla verifica interna della #867 (giro 3), famiglia della
«composizione ignota». Niente DB.
  - «biscotti», «torta» (anche «torta salata») vegani: un prodotto da forno generico ha di solito
    uova, burro o latte → vegano/vegetariano non determinabili, da verificare, Uova e Latte possibili;
  - prodotti da forno non riconosciuti (ciambella, plumcake, muffin, pancake, waffle, crêpe, cake,
    cookie, shortbread, frollini, cupcake, cheesecake): Glutine certo (farina di grano per definizione),
    Uova e Latte possibili, sempre da verificare;
  - «porridge» senza Glutine e «senza glutine: sì»: è avena (Allegato II, punto 1) → Glutine certo;
  - «toast», «avocado toast» senza Glutine: è pane in cassetta → Glutine certo; il toast all'italiana
    ha prosciutto e formaggio → da verificare."""
import pytest

from routes.allergeni import analizza_allergeni, analizza_dieta


def _r(nome):
    return analizza_allergeni([nome])


def _presenti(nome):
    r = _r(nome)
    return set(r["allergeni"]) | {p["id"] for p in r["possibili"]}


def _stato(nome):
    return analizza_dieta([nome])["stato"]


FORNO = ["biscotti", "torta", "torta salata", "ciambella", "plumcake", "muffin", "pancake", "waffle",
         "crêpe", "crepes", "cake", "cookie", "cookies", "shortbread", "frollini", "cupcake", "cheesecake",
         "biscotti scozzesi", "torta scozzese", "torta scozzese di frutta"]


@pytest.mark.parametrize("nome", FORNO)
def test_prodotti_da_forno_generici_da_verificare(nome):
    r = _r(nome)
    assert 1 in r["allergeni"], nome
    assert {3, 7} <= _presenti(nome), nome
    assert r["informazione_insufficiente"], nome
    st = _stato(nome)
    assert "si" not in (st["vegano"], st["vegetariano"], st["senza_glutine"], st["senza_lattosio"]), (nome, st)


@pytest.mark.parametrize("nome", ["porridge", "porridge di avena", "porridge scozzese"])
def test_porridge_glutine_certo_mai_senza_glutine(nome):
    assert 1 in _r(nome)["allergeni"], nome
    assert _stato(nome)["senza_glutine"] == "no", nome


@pytest.mark.parametrize("nome", ["toast", "avocado toast", "toasts"])
def test_toast_glutine_certo_e_da_verificare(nome):
    r = _r(nome)
    assert 1 in r["allergeni"] and r["informazione_insufficiente"], nome
    st = _stato(nome)
    assert "si" not in (st["vegano"], st["vegetariano"], st["senza_glutine"]), (nome, st)


@pytest.mark.parametrize("nome", ["mandorle tostate", "pane tostato", "toasted almonds"])
def test_tostato_non_e_toast(nome):
    # «toast» a parola intera: «tostato», «toasted» non sono il toast
    assert not ({1} & set(_r(nome)["allergeni"])) or "pane" in nome, nome


@pytest.mark.parametrize("nome,attesi", [("crostata", {1, 3, 7}), ("brioche", {1, 3, 7}), ("frolla", {1, 3, 7}),
                                         ("pan di spagna", {1, 3})])
def test_prodotti_da_forno_gia_riconosciuti_invariati(nome, attesi):
    assert set(_r(nome)["allergeni"]) == attesi, nome
