"""Allergeni: ingredienti generici o misti (ramo allergeni-misti-mare).

Difetto del giro in produzione del 23/12: nel Planner, modalità rigorosa, escludendo i crostacei
restava «Brodetto all'anconetana» come piatto verificato. La ricetta ha «pesce misto 1 kg» e il
motore la leggeva come solo Pesce. Un nome generico o misto non dimostra l'assenza degli allergeni
che il misto può contenere: «non trovato» ≠ «verificato» (stesso metodo della #831).
Pesce resta certo dove la parola «pesce» c'è; crostacei e molluschi (e il pesce dove non è
nominato) sono POSSIBILI. Nessun allergene certo nuovo o tolto (tranne due nomi di molluschi
bivalvi), nessun ingrediente diventa «riconosciuto».
Allergeni = i 14 del Reg. UE 1169/2011, Allegato II. Dati scritti qui: nessun DB, nessuna rete."""
import pytest
from flask import Flask

from routes import allergeni as al
from routes.allergeni import analizza_allergeni
from routes.planner_esclusioni import motivo_esclusione, valuta


def _r(ingredienti, nome=""):
    r = analizza_allergeni(ingredienti, nome)
    return set(r["allergeni"]), {p["id"] for p in r["possibili"]}


def _presenti(ingredienti, nome=""):
    c, p = _r(ingredienti, nome)
    return c | p


# ── 1. il difetto: Brodetto all'anconetana (ingredienti come nella copia locale, id
#       ric-fig-brodetto-all-anconetana) ────────────────────────────────────────────────

BRODETTO = ("Brodetto all'anconetana",
            ["pesce misto", "pomodori pelati", "peperoncino", "aglio", "olio extravergine d'oliva",
             "sale", "acqua"])


def test_brodetto_pesce_certo_crostacei_e_molluschi_possibili():
    c, p = _r(BRODETTO[1], BRODETTO[0])
    assert c == {4}                       # Pesce certo, come prima
    assert {2, 14} <= p                   # prima: nessuno dei due


def test_brodetto_esce_dal_planner_rigoroso_senza_crostacei():
    stato, v = valuta(BRODETTO[0], BRODETTO[1], {2}, [])
    assert stato == "non_verificata" and v["causa"] == "possibile"
    assert [x["id"] for x in v["possibili"]] == [2] and v["possibili"][0]["termine"] == "pesce misto"
    assert motivo_esclusione(BRODETTO[0], BRODETTO[1], {2}, [], rigorosa=True) == "non_verificata"
    # modalità normale: resta, segnato «non verificato» (regola dei tre stati della #824)
    assert motivo_esclusione(BRODETTO[0], BRODETTO[1], {2}, [], rigorosa=False) is None
    # e lo stesso per i molluschi
    assert valuta(BRODETTO[0], BRODETTO[1], {14}, [])[0] == "non_verificata"


# ── 2. ingredienti generici o misti di mare: mai «senza crostacei/molluschi» ──────────

@pytest.mark.parametrize("nome", [
    "pesce misto", "Pesce misto 1 kg", "pesci misti", "misto mare", "misto di mare", "mistomare",
    "misto di pesce", "mix di mare", "frutti di mare", "frutto di mare", "pescato del giorno",
    "pescato locale", "zuppa di pesce", "zuppa di mare", "brodo di pesce", "brodo di pesce pronto",
    "fumetto di pesce", "fumetto", "fondo di pesce", "brodetto", "brodetto di pesce", "cacciucco",
    "bouillabaisse", "paella marinera", "paella", "fritto misto di mare", "fritto misto di paranza",
    "frittura di paranza", "frittura mista di pesce", "insalata di mare", "antipasto di mare",
    "crudo di mare", "sugo alla pescatora", "sugo allo scoglio", "fruits de mer", "bisque",
    "pesce misto (circa 1 kg)", "pesce misto (es. merluzzo, gallinella)",
    "pesce misto (merluzzo, gallinella, ecc.)",
])
def test_misti_di_mare_crostacei_e_molluschi_presenti(nome):
    c, p = _r([nome])
    assert {2, 14} <= c | p, nome
    assert valuta("Piatto", [nome], {2}, [])[0] is not None, nome      # mai «verificato»
    assert valuta("Piatto", [nome], {14}, [])[0] is not None, nome


