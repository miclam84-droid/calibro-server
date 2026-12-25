"""Revisione sistematica della mappa allergeni (Reg. UE 1169/2011, Allegato II) — 19/12.

Decisione del revisore: la deduzione è una PROPOSTA da verificare dal ristoratore; serve una
mappa completa con test positivi e negativi, inclusi i falsi positivi (melagrana, granatina…).

Ogni voce della TABELLA è un ingrediente comune da bar, pasticceria, panificazione o cucina
italiana, con:
  - attesi:   l'insieme ESATTO degli allergeni affermati (test positivo + negativo insieme:
              niente allergeni mancanti, niente allergeni in più);
  - possibili: allergeni che variano per marca/ricetta e devono comparire nel warning
              come "possibili" (non affermati).
"""
import pytest
from flask import Flask

import db
from routes.allergeni import bp_allergeni, deduci_allergeni

# (ingrediente, attesi, possibili)
TABELLA = [
    # ── bar: vini, aperitivi, cocktail ─────────────────────────────────────────
    ("vino rosso", {12}, set()),
    ("prosecco", {12}, set()),
    ("vin santo", {12}, set()),
    ("passito di pantelleria", {12}, set()),
    ("marsala", {12}, set()),
    ("vermouth rosso", {12}, set()),
    ("aperol", set(), set()),     # #831 (revisore 23/12): niente Solfiti certi dal solo nome di marca: prodotto composto da verificare
    ("campari", set(), set()),    # idem
    ("spritz", {12}, set()),
    ("negroni", {12}, set()),
    ("bellini", {12}, set()),
    ("sangria", {12}, set()),
    ("vin brulé", {12}, set()),
    ("birra", {1}, set()),
    ("whisky", set(), set()),           # distillato: esente (All. II punto 1 d)
    ("vodka", set(), set()),
    ("gin", set(), set()),
    ("rum", set(), set()),
    ("tequila", set(), set()),
    ("baileys", {7}, set()),
    ("crema di whisky", {7}, set()),
    ("advocaat", {3}, set()),
    ("vov", {3}, {12}),
    ("amaretto", set(), {3, 8}),
    # revisore 19/12 sera: nome generico/di marca → POSSIBILE («varia secondo marca/ricetta»)
    ("frangelico", set(), {8}),
    ("nocino", {8}, set()),
    # revisore 19/12 notte: orzata = mandorle POSSIBILI (alcuni sciroppi hanno solo aromi)
    ("orzata", set(), {8}),
    ("sciroppo di orzata", set(), {8}),
    ("orgeat", set(), {8}),
    ("granatina", set(), set()),
    ("grenadine", set(), set()),
    ("sciroppo di melagrana", set(), set()),
    ("succo di melograno", set(), set()),
    ("melagrana", set(), set()),
    ("acqua tonica", set(), set()),
    ("ginger beer", set(), set()),
    ("angostura", set(), set()),
    # revisore 19/12 notte: pesce POSSIBILE (acciughe), glutine secondo la formulazione
    ("worcestershire", set(), {1, 4}),
    ("salsa worcester", set(), {1, 4}),
    ("bloody mary", set(), {4, 9}),
    ("tabasco", set(), set()),
    ("lime", set(), set()),
    ("menta", set(), set()),
    ("zucchero di canna", set(), set()),
    ("acqua panna", set(), set()),
    ("latte di cocco", set(), set()),
    ("crema di cocco", set(), set()),
    ("cocco", set(), set()),
    ("caffè", set(), set()),
    ("caffè d'orzo", {1}, set()),
    ("cacao amaro", set(), set()),
    ("albume", {3}, set()),
    ("panna montata", {7}, set()),
    ("latte intero", {7}, set()),
    ("latte d'avena", {1}, set()),      # l'avena è un cereale con glutine (All. II punto 1)
    ("latte di avena", {1}, set()),
    ("latte di soia", {6}, set()),
    ("latte di riso", set(), set()),
    ("latte di mandorla", {8}, set()),
    ("latte di nocciola", {8}, set()),
    ("latte di anacardi", {8}, set()),
    ("latte di capra", {7}, set()),
    ("bevanda di soia", {6}, set()),
    ("miele", set(), set()),
    ("cannella", set(), set()),
    ("vaniglia", set(), set()),
    ("noce moscata", set(), set()),
    ("chiodi di garofano", set(), set()),
    ("cardamomo", set(), set()),
    ("zenzero", set(), set()),
    ("pepe nero", set(), set()),
    ("peperoncino", set(), set()),
    ("sale", set(), set()),
    ("olive", set(), set()),
    ("capperi", set(), set()),
    # ── pasticceria ────────────────────────────────────────────────────────────
    ("farina 00", {1}, set()),
    ("farina manitoba", {1}, set()),
    ("farina di riso", set(), set()),
    ("farina di mais", set(), set()),
    ("farina di ceci", set(), set()),
    ("farina di mandorle", {8}, set()),
    ("farina di cocco", set(), set()),
    ("farina di castagne", set(), set()),
    ("farina di grano saraceno", set(), set()),
    ("grano saraceno", set(), set()),
    ("farina di lupino", {13}, set()),
    ("fecola di patate", set(), set()),
    ("amido di mais", set(), set()),
    ("amido di frumento", {1}, set()),
    ("semolino", {1}, set()),
    ("semola rimacinata", {1}, set()),
    ("spelta", {1}, set()),
    ("burro", {7}, set()),
    ("burro chiarificato", {7}, set()),
    ("ghee", {7}, set()),
    ("panna fresca", {7}, set()),
    ("mascarpone", {7}, set()),
    ("ricotta", {7}, set()),
    ("yoghurt", {7}, set()),
    ("yogurt greco", {7}, set()),
    ("lattosio", {7}, set()),
    ("caseinato di sodio", {7}, set()),
    ("siero di latte in polvere", {7}, set()),
    ("latte condensato", {7}, set()),
    ("uova", {3}, set()),
    ("tuorli", {3}, set()),
    ("albumi", {3}, set()),
    ("zucchero a velo", set(), set()),
    ("lievito di birra", set(), set()),
    ("lievito di birra fresco", set(), set()),
    ("lievito madre", {1}, set()),
    ("maltodestrine", set(), set()),   # esenti (All. II punto 1 b)
    ("maltitolo", set(), set()),
    ("sciroppo di glucosio", set(), set()),
    ("destrosio", set(), set()),
    ("malto d'orzo", {1}, set()),
    ("estratto di malto", {1}, set()),
    ("cioccolato fondente", set(), {6, 7}),
    ("cioccolato al latte", {7}, {6}),
    ("cioccolato bianco", {7}, {6}),
    ("burro di cacao", set(), set()),
    ("cacao", set(), set()),
    ("pasta di zucchero", set(), set()),
    ("marzapane", {8}, set()),
    ("pasta di mandorle", {8}, set()),
    ("pasta di pistacchio", {8}, set()),
    ("pasta di nocciole", {8}, set()),
    ("granella di nocciole", {8}, set()),
    ("mandorle", {8}, set()),
    ("nocciole", {8}, set()),
    ("noci", {8}, set()),
    ("gherigli di noce", {8}, set()),
    ("pistacchi", {8}, set()),
    ("anacardi", {8}, set()),
    ("noci pecan", {8}, set()),
    ("noci del brasile", {8}, set()),
    ("noci macadamia", {8}, set()),
    ("pinoli", set(), set()),          # NON frutta a guscio per l'All. II
    ("castagne", set(), set()),        # NON frutta a guscio per l'All. II
    ("marroni", set(), set()),
    ("marron glacé", set(), set()),
    ("noce di cocco", set(), set()),
    ("noci di cocco", set(), set()),
    ("noce di burro", {7}, set()),
    ("arachidi", {5}, set()),
    ("noccioline americane", {5}, set()),
    ("noccioline", set(), {5, 8}),     # ambiguo: nessuno certo, entrambi possibili (revisore)
    ("burro di arachidi", {5}, set()),
    ("burro di mandorle", {8}, set()),
    ("nutella", set(), {6, 7, 8}),         # revisore 19/12 sera: varia secondo marca/ricetta
    ("crema di nocciole", {8}, {6, 7}),
    ("gianduiotti", {8}, {7}),
    ("pralinato", {8}, set()),
    ("torrone", set(), {3, 5, 8}),         # revisore 19/12 sera: varia secondo marca/ricetta
    ("frangipane", {1, 3, 7, 8}, set()),
    ("amaretti", {3}, {8}),            # DM 22/7/2005 art. 5: armelline e/o mandorle + albume
    ("cantucci", {1, 3, 8}, set()),
    ("savoiardi", {1, 3}, set()),
    ("pan di spagna", {1, 3}, set()),
    ("pasta frolla", {1, 3, 7}, set()),
    ("pasta sfoglia", {1}, {7}),
    ("crema pasticcera", {3, 7}, {1}),
    ("crema chantilly", {7}, {3}),
    ("crème caramel", {3, 7}, set()),
    ("crema catalana", {3, 7}, set()),
    ("crème brûlée", {3, 7}, set()),
    ("panna cotta", {7}, set()),
    ("tiramisù", {1, 3, 7}, set()),
    ("tiramisu", {1, 3, 7}, set()),
    ("zabaione", {3}, {12}),
    ("meringa", {3}, set()),
    ("meringhe", {3}, set()),
    ("bignè", {1, 3, 7}, set()),
    ("profiteroles", {1, 3, 7}, set()),
    ("panettone", {1, 3, 7}, set()),   # DM 22/7/2005: uova/tuorlo + materia grassa butirrica
    ("pandoro", {1, 3, 7}, set()),
    ("colomba pasquale", {1, 3, 7, 8}, set()),  # DM 22/7/2005: mandorle nella decorazione
    ("brioche", {1, 3, 7}, set()),
    ("cornetto", {1}, {3, 7}),
    ("croissant", {1}, {3, 7}),
    ("babà", {1, 3, 7}, set()),
    ("sfogliatella", {1, 3, 7}, set()),
    ("cannolo siciliano", {1, 7}, set()),
    ("pastiera", {1, 3, 7}, set()),
    ("crostata", {1, 3, 7}, set()),
    ("wafer", {1}, set()),
    ("cialda", {1}, set()),
    ("biscotti", {1}, set()),
    ("fette biscottate", {1}, set()),
    ("canditi", set(), {12}),
    ("frutta candita", set(), {12}),
    ("uvetta", {12}, set()),
    ("albicocche secche", {12}, set()),
    ("fichi secchi", {12}, set()),
    ("datteri", set(), set()),
    ("gelato", {7}, set()),
    ("sorbetto al limone", set(), set()),
    ("stracciatella", {7}, set()),
    # ── panificazione ──────────────────────────────────────────────────────────
    ("pane", {1}, set()),
    ("pane carasau", {1}, set()),
    ("pangrattato", {1}, set()),
    ("panko", {1}, set()),
    ("pan carré", {1}, set()),
    ("piadina", {1}, set()),
    ("taralli", {1}, set()),
    ("friselle", {1}, set()),
    ("grissini", {1}, set()),
    ("crackers", {1}, set()),
    ("crostini", {1}, set()),
    ("bruschetta", {1}, set()),
    ("focaccia", {1}, set()),
    ("pizza", {1}, set()),
    ("farro", {1}, set()),
    ("orzo perlato", {1}, set()),
    ("fiocchi d'avena", {1}, set()),
    ("segale", {1}, set()),
    ("kamut", {1}, set()),
    ("cous cous", {1}, set()),
    ("bulgur", {1}, set()),
    ("seitan", {1}, set()),
    ("semi di sesamo", {11}, set()),
    ("semi di girasole", set(), set()),
    ("semi di lino", set(), set()),
    ("semi di papavero", set(), set()),
    ("polenta", set(), set()),
    ("granoturco", set(), set()),
    ("riso", set(), set()),
    # ── cucina ─────────────────────────────────────────────────────────────────
    ("spaghetti", {1}, set()),
    ("fettuccine", {1, 3}, set()),
    ("pappardelle", {1, 3}, set()),
    ("tagliolini", {1, 3}, set()),
    ("pasta all'uovo", {1, 3}, set()),
    ("stelline", {1}, set()),
    ("gnocchi di patate", {1}, set()),
    ("pizzaiola", set(), set()),
    ("carne alla pizzaiola", set(), set()),
    ("salsa marinara", set(), set()),
    ("cozze alla marinara", {14}, set()),
    ("margherita", {1, 7}, set()),
    ("marinara", {1}, set()),
    # revisore 19/12 notte: pesto = latte POSSIBILE (esistono pesti senza formaggio)
    ("pesto alla genovese", set(), {7, 8}),
    ("pesto alla trapanese", {8}, {7}),
    ("pesto rosso", set(), {7, 8}),
    ("cacio e pepe", {1, 7}, set()),
    ("amatriciana", {1, 7}, set()),
    ("gricia", {1, 7}, set()),
    ("carbonara", {1, 3, 7}, set()),
    ("besciamella", {1, 7}, set()),
    ("parmigiano reggiano", {7}, set()),
    ("grana padano", {7}, set()),
    ("pecorino romano", {7}, set()),
    ("pecorino sardo", {7}, set()),
    ("mozzarella di bufala", {7}, set()),
    ("mozzarelline", {7}, set()),
    ("fior di latte", {7}, set()),
    ("provola affumicata", {7}, set()),
    ("scamorza", {7}, set()),
    ("caciocavallo", {7}, set()),
    ("gorgonzola", {7}, set()),
    ("feta", {7}, set()),
    ("emmental", {7}, set()),
    ("asiago", {7}, set()),
    ("burrata", {7}, set()),
    ("maionese", {3}, {10}),
    ("salsa tartara", {3}, {10}),
    ("salsa rosa", {3}, {10}),
    ("aioli", set(), {3}),
    ("vitello tonnato", {3, 4}, set()),
    ("tonno", {4}, set()),
    ("orata", {4}, set()),
    ("torta decorata", {1}, set()),
    ("panatura dorata", {1}, set()),
    ("cipolla dorata", set(), set()),
    ("alici", {4}, set()),
    ("colatura di alici", {4}, set()),
    ("acciughe", {4}, set()),
    ("sarde", {4}, set()),
    ("pasta con le sarde", {1, 4}, set()),
    ("rana pescatrice", {4}, set()),
    ("trota", {4}, set()),
    ("aringa affumicata", {4}, set()),
    ("caviale", {4}, set()),
    ("bottarga", {4}, set()),
    ("uova di lompo", {4}, set()),     # uova di pesce = pesce, non "uova" (All. II punto 3)
    ("uova di salmone", {4}, set()),
    ("dashi", {4}, set()),
    ("surimi", {4}, {1, 2, 3, 6}),
    ("baccalà", {4}, set()),
    ("gamberi", {2}, set()),
    ("scampi", {2}, set()),
    ("astici", {2}, set()),
    ("granchi", {2}, set()),
    ("mazzancolle", {2}, set()),
    ("cicale di mare", {2}, set()),
    ("cozza", {14}, set()),
    ("vongola", {14}, set()),
    ("vongole veraci", {14}, set()),
    ("seppia", {14}, set()),
    ("nero di seppia", {14}, set()),
    ("polipo", {14}, set()),
    ("polpo", {14}, set()),
    ("capesante", {14}, set()),
    ("ostrica", {14}, set()),
    ("calamari", {14}, set()),
    ("totani", {14}, set()),
    ("telline", {14}, set()),
    ("cannolicchi", {14}, set()),
    ("lumaca", {14}, set()),
    ("frutti di mare", {14}, {2}),
    ("tofu", {6}, set()),
    ("edamame", {6}, set()),
    ("salsa di soia", {6}, {1}),       # revisore 19/12 notte: glutine POSSIBILE
    ("tamari", {6}, {1}),
    ("salsa teriyaki", {6}, {1}),      # si fa con salsa di soia: stesso criterio
    ("miso", {6}, set()),
    ("lecitina di soia", {6}, set()),
    ("tahina", {11}, set()),
    ("hummus", {11}, set()),
    ("senape", {10}, set()),
    ("senape di digione", {10}, set()),
    ("mostarda", {10}, set()),
    ("sedano", {9}, set()),
    ("sedano rapa", {9}, set()),
    ("soffritto", set(), {9}),
    ("lupini", {13}, set()),
    ("tempura", {1}, {3}),
    ("pastella", {1}, set()),
    ("impanatura", {1}, set()),
    ("panelle", set(), set()),
    ("olio di arachidi", {5}, set()),
    ("olio di sesamo", {11}, set()),
    ("olio extravergine di oliva", set(), set()),
    ("olio nuovo", set(), set()),
    ("patate novelle", set(), set()),
    ("cipolla nuova", set(), set()),
    ("funghi portobello", set(), set()),
    ("funghi porcini", set(), set()),
    ("mortadella", set(), {8}),
    ("guanciale", set(), set()),
    ("prosciutto crudo", set(), set()),
    ("aceto balsamico", {12}, set()),
    ("aceto di mele", set(), set()),
    ("pomodoro", set(), set()),
    ("basilico", set(), set()),
    ("aglio", set(), set()),
    ("zucchine", set(), set()),
    ("melanzane", set(), set()),
    ("ceci", set(), set()),
    ("lenticchie", set(), set()),
    ("risotto", {1}, set()),           # scelta prudente già esistente (brodo/impanatura)
]

