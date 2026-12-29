# -*- coding: utf-8 -*-
"""Difetti del motore allergeni dal registro del revisore (27/12):
  1. «farina di semi di carrube» (E410) dava Glutine: la regola «farina» scattava perché la
     precedenza delle farine senza glutine non vedeva «semi di» né il singolare «carruba»;
  2. «linguine» (e «paccheri») non davano Glutine: formati di pasta secca non in elenco;
  3. uova di pesce/molluschi/crostacei: «uovo di lompo» (singolare), «uova di muggine»,
     «uova di merluzzo», «uova di seppia»… davano Uova (e a volte niente Pesce);
  4. «wasabi in pasta» dava Glutine (scattava «pasta»);
  5. radici corte trovate dentro altre parole: «oca» in avocado/focaccia/tapioca/caciocavallo,
     «pollo» in cipollotto, «orzo» in scorzone, «cozz» in scozzese, «nocciol» in snocciolate…
     («pane» in «japanese» resta Glutine prudente: revisione interna #867, D4)
Ogni caso «prima» qui sotto falliva su master b51ce06. Niente DB."""
import pytest

from categorie_cucina import categoria_cucina
from routes.allergeni import analizza_allergeni, analizza_dieta


def _certi(nome):
    return set(analizza_allergeni([nome])["allergeni"])


def _possibili(nome):
    return {p["id"] for p in analizza_allergeni([nome])["possibili"]}


def _riconosciuto(nome):
    return not analizza_allergeni([nome])["informazione_insufficiente"]


# ── 1. carrube / farine senza glutine ─────────────────────────────────────────────────────
@pytest.mark.parametrize("nome", [
    "farina di semi di carrube",          # E410: endosperma del seme di Ceratonia siliqua
    "farina di semi di carruba",
    "farina di carruba",                  # singolare: prima «carrube» non lo prendeva
    "farina di semi di guar",             # E412: seme di Cyamopsis tetragonoloba (legume)
    "Farina di semi di carrube (LBG)",
])
def test_farina_di_semi_di_carrube_e_guar_senza_glutine(nome):
    assert 1 not in _certi(nome) and 1 not in _possibili(nome), nome
    assert _riconosciuto(nome), nome


def test_pane_di_farina_di_semi_di_carrube_come_pane_di_carrube():
    # un «pane di …» come voce resta Glutine POSSIBILE (giro 4, revisore 23/12), non certo
    for nome in ("pane di carrube", "pane di farina di semi di carrube"):
        assert 1 not in _certi(nome) and 1 in _possibili(nome), nome


@pytest.mark.parametrize("nome,attesi", [
    ("farina di carrube", set()),
    ("farina di mandorle", {8}),
    ("farina di nocciole", {8}),
    ("farina di riso", set()),
    ("farina di mais", set()),
    ("farina di castagne", set()),
    ("farina 00", {1}),
    ("farina 0", {1}),
    ("farina", {1}),
    ("farina di grano tenero", {1}),
    ("farina di frumento", {1}),
    ("farina di farro", {1}),
    ("farina di segale", {1}),
    ("farina di orzo", {1}),
    ("farina di kamut", {1}),
    ("farina di semi di carrube e farina 00", {1}),   # l'altra farina dà ancora Glutine
])
def test_farine_nessuna_regressione(nome, attesi):
    assert _certi(nome) == attesi, nome


# ── 2. linguine e altri formati di pasta ──────────────────────────────────────────────────
@pytest.mark.parametrize("nome,attesi", [
    ("linguine", {1}),
    ("Linguine", {1}),
    ("linguina", {1}),
    ("linguine trafilate al bronzo", {1}),
    ("linguine al nero di seppia", {1, 14}),
    ("linguine senza glutine", {1}),      # come «spaghetti senza glutine»: decide il ristoratore
    ("paccheri", {1}),
    ("paccheri di Gragnano", {1}),
])
def test_linguine_e_paccheri_pasta_di_grano(nome, attesi):
    assert _certi(nome) == attesi, nome


@pytest.mark.parametrize("nome", ["linguine di riso", "spaghetti di riso", "pasta di riso",
                                  "tagliatelle di riso"])
def test_pasta_di_riso_senza_glutine(nome):
    assert 1 not in _certi(nome), nome
    assert _riconosciuto(nome), nome


@pytest.mark.parametrize("nome,attesi", [
    ("spaghetti", {1}), ("bucatini", {1}), ("tagliatelle", {1, 3}), ("gnocchi", {1}),
    ("penne", {1}), ("rigatoni", {1}), ("fettuccine", {1, 3}), ("pasta", {1}),
    ("pasta di semola", {1}),
])
def test_formati_di_pasta_nessuna_regressione(nome, attesi):
    assert _certi(nome) == attesi, nome