def test_pesce_certo_solo_dove_c_e_la_parola():
    assert 4 in _r(["pesce misto"])[0] and 4 in _r(["zuppa di pesce"])[0]
    for nome in ("misto mare", "pescato del giorno", "insalata di mare", "paella", "frittura di paranza"):
        c, p = _r([nome])
        assert 4 not in c and 4 in p, nome         # non nominato: possibile, non certo


def test_pescato_e_insalata_di_mare_non_sono_pesca_e_insalata():
    # prima: «pescato del giorno» cominciava con «pesca» (frutta) e «insalata di mare» con
    # «insalat»: riconosciuti SENZA allergeni
    for nome in ("pescato del giorno", "insalata di mare", "sugo alla pescatora"):
        assert {2, 4, 14} <= _presenti([nome]), nome


def test_frutti_di_mare_invariato():
    # Molluschi certi e Crostacei possibili, col motivo di prima
    r = analizza_allergeni(["frutti di mare"])
    assert r["allergeni"] == [14] and [p["id"] for p in r["possibili"]] == [2]
    assert r["possibili"][0]["motivo"] == "il misto può contenere crostacei"


@pytest.mark.parametrize("nome", ["tartufi di mare", "tartufo di mare", "datteri di mare"])
def test_bivalvi_dal_nome_ingannevole_molluschi_certi(nome):
    # prima riconosciuti senza allergeni (cominciano con «tartufo»/«datter»)
    assert 14 in _r([nome])[0]


# ── 3. composizione esplicita tra parentesi: decidono le voci ─────────────────────────

def test_elenco_chiuso_tra_parentesi_decide():
    assert _r(["pesce misto (gamberetti, calamari, alici)"]) == ({2, 4, 14}, set())
    assert _r(["pesce misto (merluzzo e nasello)"]) == ({4}, set())


def test_elenco_aperto_o_voce_ignota_non_decide():
    for nome in ("pesce misto (es. merluzzo, nasello)", "pesce misto (merluzzo, zorbaflex)",
                 "pesce misto (circa 1 kg)", "pesce misto (merluzzo o altro)"):
        assert {2, 14} <= _r([nome])[1], nome


# ── 4. il NOME del piatto, quando gli ingredienti sono generici ───────────────────────

@pytest.mark.parametrize("nome,ingredienti", [
    ("Spaghetti allo scoglio", ["spaghetti", "aglio", "prezzemolo", "olio"]),
    ("Brodetto all'anconetana", ["pomodori pelati", "aglio"]),
    ("Cacciucco", ["pane toscano", "pomodori pelati"]),
    ("Zuppa di pesce", ["pesce", "pomodoro"]),                  # «pesce» da solo non è una specie
    ("Risotto alla pescatora", ["riso", "pesce bianco", "brodo vegetale"]),
    ("Fritto misto", ["farina", "olio di semi", "sale"]),
    ("Insalata di mare", ["sedano", "limone"]),
    ("Ceviche misto di mare", ["pesce crudo (es. branzino, gamberi)", "lime"]),   # esempi ≠ composizione
    ("Paella", []),
])
def test_nome_con_ingredienti_generici(nome, ingredienti):
    assert {2, 14} <= _presenti(ingredienti, nome), nome
    assert valuta(nome, ingredienti, {2}, [])[0] is not None, nome


