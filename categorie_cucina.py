# -*- coding: utf-8 -*-
# ============================================================
# CATEGORIE DI CUCINA — un solo posto che dice «in che reparto sta questo ingrediente».
#
# Il campo data["categoria"] dei nodi è disordinato: circa 130 etichette diverse,
# inglese della rete Ahn 2011 («plant derivative», «nut/seed/pulse»), sinonimi
# (ortaggio / ortaggi / verdura), sottocategorie (pomodoro_varieta, carne_bovina),
# etichette di mestiere (bar, gelateria) ed errori (caffè in «cereali»).
#
# Qui NON si corregge il database: si LEGGE l'etichetta e la si riduce a una delle
# 17 categorie di cucina qui sotto, con nome in italiano, inglese e spagnolo.
#
# Come decide categoria_cucina(nodo), in quest'ordine:
#   1. ECCEZIONI_NOME — nome esatto del nodo -> categoria (errori evidenti e vuoti
#      su ingredienti base: honey, coffee, pecorino, zucchero…).
#   2. REGOLE_NOME — prima parola del nome (caffè…, miele…, cacao…, semi di…,
#      acciuga/alici… — lotto 13); uovo/albume/tuorlo con regola a parte (_da_uova).
#      Alcune regole correggono solo certe categorie (es. «semi di» sposta in
#      «Frutta secca e semi» solo se l'etichetta diceva cereali o niente: i semi di
#      finocchio restano spezie).
#   3. ETICHETTE — la tabella fissa etichetta -> categoria.
#   4. Niente di tutto questo -> «altro».
#
# Tutto è deterministico: nessuna AI, nessuna rete, nessun DB. I casi dubbi non si
# decidono qui: finiscono in «altro» e in un elenco per Michele.
# I primi 88 casi dubbi li ha decisi Michele il 23-12 (regola sotto ECCEZIONI_NOME e
# NASCOSTI_DALLE_CATEGORIE): nomi di famiglie e generi botanici, razze di api ed essenze
# da profumeria non vanno in nessuna categoria (nascosti dalla vista, non cancellati).
# ============================================================
import json
import re
import unicodedata

ALTRO = "altro"

# Le 17 categorie, nell'ordine in cui le mostra la pagina (Altro sempre in fondo).
CATEGORIE = {
    "ortaggi":              {"it": "Ortaggi",                        "en": "Vegetables",                          "es": "Hortalizas"},
    "frutta":               {"it": "Frutta",                         "en": "Fruit",                               "es": "Fruta"},
    "erbe_spezie":          {"it": "Erbe e spezie",                  "en": "Herbs and spices",                    "es": "Hierbas y especias"},
    "cereali":              {"it": "Cereali, farine e pane",         "en": "Grains, flours and bread",            "es": "Cereales, harinas y pan"},
    "legumi":               {"it": "Legumi",                         "en": "Pulses",                              "es": "Legumbres"},
    "frutta_secca_semi":    {"it": "Frutta secca e semi",            "en": "Nuts and seeds",                      "es": "Frutos secos y semillas"},
    "latte_formaggi":       {"it": "Latte e formaggi",               "en": "Milk and cheese",                     "es": "Leche y quesos"},
    "uova":                 {"it": "Uova",                           "en": "Eggs",                                "es": "Huevos"},
    "carne":                {"it": "Carne e salumi",                 "en": "Meat and cured meats",                "es": "Carne y embutidos"},
    "pesce":                {"it": "Pesce",                          "en": "Fish",                                "es": "Pescado"},
    "molluschi_crostacei":  {"it": "Molluschi e crostacei",          "en": "Shellfish",                           "es": "Moluscos y crustáceos"},
    "grassi_oli":           {"it": "Grassi e oli",                   "en": "Fats and oils",                       "es": "Grasas y aceites"},
    "zuccheri":             {"it": "Zuccheri, miele e dolci",        "en": "Sugars, honey and sweets",            "es": "Azúcares, miel y dulces"},
    "bevande_alcoliche":    {"it": "Bevande alcoliche",              "en": "Alcoholic drinks",                    "es": "Bebidas alcohólicas"},
    "caffe_te":             {"it": "Caffè, tè, cacao e analcolici",  "en": "Coffee, tea, cocoa and soft drinks",  "es": "Café, té, cacao y bebidas sin alcohol"},
    "condimenti":           {"it": "Condimenti e salse",             "en": "Seasonings and sauces",               "es": "Condimentos y salsas"},
    ALTRO:                  {"it": "Altro",                          "en": "Other",                               "es": "Otros"},
}