_IDS = [t[0] for t in TABELLA]


def test_tabella_almeno_150_voci_senza_doppioni():
    assert len(TABELLA) >= 150
    assert len(set(_IDS)) == len(_IDS)


@pytest.mark.parametrize("ingrediente,attesi,possibili", TABELLA, ids=_IDS)
def test_allergeni_esatti(ingrediente, attesi, possibili):
    ids, _ = deduci_allergeni([ingrediente])
    mancanti = attesi - set(ids)
    in_piu = set(ids) - attesi
    assert not mancanti, f"{ingrediente!r}: allergeni MANCANTI {sorted(mancanti)}"
    assert not in_piu, f"{ingrediente!r}: falsi positivi {sorted(in_piu)}"


@pytest.mark.parametrize("ingrediente,attesi,possibili",
                         [t for t in TABELLA if t[2]], ids=[t[0] for t in TABELLA if t[2]])
def test_possibili_nel_warning(ingrediente, attesi, possibili):
    ids, warning = deduci_allergeni([ingrediente])
    assert warning and "Possibile" in warning
    for aid in possibili:
        assert f"(#{aid})" in warning, f"{ingrediente!r}: #{aid} non segnalato come possibile"
        assert aid not in ids          # possibile = non affermato


def test_possibili_non_inventati_su_ingredienti_semplici():
    # un ingrediente semplice non deve portare avvisi "possibile"
    for ing in ("nocciole", "mandorle", "farina 00", "uova", "burro", "melagrana", "pinoli"):
        _, warning = deduci_allergeni([ing])
        assert not warning or "Possibile" not in warning, ing