@pytest.mark.parametrize("nome,ingredienti,assenti", [
    # gli ingredienti nominano le specie: il nome non prevale sulla composizione (revisore 23/12)
    ("Spaghetti allo scoglio", ["spaghetti", "cozze", "vongole"], {2}),
    ("Cacciucco", ["scorfano", "polpo", "pomodoro"], {2}),
    ("Zuppa di pesce", ["pesce spada", "pomodoro"], {2, 14}),  # «pesce spada» è una specie
    # nomi che non sono di mare
    ("Abbacchio al brodetto", ["agnello", "uova", "limone"], {2, 4, 14}),
    ("Brodetto pasquale", ["brodo di carne", "uova"], {2, 4, 14}),
    ("Fritto misto alla piemontese", ["vitello", "semolino"], {2, 4, 14}),
    ("Paella valenciana", ["riso", "pollo", "coniglio"], {2, 4, 14}),
])
def test_nome_con_ingredienti_specifici_o_non_di_mare(nome, ingredienti, assenti):
    assert not (_presenti(ingredienti, nome) & assenti), nome


@pytest.mark.parametrize("nome", ["ricci di mare", "ricci di mare (polpa)", "branzino appena pescato",
                                  "olio di semi", "acqua di mare", "cicale di mare"])
def test_niente_misto_dove_non_c_e(nome):
    # ricci di mare = echinodermi (non nell'Allegato II); cicale di mare = Crostacei certi, non molluschi
    c, p = _r([nome])
    assert 14 not in c | p, nome
    assert 2 not in p, nome


# ── 5. altri generici con lo stesso criterio ──────────────────────────────────────────

@pytest.mark.parametrize("nome", ["frutta secca", "frutta secca mista", "mix di frutta secca",
                                  "granella di frutta secca", "noci miste"])
def test_frutta_secca_arachidi_e_solfiti_possibili(nome):
    c, p = _r([nome])
    assert 8 in c                         # frutta a guscio certa come prima
    assert 5 in p and 5 not in c and 12 in p, nome
    assert valuta("Dolce", [nome], {5}, [])[0] == "non_verificata", nome   # prima: verificato


def test_frutta_secca_con_elenco_chiuso():
    assert _r(["frutta secca (noci, mandorle)"]) == ({8}, set())


@pytest.mark.parametrize("nome", ["cereali", "cereali misti", "fiocchi di cereali", "multicereali"])
def test_cereali_glutine_possibile(nome):
    c, p = _r([nome])
    assert 1 in p and 1 not in c, nome


def test_cereali_con_elenco_o_senza_glutine():
    assert 1 not in _presenti(["cereali misti (semi di girasole, semi di sesamo)"])
    assert 1 not in _presenti(["cereali senza glutine"])


@pytest.mark.parametrize("nome", ["semi misti", "mix di semi", "semi assortiti"])
def test_semi_misti_sesamo_possibile(nome):
    assert 11 in _r([nome])[1], nome


def test_olio_di_semi_e_semi_singoli_invariati():
    assert _r(["olio di semi"]) == (set(), set())
    assert _r(["semi di girasole"]) == (set(), set())


# ── 6. contratto: solo possibili in più, firma e forma invariate, motivi tradotti ─────

def test_nessun_ingrediente_diventa_riconosciuto():
    # «misto mare» resta da verificare (non riconosciuto) e ha anche i possibili
    r = analizza_allergeni(["misto mare"])
    assert [v["motivo"] for v in r["informazione_insufficiente"]] == [al._MOTIVO_SCONOSCIUTO]
    assert {p["id"] for p in r["possibili"]} == {2, 4, 14}


def test_forma_output_invariata():
    r = analizza_allergeni(BRODETTO[1], BRODETTO[0])
    assert set(r) == {"allergeni", "possibili", "informazione_insufficiente", "warning"}
    assert all(set(p) == {"id", "motivo", "termine"} for p in r["possibili"])
    assert "Possibile" in r["warning"] and "«pesce misto»" in r["warning"]
    ids, warning = al.deduci_allergeni(BRODETTO[1], BRODETTO[0])
    assert ids == [4] and "Crostacei" in warning and "Molluschi" in warning