def _norm(testo):
    """Chiave di confronto: minuscolo, senza accenti, '_' -> spazio, spazi singoli.
    «Caffè_Espresso » -> «caffe espresso»."""
    if not isinstance(testo, str):
        return ""
    s = unicodedata.normalize("NFKD", testo)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.replace("_", " ").replace("’", "'").lower()
    return re.sub(r"\s+", " ", s).strip()


# ─────────────────────────────────────────────────────────────────────────────
# 3. TABELLA FISSA: etichetta (normalizzata) -> categoria
#    Contiene tutte le etichette di data.categoria che si trovano nel repo
#    (grafo/seed-ahn-ingredienti.sql, grafo/seed-ingredienti-bar.sql,
#    data/biodiversita_seed.json, data/ingredienti_cucina_seed.json, le mappe
#    di routes/admin_migrazioni.py) più quelle viste in produzione il 22-12.
# ─────────────────────────────────────────────────────────────────────────────
_T = {
    "ortaggi": [
        "ortaggio", "ortaggi", "verdura", "verdure", "vegetable", "vegetables",
        "ortaggio (aglio)", "ortaggio (peperoni)", "ortaggio (pomodoro)",
        "pomodoro", "pomodoro varieta", "peperone", "peperoni", "patata", "patate",
        "tubero", "tuberi", "radice", "radici", "root",
        "vegetale selvatico", "erbe spontanee",
        # funghi e alghe stanno con gli ortaggi, come nella rete Ahn
        # (mushroom, kelp e algae sono «vegetable»)
        "fungo", "funghi", "mushroom", "tartufo", "tartufi", "alga", "alghe",
    ],
    "frutta": [
        "frutto", "frutta", "frutti", "fruit",
        "frutto (pera)", "frutto (pere essiccate)", "frutto (prugna)", "frutto (sorbo)",
        "frutta essiccata", "agrume", "agrumi",
        # l'oliva è un frutto (Ahn: olive = fruit)
        "oliva", "olive", "oliva da tavola",
    ],
    "erbe_spezie": [
        "erba", "erbe", "erba aromatica", "erbe aromatiche", "herb", "herbs",
        "spezia", "spezie", "spice", "spices", "peperoncino",
        "fiore", "fiori", "fiore aromatico", "flower", "flowers",
        "resina", "luppolo", "luppoli",
    ],
    "cereali": [
        "cereale", "cereali", "cereal/crop", "grain", "grains",
        "cereale (farina)", "cereale (grano saraceno)", "cereale (segale)",
        "pseudocereale", "riso", "farina", "farine", "farina di castagne",
        "pane", "prodotto da forno", "prodotti da forno", "pasta",
    ],
    "legumi": ["legume", "legumi"],
    "frutta_secca_semi": [
        "frutta secca", "frutta a guscio", "nut/seed/pulse", "nut", "nuts",
        "seme", "semi", "seed", "seeds", "castagna", "castagne",
    ],
    "latte_formaggi": [
        "formaggio", "formaggi", "formaggio (latticino)", "latticino", "latticini",
        "dairy", "cheese", "latte", "panna", "yogurt",
    ],
    "uova": ["uovo", "uova", "egg", "eggs"],
    "carne": [
        "carne", "carni", "meat", "carne bovina", "carne suina", "carne ovina",
        "pollame", "pollame (oca)", "poultry", "coniglio", "selvaggina",
        "salume", "salumi", "salume (renna)",
        "prodotto di carne", "prodotto di carne (foie gras)",
        "razza bovina", "razza ovina", "razza suina", "razza caprina", "razza asinina",
    ],
    "pesce": [
        "pesce", "pesci", "fish", "fish/seafood", "pesce conservato", "conserva ittica",
        "caviale", "uova di pesce",
    ],
    "molluschi_crostacei": [
        "mollusco", "molluschi", "crostaceo", "crostacei", "frutti di mare", "seafood",
        "pesce (aragosta)",
    ],
    "grassi_oli": [
        "olio", "oli", "oil", "grasso", "grassi", "burro",
    ],
    "zuccheri": [
        "miele", "zucchero", "zuccheri", "sciroppo", "sciroppi", "dolce", "dolci",
        "conserva (confettura di prugne)", "conserva (fichi selvatici)",
        "conserva (frutta)", "conserva (mosto cotto)", "conserva (sciroppo di frutta)",
    ],
    "bevande_alcoliche": [
        "alcoholic beverage", "alcohol", "alcolico", "alcolici", "spirito", "spiriti",
        "distillato", "distillati", "liquore", "liquori", "amaro", "bitter",
        "fortificato", "vino", "vini", "birra", "birre",
    ],
    "caffe_te": [
        "caffe", "caffetteria", "te", "soft", "analcolico", "analcolici", "bibite",
    ],
    "condimenti": [
        "condimento", "condimenti", "salsa", "salse", "salsa di pesce", "aceto",
        "sale", "senape", "fermentato", "fermentati", "conserva", "acido",
    ],
    ALTRO: [
        # Ahn: etichette troppo larghe per dire un reparto (buchu, smoke, honey,
        # tea, cacao stanno tutti qui): decidono le eccezioni per nome o Michele.
        "plant", "plant derivative", "animal product",
        # «bevanda» da sola non dice se è alcolica
        "bevanda", "bevande", "beverage",
        # api, non miele (Swiss Black Bee, Belgian Black Bee…)
        "miele (ape)",
        # etichette di mestiere o di altri tipi di nodo (fenomeni, tecniche),
        # non categorie di un ingrediente
        "bar", "gelateria", "pasticceria", "cucina", "panificazione", "trasversale",
        "bassa", "alta", "protetto", "non sensoriale", "gia derivati", "senza en", "...",
    ],
}

