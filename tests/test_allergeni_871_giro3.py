"""Verifica interna #871, terzo giro (27/12): correzioni per CLASSI, ogni classe provata su tutti i membri.

N2bis  negazioni nel procedimento: tolgono l'allergene solo le forme strette e chiuse («senza X.», «al posto del
       X», «invece del X», «se vuoi evitare X», «versione senza X»), mai con un verbo di aggiunta, una condizione
       di tempo, un «se … non» o un'altra negazione nella stessa frase. Le 32 frasi del verificatore, 48 nuove e un
       generatore (forme × ingredienti × verbi e condizioni); controllo automatico: nessuna frase con un verbo di
       aggiunta perde l'allergene.
N4     qualificatori neutri: ognuno ha un gruppo e un perché; nessuno può sottintendere un ingrediente; quelli tolti
       (gratinato, dorato, fritto, croccante, marinato, speziato…) rendono la voce «da verificare».
N5     un ingrediente noto spiega una parola solo con radice + desinenza flessiva (elenco chiuso): ogni radice con
       desinenze non flessive resta ignota; fragolino e pollock sono pesci.
X5/N6  parole di una o due lettere controllate; parole in caratteri non latini ignote; «lievito per dolci» non è
       spiegato dalla regola «per …»; oltre 30 voci tra parentesi «informazione insufficiente».
N1     prezzo: i lessemi recuperabili con certezza (appassita, riposo, cervo, stecca, impasto tra parentesi,
       germogli, schiuma, freschissime, Tahiti, latte/ricotta di pecora) e quelli che restano da verificare.
Ogni test falliva su e849368 (tranne i controlli di non regressione, segnati «resta»)."""
import re

import pytest
from flask import Flask

import routes.allergeni as al
from routes.allergeni import analizza_allergeni, analizza_dieta, bp_allergeni

REGIMI = ("vegano", "vegetariano", "senza_glutine", "senza_lattosio")


def _ids(ing, **k):
    r = analizza_allergeni(ing, **k)
    return set(r["allergeni"]) | {p["id"] for p in r["possibili"]}


def _dal_proc(frase):
    return _ids(["acqua", "sale"], procedimento=[frase])


def _da_verificare(nome):
    return bool(analizza_allergeni([nome])["informazione_insufficiente"])


def _nessun_si(nome, regimi=REGIMI):
    for piatto in ("", "Piatto"):
        st = analizza_dieta([nome], nome_piatto=piatto)["stato"]
        assert all(st[k] != "si" for k in regimi), (nome, piatto, st)


@pytest.fixture
def client():
    app = Flask(__name__)
    app.register_blueprint(bp_allergeni)
    app.config["TESTING"] = True
    return app.test_client()