@pytest.mark.parametrize("lang", ["en", "es"])
def test_motivi_nuovi_tradotti(lang):
    for _fam, _rx, voci in al._GENERICI:
        for _aid, motivo in voci:
            assert al._traduci_motivo(motivo, lang) != motivo, motivo
    r = analizza_allergeni(BRODETTO[1], BRODETTO[0], lang=lang)
    assert "verificare" not in r["warning"]


# ══ CORREZIONI DEL REVISORE 26/12 (verdetto DA CORREGGERE) ═══════════════════════════
# (1) composizione esplicita: chiusa solo se OGNI voce è riconosciuta come ingrediente, nessuna è
#     generica, e nei misti di mare ogni voce è una specie; gli allergeni delle voci restano applicati.

def _chiuso(nome, fam="mare"):
    return al._composizione_esplicita(nome, fam)


@pytest.mark.parametrize("nome,certi", [
    ("pesce misto (gamberetti, calamari, alici)", {2, 4, 14}),   # esempio del revisore
    ("pesce misto (merluzzo e nasello)", {4}),
    ("misto mare (cozze, vongole)", {14}),
    ("misto mare (gamberi; cozze; sardine)", {2, 4, 14}),
])
def test_elenco_chiuso_decide_e_applica_gli_allergeni_delle_voci(nome, certi):
    assert _chiuso(nome)
    assert _r([nome]) == (certi, set()), nome           # voci certe, nessun avviso generico


@pytest.mark.parametrize("nome", [
    "pesce misto (es. gamberetti, calamari)",            # esempi del revisore
    "pesce misto (gamberetti, calamari e altro)",
    "pesce misto (merluzzo, nasello ecc.)",
    "pesce misto (circa 1 kg)",
    "pesce misto (gamberetti, calamari, misto)",          # «misto/vari» dentro la parentesi
    "pesce misto (merluzzo, nasello vari)",
])
def test_elenco_aperto_lascia_l_avviso_generico(nome):
    assert not _chiuso(nome), nome
    assert {2, 4, 14} <= set(al._generici("", [nome])), nome


@pytest.mark.parametrize("nome,mancanti", [
    # prima del 26/12 questi elenchi risultavano CHIUSI e i possibili sparivano
    ("pesce misto (tra cui merluzzo, nasello)", {2, 14}),
    ("pesce misto (soprattutto merluzzo e nasello)", {2, 14}),
    ("pesce misto (merluzzo, nasello assortiti)", {2, 14}),
    ("pesce misto (merluzzo, nasello...)", {2, 14}),
    ("pesce misto (merluzzo, nasello…)", {2, 14}),
    ("pesce misto (merluzzo, pescato del giorno)", {2, 14}),    # voce a sua volta generica
    ("pesce misto (merluzzo, insalata di mare)", {2, 14}),
    ("pesce misto (gamberi, datteri)", {14}),     # «datteri» per il motore è un frutto, non una specie
    ("pesce misto (merluzzo) (1 kg)", {2, 14}),   # ogni parentesi conta: «1 kg» non è una voce
    ("frutta secca (noci, frutta secca)", {5, 12}),
])
def test_elenco_non_chiuso_correzioni_26_12(nome, mancanti):
    fam = "frutta_secca" if nome.startswith("frutta") else "mare"
    assert not _chiuso(nome, fam), nome
    assert mancanti <= _r([nome])[1], nome


def test_voce_ignota_elenco_non_chiuso():
    assert not _chiuso("pesce misto (merluzzo, zorbaflex)")
    assert {2, 14} <= _r(["pesce misto (merluzzo, zorbaflex)"])[1]