ETICHETTE = {}
for _slug, _lista in _T.items():
    for _e in _lista:
        _k = _norm(_e)
        assert _k not in ETICHETTE, "etichetta doppia nella tabella: %s" % _e
        ETICHETTE[_k] = _slug
del _T


# ─────────────────────────────────────────────────────────────────────────────
# 1. ECCEZIONI PER NOME (nome esatto, normalizzato) — solo correzioni ovvie
# ─────────────────────────────────────────────────────────────────────────────
ECCEZIONI_NOME = {
    # Ahn, «animal product» / «plant derivative» che hanno un reparto chiaro
    # («egg» non più qui dal lotto 13 PR #860: lo decide _da_uova, che vuole un contesto)
    "honey": "zuccheri", "lard": "grassi_oli",
    "coffee": "caffe_te", "cacao": "caffe_te", "cocoa": "caffe_te", "tea": "caffe_te",
    "mate": "caffe_te", "guarana": "caffe_te",
    "vinegar": "condimenti", "mustard": "condimenti", "condiment": "condimenti",
    "sugarcane": "zuccheri", "nettle": "ortaggi", "laurel": "erbe_spezie",
    # Ahn, etichetta giusta in grande ma reparto sbagliato
    "butter": "grassi_oli", "butterfat": "grassi_oli",          # dairy -> come «burro»
    "bergamot": "frutta",                                      # flower: è un agrume
    "citron": "frutta",                                        # herb: è il cedro
    "hop": "erbe_spezie",                                      # cereal/crop: come «luppolo»
    "lentil": "legumi",                                        # nut/seed/pulse
    "soybean": "legumi", "chickpea": "legumi", "bean": "legumi", "pea": "legumi",  # vegetable
    "okra": "ortaggi", "chayote": "ortaggi",                   # fruit
    "seaweed": "ortaggi",                                      # fish/seafood: è un'alga
    "trassi": "condimenti",                                    # fish/seafood: pasta di gamberi
    "prawn": "molluschi_crostacei", "shrimp": "molluschi_crostacei",
    "lobster": "molluschi_crostacei", "crab": "molluschi_crostacei",
    "crayfish": "molluschi_crostacei", "krill": "molluschi_crostacei",
    "shellfish": "molluschi_crostacei", "clam": "molluschi_crostacei",
    "oyster": "molluschi_crostacei", "scallop": "molluschi_crostacei",
    "mussel": "molluschi_crostacei", "octopus": "molluschi_crostacei",
    "squid": "molluschi_crostacei", "cuttlefish": "molluschi_crostacei",
    # vuoti su ingredienti base visti in produzione (indagine 22-12)
    "zucchero": "zuccheri", "pecorino": "latte_formaggi", "ricotta": "latte_formaggi",
    "gorgonzola": "latte_formaggi", "taleggio": "latte_formaggi",
    "miso": "condimenti", "ginepro": "erbe_spezie", "bacche di ginepro": "erbe_spezie",
    # Casi dubbi decisi da Michele (23-12), regola 2: uso di cucina chiaro -> la categoria
    # dove lo usa un cuoco. Una riga ciascuno.
    "buchu": "erbe_spezie",           # foglie aromatiche: tisane e liquori
    "ribes": "frutta",                # in italiano è il frutto, non solo il genere
    "bachang": "frutta",              # mango selvatico del Sud-est asiatico
    "calamus": "erbe_spezie",         # radice aromatica di amari e bitter
    "boldo": "erbe_spezie",           # foglie da tisana e per insaporire
    "rapeseed": "grassi_oli",         # colza: in cucina si usa come olio
    "yeast": "cereali",               # lievito: impasti, con farine e pane
    "orris": "erbe_spezie",           # radice di iris, botanica del gin
    "neroli": "erbe_spezie",          # aroma di fiori d'arancio in pasticceria e liquori
    "horseradish": "erbe_spezie",     # rafano, grattugiato come spezia
    "imperatoria": "erbe_spezie",     # radice amara di liquori e amari
    "kumazasa": "erbe_spezie",        # foglie di bambù per tè e per avvolgere
    "starch": "cereali",              # amido (maizena, fecola), con le farine
    "sassafras": "erbe_spezie",       # foglie in polvere (filé) della cucina cajun
    "cascarilla": "erbe_spezie",      # corteccia amara dei bitter
    "capsicum": "ortaggi",            # in inglese è il peperone (Capsicum annuum, CIQUAL 20041)
    # Casi dubbi decisi da Michele (23-12), regola 4: reparto incerto -> il reparto più
    # usato in cucina.
    "acido citrico": "condimenti",                    # acidulante, come aceto e limone
    "liquirizia di calabria": "erbe_spezie",          # radice in polvere o estratto, aroma
    "angelica": "erbe_spezie",                        # erba aromatica, non ortaggio
    "enset": "cereali",                               # si mangia fermentato (kocho) come pane
    "saxon village preserves": "zuccheri",            # confetture e sciroppi di frutta
    "acqua di fiori di arancio amaro": "erbe_spezie", # aroma per dolci, come la vaniglia
    "brovadar di moggio udinese": "ortaggi",          # rape nelle vinacce, verdura di contorno
    "pestith": "ortaggi",                             # conserva di rapa e verza
    "peperoncino": "erbe_spezie",                     # in cucina è una spezia
    "zenzero": "erbe_spezie",                         # in cucina è una spezia
    # Verifica dei prefissi (revisore 23-12): nomi dove la regola sulla prima parola sbagliava.
    "honey fungus": "ortaggi",        # Ahn «vegetable»: è un fungo (chiodino), non miele
    "tea tree oil": ALTRO,            # Ahn «plant derivative»: olio di melaleuca, non è tè
    "fave di cacao": "caffe_te",      # semi del cacao, non un legume (come «cacao»)
}