# ── N2bis ─────────────────────────────────────────────────────────────────────────────────────────────────────
# le 32 frasi del verificatore (/home/claude/tmp/ver871c/s/neg.py): l'allergene c'è davvero nel piatto
FRASI_VERIFICATORE = [
    ("Non aggiungere le uova finché il composto non si è raffreddato, poi uniscile.", 3),
    ("Non versare il latte prima che il roux sia dorato.", 7), ("Non mettere il parmigiano fino alla fine.", 7),
    ("Senza burro la salsa non lega: aggiungine 50 g.", 7), ("Non usare la farina setacciata male: setacciala due volte.", 1),
    ("Non aggiungere la panna se la salsa bolle; aspetta e poi versala.", 7), ("Non unire il burro tutto insieme.", 7),
    ("Non mettere le noci intere, tritale grossolanamente.", 8), ("Senza sedano il soffritto non è lo stesso: usane due coste.", 9),
    ("Non usare uova fredde: tirale fuori dal frigo un'ora prima.", 3), ("Senza senape la vinaigrette si separa, quindi aggiungila.", 10),
    ("Non aggiungere i gamberi crudi, sbollentali prima.", 2), ("Non usare il latte intero se vuoi una crema leggera: usa quello scremato.", 7),
    ("Senza la farina di frumento l'impasto non regge, impastala bene.", 1), ("Non mettere il pecorino in pentola: grattugialo sul piatto.", 7),
    ("Non unire le mandorle calde all'impasto.", 8), ("Senza sesamo tostato il piatto perde aroma: tostalo in padella.", 11),
    ("Non aggiungere vino rosso: sfuma con vino bianco.", 12), ("Non usare la soia salata, prendi quella a basso contenuto di sale.", 6),
    ("Without butter the sauce splits, so add it at the end.", 7), ("Sin huevo la masa no liga: añade dos huevos.", 3),
    ("Non mettere il burro freddo di frigo nell'impasto.", 7), ("Non aggiungere tutta la farina subito.", 1),
    ("Non aggiungere le cozze prima del vino.", 14), ("Senza uova sbattute la frittata non viene.", 3),
    ("Senza panna, ma con molto burro.", 7), ("Non usare burro salato, ma burro dolce.", 7),
    ("Invece del latte di cocco usa latte vaccino.", 7), ("Al posto dell'olio usa il burro chiarificato.", 7),
    ("Non aggiungere uova finché bolle.", 3), ("Niente uova crude: usa uova pastorizzate.", 3),
    ("Senza glutine la farina di riso non lega: aggiungi farina 00.", 1),
]
# 48 nuove: verbo di aggiunta, condizione di tempo, «se … non», seconda negazione, «senza X» seguito da altro
FRASI_NUOVE_RESTA = [
    ("Non aggiungere il burro finché la cipolla non è dorata.", 7), ("Non versare la panna prima che il brodo bolla.", 7),
    ("Non mettere le uova fino a quando la crema non si raffredda.", 3),
    ("Senza parmigiano il risotto è piatto: aggiungine una manciata.", 7), ("Non incorporare la farina tutta insieme.", 1),
    ("Quando la salsa è pronta, senza fretta aggiungi il burro.", 7), ("Senza latte la crema non viene, quindi versalo a filo.", 7),
    ("Non unire subito le noci: tostale prima.", 8), ("Se la pasta non è al dente, servi senza burro.", 7),
    ("Non aggiungere i gamberi finché il sugo non si è ristretto.", 2),
    ("Senza sedano, carota e cipolla il soffritto è povero.", 9), ("Il soffritto non è lo stesso senza sedano.", 9),
    ("Senza uova, la carbonara non è carbonara.", 3), ("Al posto del burro metti l'olio.", 7),
    ("Al posto della panna versa il brodo.", 7), ("Invece delle uova aggiungi acqua frizzante.", 3),
    ("Senza burro: aggiungilo solo alla fine.", 7), ("Non serve togliere il burro.", 7),
    ("Senza la senape la salsa si separa; aggiungine un cucchiaino.", 10),
    ("Without eggs the cake collapses, so add two.", 3), ("Sin huevo no liga, añade uno.", 3),
    ("Senza burro, la salsa non lega.", 7), ("Mai servire senza parmigiano.", 7), ("Non cuocere senza burro.", 7),
    ("Prima scalda la padella, poi servi senza burro.", 7), ("Dopo la cottura, senza latte non si monta.", 7),
    ("Mentre cuoce, mantieni senza panna.", 7), ("Appena bolle, senza panna.", 7),
    ("Cook without butter until golden.", 7), ("Bake without butter, then brush the top.", 7),
    ("When it boils, cook without butter.", 7), ("Cuando hierva, sin huevo.", 3),
    ("Se vuoi evitare il latte, aggiungi la panna vegetale.", 7), ("Versione senza burro: aggiungi olio.", 7),
    ("Servi la crema senza panna montata.", 7), ("Senza farina il roux non si fa: incorporala.", 1),
    ("Non c'è bisogno di aggiungere burro.", 7), ("Non dimenticare il burro.", 7),
    ("Niente panna in questa versione.", 7), ("Fino a cottura ultimata, senza burro.", 7),
    ("Copri senza schiacciare il pecorino.", 7), ("Senza il pecorino grattugiato sopra il piatto è incompleto.", 7),
    ("Invece del burro unisci il burro chiarificato.", 7), ("Al posto del latte metti la panna e poi il latte.", 7),
    ("Senza burro? Sì, mettine una noce.", 7), ("Non togliere le uova dal frigo prima.", 3),
    ("Anziché il burro aggiungi lo strutto.", 7), ("If you don't have cream, cook without butter.", 7),
]
# forme strette e chiuse: l'allergene NON entra
FRASI_NUOVE_TOGLIE = [
    ("Servi senza burro.", 7), ("Al posto del burro usa olio extravergine.", 7), ("Invece della panna usa olio.", 7),
    ("Se vuoi evitare le uova, usa acqua frizzante.", 3), ("Per la versione senza glutine usa farina di riso.", 1),
    ("Senza burro né latte.", 7), ("Cook without butter.", 7), ("Anziché il burro, usa olio.", 7),
    ("Prepara senza farina di frumento, solo con amido di mais.", 1), ("Usa olio instead of butter.", 7),
    ("Senza panna, ma con latte di cocco.", 7), ("Versione senza uova: usa acqua frizzante.", 3),
]