def test_frutti_di_mare_eccezione_dichiarata_della_824():
    # «frutti di mare» dà Crostacei POSSIBILI su tutto il testo (regola della #824, invariata): anche
    # con elenco chiuso e con specie negli ingredienti. Toglierla renderebbe meno severa una ricetta
    # della copia («Orata all'acqua pazza con frutti di mare»): decisione del revisore
    assert _r(["frutti di mare (cozze, vongole)"]) == ({14}, {2})
    assert _presenti(["orata", "vongole veraci", "cozze"], "Orata all'acqua pazza con frutti di mare") >= {2}
    assert _r(["frutti di mare (cozze, vongole, gamberi)"]) == ({2, 14}, set())


# (2) casi limite

@pytest.mark.parametrize("nome", ["cicale di mare", "cicala di mare", "canocchie"])
def test_cicale_di_mare_crostaceo_non_mollusco(nome):
    c, p = _r([nome])
    assert 2 in c and 14 not in c | p and 2 not in p, nome


@pytest.mark.parametrize("ingredienti,nome", [
    (["ricci di mare"], ""), (["ricci di mare (polpa)"], ""),
    (["spaghetti", "ricci di mare", "aglio"], "Spaghetti ai ricci di mare"),
    (["ricci di mare"], "Caponata con ricci di mare"),
])
def test_ricci_di_mare_ne_molluschi_ne_crostacei(ingredienti, nome):
    # echinodermi: fuori dai punti 2, 4 e 14 dell'Allegato II; per il motore restano «da verificare»
    c, p = _r(ingredienti, nome)
    assert not ({2, 4, 14} & (c | p)), (ingredienti, nome)
    r = analizza_allergeni(ingredienti, nome)
    assert [v["ingrediente"] for v in r["informazione_insufficiente"]] == [
        i for i in ingredienti if "ricci" in i]


@pytest.mark.parametrize("ingredienti,nome", [
    (["acqua di mare"], ""), (["pasta", "acqua di mare", "pomodorini"], "Pasta all'acqua di mare"),
    (["acqua di mare", "patate"], "Patate cotte in acqua di mare"),
])
def test_acqua_di_mare_nessun_avviso_da_misto_mare(ingredienti, nome):
    r = analizza_allergeni(ingredienti, nome)
    assert not ({2, 4, 14} & ({p["id"] for p in r["possibili"]} | set(r["allergeni"])))
    assert not r["informazione_insufficiente"]


def test_paella_valenciana_distinta_dalla_marinera():
    assert not ({2, 4, 14} & _presenti([], "Paella valenciana"))
    assert not ({2, 4, 14} & _presenti([], "Paella alla valenciana"))
    assert {2, 4, 14} <= _presenti([], "Paella marinera")
    assert {2, 4, 14} <= _presenti([], "Paella")
    assert {2, 4, 14} <= _presenti(["paella marinera"])
    # «riso per paella» è il riso, non il piatto (prima: misto di mare possibile)
    assert _r(["riso per paella"]) == (set(), set())
    assert not analizza_allergeni(["riso per paella"])["informazione_insufficiente"]
    assert not ({2, 4, 14} & _presenti(["riso per paella", "pollo", "coniglio", "fagiolini"],
                                       "Paella valenciana"))


@pytest.mark.parametrize("nome,ingredienti,certi,assenti", [
    # gli ingredienti specifici prevalgono sul nome, i certi restano (anche quelli dal nome)
    ("Spaghetti allo scoglio", ["spaghetti", "cozze", "vongole"], {1, 14}, {2, 4}),
    ("Linguine ai frutti di mare", ["linguine", "cozze", "vongole"], {14}, {4}),   # 2: vedi #824
    ("Zuppa di pesce", ["cozze", "pomodoro"], {4, 14}, {2}),        # «pesce» nel nome resta certo
    ("Fritto misto", ["calamari", "gamberi", "farina"], {1, 2, 14}, set()),
    ("Risotto alla pescatora", ["riso", "gamberi", "burro"], {2, 7}, set()),
])
def test_ingredienti_specifici_prevalgono_senza_cancellare_i_certi(nome, ingredienti, certi, assenti):
    c, p = _r(ingredienti, nome)
    assert certi <= c, nome
    assert not (assenti & (c | p)), nome


