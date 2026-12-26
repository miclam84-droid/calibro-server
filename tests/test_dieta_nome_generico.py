"""Badge dieta — il solo nome di un piatto composto NON basta (#807, revisore 19/12,
«con la stessa prudenza adottata per il bollino vegano»; decisione del revisore 19/12 notte).

Principio: «senza glutine», «senza lattosio», «vegetariano», «vegano» non si affermano dal solo
nome di un piatto/prodotto che tipicamente contiene quell'elemento. Nel dubbio il badge va a
False: si perde un badge, non si afferma il falso.

Decisione del revisore 19/12 notte: NESSUNA regola generale «se non si afferma senza lattosio o
vegetariano, niente vegano». Il vegano si nega solo nella riga del singolo nome, con il motivo.

Dopo la #797 (su master) restano solo le righe che cambiano qualcosa rispetto a master:
i test «cambia rispetto a master» falliscono su master e passano con questa PR.

Regressione: gli ingredienti la cui composizione è nota restano come prima.
"""
import pytest

from app import app
from routes import allergeni
from routes.allergeni import deduci_dieta


def _f(ingredienti):
    return deduci_dieta(ingredienti)


# ── CAMBIA RISPETTO A MASTER: «senza lattosio» non affermato ──────────────────────────

@pytest.mark.parametrize("ingredienti", [
    ["creme di nocciole"],
    ["crema alle nocciole"],
    ["lasagna"],
    ["lasagne"],
    ["lasagne alla bolognese"],
    ["panettoni"],
    ["panettoncino"],
    ["panettoncini"],
])
def test_nome_non_produce_senza_lattosio(ingredienti):
    assert _f(ingredienti)["senza_lattosio"] is False


# ── CAMBIA RISPETTO A MASTER: «senza glutine» non affermato ───────────────────────────

def test_cornetti_non_produce_senza_glutine():
    assert _f(["cornetti"])["senza_glutine"] is False


# ── CAMBIA RISPETTO A MASTER: «vegetariano» non affermato (e quindi neanche vegano) ───

@pytest.mark.parametrize("ingredienti", [
    ["carbonara"],
    ["carbonare"],
    ["spaghetti alla carbonara"],
    ["rigatoni carbonara"],
    ["sfogliatella"],
    ["sfogliatelle"],
    ["sfogliatella riccia"],
])
def test_nome_non_produce_vegetariano(ingredienti):
    d = _f(ingredienti)
    assert d["vegetariano"] is False
    assert d["vegano"] is False


# ── CAMBIA RISPETTO A MASTER: «vegano» escluso PER NOME, con motivo nella riga ────────

@pytest.mark.parametrize("ingredienti", [
    ["lasagna"], ["lasagne"], ["lasagna vegetariana"],       # besciamella, parmigiano
    ["baba"], ["baba al rum"],                                # uova e burro
    ["pastiere"],                                             # ricotta e uova
    ["cornetto"], ["cornetti"], ["cornetto alla crema"],      # burro (e uova)
    ["croissant"], ["croissants"],
    ["panettoni"], ["panettoncino"], ["pandori"], ["colombe"],  # burro e uova per legge
    ["pesto"], ["pesti"], ["pesto alla genovese"], ["trofie al pesto"],  # formaggio
])
def test_vegano_escluso_per_nome(ingredienti):
    assert _f(ingredienti)["vegano"] is False


@pytest.mark.parametrize("nome", [
    "carbonara", "lasagne", "babà", "baba", "sfogliatella", "pastiera", "cornetto",
    "croissant", "panettone", "pandoro", "colomba", "pesto",
])
def test_esclusione_vegano_scritta_nella_riga_del_nome(nome):
    assert "vegano" in allergeni._regimi_non_affermabili(" " + nome)


@pytest.mark.parametrize("ingredienti", [
    ["lasagne"], ["cornetto"], ["croissant"], ["babà"], ["pastiera"],
    ["panettone"], ["pandoro"], ["colomba"], ["pesto"],
])
def test_vegetariano_resta_vero_dove_corretto(ingredienti):
    # l'esclusione del vegano per nome non tocca il vegetariano.
    # (ramo diete-conservative: tolto «baba» senza accento, che l'analisi allergeni non
    # riconosce: ora è «non determinabile» per ogni regime, vedi test_dieta_conservativa.py)
    assert _f(ingredienti)["vegetariano"] is True


# ── NESSUNA REGOLA GENERALE sul vegano (decisione del revisore 19/12 notte) ──────────

_VUOTO = {"allergeni": [], "possibili": [], "informazione_insufficiente": []}


