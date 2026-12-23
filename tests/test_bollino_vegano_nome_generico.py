"""Bollino «vegano» — il solo nome generico o di marca NON basta (revisore 19/12, corsia veloce).

Difetto su master: «nutella» e «torrone» scritti da soli prendevano il bollino vegano.
La Nutella contiene latte; il torrone di solito albume e miele. Dal solo nome il sistema
non conosce la composizione, quindi non deve affermare la compatibilità vegana.
Stessa natura (prodotti la cui composizione varia per marca/ricetta, nomi già trattati
come «varia secondo marca» nel lavoro allergeni): crema di nocciole, amaretti (biscotti).

Regressione: gli ingredienti la cui composizione è nota restano come prima
(farina, olio extravergine, zucchero... vegani; mozzarella, miele, tonno... non vegani).
"""
import pytest

from app import app
from routes.allergeni import deduci_dieta


# ── NEGATIVI: il solo nome generico/di marca non produce «vegano» ──────────────────

@pytest.mark.parametrize("ingredienti", [
    ["nutella"],
    ["Nutella"],
    ["NUTELLA"],
    [{"nome": "Nutella", "quantita": "30 g"}],
    ["torrone"],
    ["Torrone"],
    ["torroni"],
    ["torroncini"],
    [{"nome": "torrone morbido"}],
    ["crema di nocciole"],
    ["crema alla nocciola"],
    ["amaretti"],
    ["amaretti sbriciolati"],
    # il nome generico in mezzo a ingredienti vegani non viene "coperto" dagli altri
    ["farina", "zucchero", "nutella"],
    ["pane", "torrone"],
    ["farina 00", "acqua", "amaretti"],
])
def test_nome_generico_non_produce_vegano(ingredienti):
    assert deduci_dieta(ingredienti)["vegano"] is False


def test_forma_menu_builder_nome_e_descrizione():
    # menu_builder passa nome + descrizione + ingredienti come lista di stringhe
    fonte = ["Crêpe alla Nutella", "crêpe calda con Nutella e zucchero a velo"]
    assert deduci_dieta(fonte)["vegano"] is False
    assert deduci_dieta(["Semifreddo al torrone"])["vegano"] is False


def test_endpoint_dieta_deduci_nutella_e_torrone():
    client = app.test_client()
    for ing in ("nutella", "torrone"):
        r = client.post("/v1/dieta/deduci", json={"ingredienti": [ing]})
        assert r.status_code == 200
        assert r.get_json()["dieta"]["vegano"] is False, ing


def test_vegetariano_invariato_per_nutella_e_torrone():
    # perimetro: si corregge SOLO il bollino vegano. Latte, albume e miele sono vegetariani:
    # il comportamento del bollino «vegetariano» resta quello di prima.
    assert deduci_dieta(["nutella"])["vegetariano"] is True
    assert deduci_dieta(["torrone"])["vegetariano"] is True


# ── CONFINI DI PAROLA: nessun falso aggancio ───────────────────────────────────────

@pytest.mark.parametrize("testo", [
    "torrontés",          # vitigno argentino, non torrone
    "Torrontes",
    "amaretto",           # liquore: non incluso in questa PR
    "nocciole tostate",   # composizione nota: solo nocciole
    "crema di zucca",
])
def test_nessun_aggancio_fuori_dai_nomi_generici(testo):
    from routes.allergeni import _nomi_composizione_ignota
    assert _nomi_composizione_ignota(" " + testo.lower()) == []


# ── REGRESSIONE: composizione nota → comportamento identico a prima ────────────────

@pytest.mark.parametrize("ingredienti", [
    ["farina"],
    ["olio extravergine d'oliva"],
    ["zucchero"],
    ["farina", "acqua", "sale", "lievito", "olio extravergine d'oliva"],
    ["pomodoro", "basilico", "aglio"],
    ["nocciole"],
    ["mandorle", "zucchero"],
    ["cacao amaro"],
    ["pasta di nocciole"],
    ["sale", "pepe nero"],
])
def test_regressione_vegani_restano_vegani(ingredienti):
    assert deduci_dieta(ingredienti)["vegano"] is True


@pytest.mark.parametrize("ingredienti", [
    ["mozzarella"],
    ["miele"],
    ["uova", "zucchero"],
    ["albume"],
    ["tonno"],
    ["guanciale"],
    ["burro"],
])
def test_regressione_non_vegani_restano_non_vegani(ingredienti):
    assert deduci_dieta(ingredienti)["vegano"] is False


@pytest.mark.parametrize("ingredienti,atteso", [
    (["farina", "acqua", "sale"],
     {"vegano": True, "vegetariano": True, "senza_glutine": False, "senza_lattosio": True}),
    (["riso", "zucchine", "olio extravergine d'oliva"],
     {"vegano": True, "vegetariano": True, "senza_glutine": True, "senza_lattosio": True}),
    (["mozzarella", "pomodoro"],
     {"vegano": False, "vegetariano": True, "senza_glutine": True, "senza_lattosio": False}),
    (["tonno", "pomodoro"],
     {"vegano": False, "vegetariano": False, "senza_glutine": True, "senza_lattosio": True}),
])
def test_regressione_dizionario_completo_invariato(ingredienti, atteso):
    assert deduci_dieta(ingredienti) == atteso
