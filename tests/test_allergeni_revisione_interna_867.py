# -*- coding: utf-8 -*-
"""Revisione interna indipendente della PR #867 (27/12), difetti D1-D6. Niente DB.
D1 P0 pasta ripiena: mai vegana/vegetariana senza ripieno dichiarato (prima i tortellini «in/al/
   di…» li fermava solo la radice «tellin» dentro la parola).
D2 P1 «scozzese»: niente Molluschi finti (regola mirata su «cozz»), ma «uova alla scozzese» /
   «Scotch egg» = uovo, salsiccia, pangrattato: Uova, Glutine, non vegetariane.
D3 «impasto/pasta per focaccia» = la focaccia: composizione ignota.
D4 «japanese bread/breadcrumbs/curry» non perdono il Glutine; bread/breadcrumbs/crumbs in inglese.
D6 Famiglie: «uova intere di categoria A» è un uovo di gallina."""
import pytest

from categorie_cucina import categoria_cucina
from routes.allergeni import analizza_allergeni, analizza_dieta


def _certi(nome):
    return set(analizza_allergeni([nome])["allergeni"])


def _stato(nome, nome_piatto=""):
    return analizza_dieta([nome], nome_piatto=nome_piatto)["stato"]


# ── D1: pasta ripiena ─────────────────────────────────────────────────────────────────────
PASTA_RIPIENA = [
    "tortellini", "tortellini in brodo", "tortellini in brodo vegetale", "tortellini ai funghi",
    "tortellini alla boscaiola", "tortellini di zucca", "tortellini alla panna", "tortellini al burro",
    "tortellini con panna", "tortellini in crema di parmigiano", "tortellini al formaggio",
    "tortellini ricotta e spinaci", "cappelletti", "cappelletti in brodo", "cappelletti di magro",
    "agnolotti", "agnolotti del plin", "anolini", "anolini in brodo", "cappellacci di zucca",
    "ravioli", "ravioli di ricotta", "ravioli al burro e salvia", "tortelli", "tortelli di zucca",
    "tortelloni", "tortelloni ricotta e spinaci", "mezzelune", "culurgiones", "casoncelli",
    "casunziei", "pansoti", "pansotti al sugo di noci",
]


@pytest.mark.parametrize("nome", PASTA_RIPIENA)
def test_pasta_ripiena_mai_vegana_ne_vegetariana(nome):
    for nome_piatto in ("", "Primo"):
        st = _stato(nome, nome_piatto)
        assert st["vegano"] != "si" and st["vegetariano"] != "si", (nome, st)


@pytest.mark.parametrize("nome", ["tortellini", "tortellini in brodo"])
def test_tortellini_classici_non_vegetariani(nome):
    # ripieno della ricetta depositata a Bologna (1974): lombo di maiale, prosciutto, mortadella
    assert _stato(nome)["vegetariano"] == "no"


def test_pasta_ripiena_preparata_decidono_gli_ingredienti():
    ing = ["farina", "uova", "ricotta", "spinaci", "parmigiano"]
    assert _stato_lista(ing, "Ravioli di ricotta")["vegetariano"] == "si"


def _stato_lista(ing, nome_piatto):
    return analizza_dieta(ing, nome_piatto=nome_piatto)["stato"]


# ── D2: scozzese ──────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("nome", ["uova alla scozzese", "Scotch egg", "scotch eggs",
                                  "uova alla scozzese (salsiccia, pangrattato)"])
def test_uova_alla_scozzese_uova_glutine_non_vegetariane(nome):
    assert {1, 3} <= _certi(nome), nome
    st = _stato(nome)
    assert st["vegano"] == "no" and st["vegetariano"] == "no", (nome, st)


@pytest.mark.parametrize("nome", ["whisky scozzese", "salmone scozzese", "Glen scozzese",
                                  "whisky scozzese di malto"])
def test_scozzese_niente_molluschi(nome):
    assert 14 not in _certi(nome), nome


def test_salmone_scozzese_resta_pesce():
    assert 4 in _certi("salmone scozzese") and _stato("salmone scozzese")["vegetariano"] == "no"


@pytest.mark.parametrize("nome", ["cozze", "cozze alla marinara", "pepata di cozze", "sautè di cozze"])
def test_cozze_restano_molluschi(nome):
    assert 14 in _certi(nome), nome


# ── D3: impasto per focaccia ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("nome", ["impasto per focaccia", "pasta per focaccia", "base per focaccia",
                                  "preparato per focaccia", "mix per focaccia"])
def test_impasto_per_focaccia_composizione_ignota(nome):
    st = _stato(nome)
    assert st["vegano"] != "si" and st["vegetariano"] != "si", (nome, st)


@pytest.mark.parametrize("nome", ["farina per focaccia", "farina da focaccia", "lievito per focaccia",
                                  "semola per focaccia"])
def test_farina_e_lievito_per_focaccia_non_sono_la_focaccia(nome):
    st = _stato(nome)
    assert st["vegano"] == "si" and st["vegetariano"] == "si", (nome, st)


# ── D4: inglese e «japanese» ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("nome", ["japanese bread", "japanese breadcrumbs", "japanese style breadcrumbs",
                                  "Japanese panko", "japanese curry", "curry giapponese",
                                  "bread", "breadcrumbs", "bread crumbs", "crumbs", "white bread"])
def test_bread_e_japanese_glutine_certo(nome):
    assert 1 in _certi(nome), nome


@pytest.mark.parametrize("nome", ["sweetbreads", "eggplant"])
def test_parole_inglesi_simili_non_danno_glutine(nome):
    assert 1 not in _certi(nome), nome


# ── D6: famiglie ──────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("nome", ["uova intere di categoria A", "uova intere di allevamento a terra",
                                  "uova di categoria A", "uova di allevamento all'aperto",
                                  "uova di giornata", "uova pastorizzate di allevamento biologico"])
def test_famiglie_uova_di_gallina_con_qualificatori(nome):
    assert categoria_cucina((nome, {"categoria": None})) == "uova", nome


@pytest.mark.parametrize("nome", ["uova cotte di seppia", "uova pastorizzate di merluzzo",
                                  "uova sode di carpa", "uova di lompo"])
def test_famiglie_specie_non_volatili_restano_fuori(nome):
    assert categoria_cucina((nome, {"categoria": None})) != "uova", nome