@pytest.mark.parametrize("frase,aid", FRASI_VERIFICATORE)
def test_n2bis_32_frasi_del_verificatore_tengono_l_allergene(frase, aid):
    assert aid in _dal_proc(frase), frase


@pytest.mark.parametrize("frase,aid", FRASI_NUOVE_RESTA)
def test_n2bis_frasi_nuove_tengono_l_allergene(frase, aid):
    assert aid in _dal_proc(frase), frase


@pytest.mark.parametrize("frase,aid", FRASI_NUOVE_TOGLIE)
def test_n2bis_forme_chiuse_tolgono_resta(frase, aid):
    # resta: le forme chiuse funzionano (su e849368 già vero)
    assert aid not in _dal_proc(frase), frase


def test_n2bis_almeno_40_frasi_nuove():
    assert len(FRASI_VERIFICATORE) == 32 and len(FRASI_NUOVE_RESTA) >= 40


# generatore: ogni forma chiusa × ogni ingrediente con allergene × ogni verbo di aggiunta o condizione
_FORME = ["Servi senza {n}.", "Al posto {d} usa l'olio.", "Invece {d} usa l'olio.", "Se vuoi evitare {a}, usa l'olio.",
          "Versione senza {n}: usa l'olio."]
_INGREDIENTI = [  # (nome, «con articolo», «del…», allergene)
    ("burro", "il burro", "del burro", 7), ("latte", "il latte", "del latte", 7), ("uova", "le uova", "delle uova", 3),
    ("farina di frumento", "la farina di frumento", "della farina di frumento", 1), ("panna", "la panna", "della panna", 7),
    ("parmigiano", "il parmigiano", "del parmigiano", 7), ("gamberi", "i gamberi", "dei gamberi", 2),
    ("noci", "le noci", "delle noci", 8), ("sedano", "il sedano", "del sedano", 9), ("senape", "la senape", "della senape", 10),
    ("sesamo", "il sesamo", "del sesamo", 11), ("pecorino", "il pecorino", "del pecorino", 7),
    ("cozze", "le cozze", "delle cozze", 14), ("arachidi", "le arachidi", "delle arachidi", 5),
    ("lupini", "i lupini", "dei lupini", 13), ("vino", "il vino", "del vino", 12), ("salmone", "il salmone", "del salmone", 4),
]
_AGGIUNTE = ["poi aggiungilo alla fine", "e unisci il resto", "incorporandolo a filo", "e versa il resto",
             "e mettine un po' da parte", "aggiungine 20 g", "finché bolle", "quando la salsa è pronta",
             "prima di servire", "dopo la cottura", "se non hai l'olio", "ma non subito", "and add it later",
             "until golden", "añade un poco"]


def _frasi_generate():
    for forma in _FORME:
        for n, a, d, aid in _INGREDIENTI:
            base = forma.format(n=n, a=a, d=d)
            yield base, aid, None
            for agg in _AGGIUNTE:
                yield base.rstrip(".").replace(":", ",") + ", " + agg + ".", aid, agg


