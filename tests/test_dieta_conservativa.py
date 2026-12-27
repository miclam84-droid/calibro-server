"""Diete conservative (ramo diete-conservative, difetto trovato durante la #841).

Su master «vegano/vegetariano» si davano per esclusione: bastava che nel testo non ci fosse una
radice delle liste _CARNE/_PESCE/_LATTICINI_UOVA. Così «insalata di mare» (riconosciuta come
«insalat»), «paella», «cacciucco» e qualunque ingrediente non riconosciuto risultavano VEGANI.
Principio (lo stesso degli allergeni): «non trovato» ≠ «vegano». Vegano/vegetariano solo se TUTTI
gli ingredienti sono riconosciuti e compatibili; nomi generici di mare/carne/salumi/formaggio
escludono; ingrediente non riconosciuto → «non determinabile», mai «vegano».
Le regole possono solo TOGLIERE un bollino: test di confronto con la logica di master in fondo.
"""
import pytest

from routes import allergeni
from routes.allergeni import analizza_dieta, deduci_dieta


def _master(ingredienti):
    """Logica di deduci_dieta su master (fd58beb), per il confronto «mai meno severo»."""
    testo = ""
    for ing in (ingredienti or []):
        nome = ing.get("nome", "") if isinstance(ing, dict) else str(ing)
        testo += " " + nome.lower()
    r = allergeni.analizza_allergeni(ingredienti)
    negati = allergeni._regimi_non_affermabili(testo)
    non_garantiti = set(r["allergeni"]) | {p["id"] for p in r["possibili"]}
    incerto = bool(r["informazione_insufficiente"])
    vegano = (not any(k in testo for k in allergeni._NON_VEGANO)
              and not allergeni._nomi_composizione_ignota(testo)
              and not (set(r["allergeni"]) & {2, 3, 4, 7, 14})
              and "vegano" not in negati)
    vegetariano = not any(k in testo for k in allergeni._NON_VEGETARIANO) and "vegetariano" not in negati
    return {"vegano": vegano, "vegetariano": vegetariano or vegano,
            "senza_glutine": 1 not in non_garantiti and not incerto and "senza_glutine" not in negati,
            "senza_lattosio": 7 not in non_garantiti and not incerto and "senza_lattosio" not in negati}


# ── IL DIFETTO: nomi generici di mare (stesso elenco della #841) ─────────────────────────
MARE = [
    ["insalata di mare"], ["paella"], ["cacciucco"], ["cacciucco alla livornese"], ["brodetto"],
    ["bouillabaisse"], ["zarzuela"], ["cioppino"], ["caldeirada"], ["paella valenciana"],
    ["paella marinera"], ["frittura mista"], ["fritto misto"], ["fritto misto alla piemontese"],
    ["paranza"], ["antipasto di mare"], ["crudo di mare"], ["spaghetti allo scoglio"],
    ["linguine alla pescatora"], ["frutto di mare"], ["datteri di mare"], ["tartufi di mare"],
    ["mariscos"], ["bisque"], ["seafood mix"], ["misto mare"], ["mix di mare"], ["fruits de mer"],
    ["risotto di mare"], ["bagoong"],
]


@pytest.mark.parametrize("ingredienti", MARE)
def test_mare_generico_mai_vegano_ne_vegetariano(ingredienti):
    a = analizza_dieta(ingredienti)
    assert a["dieta"]["vegano"] is False and a["dieta"]["vegetariano"] is False, ingredienti
    assert a["stato"]["vegano"] in ("no", "non_determinabile")


@pytest.mark.parametrize("ingredienti", [["insalata di mare"], ["datteri di mare"], ["frutto di mare"],
                                         ["tartufi di mare"]])