# ─────────────────────────────────────────────────────────────────────────────
# NASCOSTI DALLA VISTA PER CATEGORIE (regola 1 di Michele, 23-12)
# Non sono ingredienti di cucina: non vanno in nessuna categoria e la pagina Famiglie
# non li mostra. NON si cancellano: i nodi restano nel grafo e i nomi delle famiglie
# botaniche serviranno a una futura vista botanica. Voce per voce, nomi normalizzati.
# ─────────────────────────────────────────────────────────────────────────────
FAMIGLIE_E_GENERI_BOTANICI = {
    # famiglie
    "saxifragaceae", "umbelliferae", "rutaceae", "solanaceae", "graminaceae",
    "zingiberaceae", "lauraceae", "geraniaceae", "labiatae", "rosaceae",
    "cupressaceae", "caprifoliaceae", "verbenaceae", "pinaceae", "compositae",
    # generi (rhizopus è un genere di muffe: quella del tempeh)
    "cinnamomum", "michelia", "brassica", "prunus", "vitis", "larix", "chenopodium",
    "callitris", "orthodon", "rhizopus", "artemisia",
}
RAZZE_DI_API = {"swiss black bee", "belgian black bee", "macedonian honeybee"}
ESSENZE_NON_DI_CUCINA = {
    "petitgrain", "agarwood", "benzoin", "farnesol", "storax", "copaiba", "labdanum",
    "jonquil", "cabreuva", "palmarosa", "wallflower", "hinoki", "cajeput", "vetiver",
    "sandalwood", "ambrette", "cypress",
}
NASCOSTI_DALLE_CATEGORIE = FAMIGLIE_E_GENERI_BOTANICI | RAZZE_DI_API | ESSENZE_NON_DI_CUCINA

