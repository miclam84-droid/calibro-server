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


# ── Verifica interna, giro 4 (0f7e36c) ────────────────────────────────────────────────────
@pytest.mark.parametrize("nome", ["fishcake", "fishcakes", "fish cakes", "crab cakes", "salmon cakes",
                                  "potato cakes", "oatcake", "oatcakes", "cakes", "rice cake", "carrot cake"])
def test_cake_dentro_la_parola_resta_da_verificare(nome):
    # regressione di 49b2db3: «cake» dava Glutine anche dentro la parola, ma la regola «da verificare»
    # voleva «\bcake\b»: fishcake e crab cakes diventavano vegetariani senza Pesce/Crostacei
    r = _r(nome)
    assert r["informazione_insufficiente"], nome
    st = _stato(nome)
    assert st["vegano"] != "si" and st["vegetariano"] != "si", (nome, st)


COMPOSTI_GIRO4 = ["pizza", "pizza fritta", "pizza margherita", "pizza marinara", "pizza di scarola",
                  "tarallucci", "taralli", "arancini", "arancine", "supplì", "piadina", "pancarrè",
                  "pane in cassetta", "wafer", "cialde", "crackers", "castagnole"]


@pytest.mark.parametrize("nome", COMPOSTI_GIRO4)
def test_composti_giro4_mai_vegani_ne_vegetariani(nome):
    r = _r(nome)
    assert r["informazione_insufficiente"], nome
    st = _stato(nome)
    assert st["vegano"] != "si" and st["vegetariano"] != "si", (nome, st)


@pytest.mark.parametrize("nome", ["pizza", "pizza fritta", "pizza di scarola", "tarallucci", "taralli",
                                  "piadina", "pancarrè", "wafer", "crackers", "castagnole", "arancini"])
def test_composti_giro4_glutine_certo(nome):
    assert 1 in _r(nome)["allergeni"], nome
    assert _stato(nome)["senza_glutine"] == "no", nome


def test_pizza_di_scarola_pesce_possibile():
    assert 4 in _presenti("pizza di scarola")


@pytest.mark.parametrize("nome", ["arancini", "arancine", "supplì"])
def test_arancini_supplì_latte_uova_glutine_almeno_possibili(nome):
    assert {1, 3, 7} <= _presenti(nome), nome


@pytest.mark.parametrize("nome", ["tarallucci", "castagnole"])
def test_dolci_giro4_uova_e_latte_possibili(nome):
    assert {3, 7} <= _presenti(nome), nome


def test_castagne_restano_castagne():
    assert 1 not in _r("castagne")["allergeni"] and 1 not in _r("farina di castagne")["allergeni"]


# ── Verifica interna, giro 5 (5d5ea1d): stessa causa del «cake» ───────────────────────────
@pytest.mark.parametrize("nome", ["minisupplì", "cakepops", "cakeballs", "fortunecookie", "minimuffin",
                                  "miniwaffle", "minicrêpe", "superfrollini", "miniciambelle", "minicastagnole",
                                  "cupcakeria", "pancakeria", "minicookies", "cakery"])
def test_radici_composte_dentro_la_parola_da_verificare(nome):
    r = _r(nome)
    assert r["informazione_insufficiente"], nome
    st = _stato(nome)
    assert st["vegano"] != "si" and st["vegetariano"] != "si", (nome, st)


# Principio (giro 6): l'elenco delle radici NON è scritto qui a mano. Lo legge dal modulo
# (routes.allergeni._RADICI_COMPOSTE, la stessa lista da cui il codice costruisce le regole «da
# verificare» e «composizione ignota»). Per ogni radice: prefissi mini/maxi/super attaccati o staccati
# e suffissi -ina/-ino/-etti/-oni; se scatta il Glutine o un allergene possibile, deve scattare anche
# «da verificare» e nessun bollino deve essere «sì».
import routes.allergeni as _A


def _varianti(esempio):
    tema = esempio.replace("ê", "e")
    tema = tema[:-1] if tema[-1] in "aeiouì" else tema
    return ([p + esempio for p in ("mini", "maxi", "super")] + ["mini " + esempio, esempio + " mini"]
            + [tema + s for s in ("ina", "ino", "etti", "oni")] + [esempio])


_CASI_PRINCIPIO = sorted({v for _rx, esempio in _A._RADICI_COMPOSTE for v in _varianti(esempio)})


def test_principio_lista_radici_non_vuota_e_usata_dal_codice():
    assert len(_A._RADICI_COMPOSTE) >= 30
    for rx, esempio in _A._RADICI_COMPOSTE:
        assert _A._composto_ignoto(esempio), (rx, esempio)


@pytest.mark.parametrize("nome", _CASI_PRINCIPIO)
def test_principio_radice_composta_dentro_la_parola(nome):
    r = _r(nome)
    if 1 in r["allergeni"] or r["possibili"]:
        assert r["informazione_insufficiente"], nome
        st = _stato(nome)
        assert "si" not in st.values(), (nome, st)


@pytest.mark.parametrize("nome", ["minifocaccia", "maxifocaccia", "superfocaccia", "minicappelletti",
                                  "maxiagnolotti", "superpansoti", "miniravioli", "minitortellini",
                                  "minipizza", "minitaralli", "miniarancini", "cialdine", "cialdone"])
def test_giro6_composti_con_prefisso_da_verificare(nome):
    r = _r(nome)
    assert r["informazione_insufficiente"], nome
    st = _stato(nome)
    assert st["vegano"] != "si" and st["vegetariano"] != "si", (nome, st)


@pytest.mark.parametrize("nome", ["supplizio", "cialde di caffè", "caffè in cialde", "breadcrumbs",
                                  "bread crumbs", "farina per focaccia"])
def test_giro6_esclusioni_restano(nome):
    assert not _A._composto_ignoto(nome), nome


# ── giro 7: «torta» anche con suffisso (tortano, tortaccia) ───────────────────────────────
@pytest.mark.parametrize("nome", ["tortano", "tortaccia", "tortata", "minitortata"])
def test_torta_con_suffisso_da_verificare(nome):
    assert _r(nome)["informazione_insufficiente"], nome
    st = _stato(nome)
    assert st["vegetariano"] != "si" and st["vegano"] != "si", (nome, st)
