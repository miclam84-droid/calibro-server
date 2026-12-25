# -*- coding: utf-8 -*-
"""LOTTO 13 (giro 23/12) — Famiglie: «Uova» aveva 2 voci su 4.068, «Altro» 766.
Le uova vere portano etichette fuori tabella («prodotti avicoli», «prodotti animali», «alimenti»),
«animal product» (Ahn) o nessuna; prod-aeropress è un attrezzo salvato come Prodotto.
Nomi ed etichette qui sotto come nelle GET pubbliche /v1/ingrediente del 23/12. Niente DB."""
import pytest

import categorie_cucina as cc
from categorie_cucina import ALTRO, categoria_cucina, categoria_cucina_info
import routes.pagina_famiglia as pf


@pytest.mark.parametrize("nome,etichetta", [
    ("tuorli freschi", "prodotti avicoli"),
    ("uova di gallina", "prodotti animali"),
    ("albume d'uovo", "alimenti"),
    ("Egg, whole, raw, fresh", "animal product"),
    ("Egg, white, raw, fresh", None),
    ("Tuorlo", None),
    ("Albume in polvere", ""),
    ("uova di quaglia", None),
    ("uova di anatra", None),
    ("uovo intero", None),
])
def test_uova_dal_nome_quando_l_etichetta_non_dice_un_reparto(nome, etichetta):
    assert categoria_cucina((nome, {"categoria": etichetta})) == "uova", nome
    assert categoria_cucina_info((nome, {"categoria": etichetta}))["it"] == "Uova"


@pytest.mark.parametrize("nome,etichetta,atteso", [
    ("uova di pesce", "uova di pesce", "pesce"),   # l'etichetta vince
    ("uova di lompo", None, ALTRO),                # uova di pesce senza etichetta: non «Uova»
    ("uova di salmone", "pesce", "pesce"),
    ("uovo di cioccolato", "dolce", "zuccheri"),   # etichetta buona: la regola non la tocca
    ("Egg", "animal product", "uova"),             # «Egg» + etichetta che dà il contesto
])
def test_la_regola_uova_non_rovina_le_etichette_buone(nome, etichetta, atteso):
    assert categoria_cucina((nome, {"categoria": etichetta})) == atteso, nome


def test_acciuga_e_alici_in_pesce():
    assert categoria_cucina(("acciuga salata", {})) == "pesce"
    assert categoria_cucina(("alici marinate", {"categoria": None})) == "pesce"
    assert categoria_cucina(("acciughe", {"categoria": "pesce conservato"})) == "pesce"


def test_attrezzo_non_e_un_ingrediente():
    assert cc.e_non_alimento(("AeroPress", {"categoria": None}))
    assert categoria_cucina(("AeroPress", {})) == ALTRO
    assert categoria_cucina_info(("AeroPress", {})) is None
    # solo il nome esatto: un caffè «per AeroPress» resta un ingrediente
    assert not cc.e_non_alimento(("caffè macinato per aeropress", {}))


def test_pagina_famiglie_uova_contate_attrezzo_fuori():
    nodi = [
        ("tuorli freschi", {"categoria": "prodotti avicoli"}),
        ("uova di gallina", {"categoria": "prodotti animali"}),
        ("albume d'uovo", {"categoria": "alimenti"}),
        ("Egg, whole, raw, fresh", {"categoria": "animal product"}),
        ("AeroPress", {"categoria": None}),
        ("acacia", {"categoria": None}),
    ]
    conteggi = {c["slug"]: c["conteggio"] for c in pf._aggrega_categorie(nodi)}
    assert conteggi == {"uova": 4, ALTRO: 1}
    assert [v["nome"] for v in pf._ingredienti_di_categoria(nodi, ALTRO)] == ["acacia"]
    tutti = [v["nome"] for s in cc.CATEGORIE for v in pf._ingredienti_di_categoria(nodi, s)]
    assert "AeroPress" not in tutti


# ── PR #860, correzioni chieste dal revisore (giro 25/12) ────────────────────
# Uova di pesce anche in inglese; specie non elencate MAI in «Uova» (l'elenco chiuso è quello
# dei volatili, non quello dei pesci); «Egg»/«uovo» da soli solo con un contesto.

@pytest.mark.parametrize("nome,etichetta", [
    ("Eggs of salmon", None),
    ("Eggs of salmon", "prodotti animali"),      # etichetta debole: comunque non «Uova»
    ("Eggs of sturgeon", None),
    ("uova di aragosta", None),                  # specie in nessun elenco
    ("uova di lompo", None),
    ("uova di lompo", "prodotti animali"),
    ("Eggs of flying fish", None),
    ("uova di gamberetto", None),                # specie in nessun elenco
    ("egg of trout", "alimenti"),
    ("uovo di Pasqua", None),
    ("Egg substitute, powder", None),
    ("Preparazione con uova crude", None),       # preparazione, non l'ingrediente uovo
])
def test_uova_non_avicole_o_ignote_mai_in_uova(nome, etichetta):
    assert categoria_cucina((nome, {"categoria": etichetta})) != "uova", nome


@pytest.mark.parametrize("nome,etichetta,atteso", [
    ("Eggs of salmon", "pesce", "pesce"),        # etichetta attendibile: resta
    ("Eggs of sturgeon", "caviale", "pesce"),
    ("uova di aragosta", "pesce (aragosta)", "molluschi_crostacei"),
    ("uova di lompo", "uova di pesce", "pesce"),
])
def test_uova_di_pesce_con_etichetta_buona_restano_dove_sono(nome, etichetta, atteso):
    assert categoria_cucina((nome, {"categoria": etichetta})) == atteso, nome


@pytest.mark.parametrize("nome,etichetta", [
    ("uova di gallina", None),
    ("uova di gallina", "prodotti animali"),
    ("Egg, whole, raw, fresh", None),
    ("Egg, whole, raw, fresh", "animal product"),
    ("Eggs of hen", None),
    ("uova d'anatra", None),
    ("Egg, duck, whole, fresh, raw", None),
    ("egg yolk", None),
    ("whole egg", None),
    ("Uovo sous-vide / onsen", None),            # preparazione solo di uovo di volatile
    ("Uova a bassa temperatura", None),
    ("Egg, whole, cooked, omelet", None),
    ("uovo", "animal product"),                  # Ahn «egg» tradotto: l'etichetta dà il contesto
    ("uovo", "prodotti avicoli"),
])
def test_uova_avicole_certe_in_uova(nome, etichetta):
    assert categoria_cucina((nome, {"categoria": etichetta})) == "uova", nome


@pytest.mark.parametrize("nome,etichetta", [
    ("Egg", None),
    ("Egg", ""),
    ("Egg", "alimenti"),                         # etichetta generica: non è un contesto
    ("eggs", None),
    ("uovo", None),
    ("uova", "alimenti"),
])
def test_egg_senza_contesto_sufficiente_non_va_in_uova(nome, etichetta):
    assert categoria_cucina((nome, {"categoria": etichetta})) == ALTRO, nome
    assert categoria_cucina_info((nome, {"categoria": etichetta})) is None