# Nomi che non sono alimenti (voci della rete aromatica Ahn: odori, non ingredienti).
# Non hanno una categoria di cucina e la pagina Famiglie non li mostra.
NON_ALIMENTI = {
    "feces", "cockroach", "cigarette", "tobacco", "smoke", "creosote", "turpentine",
    "castoreum", "musk",
}

# LOTTO 13 (giro 23/12): ATTREZZI salvati come nodo Prodotto. Non sono ingredienti: niente
# categoria di cucina e la pagina Famiglie non li mostra (prima finivano in «Altro»).
# Nome esatto, normalizzato; si allunga voce per voce.
ATTREZZI = {"aeropress"}


# ─────────────────────────────────────────────────────────────────────────────
# 2. REGOLE SULLA PRIMA PAROLA DEL NOME
#    (parole, categoria, solo_se_da). solo_se_da=None: vale sempre.
#    Altrimenti corregge solo se dalla tabella esce una di quelle categorie
#    (None nell'insieme = etichetta assente o sconosciuta).
# ─────────────────────────────────────────────────────────────────────────────
_DEBOLI = {None, ALTRO}
REGOLE_NOME = [
    ({"caffe", "coffee", "espresso"}, "caffe_te", None),
    ({"te", "tea", "matcha"}, "caffe_te", None),
    ({"cacao", "cocoa", "cioccolato", "cioccolata"}, "caffe_te", None),
    ({"miele", "honey"}, "zuccheri", None),
    ({"zucchero", "zuccheri"}, "zuccheri", None),
    ({"sciroppo"}, "zuccheri", _DEBOLI | {"condimenti", "cereali"}),
    ({"liquirizia"}, "erbe_spezie", _DEBOLI | {"ortaggi", "cereali"}),
    ({"lenticchie", "lenticchia", "ceci", "cece", "fagioli", "fagiolo", "lupini",
      "cicerchie", "cicerchia", "piselli", "fave", "soia"},
     "legumi", _DEBOLI | {"frutta_secca_semi", "cereali"}),
    ({"farina", "farine", "semola"}, "cereali", _DEBOLI),
    ({"aceto"}, "condimenti", _DEBOLI | {"cereali"}),
    ({"vino", "birra", "liquore", "grappa", "whisky", "whiskey", "rum", "gin",
      "vodka", "vermouth", "brandy", "cognac", "tequila", "mezcal", "sake"},
     "bevande_alcoliche", _DEBOLI | {"cereali", "frutta", "caffe_te"}),
    ({"gambero", "gamberi", "gamberetto", "gamberetti", "gamberone", "gamberoni",
      "scampo", "scampi", "aragosta", "astice", "granchio", "granseola",
      "mazzancolla", "mazzancolle", "canocchia", "canocchie", "cozza", "cozze",
      "vongola", "vongole", "ostrica", "ostriche", "capasanta", "capesante",
      "cappasanta", "polpo", "polipo", "moscardino", "moscardini", "seppia", "seppie",
      "calamaro", "calamari", "totano", "totani", "fasolari", "cannolicchi"},
     "molluschi_crostacei", _DEBOLI | {"pesce"}),
    # (uovo/uova/egg/albume/tuorlo: regola a parte, _da_uova, qui sotto — lotto 13)
    ({"acciuga", "acciughe", "alice", "alici"}, "pesce", _DEBOLI),
]

