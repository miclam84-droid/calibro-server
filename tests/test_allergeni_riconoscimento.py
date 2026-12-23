"""Allergeni, 23/12: 4 difetti noti corretti e i 30 ingredienti non riconosciuti più frequenti.

Misura del Planner (23/12, PR #824): escludendo i crostacei, 412 piatti su 1.078 erano «non
verificati» perché il motore allergeni non riconosceva un ingrediente (316 ingredienti diversi).
Qui: un test per ogni difetto corretto e per ognuno dei 30 ingredienti, con il suo esito
(anche «nessuno dei 14 allergeni UE» è un esito: l'ingrediente è riconosciuto).
Allergeni = i 14 del Reg. UE 1169/2011, Allegato II. Dati scritti qui: nessun DB, nessuna rete."""
import pytest

from routes import allergeni as al
from routes.allergeni import analizza_allergeni
from routes.planner_esclusioni import valuta


def _esito(nome):
    r = analizza_allergeni([nome])
    return (set(r["allergeni"]), {p["id"] for p in r["possibili"]},
            [v["motivo"] for v in r["informazione_insufficiente"]])


def _riconosciuto(nome):
    return _esito(nome)[2] == []


# ── 1. i 4 difetti noti ───────────────────────────────────────────────────────

@pytest.mark.parametrize("nome", ["cosce di pollo", "grasso d'anatra", "spalla d'agnello",
                                  "Cosce di pollo", "spalla di agnello", "grasso di anatra"])
def test_difetti_carni_riconosciute_senza_allergeni(nome):
    assert _esito(nome) == (set(), set(), [])


def test_difetto_pasta_di_peperoncino_non_e_glutine():
    assert _esito("pasta di peperoncino") == (set(), set(), [])


# «pasta di» + vegetale/condimento: regole esplicite, l'allergene è quello dell'ingrediente
@pytest.mark.parametrize("nome,certi", [
    ("pasta di sesamo", {11}),          # Sesamo
    ("pasta di acciughe", {4}),         # Pesce
    ("pasta di miso", {6}),             # Soia
    ("pasta di mandorle", {8}),         # Frutta a guscio
    ("pasta di pistacchio pura", {8}),
    ("pasta di gamberetti", {2}),       # Crostacei, non Glutine
    ("pasta di soia", {6}),
    ("pasta di vaniglia", set()),
    ("pasta di pomodoro", set()),
    ("pasta d'aglio", set()),
])
def test_pasta_di_vegetale_o_condimento(nome, certi):
    c, _p, ins = _esito(nome)
    assert c == certi and 1 not in c and ins == []


def test_pasta_di_curry_dipende():
    # prodotto composto: niente Glutine, allergeni POSSIBILI della composizione tipica, e resta
    # da verificare sull'etichetta
    for nome in ("pasta di curry", "pasta di curry verde", "pasta di curry Massaman"):
        c, p, ins = _esito(nome)
        assert c == set() and p == {2, 4, 10} and ins == [al._MOTIVO_COMPOSTO], nome


def test_pasta_di_ingrediente_ignoto_niente_glutine_ma_da_verificare():
    c, _p, ins = _esito("pasta di achiote")
    assert 1 not in c and ins == [al._MOTIVO_SCONOSCIUTO]


@pytest.mark.parametrize("nome", ["pasta", "pasta di semola", "pasta di grano duro",
                                  "pasta di farro", "pasta e fagioli", "pasta all'uovo"])
def test_pasta_di_grano_resta_glutine(nome):
    assert 1 in _esito(nome)[0]


# ── 2. i 30 ingredienti più frequenti (top30.json della misura del 23/12) ─────
# (nome, certi, possibili, da verificare: None | "composto")
TOP30 = [
    ("brodo di carne", set(), {9}, None),
    ("stabilizzante", set(), set(), "composto"),
    ("petto di pollo", set(), set(), None),
    ("luppolo", set(), set(), None),
    ("triple sec", set(), set(), None),
    ("brodo vegetale", set(), {9}, None),
    ("liquore al caffè", set(), set(), None),
    ("tonnarelli", {1}, {3}, None),
    ("spalla di maiale", set(), set(), None),
    ("ragù", set(), {7, 9, 12}, None),
    ("crème de cassis", set(), set(), None),
    ("luppolo saaz", set(), set(), None),
    ("bistecca di manzo", set(), set(), None),
    ("brodo di pollo", set(), {9}, None),
    ("fettine di vitello", set(), set(), None),
    ("baccello di vaniglia", set(), set(), None),
    ("cointreau", set(), set(), None),
    ("sciroppo semplice", set(), set(), None),
    ("saccarosio", set(), set(), None),
    ("stabilizzante neutro", set(), set(), "composto"),
    ("maraschino", set(), set(), None),
    ("barbabietola cotta", set(), set(), None),
    ("sciroppo di miele", set(), set(), None),
    ("caramello", set(), {7}, None),
    ("gochujang", set(), {1, 6}, None),
    ("rigatoni", {1}, set(), None),
    ("noodles di riso", set(), set(), None),
    ("angostura", set(), set(), None),
    ("apricot brandy", set(), set(), None),
    ("luppolo cascade", set(), set(), None),
]


