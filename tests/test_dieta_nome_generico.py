"""Badge dieta — il solo nome generico, di marca o di piatto composto NON basta
(revisore 19/12, priorità alta, «con la stessa prudenza adottata per il bollino vegano»).

Falsi positivi verificati in produzione il 19/12:
  - «nutella» da sola → senza_lattosio = true (la Nutella contiene latte);
  - «tiramisù» da solo → senza_glutine = true (i savoiardi contengono glutine).

Principio: «senza glutine», «senza lattosio», «vegetariano» non si affermano dal solo nome
di un prodotto o di un piatto la cui composizione è ignota o che tipicamente contiene
quell'elemento. Nel dubbio il flag va a False: si perde un badge, non si afferma il falso.

Regressione: gli ingredienti la cui composizione è nota restano come prima.
"""
import pytest

from app import app
from routes import allergeni
from routes.allergeni import deduci_dieta


# ── NEGATIVI «senza lattosio» ───────────────────────────────────────────────────────

@pytest.mark.parametrize("ingredienti", [
    ["nutella"],
    ["Nutella"],
    [{"nome": "Nutella", "quantita": "30 g"}],
    ["farina", "zucchero", "nutella"],
    ["crema di nocciole"],
    ["crema alla nocciola"],
    ["tiramisu"],                 # senza accento: oggi non prende neanche il latte
    ["lasagna"],
    ["lasagne"],
    ["cannolo"],
    ["cannoli"],
    ["babà"],
    ["baba"],
    ["sfogliatella"],
    ["sfogliatelle"],
    ["pastiera"],
    ["cornetto"],
    ["cornetti"],
    ["croissant"],
    ["panettone"],
    ["pandoro"],
    ["colomba"],
    ["pesto"],
    ["pesto alla genovese"],
])
def test_nome_generico_non_produce_senza_lattosio(ingredienti):
    assert deduci_dieta(ingredienti)["senza_lattosio"] is False


# ── NEGATIVI «senza glutine» ────────────────────────────────────────────────────────

@pytest.mark.parametrize("ingredienti", [
    ["tiramisù"],
    ["Tiramisù"],
    ["tiramisu"],
    ["TIRAMISU"],
    [{"nome": "tiramisù", "quantita": "1 porzione"}],
    ["pastiera"],
    ["pastiera napoletana"],
    ["colomba"],
    ["croissant"],
    ["cornetti"],
    ["baba"],
])
def test_nome_generico_non_produce_senza_glutine(ingredienti):
    assert deduci_dieta(ingredienti)["senza_glutine"] is False


# ── NEGATIVI «vegetariano» ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("ingredienti", [
    ["carbonara"],
    ["spaghetti alla carbonara"],
    ["sfogliatella"],
    ["sfogliatelle ricce"],
])
def test_nome_generico_non_produce_vegetariano(ingredienti):
    d = deduci_dieta(ingredienti)
    assert d["vegetariano"] is False
    assert d["vegano"] is False


# ── COERENZA: dove non si afferma «senza lattosio» o «vegetariano», niente «vegano» ──

@pytest.mark.parametrize("ingredienti", [
    ["cannolo"], ["babà"], ["sfogliatella"], ["pastiera"], ["cornetto"], ["croissant"],
    ["panettone"], ["pandoro"], ["colomba"], ["pesto"], ["lasagne"], ["tiramisu"],
])
def test_vegano_non_convive_con_lattosio_o_carne_non_affermabili(ingredienti):
    assert deduci_dieta(ingredienti)["vegano"] is False


# ── Forme reali di menu_builder (nome + descrizione + ingredienti) ──────────────────

def test_forma_menu_builder():
    d = deduci_dieta(["Crêpe alla Nutella", "crêpe calda con Nutella e zucchero a velo"])
    assert d["senza_lattosio"] is False
    d = deduci_dieta(["Tiramisù della casa", "mascarpone, caffè, cacao"])
    assert d["senza_glutine"] is False
    d = deduci_dieta(["Trofie al pesto"])
    assert d["senza_lattosio"] is False


def test_endpoint_dieta_deduci_nutella_e_tiramisu():
    client = app.test_client()
    r = client.post("/v1/dieta/deduci", json={"ingredienti": ["nutella"]})
    assert r.status_code == 200
    assert r.get_json()["dieta"]["senza_lattosio"] is False
    r = client.post("/v1/dieta/deduci", json={"ingredienti": ["tiramisù"]})
    assert r.status_code == 200
    assert r.get_json()["dieta"]["senza_glutine"] is False


# ── PERIMETRO: «vegetariano» resta com'era dove era corretto ────────────────────────

@pytest.mark.parametrize("ingredienti", [
    ["nutella"], ["tiramisù"], ["tiramisu"], ["pesto"], ["cannolo"], ["lasagne"],
    ["panettone"], ["pastiera"], ["cornetto"], ["babà"],
])
def test_vegetariano_invariato_dove_corretto(ingredienti):
    assert deduci_dieta(ingredienti)["vegetariano"] is True


# ── CONFINI DI PAROLA: nessun falso aggancio ───────────────────────────────────────

@pytest.mark.parametrize("testo", [
    "cannolicchi",        # molluschi, non cannoli
    "baba ganoush",       # crema di melanzane
    "babaco",             # frutto
    "colombaccio",
    "pestato di erbe",
    "carbone vegetale",
    "torrontés",
    "riso",
    "crema di zucca",
])
def test_nessun_aggancio_fuori_dai_nomi(testo):
    assert allergeni._regimi_non_affermabili(" " + testo.lower()) == set()


# ── REGRESSIONE: composizione nota → comportamento identico a prima ────────────────

TUTTO_VERO = {"vegano": True, "vegetariano": True, "senza_glutine": True, "senza_lattosio": True}


@pytest.mark.parametrize("ingredienti", [
    ["riso"],
    ["olio extravergine d'oliva"],
    ["pomodoro"],
    ["patate"],
    ["zucchero"],
    ["riso", "pomodoro", "patate", "olio extravergine d'oliva", "zucchero"],
    ["nocciole", "cacao amaro", "zucchero"],
])
def test_regressione_senza_glutine_e_lattosio_mantenuti(ingredienti):
    assert deduci_dieta(ingredienti) == TUTTO_VERO


@pytest.mark.parametrize("ingredienti,atteso", [
    (["farina", "acqua", "sale"],
     {"vegano": True, "vegetariano": True, "senza_glutine": False, "senza_lattosio": True}),
    (["mozzarella", "pomodoro"],
     {"vegano": False, "vegetariano": True, "senza_glutine": True, "senza_lattosio": False}),
    (["tonno", "pomodoro"],
     {"vegano": False, "vegetariano": False, "senza_glutine": True, "senza_lattosio": True}),
    (["mascarpone", "savoiardi", "caffè", "uova", "zucchero"],
     {"vegano": False, "vegetariano": True, "senza_glutine": False, "senza_lattosio": False}),
    (["guanciale", "uova", "pecorino", "spaghetti"],
     {"vegano": False, "vegetariano": False, "senza_glutine": False, "senza_lattosio": False}),
])
def test_regressione_dizionario_completo_invariato(ingredienti, atteso):
    assert deduci_dieta(ingredienti) == atteso