@pytest.mark.parametrize("ingredienti,nome", [
    (["frutta secca"], ""), (["frutta secca mista", "zucchero"], ""), ([], "Torta alla frutta secca"),
    (["mix di frutta secca"], "Barretta"),
])
def test_frutta_secca_arachidi_e_solfiti_mai_certi(ingredienti, nome):
    r = analizza_allergeni(ingredienti, nome)
    poss = {p["id"]: p["motivo"] for p in r["possibili"]}
    assert 5 in poss and 12 in poss and not ({5, 12} & set(r["allergeni"]))
    assert all("può" in poss[i] and "verificare" in poss[i] for i in (5, 12))


@pytest.mark.parametrize("ingrediente", [
    "amarene sciroppate", "amarena", "marena", "Marsala", "vino Marsala", "salsa alla marinara",
    "pizza marinara", "maremmana", "pesca", "pesche sciroppate", "rana pescatrice", "pescespada",
    "mareggiata", "pescheria", "scogliera", "brodettato", "fumettista",
])
def test_regex_non_prendono_parole_simili(ingrediente):
    r = analizza_allergeni([ingrediente])
    motivi = [p["motivo"] for p in r["possibili"]]
    assert not any(m in al._MOTIVO_MARE.values() for m in motivi), ingrediente
    assert not ({2, 14} & (set(r["allergeni"]) | {p["id"] for p in r["possibili"]})), ingrediente


@pytest.mark.parametrize("nome", ["Torta all'amarena", "Scaloppine al Marsala", "Pesca melba",
                                  "Spaghetti alla marinara", "Cinghiale alla maremmana"])
def test_nomi_simili_non_sono_misti_di_mare(nome):
    assert not ({2, 14} & _presenti([], nome)), nome


def test_pescespada_pesce_certo_pesca_frutta_no():
    assert _r(["pescespada"])[0] == {4}
    assert 4 not in _presenti(["pesca"]) and 4 not in _presenti(["pesche sciroppate"])


def test_generici_di_mare_non_riconosciuti_come_frutta_o_verdura():
    # prima: «pescato» cominciava con «pesca» (frutta), «insalata di mare» con «insalat» → riconosciuti
    for nome in ("pescato del giorno", "insalata di mare", "pomodorini allo scoglio"):
        r = analizza_allergeni([nome])
        assert [v["ingrediente"] for v in r["informazione_insufficiente"]] == [nome], nome


# (3) un avviso di possibile presenza non è una dichiarazione legale

_RE_AFFERMA = __import__("re").compile(
    r"\bcontiene\s+(?:crostacei|pesce|molluschi|arachidi|solfiti|glutine|sesamo)")


def test_motivi_generici_dicono_possibilita_non_presenza():
    for _fam, _rx, voci in al._GENERICI:
        for _aid, motivo in voci:
            assert "può" in motivo or "possono" in motivo, motivo
            assert not _RE_AFFERMA.search(motivo), motivo


def test_possibile_non_finisce_tra_i_certi_ne_nel_dettaglio():
    app = Flask(__name__)
    app.register_blueprint(al.bp_allergeni)
    for lang, frase in (("it", "non è una dichiarazione di presenza né di assenza"),
                        ("en", "not a declaration of presence or absence"),
                        ("es", "no es una declaración de presencia ni de ausencia")):
        body = app.test_client().post("/v1/allergeni/deduci",
                                      json={"ingredienti": ["pesce misto"], "lang": lang}).get_json()
        assert body["allergeni"] == [4] and [d["id"] for d in body["dettaglio"]] == [4]
        assert {p["id"] for p in body["allergeni_possibili"]} == {2, 14}
        assert frase in body["disclaimer"], lang
    # Planner: un possibile rende il piatto «non verificato», non «con allergene»
    stato, v = valuta("Piatto", ["pesce misto"], {2}, [])
    assert stato == "non_verificata" and v["causa"] == "possibile"