def test_nessuna_regola_generale_lattosio_implica_non_vegano(monkeypatch):
    # una riga che nega SOLO «senza lattosio» non deve togliere il «vegano»
    import re
    monkeypatch.setattr(allergeni, "_COMPOSIZIONE_IGNOTA_DIETA",
                        ((re.compile(r"\bprova\b"), ("senza_lattosio",)),), raising=False)
    # ramo diete-conservative: «prova» non è riconosciuto e da solo darebbe «non determinabile»;
    # qui si isola la riga del nome, come nel test seguente
    monkeypatch.setattr(allergeni, "analizza_allergeni", lambda *a, **k: _VUOTO)
    d = _f(["prova"])
    assert d["senza_lattosio"] is False
    assert d["vegano"] is True


def test_nessuna_regola_generale_vegetariano_senza_riga(monkeypatch):
    # CAMBIATO dal ramo diete-conservative: prima un nome che negava SOLO «vegetariano» lasciava
    # il vegano vero (e con «vegetariano or vegano» rimetteva a vero anche il vegetariano, cioè
    # la riga non aveva effetto). Ora un regime non vegetariano non può essere vegano: è
    # un'implicazione logica, non una regola euristica sul nome. Le righe vere della tabella
    # negano sempre anche il vegano, quindi sui dati non cambia nulla.
    import re
    monkeypatch.setattr(allergeni, "_COMPOSIZIONE_IGNOTA_DIETA",
                        ((re.compile(r"\bprova\b"), ("vegetariano",)),), raising=False)
    monkeypatch.setattr(allergeni, "analizza_allergeni", lambda *a, **k: _VUOTO)
    d = _f(["prova"])
    assert d["vegetariano"] is False and d["vegano"] is False


@pytest.mark.parametrize("nome", ["sfogliatella", "carbonara"])
def test_vegetariano_negato_anche_senza_allergeni_dedotti(monkeypatch, nome):
    # caso sfogliatella: «vegetariano or vegano» rimetterebbe il vegetariano a vero se il vegano
    # restasse vero. L'esclusione esplicita del vegano nella riga del nome lo impedisce anche
    # se la mappa allergeni non deducesse nulla.
    monkeypatch.setattr(allergeni, "analizza_allergeni", lambda *a, **k: _VUOTO)
    d = _f([nome])
    assert d["vegano"] is False
    assert d["vegetariano"] is False


# ── GIÀ COPERTI DA MASTER (#797/#806): devono restare negati ──────────────────────────

@pytest.mark.parametrize("ingredienti,chiave", [
    (["nutella"], "senza_lattosio"), (["Nutella"], "senza_lattosio"),
    (["crema di nocciole"], "senza_lattosio"), (["crema alla nocciola"], "senza_lattosio"),
    (["tiramisù"], "senza_glutine"), (["tiramisu"], "senza_glutine"),
    (["tiramisu"], "senza_lattosio"), (["cannolo"], "senza_lattosio"),
    (["cannoli"], "vegano"), (["babà"], "senza_glutine"), (["pastiera"], "senza_lattosio"),
    (["panettone"], "senza_lattosio"), (["pandoro"], "vegano"), (["colomba"], "senza_glutine"),
    (["sfogliatella"], "senza_lattosio"), (["pesto"], "senza_lattosio"),
])
def test_gia_coperti_da_master_restano_negati(ingredienti, chiave):
    assert _f(ingredienti)[chiave] is False


# ── Forme reali di menu_builder ed endpoint ───────────────────────────────────────────

def test_forma_menu_builder():
    d = _f(["Spaghetti alla carbonara", "guanciale croccante"])
    assert d["vegetariano"] is False
    d = _f(["Lasagne della nonna", "al forno"])
    assert d["senza_lattosio"] is False and d["vegano"] is False
    d = _f(["Trofie al pesto"])
    assert d["vegano"] is False


def test_endpoint_dieta_deduci_carbonara_e_lasagne():
    client = app.test_client()
    r = client.post("/v1/dieta/deduci", json={"ingredienti": ["carbonara"]})
    assert r.status_code == 200
    assert r.get_json()["dieta"]["vegetariano"] is False
    r = client.post("/v1/dieta/deduci", json={"ingredienti": ["lasagne"]})
    assert r.status_code == 200
    assert r.get_json()["dieta"]["senza_lattosio"] is False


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


# ── REGRESSIONE: prodotti semplici e composizione nota → identico a master ─────────

TUTTO_VERO = {"vegano": True, "vegetariano": True, "senza_glutine": True, "senza_lattosio": True}


@pytest.mark.parametrize("ingredienti", [
    ["riso"],
    ["olio extravergine d'oliva"],
    ["pomodoro"],
    ["patate"],
    ["zucchero"],
    ["riso", "pomodoro", "patate", "olio extravergine d'oliva", "zucchero"],
])
def test_regressione_prodotti_semplici(ingredienti):
    assert _f(ingredienti) == TUTTO_VERO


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
    assert _f(ingredienti) == atteso
