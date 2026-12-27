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
    ("triple sec", set(), set(), "composto"),   # liquore: prodotto composto da verificare (secondo giro)
    ("brodo vegetale", set(), {9}, None),
    ("liquore al caffè", set(), set(), "composto"),   # liquore: prodotto composto da verificare (secondo giro)
    ("tonnarelli", {1}, {3}, None),
    ("spalla di maiale", set(), set(), None),
    ("ragù", set(), {9, 12}, None),          # secondo giro: niente latte per il ragù generico
    ("crème de cassis", set(), set(), "composto"),   # liquore: prodotto composto da verificare (secondo giro)
    ("luppolo saaz", set(), set(), None),
    ("bistecca di manzo", set(), set(), None),
    ("brodo di pollo", set(), {9}, None),
    ("fettine di vitello", set(), set(), None),
    ("baccello di vaniglia", set(), set(), None),
    ("cointreau", set(), set(), "composto"),   # liquore: prodotto composto da verificare (secondo giro)
    ("sciroppo semplice", set(), set(), None),
    ("saccarosio", set(), set(), None),
    ("stabilizzante neutro", set(), set(), "composto"),
    ("maraschino", set(), set(), "composto"),   # liquore: prodotto composto da verificare (secondo giro)
    ("barbabietola cotta", set(), set(), None),
    ("sciroppo di miele", set(), set(), None),
    ("caramello", set(), {7}, None),
    ("gochujang", set(), {1, 6}, None),
    ("rigatoni", {1}, set(), None),
    ("noodles di riso", set(), set(), None),
    ("angostura", set(), set(), "composto"),   # liquore: prodotto composto da verificare (secondo giro)
    ("apricot brandy", set(), set(), "composto"),   # liquore: prodotto composto da verificare (secondo giro)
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
        assert radice and esito == "nessuno" and len(fonte) > 20, radice
        assert radice in al._NOTI_SENZA_ALLERGENI
    # secondo giro: nessun liquore/bitter tra i «senza allergeni»
    radici = {r for r, _e, _f in al._RICONOSCIUTI_SENZA_ALLERGENI}
    assert not radici & {r for r, _c, _p in al._COMPOSTI_DA_VERIFICARE}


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
    assert _riconosciuto("carne di manzo")
    # verifica interna #871 (N1): ogni parola significativa deve essere riconosciuta; «cavallo» non è tra gli
    # ingredienti noti, quindi «carne di cavallo» ora resta da verificare (prima bastava «carne» in testa)
    assert not _riconosciuto("carne di cavallo")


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
    # «maraschino cherries» comincia con «maraschino»: anche prodotto composto (secondo giro)
    assert 12 in p and 12 not in c and ins in ([], [al._MOTIVO_COMPOSTO]), nome
    r = analizza_allergeni([nome])
    assert "verificare l'etichetta" in r["possibili"][0]["motivo"]


def test_maraschino_liquore_e_ciliegie_semplici_invariati():
    assert _esito("maraschino") == (set(), set(), [al._MOTIVO_COMPOSTO])   # liquore: da verificare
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


# secondo giro del revisore: liquori e bitter = prodotti composti DA VERIFICARE, coerenti tra loro,
# senza allergeni inventati; niente Solfiti certi dal solo nome commerciale
@pytest.mark.parametrize("nome", ["angostura", "angostura bitters", "angostura bitter", "bitter angostura",
                                  "bitter all'angostura", "bitter", "bitter all'arancia",
                                  "peychaud's bitters", "bitter aromatico", "bitter campari", "campari",
                                  "Campari", "aperol", "Aperol", "triple sec", "triple sec / cointreau",
                                  "Cointreau", "crème de cassis", "creme de cassis", "maraschino luxardo",
                                  "apricot brandy", "liquore al caffè", "liquore al caffè (kahlúa o simile)"])
def test_liquori_e_bitter_composti_da_verificare(nome):
    r = analizza_allergeni([nome])
    assert r["allergeni"] == [] and r["possibili"] == [], nome     # niente certi, niente inventati
    assert r["informazione_insufficiente"] == [{"ingrediente": nome, "motivo": al._MOTIVO_COMPOSTO}]


def test_mai_nessun_allergene_per_un_liquore():
    # «non ho trovato allergeni» ≠ «ho verificato che non ne contiene»
    for radice, _cosa, _perche in al._COMPOSTI_DA_VERIFICARE:
        r = analizza_allergeni([radice])
        assert r["informazione_insufficiente"], radice
        assert r["warning"] and "Informazione insufficiente" in r["warning"], radice