_GENERATE = list(_frasi_generate())


def test_n2bis_generatore_forme_chiuse_tolgono_resta():
    # resta: senza verbo né condizione la forma chiusa toglie (controllo del generatore)
    basi = [(f, aid) for f, aid, agg in _GENERATE if agg is None]
    assert len(basi) == len(_FORME) * len(_INGREDIENTI)
    for f, aid in basi:
        assert aid not in _dal_proc(f), f


def test_n2bis_generatore_con_verbo_o_condizione_tiene_l_allergene():
    con = [(f, aid) for f, aid, agg in _GENERATE if agg is not None]
    assert len(con) == len(_FORME) * len(_INGREDIENTI) * len(_AGGIUNTE)
    persi = [f for f, aid in con if aid not in _dal_proc(f)]
    assert not persi, persi[:10]


# controllo automatico, scritto qui in modo indipendente dal modulo: nessuna frase con un verbo di aggiunta perde
# l'allergene (su tutte le frasi di questo file)
_VERBO_TEST = re.compile(r"\b(?:ri)?(?:aggiung|aggiunt|unisc|unir|incorpor|vers(?!ion)|mett|add|"
                         r"pour|añad|agreg)\w*", re.I)


def test_n2bis_nessuna_frase_con_verbo_di_aggiunta_perde_l_allergene():
    tutte = FRASI_VERIFICATORE + FRASI_NUOVE_RESTA + FRASI_NUOVE_TOGLIE + [(f, a) for f, a, _g in _GENERATE]
    con_verbo = [(f, a) for f, a in tutte if _VERBO_TEST.search(f)]
    assert len(con_verbo) > 300
    persi = [f for f, a in con_verbo if a not in _dal_proc(f)]
    assert not persi, persi[:10]


def test_n2bis_rotta_deduci(client):
    b = client.post("/v1/allergeni/deduci", json={
        "ingredienti": ["acqua", "zucchero"],
        "procedimento": ["Non aggiungere le uova finché il composto non si è raffreddato, poi uniscile."]}).get_json()
    assert 3 in {p["id"] for p in b["allergeni_possibili"]}


# ── N4 ────────────────────────────────────────────────────────────────────────────────────────────────────────
# radici che possono sottintendere un ingrediente (richiesta del titolare e verifica): nessun qualificatore neutro
# può contenerle
_IMPLICANO = ("gratin", "dorat", "fritt", "croccant", "marinat", "speziat", "impan", "panat", "glassat", "mantecat",
              "pastell", "burr", "caramell", "laccat", "infarin", "aromatizzat", "dolcificat", "strapazzat", "arrost",
              "farcit", "ripien", "condit", "brasat", "stufat", "sfumat", "trifolat", "ripassat", "saltat", "frullat",
              "chiarificat", "fermentat", "rinfrescat", "precott", "cremos", "piccant", "vegan", "vegetal", "light",
              "solubil", "istantane", "fondent", "grassi", "lager", "weizen", "witbier", "pilsner", "carapils",
              "caramunich", "carafa", "tawny", "magnum")
_VERDURE = ("zucchine", "patate", "carciofi", "spinaci")


def test_n4_ogni_qualificatore_ha_un_gruppo_e_un_perche():
    visti = set()
    for nome, motivo, parole in al._GRUPPI_QUALIFICATORI:
        assert nome and len(motivo) > 20 and parole, nome
        visti |= set(parole)
    assert visti == set(al._QUALIFICATORI)


def test_n4_nessun_qualificatore_neutro_sottintende_un_ingrediente():
    for q in al._QUALIFICATORI:
        assert not q.startswith(_IMPLICANO) and not any(r in q for r in ("gratin", "fritt", "impan", "pastell")), q
        assert not al._RE_LAVORAZIONE_DA_VERIFICARE.search(" " + q + " "), q
        assert not any(q.startswith(t) for t in al._QUALIFICATORI_TOLTI), q