def test_lingua_di_manzo_non_e_pasta():
    assert 1 not in _certi("lingua di manzo")


# ── 3. uova di volatili sì, uova di pesce/molluschi/crostacei no ───────────────────────────
@pytest.mark.parametrize("nome", [
    "uova", "uovo", "tuorlo", "albume", "uovo pastorizzato", "uova di quaglia", "uovo di quaglia",
    "uova di gallina", "uova d'anatra", "uova di oca", "tuorlo d'uovo", "albumi", "uova sode",
])
def test_uova_di_volatili_restano_uova(nome):
    assert 3 in _certi(nome), nome


@pytest.mark.parametrize("nome,attesi", [
    ("uova di lompo", {4}),
    ("uovo di lompo", {4}),               # prima: Uova e niente Pesce
    ("uova d'aringa", {4}),
    ("uova di salmone", {4}),
    ("uova di trota", {4}),
    ("uova di storione", {4}),
    ("uova di pesce volante", {4}),
    ("uova di muggine", {4}),             # prima: Uova e niente Pesce (bottarga di muggine)
    ("bottarga", {4}),
    ("bottarga di muggine", {4}),
    ("uova di merluzzo", {4}),
    ("uova di tonno", {4}),
    ("uova di seppia", {14}),
    ("uova di gamberi", {2}),
    ("uova di granchio", {2}),
    ("uova di sarde", {4}),
])
def test_uova_di_pesce_molluschi_crostacei_non_sono_uova(nome, attesi):
    assert _certi(nome) == attesi, nome


@pytest.mark.parametrize("ingredienti", [
    ["uova di lompo", "tuorlo"], ["bottarga", "uova"], ["salmone", "uova"],
    ["uova di quaglia", "uova di salmone"], ["uova di merluzzo", "uovo"],
])
def test_uova_vere_insieme_alle_uova_di_pesce(ingredienti):
    assert {3, 4} <= set(analizza_allergeni(ingredienti)["allergeni"]), ingredienti


# ── 4. wasabi in pasta ────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("nome", ["wasabi in pasta", "Wasabi in pasta", "wasabi (in pasta)",
                                  "pasta di wasabi"])
def test_wasabi_in_pasta_non_e_pasta_di_grano(nome):
    assert 1 not in _certi(nome), nome


@pytest.mark.parametrize("nome", ["pasta al wasabi", "spaghetti al wasabi", "linguine al wasabi"])
def test_pasta_condita_col_wasabi_resta_pasta(nome):
    assert 1 in _certi(nome), nome


# ── 5. radici corte dentro altre parole: allergeni ────────────────────────────────────────
@pytest.mark.parametrize("nome,assente", [
    ("tartufo scorzone", 1),              # «orzo» dentro «scorzone» (Tuber aestivum)
    ("scorzone", 1),
    ("scorzonera", 1),                    # ortaggio (Scorzonera hispanica)
    ("whisky scozzese", 14),              # «cozz» dentro «scozzese»
    ("olive snocciolate", 8),             # «nocciol» dentro «snocciolate»
    ("olive denocciolate", 8),
])
def test_radici_corte_non_danno_allergeni_finti(nome, assente):
    assert assente not in _certi(nome), nome


@pytest.mark.parametrize("nome,atteso", [
    ("orzo perlato", 1), ("caffè d'orzo", 1), ("cozze", 14), ("nocciole", 8),
    ("nocciole tostate", 8), ("pane", 1), ("pan di spagna", 1),
])
def test_radici_corte_nessuna_regressione(nome, atteso):
    assert atteso in _certi(nome), nome


def test_olive_snocciolate_restano_olive():
    assert _certi("olive snocciolate") == set() and _riconosciuto("olive snocciolate")


# ── 5. radici corte dentro altre parole: diete ────────────────────────────────────────────
@pytest.mark.parametrize("nome", [
    "avocado", "amido di tapioca", "caciocavallo",               # «oca»
    "cipollotto",                                                  # «pollo»
    "crema pasticcera",                                            # «astic»
    "whisky scozzese",                                             # «cozz»
])
def test_vegetariano_non_tolto_da_radici_dentro_le_parole(nome):
    assert analizza_dieta([nome])["stato"]["vegetariano"] == "si", nome


@pytest.mark.parametrize("nome", ["melagrana", "caffè nuovo", "olio nuovo", "cipollotto"])
def test_vegano_non_tolto_da_radici_dentro_le_parole(nome):
    assert analizza_dieta([nome])["stato"]["vegano"] == "si", nome