def test_vino_e_vermouth_espliciti_restano_solfiti_certi():
    # la regola del vino ha fonte (Reg. UE 1169/2011 All. II n. 12; vermouth = vino aromatizzato,
    # Reg. UE 251/2014): un piatto con vino o vermouth scritti resta certo, il bitter no
    assert 12 in analizza_allergeni(["bitter", "prosecco"])["allergeni"]
    assert 12 in analizza_allergeni(["campari", "vermouth rosso", "gin"])["allergeni"]
    assert 12 in _esito("negroni")[0] and 12 in _esito("spritz")[0]
    assert 12 not in _esito("bitter campari")[0] and 12 not in _esito("aperol")[0]


def test_bittering_del_luppolo_non_e_bitter():
    for nome in ("luppolo citra (bittering, 60 min)", "Luppolo (bittering)"):
        assert _esito(nome) == (set(), set(), []), nome


@pytest.mark.parametrize("lang", ["en", "es"])
def test_motivi_secondo_commit_tradotti(lang):
    for chiave in ("ciliegie conservate", "frutta disidratata", "ragubolognese", "ragunapoletano",
                   "ragugenovese", "ragù"):
        for _aid, motivo in al._POSSIBILI[chiave]:
            assert al._traduci_motivo(motivo, lang) != motivo, chiave


# ── 6. secondo giro del revisore: ragù distinti, brodo industriale con entrambe le informazioni ──

@pytest.mark.parametrize("nome,possibili", [
    ("ragù alla bolognese", {7, 9, 12}),      # latte facoltativo nella ricetta depositata AIC
    ("ragù bolognese", {7, 9, 12}),
    ("ragù napoletano", {12}),                # niente latte, niente sedano obbligatorio
    ("ragù alla napoletana", {12}),
    ("ragù alla genovese", {9, 12}),          # niente latte
    ("ragù", {9, 12}),                        # generico: il latte della bolognese NON si trasferisce
    ("ragu", {9, 12}),
])
def test_ragu_distinti_dal_nome(nome, possibili):
    c, p, ins = _esito(nome)
    assert c == set() and p == possibili and ins == [], nome


def test_ragu_nel_nome_del_piatto():
    poss = lambda n: {p["id"] for p in analizza_allergeni(["carne"], n)["possibili"]}
    assert 7 not in poss("Ragù Napoletano") and 7 not in poss("Ragù alla Genovese")
    assert 7 not in poss("Calamari ripieni al ragù")
    assert 7 in poss("Ragù alla Bolognese") and 7 in poss("Tagliatelle alla bolognese")
    assert _esito("ragusano")[1] == set()    # il formaggio non diventa ragù


@pytest.mark.parametrize("nome", ["brodo granulare", "brodo pronto", "dado per brodo",
                                  "brodo di carne industriale"])
def test_brodo_industriale_conserva_entrambe_le_informazioni(nome):
    r = analizza_allergeni([nome])
    assert [p["id"] for p in r["possibili"]] == [9]                         # sedano possibile
    assert r["informazione_insufficiente"] == [{"ingrediente": nome, "motivo": al._MOTIVO_COMPOSTO}]
    assert "Possibile" in r["warning"] and "Informazione insufficiente" in r["warning"]
    # e nel Planner: con il sedano escluso entrambe le cose arrivano alla pagina
    stato, v = valuta("Risotto", ["riso", nome], {9}, [])
    assert stato == "non_verificata" and v["causa"] == "possibile"
    assert [p["id"] for p in v["possibili"]] == [9]
    assert v["ingredienti"] == [{"ingrediente": nome, "tipo": "composto"}]


# ── 7. quarto commit: due falsi positivi di Glutine trovati dopo il verdetto (analisi lotto 12) ──

@pytest.mark.parametrize("nome", ["zucchero semolato", "Zucchero semolato", "zucchero semolato fine",
                                  "zucchero semolato extrafine"])
def test_zucchero_semolato_non_e_glutine(nome):
    # prima: Glutine CERTO per la sottostringa «semola»
    assert _esito(nome) == (set(), set(), [])


def test_semolato_da_solo_non_diventa_riconosciuto():
    c, _p, ins = _esito("semolato")
    assert 1 not in c and ins == [al._MOTIVO_SCONOSCIUTO]


@pytest.mark.parametrize("nome", ["semola", "semola di grano duro", "semola rimacinata",
                                  "semola rimacinata di grano duro", "semolino", "farina di semola"])
def test_semola_e_semolino_restano_glutine(nome):
    assert 1 in _esito(nome)[0]


@pytest.mark.parametrize("nome", ["farina di cicerchia", "Farina di cicerchia", "semola di cicerchia"])
def test_farina_di_cicerchia_non_e_glutine(nome):
    # cicerchia = legume (Lathyrus sativus), non un cereale dell'Allegato II punto 1
    assert _esito(nome) == (set(), set(), [])