def test_formato_id_invariato():
    # gli id restano 1..14, interi, ordinati
    ids, _ = deduci_allergeni(["gamberi", "vino", "nutella", "surimi", "sedano", "lupini"])
    assert ids == sorted(ids) and all(isinstance(i, int) and 1 <= i <= 14 for i in ids)


def test_solfiti_e_possibili_nello_stesso_warning():
    _, warning = deduci_allergeni(["vino bianco", "tempura"])
    assert warning.startswith("Contiene solfiti (allergene #12)")
    assert "Uova (#3)" in warning


# ── avvertenza sempre presente sulla rotta ricetta ─────────────────────────────

@pytest.fixture
def client():
    app = Flask(__name__)
    app.register_blueprint(bp_allergeni)
    app.config["TESTING"] = True
    return app.test_client()


class _Riga(dict):
    pass


class _DBRicetta:
    def __init__(self, ingredienti):
        self._ing = ingredienti

    def execute(self, *a, **k):
        ing = self._ing

        class _Cur:
            def fetchone(self_inner):
                return None if ing is None else _Riga(ingredienti=ing)
        return _Cur()


_AVVISO = {
    "it": "Il ristoratore deve verificare e confermare",
    "en": "The restaurateur must check and confirm",
    "es": "El restaurador debe verificar y confirmar",
}