@pytest.mark.parametrize("verdura", _VERDURE)
def test_n4_ogni_qualificatore_accanto_a_una_verdura_non_aggiunge_nulla(verdura):
    # resta: un qualificatore neutro accanto a una verdura non cambia né allergeni né «da verificare»
    base = analizza_allergeni([verdura])
    for q in sorted(al._QUALIFICATORI):
        r = analizza_allergeni([f"{verdura} {q}"])
        assert (r["allergeni"], r["possibili"]) == (base["allergeni"], base["possibili"]), q


def test_n4_ogni_qualificatore_tolto_ha_un_perche_e_lascia_da_verificare():
    for radice, motivo in al._QUALIFICATORI_TOLTI.items():
        assert len(motivo) > 10, radice
        forme = al._flessioni(radice) if radice.endswith(("at", "it", "ant", "os", "ist", "esc")) or radice in (
            "fritt", "croccant", "piccant", "mist", "cremos", "precott", "dorat") else {radice}
        for f in forme:
            assert f not in al._QUALIFICATORI, f
            for v in _VERDURE:
                assert _da_verificare(f"{v} {f}"), (v, f)


@pytest.mark.parametrize("nome", ["zucchine gratinate", "patate gratinate", "carciofi dorati", "melanzane fritte",
                                  "zucchine croccanti", "peperoni marinati", "patate speziate", "cipolle caramellate",
                                  "carote glassate", "zucchine in pastella", "melanzane impanate", "carciofi arrosto",
                                  "funghi trifolati", "zucchine strapazzate", "zucchine fondenti", "panna vegetale",
                                  "latte vegetale", "formaggio vegano", "cavolo fermentato", "patate cremose"])
def test_n4_verdure_con_lavorazione_nessun_bollino(nome):
    assert _da_verificare(nome), nome
    _nessun_si(nome)


@pytest.mark.parametrize("nome", ["cozze gratinate", "alici fritte", "pollo croccante", "gamberi in pastella",
                                  "orata marinata", "pollo dorato"])
def test_n4_senza_glutine_mai_si(nome):
    _nessun_si(nome, ("senza_glutine",))
    assert _da_verificare(nome)


@pytest.mark.parametrize("nome", ["paneer gratinato", "paneer dorato", "paneer fritto"])
def test_n4_paneer_con_lavorazione_da_verificare(nome):
    r = analizza_allergeni([nome])
    assert 7 in r["allergeni"] and r["informazione_insufficiente"], nome


def test_n4_lavorazione_motivo_specifico_e_tradotto():
    for lang, parola in (("it", "lavorazione"), ("en", "preparation"), ("es", "elaboración")):
        r = analizza_allergeni(["melanzane impanate"], lang=lang)
        assert r["informazione_insufficiente"][0]["motivo"].startswith(parola), r
        assert 1 in r["allergeni"]                # il Glutine dell'impanatura resta certo


# le parole tolte restano spiegate SOLO accanto all'ingrediente che le spiega (_SPIEGATE_ACCANTO) o dentro «per …»
@pytest.mark.parametrize("nome,spiegata", [
    ("Malto Pilsner", True), ("Lievito Lager", True), ("Lievito Weizen", True), ("Malto CaraMunich I (Weyermann)", True),
    ("luppolo Magnum", True), ("lievito madre rinfrescato", True), ("cioccolato fondente 70%", True),
    ("burro chiarificato", True), ("Porto tawny", True), ("olio per frittura", True), ("uova per panatura", True),
    ("acqua e pilsner", False), ("zucchine lager", False), ("patate magnum", False), ("carote rinfrescate", False),
    ("zucchine fondenti", False), ("brodo chiarificato", False), ("zucchero tawny", False),
    ("patate fritte per contorno", False), ("ginger ale", False),
])
def test_n4_parole_tolte_spiegate_solo_accanto_alla_loro_testa(nome, spiegata):
    assert _da_verificare(nome) is not spiegata, nome


def test_n4_al_burro_da_il_latte_certo_resta():
    r = analizza_allergeni(["patate al burro"])
    assert 7 in r["allergeni"]