def test_mare_riconosciuti_senza_allergeni_ora_esclusi(ingredienti):
    # su master (fd58beb) erano vegani: riconosciuti dalle radici «insalat», «datter», «frutto»,
    # «tartufo». Nessun controllo su _master qui: con la #841 «datteri/tartufi/frutto di mare»
    # avranno Molluschi certi e anche la logica vecchia li escluderebbe
    a = analizza_dieta(ingredienti)
    assert a["stato"]["vegetariano"] == "no"
    assert any("mare" in m for m in a["motivi"]["vegetariano"])


# ── carne, salumi, ripieni non dichiarati ───────────────────────────────────────────────
CARNE = [
    ["ragù"], ["salumi misti"], ["affettati"], ["porchetta"], ["capocollo"], ["soppressata"],
    ["finocchiona"], ["chorizo"], ["olive ascolane"], ["insalata nizzarda"], ["risotto alla milanese"],
    ["kebab"], ["fondo bruno"], ["demi-glace"], ["tortellini"], ["peperoni ripieni"],
    ["fiori di zucca ripieni"], ["polpette"], ["cotoletta"], ["amatriciana"], ["gricia"],
    ["ossobuco"], ["cotenna"], ["cotiche"], ["midollo"], ["cocciniglia"], ["E120"], ["lonza"],
    ["paccheri alla genovese"], ["burger"],
]


@pytest.mark.parametrize("ingredienti", CARNE)
def test_carne_salumi_generici_mai_vegano_ne_vegetariano(ingredienti):
    d = deduci_dieta(ingredienti)
    assert d["vegano"] is False and d["vegetariano"] is False, ingredienti


@pytest.mark.parametrize("ingredienti", [["olive ascolane"], ["insalata nizzarda"], ["peperoni ripieni"],
                                         ["risotto alla milanese"], ["cotenna"]])
def test_carne_su_master_era_vegetariano(ingredienti):
    assert _master(ingredienti)["vegetariano"] is True
    assert analizza_dieta(ingredienti)["stato"]["vegetariano"] == "no"


@pytest.mark.parametrize("ingredienti", [["melanzane", "olio evo", "sale"]])
def test_ripieno_o_polpette_dichiarati_decidono_gli_ingredienti(ingredienti):
    # «polpette DI melanzane»: la composizione è detta, la regola generica non si applica
    assert deduci_dieta(ingredienti, nome_piatto="Polpette di melanzane")["vegano"] is True
    assert deduci_dieta(ingredienti, nome_piatto="Zucchine ripiene di riso")["vegano"] is True
    assert deduci_dieta(ingredienti, nome_piatto="Zucchine ripiene")["vegano"] is False


# ── formaggi e altri prodotti animali: solo il vegano ───────────────────────────────────
@pytest.mark.parametrize("ingredienti", [["provola"], ["cacio"], ["philadelphia"], ["paneer"],
                                         ["besciamella"], ["pappa reale"], ["propoli"]])
def test_formaggio_e_prodotti_animali_non_vegani(ingredienti):
    assert deduci_dieta(ingredienti)["vegano"] is False


@pytest.mark.parametrize("ingredienti", [["provola"], ["cacio"]])
def test_formaggio_resta_vegetariano(ingredienti):
    assert deduci_dieta(ingredienti)["vegetariano"] is True


# ── non riconosciuto → «non determinabile», mai vegano ──────────────────────────────────
@pytest.mark.parametrize("ingredienti", [
    ["riso", "salsa della casa"], ["riso", "xyzzy"], ["zucchine", "condimento segreto"],
    ["riso", "Benedictine"], ["pomodoro", "triple sec"],
])
def test_non_riconosciuto_non_determinabile(ingredienti):
    assert _master(ingredienti)["vegano"] is True          # su master: vegano
    a = analizza_dieta(ingredienti)
    assert a["dieta"]["vegano"] is False and a["dieta"]["vegetariano"] is False
    assert a["stato"]["vegano"] == "non_determinabile"
    assert a["stato"]["vegetariano"] == "non_determinabile"
    assert any("non riconosciuto" in m for m in a["motivi"]["vegano"])