@pytest.mark.parametrize("lang", ["it", "en", "es"])
def test_ricetta_include_sempre_avvertenza(client, monkeypatch, lang):
    monkeypatch.setattr(db, "carica_grafo", lambda: _DBRicetta('["gamberi", "vino"]'))
    r = client.get(f"/v1/ricetta/r1/allergeni?lang={lang}")
    assert r.status_code == 200
    body = r.get_json()
    assert body["allergeni"] == [2, 12]
    assert _AVVISO[lang] in body["disclaimer"]
    # chiavi esistenti invariate
    for k in ("ricetta_id", "allergeni", "dettaglio", "warning"):
        assert k in body


def test_ricetta_avvertenza_anche_senza_allergeni(client, monkeypatch):
    # "nessun allergene trovato" è proprio il caso in cui l'avvertenza serve di più
    monkeypatch.setattr(db, "carica_grafo", lambda: _DBRicetta('["pomodoro", "basilico"]'))
    body = client.get("/v1/ricetta/r1/allergeni").get_json()
    assert body["allergeni"] == []
    assert _AVVISO["it"] in body["disclaimer"]


def test_ricetta_lang_sconosciuta_avvertenza_in_italiano(client, monkeypatch):
    monkeypatch.setattr(db, "carica_grafo", lambda: _DBRicetta('["burro"]'))
    body = client.get("/v1/ricetta/r1/allergeni?lang=de").get_json()
    assert _AVVISO["it"] in body["disclaimer"]


def test_avvertenza_ricetta_uguale_a_rotta_deduci(client, monkeypatch):
    monkeypatch.setattr(db, "carica_grafo", lambda: _DBRicetta('["burro"]'))
    a = client.get("/v1/ricetta/r1/allergeni").get_json()["disclaimer"]
    b = client.post("/v1/allergeni/deduci", json={"ingredienti": ["burro"]}).get_json()["disclaimer"]
    assert a == b