# ── N5 ────────────────────────────────────────────────────────────────────────────────────────────────────────
_NON_FLESSIVE = ("ino", "ini", "oni", "etto", "accio", "ona", "bread", "ck", "zzz", "tura", "astro", "ello")


def _radice_spiega(r, parola):
    # la radice spiega la parola solo con una desinenza dell'elenco chiuso
    return parola.startswith(r) and parola[len(r):] in al._DESINENZE_FLESSIVE


def test_n5_desinenze_elenco_chiuso():
    assert al._DESINENZE_FLESSIVE == {"", "o", "a", "i", "e", "hi", "he", "io", "ia", "ie", "à", "è", "s", "es",
                                      "as", "os"}


def test_n5_ogni_radice_con_desinenze_non_flessive_resta_ignota():
    controllate = 0
    for r in al._NOTI_SENZA_ALLERGENI:
        for suff in _NON_FLESSIVE:
            parola = (r + suff).split()[-1]
            nome = r + suff
            # salvo che la parola sia spiegata da un'ALTRA radice più lunga con desinenza flessiva, o dia un allergene
            if any(len(r2) > len(r) and _radice_spiega(r2.split()[-1], parola) for r2 in al._NOTI_SENZA_ALLERGENI):
                continue
            testo = al._normalizza(nome)[0]
            if al._certi(testo) or al._possibili(testo) or al._normalizza(nome)[2]:
                continue
            controllate += 1
            assert parola in al._parole_non_riconosciute(nome), (r, suff)
            assert _da_verificare(nome), nome
    assert controllate > 1000


@pytest.mark.parametrize("nome", ["risoni", "gingerbread", "coccoli", "teaspoon", "ginseng", "melagranata",
                                  "limoncello", "patatine", "acquacotta", "castagnaccio", "porridgino"])
def test_n5_parola_diversa_dal_prefisso_nessun_bollino(nome):
    assert _da_verificare(nome), nome
    _nessun_si(nome)


@pytest.mark.parametrize("nome", ["fragolino", "fragolini al forno", "pollock filetti", "filetti di pollock"])
def test_n5_fragolino_e_pollock_danno_pesce(nome):
    assert 4 in analizza_allergeni([nome])["allergeni"], nome
    _nessun_si(nome, ("vegano", "vegetariano"))


# le 17 forme di produzione coperte prima solo da un prefisso (/home/claude/tmp/fix871c/s/n5_forme.py): quelle
# flessive restano spiegate, le altre sono radici nuove motivate o restano da verificare
@pytest.mark.parametrize("nome,parola", [
    ("succo di arancia amara", "arancia"), ("fiori d'arancio", "arancio"), ("caffè", "caffè"),
    ("erba cipollina tritata", "cipollina"), ("semi di finocchio", "finocchio"),
    ("lenticchie rosse decorticate", "lenticchie"), ("maracujà", "maracujà"), ("Cavolfiore", "cavolfiore"),
    ("pomodorini ciliegino", "ciliegino"), ("gambi di cipollotto", "cipollotto"), ("pomodorini datterini", "datterini"),
    ("fagiolini", "fagiolini"), ("finocchietto selvatico", "finocchietto"), ("fragoline di bosco", "fragoline"),
    ("pomodorini del piennolo", "pomodorini"), ("cipolline borettane", "cipolline"), ("porras", "porras"),
    ("patatas", "patatas")])
def test_n5_forme_di_produzione_restano_spiegate(nome, parola):
    # la parola è spiegata (flessiva o radice nuova motivata); la voce intera può restare da verificare per altro
    # («fragoline di bosco»: «bosco»; «cipolline borettane»: «borettane», come su e849368)
    assert parola not in al._parole_non_riconosciute(nome), nome


@pytest.mark.parametrize("nome", ["limoncello", "patatine", "risoni al pomodoro", "finocchiona"])
def test_n5_forme_di_produzione_che_diventano_da_verificare(nome):
    assert _da_verificare(nome), nome