@pytest.mark.parametrize("nome", ["farina 00", "farina di farro", "farina di frumento"])
def test_farine_di_cereali_restano_glutine(nome):
    # quinto commit: tolto «pane di cicerchia», che qui era fissato a Glutine CERTO dal solo nome
    assert 1 in _esito(nome)[0]


# ── 8. quinto commit: precedenza del «pane» (revisore 23/12: il nome non prevale sulla composizione) ──

def _r(ingredienti, nome=""):
    r = analizza_allergeni(ingredienti, nome)
    return set(r["allergeni"]), {p["id"] for p in r["possibili"]}


def test_pane_di_cicerchia_ingrediente_glutine_possibile_non_certo():
    # la composizione del pane comprato non è documentata: possibile, mai certo
    c, p = _r(["pane di cicerchia"])
    assert 1 not in c and 1 in p
    r = analizza_allergeni(["pane di cicerchia"])
    assert "verificare" in r["possibili"][0]["motivo"]
    assert al._traduci_motivo(r["possibili"][0]["motivo"], "en") != r["possibili"][0]["motivo"]


@pytest.mark.parametrize("ingredienti", [["pane di frumento"], ["pane misto cicerchia e frumento"],
                                         ["pane di cicerchia e frumento"], ["pane di cicerchia", "avena"],
                                         ["farina di frumento"], ["pane"]])
def test_pane_con_cereale_o_senza_farina_indicata_resta_certo(ingredienti):
    assert 1 in _r(ingredienti)[0]


def test_farina_di_cicerchia_da_sola():
    assert _r(["farina di cicerchia"]) == (set(), set())


def test_ricetta_pane_di_cicerchia_con_sola_farina_di_cicerchia():
    # come le tre ricette pane-di-cicerchia* della copia locale
    ingr = ["farina di cicerchia", "acqua", "sale", "lievito di birra fresco"]
    assert _r(ingr, "Pane di cicerchia") == (set(), set())
    assert _r(ingr, "Pane") == (set(), set())     # anche col nome generico: la farina è indicata


@pytest.mark.parametrize("ingredienti", [
    ["farina 0", "acqua", "sale", "lievito di birra fresco"],
    ["farina di cicerchia", "farina 0", "acqua", "sale"],
    ["farina di cicerchia", "farina di frumento", "acqua"],
])
def test_ricetta_pane_di_cicerchia_con_farina_di_frumento_resta_certo(ingredienti):
    assert 1 in _r(ingredienti, "Pane di cicerchia")[0]


def test_pane_senza_indicazione_di_farina_resta_come_prima():
    assert 1 in _r(["acqua", "sale"], "Pane")[0]
    assert 1 in _r(["farina di ceci", "pane grattugiato"], "Panelle")[0]   # pane grattugiato = frumento
    assert 1 in _r(["farina di cicerchia", "pane raffermo"], "Zuppa")[0]


def test_nome_pane_di_cicerchia_senza_farina_negli_ingredienti_possibile():
    c, p = _r(["acqua", "sale"], "Pane di cicerchia")
    assert 1 not in c and 1 in p
    c, p = _r([], "Pane di cicerchia")
    assert 1 not in c and 1 in p



# ── 9. giro 4: «pane» come ingrediente autonomo (revisore 23/12) ──
# La farina senza glutine di una voce non dimostra la composizione di un «pane …» in un'altra voce.

def test_giro4_pane_preparato_nella_ricetta_nessun_glutine():
    assert _r(["farina di cicerchia", "acqua", "sale", "lievito di birra fresco"],
              "Pane di cicerchia") == (set(), set())


def test_giro4_pane_di_cicerchia_da_solo_possibile():
    c, p = _r(["pane di cicerchia"])
    assert 1 not in c and 1 in p


@pytest.mark.parametrize("ingredienti,nome", [
    (["farina di cicerchia", "pane di cicerchia"], ""),
    (["farina di cicerchia", "pane di cicerchia", "acqua", "sale"], ""),
    (["farina di cicerchia", "pane di cicerchia", "acqua", "sale"], "Pane di cicerchia"),
    (["farina di ceci", "pane di mais"], "Zuppa"),
])
def test_giro4_farina_senza_glutine_non_documenta_un_pane_ingrediente(ingredienti, nome):
    c, p = _r(ingredienti, nome)
    assert 1 not in c and 1 in p
    r = analizza_allergeni(ingredienti, nome)
    assert [x["termine"] for x in r["possibili"] if x["id"] == 1][0].startswith("pane di")


@pytest.mark.parametrize("ingredienti", [["farina di cicerchia", "pane di frumento"],
                                         ["farina di cicerchia", "farina di frumento"]])
def test_giro4_con_frumento_resta_certo(ingredienti):
    assert 1 in _r(ingredienti)[0]