# LOTTO 13 (giro 23/12, PR #860): «Uova» aveva 2 voci. Le uova vere portano etichette fuori
# tabella («prodotti avicoli», «prodotti animali», «alimenti»), «animal product» (Ahn) o nessuna.
# Il nome le corregge SOLO se l'etichetta è debole (_DEBOLI) e l'uovo è di volatile con certezza:
#   - albume/tuorlo (e «egg white/yolk», «uovo intero»…): inequivocabili -> Uova;
#   - «uova/egg di/of X»: Uova solo se X è nell'elenco CHIUSO dei volatili; qualsiasi altra X
#     (lompo, salmone, aragosta, una specie mai vista…) -> decide l'etichetta, mai Uova;
#   - «uovo»/«Egg» da soli: Uova solo se l'etichetta grezza dice il contesto (avicoli, animale…).
_UOVA_AMBIGUI = {"uovo", "uova", "egg", "eggs"}
_UOVA_CERTI = {"albume", "albumi", "tuorlo", "tuorli"}
_VOLATILI = {"gallina", "galline", "pollo", "quaglia", "quaglie", "anatra", "anatre", "oca", "oche",
             "tacchino", "tacchina", "faraona", "fagiano", "struzzo", "hen", "hens", "chicken",
             "quail", "duck", "goose", "turkey", "guinea", "pheasant", "ostrich"}
# revisione interna #867 (D6): «uova (intere) di categoria A», «di allevamento a terra/all'aperto/
# biologico»: categorie e metodi di allevamento delle norme di commercializzazione, che valgono per le
# uova di gallina (Gallus gallus: Reg. UE 1308/2013, All. VII parte VI; Reg. CE 589/2008); «uova di
# giornata» = uova fresche di gallina. Dopo «di» valgono come un volatile dell'elenco chiuso.
_QUALIFICATORI_GALLINA = {"categoria", "allevamento", "giornata"}
# parti e preparazioni che esistono solo per l'uovo di volatile (USDA «Egg, whole/white/yolk»)
_FORME_AVICOLE = _UOVA_CERTI | {"intero", "intera", "interi", "intere", "whole", "yolk", "yolks",
                                "white", "whites", "sodo", "soda", "sodi", "sode", "pastorizzato",
                                "pastorizzata", "pastorizzati", "pastorizzate", "pasteurized",
                                "sous-vide", "onsen", "coque", "camicia", "poached", "omelet",
                                "omelette", "cotto", "cotti", "cotta", "cotte"}
# segnali contrari: bastano a togliere la regola anche fuori da «di/of» (rete di sicurezza,
# NON un elenco completo: la garanzia vera è l'elenco chiuso _VOLATILI qui sopra)
_UOVA_CONTRARI = {"pesce", "pesci", "fish", "roe", "caviale", "caviar", "lompo", "salmone",
                  "salmon", "storione", "sturgeon", "trota", "trout", "aringa", "herring",
                  "aragosta", "lobster", "riccio", "ricci", "urchin", "tonno", "muggine",
                  "cioccolato", "chocolate", "pasqua", "easter", "substitute", "sostituto"}