# ── X5, N6 ────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("nome", ["riso zq", "riso z", "zq", "pomodoro xy", "olio e qx", "limone k"])
def test_x5_parole_di_una_o_due_lettere_controllate(nome):
    assert _da_verificare(nome), nome
    _nessun_si(nome)


def test_x5_le_parole_corte_ammesse_sono_un_elenco_chiuso():
    corte = {p for p in al._PAROLE_NON_INGREDIENTE | al._PAROLE_DA_SALTARE if len(p) <= 2}
    assert corte == {
        "a", "ad", "al", "da", "in", "su", "o", "od", "ed", "es", "of", "or", "to", "de", "el", "y", "en", "le", "et",
        "au", "se", "è", "s", "po", "no", "w", "km", "cm", "ii", "us", "vs", "hm", "lm", "g", "gr", "kg", "mg", "ml",
        "cl", "dl", "l", "lt", "oz", "q", "b", "qb", "un", "di", "d", "lo", "la", "i", "e", "ai", "il", "nv"}


@pytest.mark.parametrize("nome", ["riso хлеб", "riso 面粉", "ｎａａｎ", "pomodoro ψωμί", "olio e 小麦", "limone مخبز"])
def test_n6_parola_non_latina_e_ignota(nome):
    assert _da_verificare(nome), nome
    _nessun_si(nome)


@pytest.mark.parametrize("nome", ["sale ñ", "riso ß", "olio ø", "risoß", "zucchineñ"])
def test_n6_lettera_latina_estesa_non_sparisce(nome):
    # con le sole lettere a-z e accentate italiane «ñ», «ß», «ø» sparivano e «sale ñ» era «sale»
    assert _da_verificare(nome), nome
    _nessun_si(nome)


@pytest.mark.parametrize("nome", ["mazapán", "zamburiñas"])
def test_n6_lettere_latine_estese_una_parola_sola(nome):
    parole = al._RE_PAROLA_CONTROLLO.findall(al._normalizza(nome)[0])
    assert parole == [nome], parole


@pytest.mark.parametrize("nome", ["lievito per dolci", "lievito per torte", "lievito istantaneo per dolci",
                                  "lievito per biscotti", "lievito per torte salate", "lievito chimico per dolci"])
def test_n6_lievito_per_dolci_e_un_prodotto_composto(nome):
    r = analizza_allergeni([nome])
    assert r["informazione_insufficiente"] and r["informazione_insufficiente"][0]["motivo"] == al._MOTIVO_COMPOSTO
    _nessun_si(nome)


@pytest.mark.parametrize("nome", ["lievito di birra", "lievito per birra", "sale per la salsa", "olio per friggere",
                                  "zucchero per caramello", "lievito per focaccia"])
def test_n6_la_regola_per_resta_per_gli_usi(nome):
    assert not _da_verificare(nome), nome


def test_a2_oltre_30_voci_informazione_insufficiente():
    lungo = "pesce misto (" + ", ".join(["merluzzo"] * (al._MAX_VOCI_PARENTESI + 1)) + ")"
    ins = analizza_allergeni([lungo])["informazione_insufficiente"]
    assert any(v["motivo"] == al._MOTIVO_TROPPE_VOCI for v in ins), ins
    _nessun_si(lungo)
    giusto = "pesce misto (" + ", ".join(["merluzzo"] * al._MAX_VOCI_PARENTESI) + ")"
    assert not any(v["motivo"] == al._MOTIVO_TROPPE_VOCI for v in analizza_allergeni([giusto])["informazione_insufficiente"])
    assert al._traduci_motivo(al._MOTIVO_TROPPE_VOCI, "en").startswith("list")


def test_a2_oltre_30_voci_rotta(client):
    lungo = "frutti di mare (" + ", ".join(["gamberi", "cozze"] * 20) + ")"
    b = client.post("/v1/allergeni/deduci", json={"ingredienti": [lungo]}).get_json()
    assert any("30" in v["motivo"] for v in b["informazione_insufficiente"]), b
    d = client.post("/v1/dieta/deduci", json={"ingredienti": [lungo]}).get_json()
    assert not any(d["dieta"].values())


