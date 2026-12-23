# -*- coding: utf-8 -*-
"""categorie_cucina.py — la tabella fissa che riduce le etichette di data.categoria
a 17 categorie di cucina (PR famiglie-cucina, 22-12).

Prima (master): il modulo non esiste; la scheda stampa l'etichetta grezza
(«alcoholic beverage», «nut/seed/pulse») e il caffè sta in «cereali».
Dopo: ogni etichetta conosciuta ha una categoria, i nomi mostrati sono in it/en/es
puliti, caffè/miele/cacao non finiscono in «Cereali». Niente DB, niente rete."""
import json
import os
import re

import pytest

import categorie_cucina as cc
from categorie_cucina import ALTRO, CATEGORIE, categoria_cucina, categoria_cucina_info

RADICE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _leggi(p):
    with open(os.path.join(RADICE, p), encoding="utf-8") as f:
        return f.read()


def _etichette_dal_repo():
    """Tutte le etichette di data.categoria scritte nei seed del repo."""
    out = set()
    for m in re.finditer(r'"categoria":\s*"([^"]+)"', _leggi("grafo/seed-ahn-ingredienti.sql")):
        out.add(m.group(1))
    for m in re.finditer(r'"categoria":\s*"([^"]+)"', _leggi("grafo/seed-ingredienti-bar.sql")):
        out.add(m.group(1))
    for f in ("data/biodiversita_seed.json", "data/ingredienti_cucina_seed.json"):
        for x in json.loads(_leggi(f)):
            if x.get("categoria"):
                out.add(x["categoria"])
    return out


# Etichette viste in produzione (indagine 22-12, campione di 317 ingredienti) e quelle
# che scrive /admin/pulisci-corpus-ingredienti (mappa CAT).
VISTE_IN_PRODUZIONE = [
    "cereali", "frutta", "plant derivative", "alcoholic beverage", "pomodoro_varieta",
    "carne_bovina", "ortaggio", "spezia", "carne", "latticini", "verdura", "frutto",
    "ortaggi", "spezie", "erba", "erba aromatica", "carni", "salume", "formaggio",
    "formaggi", "bevande", "analcolici", "oli", "grassi", "bar", "gelateria", "caffe",
    "dolci", "farina", "nut/seed/pulse", "salumi", "distillati", "luppoli",
    "frutta secca", "seme", "pollame", "frutti di mare", "olio", "legume", "bevanda",
    "alcolico", "fungo", "fiore", "radice",
]


def test_le_categorie_sono_diciassette_con_tre_lingue():
    assert len(CATEGORIE) == 17
    assert list(CATEGORIE)[-1] == ALTRO
    for slug, nomi in CATEGORIE.items():
        assert set(nomi) == {"it", "en", "es"}, slug
        assert all(isinstance(v, str) and v.strip() for v in nomi.values()), slug


@pytest.mark.parametrize("etichetta", sorted(_etichette_dal_repo()) + VISTE_IN_PRODUZIONE)
def test_ogni_etichetta_conosciuta_ha_una_categoria(etichetta):
    slug = cc.categoria_da_etichetta(etichetta)
    assert slug in CATEGORIE, etichetta


def test_le_etichette_del_repo_sono_tutte_nella_tabella():
    # almeno 100 etichette diverse nei seed: nessuna resta fuori
    etichette = _etichette_dal_repo()
    assert len(etichette) >= 100
    assert [e for e in etichette if not cc.etichetta_conosciuta(e)] == []


INGLESI = ["plant derivative", "alcoholic beverage", "nut/seed/pulse", "cereal/crop",
           "fish/seafood", "animal product", "plant", "vegetable", "fruit", "dairy", "meat",
           "herb", "spice", "flower"]


@pytest.mark.parametrize("etichetta", INGLESI)
def test_nessuna_etichetta_inglese_arriva_a_chi_legge(etichetta):
    info = categoria_cucina_info(("ingrediente di prova", {"categoria": etichetta}))
    if info is None:          # «Altro»: la scheda non mostra niente
        return
    assert info["it"] in [v["it"] for v in CATEGORIE.values()]
    assert etichetta.lower() not in info["it"].lower()
    assert etichetta.lower() not in info["es"].lower()


def test_whisky_e_mandorla_in_italiano():
    assert categoria_cucina_info(("whisky", {"categoria": "alcoholic beverage"}))["it"] == "Bevande alcoliche"
    assert categoria_cucina_info(("mandorla", {"categoria": "nut/seed/pulse"}))["it"] == "Frutta secca e semi"
    assert categoria_cucina(("lenticchie", {"categoria": "nut/seed/pulse"})) == "legumi"


@pytest.mark.parametrize("nome", [
    "Caffè Bolivia", "Caffè Colombia", "caffè Etiopia", "Caffè Guatemala",
    "Miele millefiori", "cacao", "Cioccolato amaro", "Semi di girasole",
])
def test_caffe_miele_cacao_non_in_cereali(nome):
    assert categoria_cucina((nome, {"categoria": "cereali"})) != "cereali", nome