def test_sono_trenta():
    assert len(TOP30) == 30 and len({t[0] for t in TOP30}) == 30


@pytest.mark.parametrize("nome,certi,possibili,verifica", TOP30)
def test_top30_esito(nome, certi, possibili, verifica):
    c, p, ins = _esito(nome)
    assert c == certi and p == possibili
    if verifica == "composto":
        assert ins == [al._MOTIVO_COMPOSTO]      # riconosciuto come prodotto composto da etichetta
    else:
        assert ins == []                         # riconosciuto: non più «non riconosciuto»
    assert al._MOTIVO_SCONOSCIUTO not in ins


def test_ogni_voce_senza_allergeni_ha_esito_e_fonte():
    for radice, esito, fonte in al._RICONOSCIUTI_SENZA_ALLERGENI:
        assert radice and esito.startswith("nessuno") and len(fonte) > 20, radice
        assert radice in al._NOTI_SENZA_ALLERGENI
        if "composizione tipica" in esito:
            assert "verificare l'etichetta" in fonte or "senza accento" in fonte, radice


@pytest.mark.parametrize("lang", ["en", "es"])
def test_motivi_nuovi_tradotti(lang):
    for chiave in ("brodo", "ragù", "caramello", "gochujang", "tonnarell", "miscela curry"):
        for _aid, motivo in al._POSSIBILI[chiave]:
            assert al._traduci_motivo(motivo, lang) != motivo, (chiave, motivo)


def test_composti_possibili_non_certi():
    # gochujang e pasta di curry: prodotti composti → allergeni POSSIBILI, mai certi
    for nome in ("gochujang", "salsa gochujang", "pasta di curry rossa"):
        assert _esito(nome)[0] == set(), nome
    r = analizza_allergeni(["gochujang"])
    assert all("prodotto composto" in p["motivo"] for p in r["possibili"])


# ── 3. limiti delle regole nuove (nessun allergene nascosto, nessun falso riconosciuto) ──

def test_il_taglio_non_toglie_allergeni():
    assert 4 in _esito("filetto di salmone")[0]
    assert 2 in _esito("polpa di granchio")[0]
    assert _esito("coscia di zorbaflex")[2] == [al._MOTIVO_SCONOSCIUTO]
    assert _esito("petto")[2] == [al._MOTIVO_SCONOSCIUTO]          # serve «di + carne nota»


def test_carne_di_resta_come_prima():
    assert _riconosciuto("carne di manzo") and _riconosciuto("carne di cavallo")


def test_stabilizzante_solo_come_nome_dell_ingrediente():
    c, _p, ins = _esito("Senape (opzionale, stabilizzante)")
    assert c == {10} and ins == []
    assert _esito("stabilizzante neutro per gelato")[2] == [al._MOTIVO_COMPOSTO]
    assert _esito("5 g stabilizzante")[2] == [al._MOTIVO_COMPOSTO]


def test_noodles_da_soli_restano_da_verificare():
    assert _esito("noodles")[2] == [al._MOTIVO_SCONOSCIUTO]


def test_caramellato_non_e_caramello():
    assert 7 not in _esito("cipolle caramellate")[1]
    assert 7 in _esito("caramello salato")[1]


def test_brodo_pronto_resta_prodotto_composto():
    for nome in ("brodo pronto", "dado per brodo", "brodo granulare"):
        assert _esito(nome)[2] == [al._MOTIVO_COMPOSTO], nome


def test_bacche_e_baccelli_sono_quantita():
    assert _riconosciuto("bacche di ginepro") and _riconosciuto("baccelli di vaniglia bourbon")


# ── 4. forma dell'output e Planner invariati ──────────────────────────────────

def test_forma_output_invariata():
    r = analizza_allergeni(["petto di pollo", "gochujang", "pasta di curry"], "Curry")
    assert set(r) == {"allergeni", "possibili", "informazione_insufficiente", "warning"}
    assert all(set(p) == {"id", "motivo", "termine"} for p in r["possibili"])
    assert all(set(v) == {"ingrediente", "motivo"} for v in r["informazione_insufficiente"])
    ids, warning = al.deduci_allergeni(["pasta di peperoncino"], "Penne all'arrabbiata")
    assert ids == [1] and warning is None      # glutine dal NOME del piatto (penne), non dalla pasta di peperoncino