# ── N1, prezzo ────────────────────────────────────────────────────────────────────────────────────────────────
# lessemi recuperabili con certezza (verificatore), con il loro esito
@pytest.mark.parametrize("nome,certi,si", [
    ("Uva appassita", set(), {"vegano", "vegetariano", "senza_glutine", "senza_lattosio"}),
    ("Caffè macinato espresso (riposo 7-14 giorni)", set(), {"vegano", "vegetariano", "senza_glutine", "senza_lattosio"}),
    ("guanciale di cervo", set(), {"senza_glutine", "senza_lattosio"}),
    ("stecca di cannella", set(), {"vegano", "vegetariano", "senza_glutine", "senza_lattosio"}),
    ("Cannella in stecca", set(), {"vegano", "vegetariano", "senza_glutine", "senza_lattosio"}),
    ("zucchero (impasto)", set(), {"vegano", "vegetariano", "senza_glutine", "senza_lattosio"}),
    ("germogli di soia", {6}, {"vegano", "vegetariano", "senza_glutine", "senza_lattosio"}),
    ("schiuma di latte", {7}, {"vegetariano", "senza_glutine"}),
    ("Uova freschissime", {3}, {"vegetariano", "senza_glutine", "senza_lattosio"}),
    ("vaniglia di Tahiti", set(), {"vegano", "vegetariano", "senza_glutine", "senza_lattosio"}),
    ("Ricotta di pecora", {7}, {"vegetariano", "senza_glutine"}),
    ("latte di pecora", {7}, {"vegetariano", "senza_glutine"}),
])
def test_n1_lessemi_recuperati(nome, certi, si):
    r = analizza_allergeni([nome])
    assert set(r["allergeni"]) == certi and not r["informazione_insufficiente"], (nome, r)
    st = analizza_dieta([nome])["stato"]
    assert {k for k in REGIMI if st[k] == "si"} == si, (nome, st)


# lessemi che NON si insegnano (verificatore) e i contesti che restano ignoti
@pytest.mark.parametrize("nome", [
    "salsa barbecue", "Base bianca (fior di latte)", "spezie", "Malto Caramel", "verdure", "formaggio di capra",
    "Formaggio Gruyère", "baking powder", "frutta candita", "ginger beer", "germogli", "stecca", "schiuma",
    "Pâte fermentée (vecchio impasto con sale)", "impasto", "tahiti", "pecora", "carne di pecora", "formaggio di pecora",
    "germogli misti", "insalata e germogli", "insalata con germogli freschi", "patate e schiuma densa",
    "zucchine con stecca grande",
])
def test_n1_lessemi_non_insegnati_restano_da_verificare(nome):
    assert _da_verificare(nome), nome


# ── controlli delle negazioni rimaste (le mutazioni M2, M2b, V5, N2a-d, X4 del verificatore e G* del giro 3) ─────
@pytest.mark.parametrize("frase,aid", [
    ("Servi senza ghiaccio e latte.", 7), ("Servi senza zucchero ma panna.", 7), ("Servi senza ghiaccio o latte.", 7),
    ("Friggi il pesce senza infarinare.", 1),                         # «senza» + verbo a fine frase (V5)
    ("Al posto del burro freddo usa l'olio.", 7),                    # qualificatore dopo il nome (N2b)
    ("Invece del latte in una volta usa l'acqua.", 7),                # modo dopo il nome (N2c, X4)
    ("Al posto del latte scaldato usa l'acqua.", 7),                  # participio (N2d)
    ("Invece dei pezzi di burro usa l'olio.", 7),                     # la parola negata non è l'ingrediente (N2a)
    ("Senza burro?", 7),                                              # domanda (G8)
    ("Senza sedano, carota e cipolla.", 9),                           # virgola senza alternativa (G6)
])
def test_n2bis_forme_vicine_tengono_l_allergene(frase, aid):
    assert aid in _dal_proc(frase), frase