# etichetta grezza che dà il contesto a «uovo»/«Egg» da soli (frammenti, etichetta normalizzata)
_ETICHETTA_AVICOLA = ("avicol", "pollame", "poultry", "animal", "uov", "egg")
# «semi di …» / «seme di …»: due parole, regola a parte
_SEMI = ({"semi", "seme"}, "frutta_secca_semi", _DEBOLI | {"cereali"})
# …ma non i semi usati come spezia: per questi decide l'etichetta (spezia resta spezia;
# senza etichetta -> «altro», non «Frutta secca e semi»).
_SEMI_SPEZIA = {"finocchio", "coriandolo", "cumino", "anice", "carvi", "aneto", "sedano",
                "senape", "fieno", "nigella", "cardamomo"}


# ─────────────────────────────────────────────────────────────────────────────
# FUNZIONI
# ─────────────────────────────────────────────────────────────────────────────

def _scomponi(nodo):
    """nodo -> (nome, data dict). Accetta:
    - una tupla/lista (nome, data) come la ritorna «SELECT name, data»;
    - un dict con «data» (e «name» o «nome»);
    - il solo dict data (con eventuale «nome» dentro).
    data può essere anche una stringa JSON. Mai solleva."""
    nome, data = None, None
    if isinstance(nodo, (tuple, list)):
        if len(nodo) >= 2:
            nome, data = nodo[-2], nodo[-1]
        elif nodo:
            data = nodo[0]
    elif isinstance(nodo, dict):
        if "data" in nodo and ("name" in nodo or "nome" in nodo or "id" in nodo):
            nome, data = nodo.get("name") or nodo.get("nome"), nodo.get("data")
        else:
            data = nodo
            nome = nodo.get("nome") or nodo.get("name")
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except Exception:
            data = {}
    if not isinstance(data, dict):
        data = {}
    return (nome if isinstance(nome, str) else ""), data


def categoria_da_etichetta(etichetta):
    """Etichetta grezza di data.categoria -> slug, oppure None se la tabella non la conosce.
    Prova l'etichetta intera, poi la parte prima della parentesi («frutto (pera)» -> «frutto»)."""
    k = _norm(etichetta)
    if not k:
        return None
    if k in ETICHETTE:
        return ETICHETTE[k]
    if "(" in k:
        base = k.split("(", 1)[0].strip()
        if base in ETICHETTE:
            return ETICHETTE[base]
    return None


def etichetta_conosciuta(etichetta):
    """True se l'etichetta è nella tabella fissa (anche come base prima della parentesi)."""
    return categoria_da_etichetta(etichetta) is not None


def e_non_alimento(nodo):
    """True per le voci della rete aromatica che non sono alimenti (feces, tobacco…)
    e per gli attrezzi salvati come Prodotto (ATTREZZI: AeroPress)."""
    nome, _ = _scomponi(nodo)
    n = _norm(nome)
    return n in NON_ALIMENTI or n in ATTREZZI


def e_nascosto_dalle_categorie(nodo):
    """True per famiglie e generi botanici, razze di api ed essenze da profumeria
    (NASCOSTI_DALLE_CATEGORIE): fuori dalla vista per categorie, ma non cancellati."""
    nome, _ = _scomponi(nodo)
    return _norm(nome) in NASCOSTI_DALLE_CATEGORIE