def test_baba_non_riconosciuto_non_e_piu_vegetariano():
    # «baba» senza accento: il vegano era già negato per nome; il vegetariano era vero
    assert _master(["baba"])["vegetariano"] is True
    assert analizza_dieta(["baba"])["stato"]["vegetariano"] == "non_determinabile"


def test_nessun_ingrediente_non_determinabile():
    a = analizza_dieta([])
    assert set(a["stato"].values()) == {"non_determinabile"}
    assert not any(a["dieta"].values())


def test_solo_nome_non_determinabile():
    a = analizza_dieta([], nome_piatto="Insalata della casa")
    assert a["stato"]["vegano"] == "non_determinabile"
    assert not any(a["dieta"].values())


# ── allergeni animali: certo → no; possibile → non determinabile ────────────────────────
@pytest.mark.parametrize("ingredienti", [["capesante"], ["mazzancolle"], ["dashi"], ["katsuobushi"],
                                         ["sarde"], ["escargot"], ["canocchie"]])
def test_pesce_crostacei_molluschi_certi_non_vegetariani(ingredienti):
    # su master il vegetariano non guardava gli allergeni: questi nomi non sono nelle radici _PESCE
    assert _master(ingredienti)["vegetariano"] is True
    a = analizza_dieta(ingredienti)
    assert a["stato"]["vegetariano"] == "no"


@pytest.mark.parametrize("ingredienti,regime", [
    (["worcestershire"], "vegetariano"),        # Pesce possibile (acciughe)
    (["cioccolato fondente"], "vegano"),        # Latte possibile
])
def test_allergene_animale_possibile_non_determinabile(ingredienti, regime):
    a = analizza_dieta(ingredienti)
    assert a["stato"][regime] == "non_determinabile"
    assert a["dieta"][regime] is False


def test_cioccolato_fondente_resta_vegetariano():
    assert deduci_dieta(["cioccolato fondente"])["vegetariano"] is True


# ── nome del piatto (facoltativo): conta come gli ingredienti ───────────────────────────
@pytest.mark.parametrize("nome", ["Paella", "Insalata di mare", "Spaghetti allo scoglio",
                                  "Spaghetti alle vongole", "Pollo al curry", "Cacciucco"])
def test_nome_del_piatto_esclude(nome):
    ing = ["riso", "zafferano", "piselli"]
    assert deduci_dieta(ing)["vegano"] is True          # senza nome: come prima
    d = deduci_dieta(ing, nome_piatto=nome)
    assert d["vegano"] is False and d["vegetariano"] is False


@pytest.mark.parametrize("nome", ["Focaccia alle olive", "Crema pasticcera", "Insalata di avocado"])
def test_nome_radici_solo_a_inizio_parola(nome):
    # «oca» in «focaccia», «astic» in «pasticcera»: nel nome le radici valgono a inizio parola
    assert deduci_dieta(["farina", "acqua", "olio evo", "sale"], nome_piatto=nome)["vegetariano"] is True


# ── positivi: il bollino resta dove tutto è riconosciuto e compatibile ──────────────────
@pytest.mark.parametrize("ingredienti", [
    ["riso", "zafferano", "piselli"], ["pasta", "pomodoro", "basilico", "olio evo", "sale"],
    ["tofu", "seitan", "tahina"], ["ceci", "lenticchie", "carote", "cipolla"],
])
def test_positivi_restano_vegani(ingredienti):
    a = analizza_dieta(ingredienti)
    assert a["stato"]["vegano"] == "si" and a["dieta"]["vegano"] is True
    assert a["dieta"]["vegetariano"] is True


# ── forma dell'output e endpoint ────────────────────────────────────────────────────────
def test_forma_deduci_dieta_invariata():
    d = deduci_dieta(["riso"])
    assert set(d) == {"vegano", "vegetariano", "senza_glutine", "senza_lattosio"}
    assert all(isinstance(v, bool) for v in d.values())