def test_planner_tre_stati_con_i_nuovi_riconoscimenti():
    # prima «non verificato» per crostacei (petto di pollo, brodo, luppolo non riconosciuti)
    assert valuta("Pollo al brodo", ["petto di pollo", "brodo di carne", "sale"], {2}, []) == (None, None)
    assert valuta("Birra artigianale", ["malto d'orzo", "luppolo saaz", "lievito"], {2}, []) == (None, None)
    # possibili che contano solo se l'allergene è escluso
    stato, v = valuta("Bibimbap", ["riso", "manzo", "gochujang"], {1}, [])
    assert stato == "non_verificata" and v["causa"] == "possibile"
    assert valuta("Bibimbap", ["riso", "manzo", "gochujang"], {2}, []) == (None, None)
    stato, v = valuta("Green curry", ["pasta di curry verde", "latte di cocco", "petto di pollo"], {2}, [])
    assert stato == "non_verificata" and v["causa"] == "possibile"
    assert v["ingredienti"] == [{"ingrediente": "pasta di curry verde", "tipo": "composto"}]
    # la pasta di curry non è più Glutine certo
    assert valuta("Green curry", ["pasta di curry verde", "latte di cocco"], {1}, [])[0] == "non_verificata"
    # lo stabilizzante resta da verificare (prodotto composto)
    stato, v = valuta("Gelato fior di latte", ["latte", "zucchero", "stabilizzante"], {2}, [])
    assert v["ingredienti"] == [{"ingrediente": "stabilizzante", "tipo": "composto"}]


# ── 5. secondo commit (#831): conservati con solfiti, noodles di riso, «bitter» ──

@pytest.mark.parametrize("nome", ["ciliegie al maraschino", "ciliegina al maraschino",
                                  "Ciliegine al maraschino", "maraschino cherries",
                                  "ciliegie da cocktail", "sciroppo di maraschino"])
def test_ciliegie_al_maraschino_solfiti_possibili(nome):
    # prima: «ciliegina al maraschino» riconosciuta SENZA allergeni (comincia con «cilieg»)
    c, p, ins = _esito(nome)
    assert 12 in p and 12 not in c and ins == [], nome
    r = analizza_allergeni([nome])
    assert "verificare l'etichetta" in r["possibili"][0]["motivo"]


def test_maraschino_liquore_e_ciliegie_semplici_invariati():
    assert _esito("maraschino") == (set(), set(), [])
    assert _esito("ciliegie") == (set(), set(), [])
    assert 12 in _esito("ciliegie candite")[1]          # regola «candit» di prima


@pytest.mark.parametrize("nome", ["frutti di bosco misti disidratati", "mango essiccato",
                                  "fragole disidratate"])
def test_frutta_disidratata_solfiti_possibili(nome):
    c, p, _ = _esito(nome)
    assert 12 in p and 12 not in c


@pytest.mark.parametrize("nome", ["frutta essiccata", "albicocche secche", "uvetta", "fichi secchi"])
def test_frutta_secca_solforata_resta_certa(nome):
    assert 12 in _esito(nome)[0]


@pytest.mark.parametrize("nome", ["spaghetti di riso", "vermicelli di riso", "noodle di riso",
                                  "noodles di riso", "tagliatelle di riso", "spaghettini di riso"])
def test_noodles_di_riso_niente_glutine(nome):
    assert _esito(nome) == (set(), set(), [])


def test_spaghetti_di_grano_restano_glutine():
    for nome in ("spaghetti", "vermicelli", "tagliatelle"):
        c, _p, ins = _esito(nome)
        assert 1 in c or ins == [al._MOTIVO_SCONOSCIUTO], nome   # «vermicelli» da solo: da verificare
    assert 1 in _esito("spaghetti")[0] and 1 in _esito("tagliatelle")[0]


@pytest.mark.parametrize("nome", ["angostura bitters", "angostura bitter", "bitter angostura",
                                  "bitter all'angostura", "Angostura"])
def test_angostura_bitters_come_angostura(nome):
    # stesso prodotto, stesso esito di «angostura»: nessuno dei 14 nella composizione tipica
    assert _esito(nome) == (set(), set(), [])


@pytest.mark.parametrize("nome", ["bitter", "bitter all'arancia", "peychaud's bitters",
                                  "bitter aromatico"])
def test_bitter_solfiti_possibili_non_certi(nome):
    # la regola «bitter → Solfiti certi» non aveva fonte: ora possibile
    c, p, _ = _esito(nome)
    assert 12 not in c and 12 in p


def test_bitter_con_vino_o_marca_resta_certo():
    assert 12 in _esito("bitter campari")[0]             # «campari» resta tra i certi
    assert 12 in _esito("negroni")[0]                    # vermouth = vino
    assert 12 in analizza_allergeni(["bitter", "prosecco"])["allergeni"]


def test_bittering_del_luppolo_non_e_bitter():
    for nome in ("luppolo citra (bittering, 60 min)", "Luppolo (bittering)"):
        assert _esito(nome) == (set(), set(), []), nome


@pytest.mark.parametrize("lang", ["en", "es"])
def test_motivi_secondo_commit_tradotti(lang):
    for chiave in ("ciliegie conservate", "frutta disidratata", "bitter"):
        for _aid, motivo in al._POSSIBILI[chiave]:
            assert al._traduci_motivo(motivo, lang) != motivo, chiave