def _da_uova(parole, da_tabella, etichetta_n):
    """Regola uova (lotto 13): "uova", None se non si applica (decide l'etichetta),
    False se il nome non comincia con una parola-uovo."""
    if parole[0] == "whole" and len(parole) > 1 and parole[1] in _UOVA_AMBIGUI:
        parole = parole[1:] + ["whole"]                 # «whole egg» = «egg, whole»
    p0 = parole[0]
    if p0 not in _UOVA_AMBIGUI and p0 not in _UOVA_CERTI:
        return False
    if da_tabella not in _DEBOLI:
        return None                                     # etichetta attendibile: non si tocca
    resto = [w for w in parole[1:] if w]
    if any(w in _UOVA_CONTRARI for w in resto):
        return None
    if p0 in _UOVA_CERTI:
        return "uova"
    # 27/12 (robustezza #860): «uova cotte di seppia», «uova pastorizzate di merluzzo» davano Uova
    # per la forma avicola («cotte», «pastorizzate») prima del «di». Le forme avicole subito dopo
    # «uova» si saltano: se poi c'è «di X», decide X con l'elenco chiuso, come per «uova di X».
    i = 0
    while i < len(resto) and resto[i] in _FORME_AVICOLE:
        i += 1
    if i < len(resto) and (resto[i] in ("di", "de", "del", "della", "of") or resto[i].startswith("d'")):
        dopo = ([resto[i][2:]] if resto[i].startswith("d'") else []) + resto[i + 1:]
        dopo = [w for w in dopo if w not in ("la", "il", "the", "a", "an")]
        return "uova" if dopo and (dopo[0] in _VOLATILI or dopo[0] in _QUALIFICATORI_GALLINA) else None
    if any(w in _VOLATILI or w in _FORME_AVICOLE for w in resto) or "bassa temperatura" in " ".join(resto):
        return "uova"
    if any(f in etichetta_n for f in _ETICHETTA_AVICOLA):
        return "uova"                                   # «uovo» + «animal product»/«prodotti avicoli»
    return None                                         # «Egg» senza contesto: non basta


def _da_regole_nome(nome_n, da_tabella, etichetta_n=""):
    # punteggiatura attaccata alle parole tolta: «Egg, white, raw» -> «egg» (nomi USDA)
    parole = [w.strip(",;:.!?()/") for w in nome_n.split(" ")]
    if not parole or not parole[0]:
        return None
    p0 = parole[0]
    uova = _da_uova(parole, da_tabella, etichetta_n)
    if uova is not False:
        return uova
    if p0 in _SEMI[0] and len(parole) >= 3 and parole[1] in ("di", "de", "of"):
        if parole[2] in _SEMI_SPEZIA:
            return None
        if da_tabella in _SEMI[2]:
            return _SEMI[1]
    for insieme, slug, solo_se_da in REGOLE_NOME:
        if p0 in insieme and (solo_se_da is None or da_tabella in solo_se_da):
            return slug
    return None


def categoria_cucina(nodo):
    """Lo slug della categoria di cucina di un nodo ingrediente (una chiave di CATEGORIE).
    Ordine: eccezioni per nome -> regole sulla prima parola -> tabella etichette -> «altro».
    Le voci non alimentari e quelle nascoste dalle categorie ritornano «altro».
    Deterministica, nessun DB."""
    nome, data = _scomponi(nodo)
    nome_n = _norm(nome)
    if nome_n in NON_ALIMENTI or nome_n in ATTREZZI or nome_n in NASCOSTI_DALLE_CATEGORIE:
        return ALTRO
    if nome_n in ECCEZIONI_NOME:
        return ECCEZIONI_NOME[nome_n]
    da_tabella = categoria_da_etichetta(data.get("categoria"))
    dalla_regola = _da_regole_nome(nome_n, da_tabella, _norm(data.get("categoria")))
    if dalla_regola:
        return dalla_regola
    return da_tabella or ALTRO


def nome_categoria(slug, lingua="it"):
    """Nome leggibile di una categoria nella lingua chiesta (it/en/es; fallback it)."""
    voce = CATEGORIE.get(slug) or CATEGORIE[ALTRO]
    return voce.get(lingua) or voce["it"]


def categoria_cucina_info(nodo):
    """Per la scheda ingrediente: {"slug", "it", "en", "es"} della categoria di cucina,
    oppure None se è «altro» (meglio niente che una parola vuota sotto il nome)."""
    slug = categoria_cucina(nodo)
    if slug == ALTRO:
        return None
    out = {"slug": slug}
    out.update(CATEGORIE[slug])
    return out