def test_vegano_implica_vegetariano():
    for ing in MARE + CARNE + [["riso"], ["provola"], ["riso", "xyzzy"]]:
        a = analizza_dieta(ing)
        if a["dieta"]["vegano"]:
            assert a["dieta"]["vegetariano"]


def test_endpoint_stato_e_motivi():
    from app import app
    c = app.test_client()
    r = c.post("/v1/dieta/deduci", json={"ingredienti": ["insalata di mare"]})
    j = r.get_json()
    assert r.status_code == 200 and j["dieta"]["vegano"] is False
    assert j["stato_dieta"]["vegano"] == "no" and j["motivi_dieta"]["vegano"]
    r = c.post("/v1/dieta/deduci", json={"ingredienti": ["riso", "xyzzy"]})
    assert r.get_json()["stato_dieta"]["vegano"] == "non_determinabile"
    r = c.post("/v1/dieta/deduci", json={"ingredienti": ["riso", "piselli"], "nome_piatto": "Paella"})
    assert r.get_json()["dieta"]["vegano"] is False
    r = c.post("/v1/dieta/deduci", json={"ingredienti": ["riso", "piselli"], "nome_piatto": 5})
    assert r.status_code == 200 and r.get_json()["dieta"]["vegano"] is True


def test_menu_builder_usa_il_nome_della_voce():
    from routes.menu_builder import _analizza_voci_allergeni
    voci = [{"nome": "Insalata di mare", "ingredienti": ["sedano", "limone", "prezzemolo"]},
            {"nome": "Spaghetti allo scoglio", "ingredienti": ["spaghetti", "aglio", "olio evo"]},
            {"nome": "Spaghetti aglio e olio", "ingredienti": ["spaghetti", "aglio", "olio evo"]}]
    _analizza_voci_allergeni(voci, "it")
    assert voci[0]["dieta"]["vegano"] is False and voci[0]["dieta"]["vegetariano"] is False
    assert voci[1]["dieta"]["vegano"] is False and voci[1]["dieta"]["vegetariano"] is False
    assert voci[2]["dieta"]["vegano"] is True


# ── MAI MENO SEVERO di master ────────────────────────────────────────────────────────────
_CORPUS = MARE + CARNE + [
    ["riso", "zafferano", "piselli"], ["pasta", "pomodoro", "basilico", "olio evo", "sale"],
    ["tofu", "seitan", "tahina"], ["provola"], ["cacio"], ["focaccia"], ["avocado"], ["nutella"],
    ["torrone"], ["carbonara"], ["lasagne"], ["pesto"], ["sfogliatella"], ["baba"], ["babà"],
    ["cioccolato fondente"], ["worcestershire"], ["capesante"], ["riso", "xyzzy"], [],
    ["latte", "zucchero"], ["pollo", "riso"], ["farina", "acqua", "lievito", "sale"],
    ["pane senza glutine"], ["farina di riso", "acqua"], ["surimi"], ["tempura"],
]


# Unica eccezione (registro del revisore 27/12, PR #867): su master «avocado» perdeva vegano e
# vegetariano per la radice «oca» trovata dentro la parola (vedi _RADICI_A_INIZIO_PAROLA). L'avocado
# è un frutto (Persea americana), un solo ingrediente senza nulla di animale: è vegano davvero.
# La focaccia NON è un'eccezione: resta non vegana/vegetariana (regola «composizione ignota»).
_ECCEZIONI_27_12 = {("avocado",): {"vegano", "vegetariano"}}


@pytest.mark.parametrize("ingredienti", _CORPUS)
def test_mai_meno_severo_di_master(ingredienti):
    prima = _master(ingredienti)
    ammessi = _ECCEZIONI_27_12.get(tuple(ingredienti), set())
    for dopo in (deduci_dieta(ingredienti), deduci_dieta(ingredienti, nome_piatto="Piatto")):
        for k, v in dopo.items():
            assert not (v and not prima[k]) or k in ammessi, (ingredienti, k)