def test_errori_evidenti_vanno_nel_reparto_giusto():
    assert categoria_cucina(("Caffè Bolivia", {"categoria": "cereali"})) == "caffe_te"
    assert categoria_cucina(("Miele millefiori", {"categoria": "cereali"})) == "zuccheri"
    assert categoria_cucina(("Cioccolato amaro", {"categoria": "cereali"})) == "caffe_te"
    assert categoria_cucina(("Semi di girasole", {"categoria": "cereali"})) == "frutta_secca_semi"
    # Ahn: honey/coffee/tea sono «animal product»/«plant derivative»
    assert categoria_cucina(("honey", {"categoria": "animal product"})) == "zuccheri"
    assert categoria_cucina(("coffee", {"categoria": "plant derivative"})) == "caffe_te"


def test_le_regole_sul_nome_non_rovinano_le_etichette_buone():
    # i semi di finocchio sono una spezia: la regola «semi di» corregge solo cereali/vuoti
    assert categoria_cucina(("Semi di finocchio", {"categoria": "spezia"})) == "erbe_spezie"
    # le fave fresche restano ortaggi
    assert categoria_cucina(("fave fresche", {"categoria": "ortaggio"})) == "ortaggi"
    # la cozza etichettata «pesce» va nei molluschi
    assert categoria_cucina(("Cozza nera di Taranto", {"categoria": "pesce"})) == "molluschi_crostacei"


def test_vuoti_su_ingredienti_base():
    for nome, atteso in [("zucchero", "zuccheri"), ("pecorino", "latte_formaggi"),
                         ("ricotta", "latte_formaggi"), ("ceci", "legumi"),
                         ("miso", "condimenti"), ("ginepro", "erbe_spezie"),
                         ("farina 00", "cereali")]:
        assert categoria_cucina((nome, {})) == atteso, nome


def test_senza_etichetta_o_sconosciuta_va_in_altro_e_la_scheda_non_mostra_nulla():
    assert categoria_cucina(("boh", {})) == ALTRO
    assert categoria_cucina(("boh", {"categoria": "etichetta-mai-vista"})) == ALTRO
    assert categoria_cucina(("boh", {"categoria": ["lista"]})) == ALTRO
    assert categoria_cucina_info(("boh", {})) is None


def test_forme_del_nodo_accettate():
    d = {"categoria": "formaggio"}
    assert categoria_cucina(("pecorino sardo", d)) == "latte_formaggi"
    assert categoria_cucina(("pecorino sardo", json.dumps(d))) == "latte_formaggi"
    assert categoria_cucina({"name": "x", "data": d}) == "latte_formaggi"
    assert categoria_cucina(d) == "latte_formaggi"
    assert categoria_cucina(None) == ALTRO


def test_non_alimenti():
    assert cc.e_non_alimento(("feces", {"categoria": "animal product"}))
    assert not cc.e_non_alimento(("pomodoro", {"categoria": "ortaggio"}))
    assert categoria_cucina(("tobacco", {"categoria": "plant derivative"})) == ALTRO


def test_eccezioni_e_regole_puntano_a_categorie_vere():
    for nome, slug in cc.ECCEZIONI_NOME.items():
        assert slug in CATEGORIE, nome
    for _, slug, _ in cc.REGOLE_NOME:
        assert slug in CATEGORIE
    for k, slug in cc.ETICHETTE.items():
        assert slug in CATEGORIE, k


def test_modulo_senza_db_ne_rete_ne_ai():
    sorgente = _leggi("categorie_cucina.py")
    for vietato in ("import requests", "urllib", "psycopg2", "from db", "ai_gateway", "anthropic", "openai"):
        assert vietato not in sorgente, vietato


# ── Verifica dei prefissi (revisore 23-12) ──────────────────────────────────────
# Nomi trovati nei seed e negli export su disco dove la regola sulla prima parola
# dava un reparto sbagliato, e composti dove la parola-chiave NON è la prima.
@pytest.mark.parametrize("nome,etichetta,atteso", [
    ("honey_fungus", "vegetable", "ortaggi"),          # seed Ahn: fungo, non miele
    ("tea_tree_oil", "plant derivative", ALTRO),       # seed Ahn: melaleuca, non tè
    ("fave di cacao", None, "caffe_te"),               # composti_amari_ingredienti.csv
    ("semi di finocchio", None, ALTRO),                # senza etichetta: non «Frutta secca e semi»
    ("Semi di coriandolo schiacciati", None, ALTRO),
    ("semi di cumino", "spezia", "erbe_spezie"),
    ("semi di girasole", None, "frutta_secca_semi"),   # la regola «semi di» resta per i semi veri
    ("tempeh", "fermentato", "condimenti"),            # «te» è una parola intera, non un prefisso
    ("lievito di birra", "cereali", "cereali"),
    ("burro di cacao", "grasso", "grassi_oli"),
    ("aceto di vino", None, "condimenti"),
    ("aceto di miele", None, "condimenti"),
    ("liquore al caffè", None, "bevande_alcoliche"),
    ("honeydew melon", "fruit", "frutta"),
    ("ginepro", None, "erbe_spezie"),
])
def test_prefissi_circoscritti(nome, etichetta, atteso):
    assert categoria_cucina((nome, {"categoria": etichetta})) == atteso, nome