def test_nuova_non_e_uova_anche_con_parole_ignote():
    # verifica interna #871 (N1): «papua», «guinea» non sono parole note, quindi il regime non è più «si»; ma
    # resta non determinabile, mai «no» per le uova dentro «nuova»
    d = analizza_dieta(["caffè papua nuova guinea"])
    assert d["stato"]["vegano"] == "non_determinabile"
    assert not any("«uov" in m for m in d["motivi"]["vegano"]), d["motivi"]


# «tellin» NON passa a inizio parola (revisione interna #867, D1): Valtellina resta come su master
@pytest.mark.parametrize("nome,radice", [("friulano (tocai)", "oca")])
def test_radice_dentro_la_parola_non_e_un_motivo(nome, radice):
    motivi = analizza_dieta([nome])["motivi"]["vegetariano"]
    assert not any(f"«{radice}»" in m for m in motivi), motivi


@pytest.mark.parametrize("nome", [
    "oca", "petto d'oca", "fegato d'oca", "oca arrosto", "pollo", "brodo di pollo",
    "cosce di pollo", "astice", "orata", "telline", "tortellini", "cozze", "whisky e cozze",
])
def test_carne_e_pesce_veri_restano_non_vegetariani(nome):
    assert analizza_dieta([nome])["stato"]["vegetariano"] != "si", nome


@pytest.mark.parametrize("nome", ["torta decorata", "panatura dorata"])
def test_orata_resta_a_sottostringa_composizione_ignota(nome):
    # «orata» NON passa a inizio parola: torta e panatura hanno spesso uova o burro
    assert analizza_dieta([nome])["stato"]["vegano"] != "si", nome


@pytest.mark.parametrize("nome", ["uova", "uovo", "pasta all'uovo", "grana padano", "grana"])
def test_uova_e_grana_veri_restano_non_vegani(nome):
    assert analizza_dieta([nome])["stato"]["vegano"] != "si", nome


# ── 3 bis. Famiglie (#860): «di X» dopo una forma avicola decide con l'elenco chiuso ──────
@pytest.mark.parametrize("nome", ["uova cotte di seppia", "uova pastorizzate di merluzzo",
                                  "uova sode di carpa"])
def test_famiglie_forma_avicola_seguita_da_specie_non_volatile(nome):
    assert categoria_cucina((nome, {"categoria": None})) != "uova", nome


@pytest.mark.parametrize("nome", ["uova sode di quaglia", "uovo pastorizzato", "uovo in camicia",
                                  "uova pastorizzate di gallina", "uova fresche di gallina",
                                  "uovo in camicia con crema di parmigiano"])
def test_famiglie_uova_di_volatile_restano_uova(nome):
    assert categoria_cucina((nome, {"categoria": None})) == "uova", nome


# ── focaccia come voce: composizione ignota, come il cornetto (revisore 27/12) ─────────────
@pytest.mark.parametrize("nome", ["focaccia", "Focaccia", "focaccia barese", "focaccia genovese",
                                  "focaccia di Recco", "focaccia alle olive", "focaccia senza glutine",
                                  "focaccine", "schiacciata", "schiacciata toscana"])
def test_focaccia_come_voce_non_vegana_ne_vegetariana(nome):
    for nome_piatto in ("", "Panino"):
        st = analizza_dieta([nome], nome_piatto=nome_piatto)["stato"]
        assert st["vegano"] != "si" and st["vegetariano"] != "si", (nome, st)


def test_focaccia_tra_altri_ingredienti():
    st = analizza_dieta(["focaccia", "pomodoro", "rucola"])["stato"]
    assert st["vegano"] == "non_determinabile" and st["vegetariano"] == "non_determinabile"


@pytest.mark.parametrize("nome", ["farina per focaccia", "farina da focaccia"])
def test_farina_per_focaccia_non_e_la_focaccia(nome):
    st = analizza_dieta([nome])["stato"]
    assert st["vegano"] == "si" and st["vegetariano"] == "si", st


def test_focaccia_preparata_decidono_gli_ingredienti():
    ing = ["farina", "acqua", "olio evo", "sale", "lievito"]
    st = analizza_dieta(ing, nome_piatto="Focaccia alle olive")["stato"]
    assert st["vegano"] == "si" and st["vegetariano"] == "si"
    st = analizza_dieta(ing + ["strutto"], nome_piatto="Focaccia")["stato"]
    assert st["vegano"] == "no" and st["vegetariano"] == "no"
