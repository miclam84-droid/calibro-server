"""Allergeni — Regolamento UE 1169/2011 (obbligo di legge, sanzioni fino a 24.000€).
Deduzione DETERMINISTICA dagli ingredienti (non AI: su una cosa legale non si può "dimenticare"
un allergene). Vantaggio su One2One: deduciamo dagli ingredienti reali, non da una foto del menu.
I 14 allergeni sono un ENUM FISSO UE, non modificabile."""
from errori_interni import testo_errore as _testo_errore  # PR errori-generici: errori interni mai al client
import bisect
import json
import re

from flask import Blueprint, request, jsonify

bp_allergeni = Blueprint("allergeni", __name__)

# I 14 ALLERGENI UE (Allegato II, lista fissa). id, nome IT/EN/ES, icona (chiave frontend).
ALLERGENI_UE = [
    {"id": 1, "it": "Glutine", "en": "Gluten", "es": "Gluten", "icona": "glutine"},
    {"id": 2, "it": "Crostacei", "en": "Crustaceans", "es": "Crustáceos", "icona": "crostacei"},
    {"id": 3, "it": "Uova", "en": "Eggs", "es": "Huevos", "icona": "uova"},
    {"id": 4, "it": "Pesce", "en": "Fish", "es": "Pescado", "icona": "pesce"},
    {"id": 5, "it": "Arachidi", "en": "Peanuts", "es": "Cacahuetes", "icona": "arachidi"},
    {"id": 6, "it": "Soia", "en": "Soy", "es": "Soja", "icona": "soia"},
    {"id": 7, "it": "Latte", "en": "Milk", "es": "Leche", "icona": "latte"},
    {"id": 8, "it": "Frutta a guscio", "en": "Tree nuts", "es": "Frutos de cáscara", "icona": "frutta-guscio"},
    {"id": 9, "it": "Sedano", "en": "Celery", "es": "Apio", "icona": "sedano"},
    {"id": 10, "it": "Senape", "en": "Mustard", "es": "Mostaza", "icona": "senape"},
    {"id": 11, "it": "Sesamo", "en": "Sesame", "es": "Sésamo", "icona": "sesamo"},
    {"id": 12, "it": "Solfiti", "en": "Sulphites", "es": "Sulfitos", "icona": "solfiti"},
    {"id": 13, "it": "Lupini", "en": "Lupin", "es": "Altramuces", "icona": "lupini"},
    {"id": 14, "it": "Molluschi", "en": "Molluscs", "es": "Moluscos", "icona": "molluschi"},
]

# Mappa deterministica: parola chiave nell'ingrediente → id allergene.
# Revisione sistematica 19/12 (Reg. UE 1169/2011, Allegato II). Il match è per SOTTOSTRINGA
# (prende singolare, plurale e derivati: "mozzarell" → mozzarella/mozzarelle/mozzarelline);
# le parole che creano falsi positivi sono neutralizzate PRIMA da _FALSE_FRIEND / _RE_FALSE_FRIEND.
# Insidie note: pinoli, castagne e cocco NON sono "frutta a guscio" (l'Allegato II, punto 8,
# elenca solo mandorle, nocciole, noci, anacardi, pecan, noci del Brasile, pistacchi, macadamia);
# il vino ha solfiti; i distillati (whisky, vodka, gin) e le maltodestrine/sciroppi di glucosio
# di grano sono esenti dal glutine (Allegato II, punto 1, lettere a-d).
_MAPPA = {
    # 1 glutine (frumento/spelta/khorasan, segale, orzo, avena e derivati)
    1: ("farina", "grano", "frumento", "pane", "pasta", "spaghetti", "penne", "orzo", "segale",
        "avena", "farro", "kamut", "spelta", "triticale", "manitoba", "semola", "semolin",
        "pangrattato", "panko", "pan carr", "pancarr", "cous cous", "couscous", "bulgur",
        "seitan", "birra", "malto", "biscott", "pizza", "focaccia", "piadin", "taral", "frisell",
        "bruschett", "crouton", "gnocc", "lasagn", "tagliatell", "fettuccin", "pappardell",
        "tagliolin", "tajarin", "stellin", "brioche", "croissant", "cracker", "grissin", "pandoro",
        "panettone", "colomba", "besciamella", "roux", "crostini", "savoiard", "pan di spagna",
        "tiramis", "cantucc", "frolla", "bign", "profiterol", "pastiera", "babà", "wafer", "ciald",
        "pastell", "impanat", "panatura", "tempura", "lievito madre",
        # 23/12: formati di pasta secca, per legge di semola di grano duro (DPR 187/2001, art. 6)
        # se non è scritto altro («senza glutine», «di riso»…)
        "rigatoni", "tonnarell",
        # anomalie su master (verifica interna #867, giro 3): prodotti da forno fatti per definizione con
        # farina di grano, prima non riconosciuti; «porridge» = fiocchi d'avena (All. II punto 1; prima
        # risultava «senza glutine: sì» perché comincia come «porr», il porro). «cake» copre plumcake,
        # cupcake, cheesecake, pancake («rice cake», gallette di riso: falso positivo prudente).
        "ciambell", "cake", "muffin", "waffle", "crêpe", "crepe", "cookie", "shortbread", "frollin",
        "porridge",
        # giro 4: castagnole = farina, uova, burro (prima senza glutine: «castagn», la castagna)
        "castagnol",
        # 27/12 (registro del revisore): «linguine» non dava Glutine. Stessa base di legge dei
        # rigatoni. «linguin» e non «lingu»: «lingua di manzo» non è pasta. «paccher»: formato
        # citato tra le non regressioni, anch'esso assente. Gli altri formati mancanti (fusilli,
        # farfalle, orecchiette…) restano «da verificare»: vedi la descrizione della PR.
        "linguin", "paccher",
        # anomalia su master (revisione interna #867): la pasta ripiena non dava Glutine fuori da
        # «tortellin»/«ravioli» nel nome del piatto («cappelletti in brodo»: senza glutine sì). La
        # sfoglia è di farina di grano (o semola, culurgiones): Glutine certo.
        "tortell", "cappellett", "cappellacc", "agnolott", "anolin", "raviol", "mezzelun",
        "casoncell", "casunzie", "pansot", "culurgion",
        # PR allergeni-procedimento (audit 27/12, C5): formati di pasta e noodles che erano solo «da
        # verificare». Stessa base di legge di rigatoni e linguine (DPR 187/2001: pasta secca art. 6,
        # pasta fresca art. 9, di semola o farina di grano). «orecchiett» e «cavatell» a sottostringa
        # (nessuna parola italiana comune li contiene); gli altri a parola intera in _MAPPA_PAROLA.
        # «baguette»: pane di farina di frumento.
        "orecchiett", "cavatell", "baguett"),
    # NON qui (revisore 19/12 notte, glutine POSSIBILE, vedi _POSSIBILI): salsa di soia, shoyu,
    # teriyaki, worcestershire: dipende dalla formulazione.
    # 2 crostacei
    2: ("gamber", "scampi", "scampo", "aragost", "granch", "mazzancoll", "canocchi", "crostace",
        "cicala di mare", "cicale di mare", "krill"),
    # 3 uova
    3: ("uovo", "uova", "tuorl", "album", "maionese", "frittat", "omelette", "zabaione", "mering",
        "pasta all'uovo", "carbonara", "tiramis", "crema pastic", "pan di spagna", "savoiard",
        "pappardell", "tagliolin", "tajarin", "tonnat", "salsa tartara", "salsa rosa", "advocaat",
        "vov", "bign", "profiterol", "pastiera", "colomba", "panettone", "pandoro", "brioche",
        "babà", "sfogliatell", "amaretti", "frangipan", "cantucc", "frolla", "crostat",
        "crème caramel", "creme caramel", "crema catalana", "crème brûl", "creme brul"),
    # 4 pesce
    4: ("pesce", "acciug", "salmone", "tonno", "tonnat", "branzino", "spigola", "merluzzo",
        "baccal", "sgombro", "sardin", "sardell", "colatura", "bottarga", "nasello", "cernia",
        "rombo", "sogliola", "trota", "aring", "anguill", "capiton", "dentic", "ricciol", "triglia",
        "stoccafiss", "cavial", "garum", "dashi", "bonito", "katsuobushi", "pescatric", "surimi"),
    # worcestershire: pesce POSSIBILE (acciughe), vedi _POSSIBILI (revisore 19/12 notte).
    # 5 arachidi
    5: ("arachid", "peanut", "satay"),   # "noccioline" da sola è AMBIGUA: vedi _AMBIGUI
    # 6 soia
    6: ("soia", "tofu", "edamame", "tempeh", "miso", "tamari", "shoyu", "teriyaki", "hoisin",
        "ponzu"),
    # NON qui: nutella (revisore 19/12 sera: nome generico/di marca → POSSIBILE, vedi _POSSIBILI)
    # 7 latte (e prodotti a base di latte, incluso il lattosio)
    7: ("latte", "burro", "panna", "formagg", "parmigian", "pecorino", "mozzarell", "ricotta",
        "mascarpone", "gorgonzola", "grana", "stracchino", "yogurt", "yoghurt", "cacio",
        "provolone", "provola", "scamorza", "fontina", "taleggio", "caprino", "burrata",
        "stracciatell", "feta", "emmental", "emmenthal", "asiago", "robiola", "crescenza",
        "squacquer", "camembert", "cheddar", "halloumi", "montasio", "ghee", "kefir", "lattos",
        "caseina", "caseinat", "latticin", "crème fraîche", "creme fraiche", "chantilly",
        # «crema pastic»: anche «pasticciera», «pasticera» (anomalia su master: senza Latte)
        "besciamella", "gelato", "crema di latte", "crema pastic", "crème caramel",
        "creme caramel", "crema catalana", "crème brûl", "creme brul", "tiramis", "bign",
        "profiterol", "pastiera", "colomba", "panettone", "pandoro", "brioche", "babà",
        "sfogliatell", "cannol", "frangipan", "frolla", "crostat", "baileys",
        "crema di whisky", "cioccolato bianco"),
    # 8 frutta a guscio (Allegato II punto 8; NON pinoli, castagne, cocco, noce moscata)
    8: ("mandorl", "nocciol", "noci", "noce", "anacard", "acagi", "pistacch", "pecan",
        "macadamia", "pralin", "giandu", "frutta secca", "frangipan",
        "cantucc", "colomba"),
    # NON qui (POSSIBILI, revisore 19/12 notte): orzata/orgeat, amaretti (DM 22/7/2005 art. 5:
    # armelline e mandorle «singolarmente o in combinazione»: le mandorle possono mancare).
    # NON qui (POSSIBILI, revisore 19/12 sera): frangelico, torrone, nutella — il nome generico
    # non identifica un prodotto o una ricetta; la composizione varia per marca/ricetta.
    # 9 sedano
    9: ("sedano", "sedano rapa"),
    # 10 senape
    10: ("senape", "mostarda", "dijon"),
    # 11 sesamo
    11: ("sesamo", "tahin", "gomasio", "hummus", "za'atar", "zaatar"),
    # 12 solfiti (VINO/spumanti/aperitivi quasi sempre, frutta secca, aceto)
    12: ("vino", "vin santo", "vinsanto", "vin brul", "passito", "prosecco", "spumante",
         "champagne", "franciacorta", "lambrusco", "moscato",
         # #831 (revisore 23/12, secondo giro): «bitter», «campari», «aperol» TOLTI dai certi. La
         # regola era sul solo nome commerciale, senza fonte sulla composizione: ora sono prodotti
         # composti DA VERIFICARE (_RE_COMPOSTO), come Angostura e i liquori. Restano certi il vino
         # e i prodotti a base di vino: il vino contiene solfiti anche senza aggiunte (li produce
         # la fermentazione) e in etichetta «contiene solfiti» è obbligatorio oltre 10 mg/l (Reg.
         # UE 1169/2011, All. II n. 12); vermouth = vino aromatizzato, almeno 75 % di vino (Reg.
         # UE 251/2014, All. II); spritz e negroni hanno per ricetta prosecco/vermouth.
         "vermouth", "vermut", "sherry", "marsala", "spritz", "negroni",
         "anidride solforosa", "solfit", "solforos",
         "bellini", "sangria", "aceto balsamico", "aceto di vino", "solfiti", "frutta essiccata",
         "albicocche secche", "uvetta", "prugne secche", "fichi secchi"),
    # 13 lupini
    13: ("lupin",),
    # 14 molluschi
    14: ("cozz", "vongol", "ostric", "calamar", "seppi", "polpo", "polip", "moscardini", "lumache",
         "lumaca", "totan", "cannolicchi", "fasolar", "capesant", "capasant", "cappesant",
         "cappasant", "escargot", "frutti di mare", "mollusch",
         # ramo allergeni-misti-mare: nomi di molluschi bivalvi che cominciano con radici di
         # «senza allergeni» (tartufo, dattero) e prima risultavano riconosciuti senza allergeni:
         # tartufo di mare = Venus verrucosa, dattero di mare = Lithophaga lithophaga (bivalvi).
         # «frutto di mare» (singolare) come «frutti di mare».
         "tartufi di mare", "tartufo di mare", "datteri di mare", "dattero di mare",
         "frutto di mare"),
}

# Parole che valgono solo come PAROLA INTERA (o a inizio parola): a sottostringa darebbero
# falsi positivi ("decorata"/"dorata" → orata, "calici" → alici, "sardegna" → sarde,
# "stelline" → telline, "pasticceria" → astice).
_MAPPA_PAROLA = {
    # revisione interna #867 (D4): pane in inglese. A parola intera: «sweetbreads» (animelle) no.
    # «toast» (pane in cassetta) a parola intera: «toasted», «tostato» no (verifica interna #867, giro 3)
    1: (r"\bbreads?\b", r"\bbreadcrumbs?\b", r"\bcrumbs?\b", r"\btoasts?\b",
        # PR allergeni-procedimento: formati a parola intera («trofi» è dentro «catastrofi», «pici»
        # dentro «capici», «ziti» dentro «graziti»). «noodles»/«udon»: di frumento; quelli di riso,
        # vetro, konjac, patata dolce, soia, grano saraceno li toglie prima _RE_NOODLES_NON_GRANO.
        r"\btrofi(?:e|ette)\b", r"\bfusill[io]\b", r"\bfarfall(?:e|ine)\b", r"\bditalin[io]\b",
        r"\bziti\b", r"\bpici\b", r"\bfregol[ae]\b", r"\bnoodles?\b", r"\budon\b",
        # verifica interna #867 (N4): la parola «glutine»/«gluten» esplicita dà sempre Glutine certo
        # («wasabi in pasta con glutine», «contiene glutine», «tracce di glutine»), tranne se negata
        # («senza glutine», «privo di glutine», «senza tracce di glutine», «sin gluten», «gluten free»)
        r"(?<!senza )(?<!privo di )(?<!priva di )(?<!privi di )(?<!prive di )(?<!senza tracce di )\bglutine\b",
        r"(?<!sin )(?<!sans )(?<!senza )\bgluten\b(?!\s*-?\s*free)"),
    2: (r"\bastic[ei]\b",),
    # anomalia su master (revisione interna #867): uova in inglese e spagnolo non riconosciute
    # («pasta al huevo» vegana). A parola intera: «eggplant» (melanzana) no. «clara» da sola NO: in
    # Spagna è anche birra con limonata (glutine); vale solo «clara(s) de huevo».
    3: (r"\beggs?\b", r"\bhuevos?\b", r"\byolks?\b", r"\byemas?\b"),
    4: (r"\borat[ae]\b", r"\balici\b", r"\bsarde\b",
        # PR allergeni-procedimento (audit 27/12, C5): scorfano (Scorpaena), gallinella (Chelidonichthys
        # lucerna; NON «gallinella d'acqua», un uccello), salsa di pesce fermentato (fish sauce, nam pla,
        # nuoc mam: per definizione da pesce, di solito acciughe)
        r"\bscorfan[oi]\b", r"\bgallinell[ae]\b(?!\s+(?:d'|di\s+)acqua)", r"\bfish\s+sauce\b",
        r"\bnam\s+pla\b", r"\bnuoc\s+mam\b",
        # verifica interna #871, giro 3 (N5): fragolino (Pagellus erythrinus) e pollock (Gadus chalcogrammus,
        # merluzzo dell'Alaska) sono pesci; prima «fragol» (fragola) e «pollo» li spiegavano come prefissi.
        # «fragoline» (di bosco) restano frutta (_NOTI_SENZA_ALLERGENI)
        r"\bfragolin[oi]\b", r"\bpollocks?\b"),
    # PR allergeni-procedimento: latticello (buttermilk) = siero del burro, prodotto del latte
    7: (r"\bbuttermilk\b", r"\blatticell[oi]\b",
        # verifica interna #871, giro 3 (N2bis): «butter» (burro) in inglese, come «eggs»; non «peanut/cocoa/shea/
        # nut butter» (burri vegetali) né «butter beans» (fagioli)
        r"(?<!peanut\s)(?<!cocoa\s)(?<!shea\s)(?<!nut\s)\bbutter\b(?!\s*beans?\b)"),
    # PR allergeni-procedimento (audit 27/12, C3, C4, P2a, P2b).
    # - Nome legale dei solfiti (Reg. UE 1169/2011, All. II n. 12: «anidride solforosa e solfiti»; additivi
    #   E220-E228, Reg. CE 1333/2008): «SO2» ed «E220»…«E228» a parola intera e senza spazio («e 220 g»
    #   è «e 220 grammi»). «solfit»/«solforos» sono in _MAPPA (sottostringa: metabisolfito, bisolfito).
    # - «porto» e «martini» a PAROLA INTERA (prima sottostringa: «olio di supporto», «Rhum di Martinica»
    #   davano Solfiti certi).
    # - Vini chiamati per vitigno o denominazione, e aperitivi a base di vino (Lillet, Dubonnet:
    #   vini aromatizzati come il vermouth, Reg. UE 251/2014): come «vino», Solfiti certi.
    # - Correzioni dopo la revisione interna #871: «Oporto» (spagnolo/portoghese per Porto) torna Solfiti
    #   certi come su master (A5); «torta Madeira» / «Madeira cake» è un pan di Spagna inglese che prende
    #   il nome dal vino con cui si serviva, senza vino nell'impasto: non è il vino Madeira (A6).
    12: (r"\bso2\b", r"\be-?22[0-8]\b", r"\bporto\b", r"\boporto\b", r"\bmartinis?\b",
         r"\bbarolo\b", r"\bbarbaresco\b", r"\bnebbiolo\b", r"\bchardonnay\b", r"\bnero\s+d'avola\b",
         r"\bnerello\b", r"\bbarbera\b", r"\bchianti\b", r"\bbrunello\b", r"\bamarone\b",
         r"\bsangiovese\b", r"\baglianico\b", r"\bfalanghina\b", r"\bvermentino\b", r"\bpinot\b",
         r"\bsauvignon\b", r"\bmerlot\b", r"\bcabernet\b", r"\briesling\b", r"\blillet\b",
         r"(?<!torta\s)(?<!torte\s)(?<!torta\sdi\s)\bmadeira\b(?!\s+cakes?\b)", r"\bdubonnet\b"),
    14: (r"\btellin",),
}

# FALSE-FRIEND: nomi composti che contengono una sottostringa-allergene ma NON sono quell'allergene
# (Reg. UE 1169/2011 Allegato II). Neutralizzati PRIMA del match a sottostringa, preservando
# l'allergene vero dove c'è ("latte di mandorla" resta frutta a guscio; "noce moscata" = spezia).
# Si applicano dal più lungo al più corto.
_FALSE_FRIEND = {
    "noce moscata": " spezia ", "noci moscate": " spezia ",
    "noce di cocco": " cocco ", "noci di cocco": " cocco ", "acqua di cocco": " cocco ",
    "noce di cola": " cola ", "noci di cola": " cola ",
    "noce di burro": " burro ",                       # "una noce di burro" = quantità
    "noce di vitello": " carne ", "noce di manzo": " carne ", "noce di maiale": " carne ",
    "noce di prosciutto": " carne ",
    "noccioline americane": " arachidi ",             # arachidi, non nocciole
    "grano saraceno": " saraceno ",                   # non è un cereale con glutine
    "granoturco": " mais ", "gran turco": " mais ",
    "melagran": " frutto ", "melogran": " frutto ",   # "grana"/"grano" dentro il nome
    "granatin": " sciroppo ", "granadin": " sciroppo ", "grenadin": " sciroppo ",
    "granadill": " frutto ",
    "marzapan": " mandorle ",                         # "pane" dentro il nome
    "lievito di birra": " lievito ",                  # lievito, non birra
    "maltodestrin": " destrine ",                     # esente: Allegato II punto 1 b)
    "maltitol": " polialcole ", "maltos": " zucchero ",
    "acqua panna": " acqua ",
    "pizzaiol": " pomodoro ",                         # "alla pizzaiola" = sugo
    "salsa marinara": " salsa ", "alla marinara": " ",
    "pesto alla trapanese": " pesto mandorle ", "trapanes": " sicil ",
    "panell": " ceci ",                               # panelle = farina di ceci
    "portobello": " fungo ",                          # "porto" dentro il nome
    "cannolicch": " molluschi ",                      # cannolicchi ≠ cannolo
    "nuov": " nv ",                                   # "nuovo"/"nuova" contengono uovo/uova
}

# Bevande/creme/burri VEGETALI: "latte di cocco", "burro di cacao", "farina di riso"…
# Si toglie solo la parola generica (latte/burro/farina/pasta/semola) e resta l'ingrediente
# vegetale, che porta il suo allergene se ce l'ha ("latte di mandorla" → mandorla → #8).
_VEGETALI = (r"cocco|mandorl|soia|avena|riso|nocciol|anacard|arachid|cacao|karit|pistacch|"
             r"sesamo|canapa|quinoa|ceci|piselli|castagn|mais")
# «pasta di» + vegetale/condimento (23/12): vedi il commento in _RE_FALSE_FRIEND. Queste due
# regole tolgono solo il falso «pasta = grano»: da sole NON rendono l'ingrediente «riconosciuto»
# (lo decide quello che resta: «pasta di achiote» resta da verificare, senza Glutine).
_RE_PASTA_CURRY = r"\bpasta\s+(?:di\s+|d')curry\b"
_RE_PASTA_NON_GRANO = (
    r"\bpasta\s+(?:di\s+|d')(?=mandorl|pistacch|nocciol|zucchero|olive|acciug|sesamo|arachid|"
    r"cacao|riso|mais|ceci|lenticch|"
    r"peperon|miso|soia|gamber|pomodor|wasabi|tamarind|zenzer|aglio|achiote|vanigli|sardin|"
    r"harissa|tahin)")
# #831, quarto commit: «zucchero semolato» (zucchero a grana media) NON è semola di grano: la
# regola a sottostringa «semola» lo prendeva per Glutine certo. «semola» (anche «di grano duro»,
# «rimacinata») e «semolino» restano Glutine. Sola correzione del falso positivo: «semolato» da solo
# non diventa «riconosciuto» (decide quello che resta, es. «zucchero»).
_RE_SEMOLATO = r"\bsemolat[oaie]\b"
_RE_FF_NON_RICONOSCE = frozenset((_RE_PASTA_CURRY, _RE_PASTA_NON_GRANO, _RE_SEMOLATO))
# Farine NATURALMENTE senza glutine (non cereali dell'Allegato II punto 1: frumento, segale, orzo,
# avena, farro, kamut e ibridi). Un solo elenco, usato da «farina/semola/amido di …» qui sotto e
# dalla precedenza del «pane» (_pane_senza_glutine). #831, quarto commit: cicerchia = legume
# (Lathyrus sativus).
# 27/12 (registro del revisore): «farina di semi di carrube» dava Glutine. Due cause: il «semi di»
# in mezzo (ora facoltativo, _SEMI_DI, nelle tre regole che usano l'elenco) e il singolare
# «carruba» («carrube» → «carrub»). «guar»: farina di semi di guar (E412, Cyamopsis tetragonoloba,
# un legume), l'addensante che si usa accanto alla carruba (vedi nuova_materia_prima.py).
_FARINE_SENZA_GLUTINE = (r"riso|mais|ceci|mandorl|cocco|castagn|grano saraceno|lupin|canapa|tapioca|"
                         r"patat|quinoa|amaranto|teff|sorgo|miglio|nocciol|pistacch|carrub|lenticch|"
                         r"piselli|fave|manioca|cicerch|guar")
_SEMI_DI = r"(?:sem[ei]\s+(?:di\s+|d'))?"
# 27/12: «wasabi in pasta» dava Glutine (scattava «pasta»). Come «pasta di wasabi» (già in
# _RE_PASTA_NON_GRANO) si toglie solo il falso «pasta = grano»: il wasabi resta da verificare.
# «pasta al wasabi» / «spaghetti al wasabi» (pasta condita) restano Glutine.
_RE_WASABI_IN_PASTA = r"\bwasabi\s*\(?\s*in\s+pasta\b"
# 27/12: radici corte trovate DENTRO un'altra parola (match a sottostringa), con un caso concreto:
# «orzo» in «scorzone» (tartufo estivo, Tuber aestivum) e «scorzonera» (ortaggio); «nocciol» in
# «snocciolate»/«denocciolate» (olive senza nocciolo). Si toglie la parola: decide quello che resta.
# «cozz» in «scozzese» (verifica interna #867, N3): «cozz» resta a SOTTOSTRINGA come su master, così
# «SpaghettiCozze», «spaghetticozze» non perdono i Molluschi (per gli allergeni il falso positivo è
# accettabile, il falso negativo no); si neutralizza solo «scozzese/i» → «scozia», DOPO la regola delle
# uova alla scozzese (_RE_PIATTI_ESPLICITI), che quindi vede ancora la parola.
# «pane» in «japanese»: NESSUNA regola (revisione interna #867, D4): toglierla faceva perdere il
# Glutine a «japanese soy sauce», «japanese curry»…; resta il Glutine prudente come su master.
_RE_RADICI_DENTRO = (
    (r"\bscorzon(?:e|i)\b", " tartufo "),
    (r"\bscorzoner[ae]\b", " radice "),
    (r"\b(?:s|de)nocciolat\w*", " "),
    (r"scozzes[ei]\b", "scozia"),
)
# revisione interna #867 (D2): uova alla scozzese / Scotch egg = uovo sodo avvolto nella salsiccia e
# impanato nel pangrattato: Uova e Glutine certi (e non vegetariano: _RE_DIETA_CARNE).
# (D4): curry giapponese = addensato con un roux di farina di frumento: Glutine certo, la scelta
# prudente (esistono versioni senza glutine: le dichiara il ristoratore).
_RE_PIATTI_ESPLICITI = (
    # verifica interna #867 (N7): tutte le varianti («uovo/uova (sode) (alla) scozzese/i», «scotch eggs»)
    # giro 3 (P1-b): anche di quaglia («uova (sode) di quaglia alla scozzese», «scotch quail eggs»)
    # giro 4: anche «strapazzate/fritte … alla scozzese» (prudente). Solo aggettivi elencati: «uova di
    # salmone scozzese» resta Pesce
    (_RE_UOVA_SCOZZESI := r"\buov[ao]\s+(?:(?:sod[aeio]|strapazzat[aeio]|fritt[aeio]|di\s+quaglia)\s+){0,2}"
                          r"(?:alla\s+)?scozzes[ei]\b|"
                          r"\bscotch\s+(?:quail\s+)?eggs?\b",
     " uova salsiccia pangrattato "),
    (r"\bjapanese\s+curry\b|\bcurry\s+giappones[ei]\b", " roux curry "),
)
_RE_FF_NON_RICONOSCE = _RE_FF_NON_RICONOSCE | {_RE_WASABI_IN_PASTA} | {p for p, _r in _RE_RADICI_DENTRO}
# 27/12 (#860 lato allergeni): uova di pesce, molluschi e crostacei non sono «Uova» (All. II punto 3
# = uova di volatili). Prima solo «uova di» + sei nomi: «uovo di lompo» (singolare), «uova d'aringa»
# e le specie fuori elenco («uova di merluzzo», «di seppia», «di gamberi»…) davano Uova, a volte
# senza Pesce. Ora: (a) nomi espliciti → «pesce» (lompo e muggine non sono nella mappa Pesce;
# muggine = bottarga di muggine, Mugil cephalus); (b) «uova di» + una specie che il motore già
# riconosce come Crostacei/Pesce/Molluschi (stesse radici di _MAPPA e _MAPPA_PAROLA, a inizio
# parola) → si toglie «uova di» e decide la specie. Una specie che il motore non conosce («uova di
# carpa») resta Uova come prima: nel dubbio non si toglie un allergene.
_RE_UOVA_DI = r"\buov[ao]\s+(?:di\s+|d')"
# formati di pasta aggiunti dalla PR allergeni-procedimento (audit 27/12, C5), senza «noodles» (che ha le sue
# regole, _RE_NOODLES_NON_GRANO): usati da _RE_FORMATI_NUOVI_SG qui sotto e da _FORMATI_PR_PROCEDIMENTO
_FORMATI_NUOVI_PASTA = (r"orecchiett\w*|trofi(?:e|ette)|fusill[io]|farfall(?:e|ine)|ditalin[io]|ziti|"
                        r"cavatell\w*|pici|fregol[ae]|udon")
_SPECIE_MARE = "|".join([re.escape(k) for aid in (2, 4, 14) for k in _MAPPA[aid]]
                        + [p.replace(r"\b", "", 1) for aid in (2, 4, 14) for p in _MAPPA_PAROLA[aid]])
_RE_FALSE_FRIEND = (
    (r"\b(?:latte|burro)\s+(?:di\s+|d')(?=" + _VEGETALI + r")", " "),
    (r"\blatte\s+vegetale", " bevanda vegetale"),
    (r"\b(?:farina|semola|amido)\s+(?:di\s+|d')" + _SEMI_DI + r"(?=" + _FARINE_SENZA_GLUTINE + r")", " "),
    (_RE_WASABI_IN_PASTA, " wasabi "),
    *_RE_PIATTI_ESPLICITI,
    *_RE_RADICI_DENTRO,
    # «pasta di» + vegetale/condimento NON è pasta di grano (difetto noto 23/12: «pasta di
    # peperoncino» → Glutine). Regole ESPLICITE, una radice per riga di significato: si toglie
    # «pasta di» e resta l'ingrediente, che porta il SUO allergene (sesamo → Sesamo, acciughe →
    # Pesce, miso → Soia, mandorle → Frutta a guscio, gamberetti → Crostacei). Tutto ciò che non è
    # qui («pasta di semola», «pasta di grano», «pasta di farro») resta pasta di grano = Glutine.
    # «pasta di curry» ha una regola sua (composizione variabile, vedi _POSSIBILI «miscela curry»).
    (_RE_SEMOLATO, " granulato "),
    (_RE_PASTA_CURRY, " miscela curry "),
    (_RE_PASTA_NON_GRANO, " "),
    # 23/12 (#831) — falsi negativi e falsi positivi chiusi con regole esplicite:
    # «bittering» (luppolo da amaricatura nelle ricette di birra) non è un bitter
    (r"\bbittering\b", " amaricatura "),
    # Angostura: «angostura bitters», «bitter (all')angostura» = lo stesso prodotto di «angostura»
    (r"\bangostura\s+bitters?\b", " angostura "),
    (r"\bbitters?\s+(?:all'|all’|di\s+|d')?\s*angostura\b", " angostura "),
    # ciliegie da cocktail (al maraschino) e il loro sciroppo: prodotti conservati, solfiti
    # POSSIBILI (vedi _POSSIBILI «ciliegie conservate»). Senza questa regola «ciliegina al
    # maraschino» era riconosciuta senza allergeni (comincia con «cilieg»).
    (r"\bciliegi\w*\s+(?:al|allo|da|del|per)\s+(?:maraschino|cocktail)\b", " ciliegie conservate "),
    (r"\b(?:maraschino|cocktail)\s+cherr\w*", " ciliegie conservate "),
    (r"\bsciroppo\s+(?:di|al|del)\s+maraschino\b", " sciroppo ciliegie conservate "),
    # frutta disidratata/essiccata nominata per frutto: solfiti POSSIBILI. «frutta essiccata»,
    # «albicocche secche», «prugne secche», «fichi secchi», «uvetta» restano certi come prima.
    ((r"\b(?:frutti\s+di\s+bosco|mel[ae]|pere|pesche|fragol\w*|lampon\w*|mirtill\w*|mango|"
      r"ananas|banan\w*|cilieg\w*|papaya|kiwi)\s+(?:mist[ie]\s+)?(?:disidratat\w*|essiccat\w*)"),
     " frutta disidratata "),
    # spaghetti/vermicelli/noodles DI RISO: farina di riso e acqua, come «noodles di riso»
    ((r"\b(?:spaghetti(?:ni)?|vermicelli|tagliatelle|fettuccine|tagliolini|capellini|linguine|noodles?)\s+"
      r"(?:di\s+|d')riso\b"), " riso "),
    # PR allergeni-procedimento: noodles NON di frumento (riso in inglese, vetro/fagioli mungo, konjac,
    # shirataki, kelp, patata dolce, tapioca, mais, soba/grano saraceno): si toglie «noodles» e decide
    # quello che resta, come su master (dove «noodles» non dava nulla). Non rende «riconosciuto».
    (_RE_NOODLES_NON_GRANO := (
        r"\b(?:rice|glass|cellophane|konjac|shirataki|kelp|mung\s+bean|sweet\s+potato|soba|buckwheat)\s+noodles?\b|"
        r"\bnoodles?\s+(?:di\s+|d'|al\s+|alla\s+|alle\s+)?(?:riso|vetro|konjac|shirataki|kelp|alghe|fagioli\s+mungo|"
        r"patat\w*|tapioca|mais|soba|grano\s+saraceno|saraceno)\b"), " "),
    # revisione interna #871 (A6): i formati nuovi di questa PR fatti con una farina NATURALMENTE senza
    # glutine dichiarata («fusilli di riso», «fusilli di mais», «udon di riso», «trofie di farina di ceci»)
    # non sono pasta di grano: si toglie il formato e decide la farina (stesso elenco di «farina di …» e
    # «pane di …», _FARINE_SENZA_GLUTINE). La voce resta «da verificare» come su master (_riconosciuto la
    # rifiuta prima di normalizzare). Fuori: «noodles di soia» (gli spaghetti di soia possono avere
    # farina di frumento: resta il Glutine prudente) e «fusilli senza glutine» (come «pasta/spaghetti senza
    # glutine» su master: Glutine certo prudente, decide l'etichetta).
    (_RE_FORMATI_NUOVI_SG := (r"\b(?:" + _FORMATI_NUOVI_PASTA + r")\s+(?:di\s+|d')(?:farina\s+(?:di\s+|d'))?"
                              + _SEMI_DI + r"(?=" + _FARINE_SENZA_GLUTINE + r")"), " "),
    # «paneer» (formaggio fresco indiano, di latte) contiene «pane»: era Glutine certo, senza Latte.
    # Revisione interna #871 (A1): la sostituzione vale SOLO per la parola «paneer» e non rende riconosciuta
    # la voce: il resto decide («naan al paneer»: «naan» resta da verificare, _riconosciuto) e il Glutine
    # certo che master dava resta finché il resto non è riconosciuto (_paneer_con_parola_ignota). Metterla
    # in _RE_FF_NON_RICONOSCE non basterebbe: «formaggio» dà Latte certo e un certo rende riconosciuta la voce.
    (_RE_PANEER_FF := r"\bpaneer\b", " formaggio "),
    # «acetosa/acetosella» (Rumex, Oxalis: erbe) contengono «aceto»
    (r"\bacetos(?:a|e|ella|elle)\b", " erba acidula "),
    # #831 secondo giro: tipo di ragù dal nome (vedi _POSSIBILI «ragù…»)
    (r"\brag(?:ù|u'|u)\s+(?:alla\s+|di\s+carne\s+alla\s+)?bolognese\b", " ragubolognese "),
    (r"\b(?:alla|salsa)\s+bolognese\b", " ragubolognese "),
    (r"\brag(?:ù|u'|u)\s+(?:alla\s+)?napoletan[oa]\b", " ragunapoletano "),
    (r"\brag(?:ù|u'|u)\s+(?:alla\s+)?genovese\b", " ragugenovese "),
    (r"\brag(?:u'|u)\b", " ragù "),
    # uova di pesce: Allegato II punto 3 = uova di volatili; le uova di pesce sono "pesce"
    # 27/12: anche «uovo» e «d'», più «muggine»; poi le specie già riconosciute (vedi _SPECIE_MARE)
    (_RE_UOVA_DI + r"(?:lompo|salmone|pesce|trota|storione|aringa|muggine)", " pesce "),
    (_RE_UOVA_DI + r"ricci", " echinoderma "),
    (_RE_UOVA_DI + r"(?=" + _SPECIE_MARE + r")", " "),
)
_RE_FF_NON_RICONOSCE = _RE_FF_NON_RICONOSCE | {_RE_NOODLES_NON_GRANO}
# verifica interna #871, giro 3 (N4): «latte vegetale» → «bevanda vegetale» toglie il Latte ma non dice di cosa è
# fatta la bevanda (soia, avena con glutine, mandorla): resta da verificare (su master era «senza glutine: sì»)
_RE_FF_NON_RICONOSCE = _RE_FF_NON_RICONOSCE | {r"\blatte\s+vegetale"}

_MOTIVO_ACETO = ("negli aceti di fermentazione sono ammessi solfiti aggiunti (E220-E228, Reg. CE 1333/2008, "
                 "cat. 12.3) e l'aceto di vino ne contiene: verificare l'etichetta")
# Motivo comune per i nomi generici o di marca (revisore 19/12 sera).
_MOTIVO_MARCA = "varia secondo marca/ricetta: verificare l'etichetta del prodotto usato"

_MOTIVO_RIPIENA = "pasta ripiena: la sfoglia è spesso all'uovo, altre volte solo farina e acqua: verificare la ricetta o l'etichetta"
_MOTIVO_RIPIENA_LATTE = "pasta ripiena: il ripieno contiene spesso formaggio (parmigiano, ricotta, pecorino): verificare la ricetta o l'etichetta"
_MOTIVO_FORNO_UOVA = "prodotto da forno: di solito contiene uova, ma esistono versioni senza: verificare la ricetta o l'etichetta"
_MOTIVO_FORNO_LATTE = "prodotto da forno: di solito contiene burro o latte, ma esistono versioni senza: verificare la ricetta o l'etichetta"
_MOTIVO_PORRIDGE = "il porridge si cuoce in acqua o nel latte: verificare la ricetta"
_MOTIVO_ARANCINI = "riso con ripieno e panatura che variano (formaggio, ragù, uova, pangrattato): verificare la ricetta"
_MOTIVO_SCAROLA = "la pizza di scarola napoletana ha di solito acciughe (con olive e capperi): verificare la ricetta"
_MOTIVO_GNOCCHI = "gli gnocchi di patate spesso contengono uovo, altri solo patate e farina: verificare la ricetta o l'etichetta"
_MOTIVO_GNOCCHI_ROMANA = "gli gnocchi alla romana si fanno di solito con semolino cotto nel latte, burro e formaggio: verificare la ricetta"
# POSSIBILI: prodotti composti la cui composizione VARIA per marca o ricetta. L'allergene non
# viene affermato ma segnalato nel warning come "possibile, da verificare sull'etichetta".
# chiave → ((id, motivo), ...)
_POSSIBILI = {
    "tamari": ((1, "alcune tamari contengono frumento"),),
    "pesto": ((7, "il pesto classico contiene formaggio, ma esistono pesti senza latte: verificare"),
              (8, "molti pesti pronti contengono anacardi o noci")),
    # revisore 19/12 notte: composizione commerciale variabile → POSSIBILE, non certo.
    "orzata": ((8, "molti sciroppi d'orzata contengono mandorle, altri solo aromi: da confermare "
                   "sull'etichetta"),),
    "orgeat": ((8, "molti sciroppi d'orzata contengono mandorle, altri solo aromi: da confermare "
                   "sull'etichetta"),),
    "worcester": ((1, "alcune versioni contengono aceto di malto d'orzo: dipende dalla formulazione"),
                  (4, "la ricetta classica contiene acciughe: verificare l'etichetta")),
    "salsa di soia": ((1, "la maggior parte contiene frumento, alcune no: verificare l'etichetta"),),
    "shoyu": ((1, "la maggior parte contiene frumento, alcune no: verificare l'etichetta"),),
    "teriyaki": ((1, "si fa con salsa di soia, che spesso contiene frumento"),),
    # revisore 19/12 sera: il motivo deve dire composizione variabile + armelline.
    "amaretti": ((8, "composizione variabile: gli amaretti si fanno con mandorle, con armelline "
                     "(noccioli di albicocca, che non sono frutta a guscio) o con entrambe, quindi "
                     "le mandorle possono mancare: verificare l'etichetta"),),
    "surimi": ((1, "spesso amido di frumento"), (2, "a volte estratto di crostacei"),
               (3, "spesso albume d'uovo"), (6, "a volte proteine di soia")),
    "tempura": ((3, "molte pastelle tempura contengono uovo"),),
    "crema di nocciol": ((7, "molte creme alla nocciola contengono latte"),
                         (6, "spesso lecitina di soia")),
    "crema alla nocciol": ((7, "molte creme alla nocciola contengono latte"),
                           (6, "spesso lecitina di soia")),
    "giandu": ((7, "il gianduia al latte contiene latte"),),
    "cioccolat": ((7, "il cioccolato contiene spesso latte o tracce di latte"),
                  (6, "spesso lecitina di soia")),
    "amaretto": ((8, "il liquore varia per marca; il biscotto ha composizione variabile (mandorle, "
                     "armelline o entrambe): verificare l'etichetta"),
                 (3, "il biscotto contiene albume")),
    "maionese": ((10, "molte maionesi contengono senape"),),
    "salsa tartara": ((10, "a base di maionese, spesso con senape"),),
    "salsa rosa": ((10, "a base di maionese, spesso con senape"),),
    "aioli": ((3, "molte versioni sono a base di maionese"),),
    "aïoli": ((3, "molte versioni sono a base di maionese"),),
    "vov": ((12, "contiene vino Marsala"),),
    "zabaion": ((12, "di solito si fa con vino Marsala"),),
    "crema pastic": ((1, "si addensa con farina o con amido: dipende dalla ricetta"),),
    "chantilly": ((3, "all'italiana contiene crema pasticcera"),),
    "pasta sfoglia": ((7, "con burro (latte) o con margarina: dipende dalla ricetta"),),
    "cornett": ((3, "di solito contiene uova"), (7, "di solito contiene burro o latte")),
    "croissant": ((3, "di solito contiene uova"), (7, "di solito contiene burro o latte")),
    "mortadell": ((8, "alcune mortadelle contengono pistacchi"),),
    "soffritt": ((9, "il soffritto classico contiene sedano"),),
    "bloody mary": ((4, "la salsa Worcestershire contiene acciughe"),
                    (9, "spesso sale al sedano o gambo di sedano")),
    # «frutti di mare»: regola della #824, NON spostata in _GENERICI (26/12): vale su tutto il testo,
    # nome del piatto compreso, anche con elenco chiuso o specie negli ingredienti. Spostarla
    # renderebbe meno severa «Orata all'acqua pazza con frutti di mare» (orata, vongole, cozze):
    # decisione lasciata al revisore
    "frutti di mare": ((2, "il misto può contenere crostacei"),),
    "candit": ((12, "la frutta candita è spesso trattata con solfiti"),),
    # PR allergeni-procedimento (verifica frontend 27/12, FE-01): «aceto» senza indicazione (o di mele, di
    # riso, di malto…) non dava nulla, «aceto di vino» e «aceto balsamico» Solfiti certi (restano certi,
    # _MAPPA). Fonte: Reg. CE 1333/2008, All. II parte E, cat. 12.3 «aceti», come modificato dal Reg. UE
    # 2016/263: solfiti E220-E228 ammessi «solo in aceto di fermentazione». Quindi POSSIBILI.
    "aceto": ((12, _MOTIVO_ACETO),),
    "vinegar": ((12, _MOTIVO_ACETO),),
    "vinagre": ((12, _MOTIVO_ACETO),),
    # 23/12 (#831), vedi _RE_FALSE_FRIEND. Solfiti = Allegato II punto 12 (oltre 10 mg/kg o
    # 10 mg/l di SO2 totale). Anidride solforosa e solfiti sono gli additivi E220-E228 (Reg. CE
    # 1333/2008), ammessi tra l'altro nella frutta secca/disidratata.
    "ciliegie conservate": ((12, "prodotto composto: le ciliegie da cocktail (al maraschino) e il loro "
                                 "sciroppo sono di solito conservati con anidride solforosa o solfiti "
                                 "(E220-E228): verificare l'etichetta"),),
    "frutta disidratata": ((12, "la frutta disidratata è spesso trattata con anidride solforosa o "
                                "solfiti (E220-E228): verificare l'etichetta"),),
    # revisore 19/12 sera: «la classificazione deve essere riferita a una ricetta o a un prodotto
    # identificabile, non al nome generico». Dal solo nome non si sa quale prodotto è stato usato.
    "frangelico": ((8, "liquore alla nocciola: " + _MOTIVO_MARCA),),
    "torron": ((8, "di solito mandorle, nocciole o pistacchi: " + _MOTIVO_MARCA),
               (3, "di solito contiene albume, ma non tutti i torroni: " + _MOTIVO_MARCA),
               (5, "esistono torroni di arachidi: " + _MOTIVO_MARCA)),
    "nutella": ((8, "crema alla nocciola: " + _MOTIVO_MARCA),
                (7, "di solito contiene latte, ma esistono versioni senza: " + _MOTIVO_MARCA),
                (6, "spesso lecitina di soia: " + _MOTIVO_MARCA)),
    # ── 23/12: dai 30 ingredienti non riconosciuti più frequenti (misura del Planner) e dalla
    # correzione di «pasta di curry». Prodotti composti o preparazioni: allergeni POSSIBILI della
    # composizione tipica, dichiarata nel motivo; mai certi. Definizione degli allergeni:
    # Reg. UE 1169/2011, Allegato II.
    # brodo (di carne, di pollo, vegetale): gli «odori» del brodo sono carota, cipolla e sedano
    # (composizione tipica). Brodo «pronto», dado o granulare restano prodotti composti da
    # etichetta (_RE_COMPOSTO).
    "brodo": ((9, "composizione tipica: il brodo si fa con carota, cipolla e sedano; verificare la "
                  "ricetta o l'etichetta"),),
    # RAGÙ (#831, revisore 23/12 secondo giro: «ricetta tipica ≠ ricetta effettiva»; niente latte
    # della bolognese trasferito agli altri ragù). Il tipo si riconosce dal nome (_RE_FALSE_FRIEND
    # lo riscrive in una chiave sola: «ragubolognese», «ragunapoletano», «ragugenovese»).
    # - alla bolognese: ricetta depositata (Accademia Italiana della Cucina, Camera di Commercio di
    #   Bologna, 17/10/1982, aggiornata il 20/04/2023): costa di sedano, vino rosso o bianco, latte
    #   intero FACOLTATIVO → Sedano, Solfiti, Latte possibili;
    # - napoletano: composizione tipica carne, pomodoro, cipolla, vino rosso; niente latte né sedano
    #   obbligatori → Solfiti possibili;
    # - genovese: composizione tipica cipolle, carne, carota, sedano, vino bianco; niente latte →
    #   Sedano e Solfiti possibili;
    # - ragù senza specificazione: Sedano e Solfiti possibili (presenti in bolognese e genovese, il
    #   vino anche nel napoletano); il latte NO.
    "ragubolognese": ((9, "ragù alla bolognese, ricetta depositata: contiene sedano; verificare la "
                          "ricetta effettiva"),
                      (12, "ragù alla bolognese, ricetta depositata: si sfuma con vino; verificare la "
                           "ricetta effettiva"),
                      (7, "nella ricetta bolognese depositata il latte è facoltativo: verificare la "
                          "ricetta")),
    "ragunapoletano": ((12, "composizione tipica del ragù napoletano: si cuoce con vino rosso; "
                            "verificare la ricetta effettiva"),),
    "ragugenovese": ((9, "composizione tipica della genovese: carota e sedano con le cipolle; "
                         "verificare la ricetta effettiva"),
                     (12, "composizione tipica della genovese: si sfuma con vino bianco; verificare "
                          "la ricetta effettiva")),
    "ragù": ((9, "ragù senza specificazione: molti ragù (bolognese, genovese) contengono sedano; "
                 "verificare la ricetta effettiva"),
             (12, "ragù senza specificazione: di solito si sfuma con vino; verificare la ricetta "
                  "effettiva")),
    # caramello: di solo zucchero non ha allergeni; «mou», salato o in salsa ha panna o burro.
    # («caramellato/caramellizzato» non contiene la chiave e non è toccato.)
    "caramello": ((7, "il caramello di solo zucchero non ha allergeni; quello mou, salato o in salsa "
                      "contiene panna o burro: verificare la ricetta"),),
    # gochujang: pasta fermentata coreana; composizione tipica: peperoncino, riso glutinoso, soia
    # fermentata (meju), sale, spesso orzo o frumento. Prodotto composto: verificare l'etichetta.
    "gochujang": ((6, "prodotto composto: la composizione tipica comprende soia fermentata; "
                      "verificare l'etichetta"),
                  (1, "prodotto composto: molte versioni contengono frumento o orzo; verificare "
                      "l'etichetta")),
    # tonnarelli: formato romano, spesso all'uovo (il glutine è certo, vedi _MAPPA 1)
    # anomalie su master (revisione interna #867): pasta ripiena senza Uova; gnocchi vegani
    "tortell": ((3, _MOTIVO_RIPIENA), (7, _MOTIVO_RIPIENA_LATTE)),
    "cappellett": ((3, _MOTIVO_RIPIENA), (7, _MOTIVO_RIPIENA_LATTE)),
    "cappellacc": ((3, _MOTIVO_RIPIENA), (7, _MOTIVO_RIPIENA_LATTE)),
    "agnolott": ((3, _MOTIVO_RIPIENA), (7, _MOTIVO_RIPIENA_LATTE)),
    "anolin": ((3, _MOTIVO_RIPIENA), (7, _MOTIVO_RIPIENA_LATTE)),
    "raviol": ((3, _MOTIVO_RIPIENA), (7, _MOTIVO_RIPIENA_LATTE)),
    "mezzelun": ((3, _MOTIVO_RIPIENA), (7, _MOTIVO_RIPIENA_LATTE)),
    "casoncell": ((3, _MOTIVO_RIPIENA), (7, _MOTIVO_RIPIENA_LATTE)),
    "casunzie": ((3, _MOTIVO_RIPIENA), (7, _MOTIVO_RIPIENA_LATTE)),
    "pansot": ((3, _MOTIVO_RIPIENA), (7, _MOTIVO_RIPIENA_LATTE)),
    "culurgion": ((7, _MOTIVO_RIPIENA_LATTE),),
    "gnocc": ((3, _MOTIVO_GNOCCHI),),
    # prodotti da forno generici (verifica interna #867, giro 3): «biscotti», «torta» erano vegani
    "biscott": ((3, _MOTIVO_FORNO_UOVA), (7, _MOTIVO_FORNO_LATTE)),
    "torta": ((3, _MOTIVO_FORNO_UOVA), (7, _MOTIVO_FORNO_LATTE)),
    "ciambell": ((3, _MOTIVO_FORNO_UOVA), (7, _MOTIVO_FORNO_LATTE)),
    "cake": ((3, _MOTIVO_FORNO_UOVA), (7, _MOTIVO_FORNO_LATTE)),
    "muffin": ((3, _MOTIVO_FORNO_UOVA), (7, _MOTIVO_FORNO_LATTE)),
    "waffle": ((3, _MOTIVO_FORNO_UOVA), (7, _MOTIVO_FORNO_LATTE)),
    "crêpe": ((3, _MOTIVO_FORNO_UOVA), (7, _MOTIVO_FORNO_LATTE)),
    "crepe": ((3, _MOTIVO_FORNO_UOVA), (7, _MOTIVO_FORNO_LATTE)),
    "cookie": ((3, _MOTIVO_FORNO_UOVA), (7, _MOTIVO_FORNO_LATTE)),
    "shortbread": ((3, _MOTIVO_FORNO_UOVA), (7, _MOTIVO_FORNO_LATTE)),
    "frollin": ((3, _MOTIVO_FORNO_UOVA), (7, _MOTIVO_FORNO_LATTE)),
    "porridge": ((7, _MOTIVO_PORRIDGE),),
    # giro 4 (già su master)
    "tarallucc": ((3, _MOTIVO_FORNO_UOVA), (7, _MOTIVO_FORNO_LATTE)),
    "castagnol": ((3, _MOTIVO_FORNO_UOVA), (7, _MOTIVO_FORNO_LATTE)),
    "arancin": ((1, _MOTIVO_ARANCINI), (3, _MOTIVO_ARANCINI), (7, _MOTIVO_ARANCINI)),
    "supplì": ((1, _MOTIVO_ARANCINI), (3, _MOTIVO_ARANCINI), (7, _MOTIVO_ARANCINI)),
    "suppli ": ((1, _MOTIVO_ARANCINI), (3, _MOTIVO_ARANCINI), (7, _MOTIVO_ARANCINI)),
    "pizza di scarola": ((4, _MOTIVO_SCAROLA),),
    "gnocchi alla romana": ((7, _MOTIVO_GNOCCHI_ROMANA),),
    "tonnarell": ((3, "molti tonnarelli sono pasta all'uovo, altri solo semola e acqua: verificare "
                      "la ricetta o l'etichetta"),),
    # «pasta di curry» (il testo normalizzato la chiama «miscela curry», vedi _RE_PASTA_CURRY):
    # le paste di curry thai (rosso, verde, massaman) di solito contengono pasta di gamberetti e/o
    # salsa di pesce; molte miscele di curry contengono senape. Resta anche «prodotto composto»
    # nell'informazione insufficiente (_RE_COMPOSTO).
    "miscela curry": ((2, "prodotto composto: le paste di curry thai di solito contengono pasta di "
                          "gamberetti; verificare l'etichetta"),
                      (4, "prodotto composto: molte paste di curry contengono salsa di pesce; "
                          "verificare l'etichetta"),
                      (10, "prodotto composto: molte miscele di curry contengono senape; verificare "
                           "l'etichetta")),
}

# Nome leggibile della chiave nel warning (le chiavi sono radici: "cornett" → "cornetto").
_ETICHETTE = {
    "crema di nocciol": "crema di nocciole", "crema alla nocciol": "crema alla nocciola",
    "giandu": "gianduia", "cioccolat": "cioccolato", "zabaion": "zabaione",
    "crema pastic": "crema pasticcera", "cornett": "cornetto", "mortadell": "mortadella",
    "soffritt": "soffritto", "candit": "canditi", "worcester": "salsa Worcestershire",
    "torron": "torrone",
    "biscott": "biscotti", "ciambell": "ciambella", "frollin": "frollini",
    "tortell": "tortellini/tortelli", "cappellett": "cappelletti", "cappellacc": "cappellacci",
    "agnolott": "agnolotti", "anolin": "anolini", "raviol": "ravioli", "mezzelun": "mezzelune",
    "casoncell": "casoncelli", "casunzie": "casunziei", "pansot": "pansoti", "gnocc": "gnocchi",
    "culurgion": "culurgiones",
    "tonnarell": "tonnarelli", "miscela curry": "pasta di curry",
    "ciliegie conservate": "ciliegie al maraschino",
    "ragubolognese": "ragù alla bolognese", "ragunapoletano": "ragù napoletano",
    "ragugenovese": "ragù alla genovese",
}

# ── INGREDIENTI GENERICI O MISTI (ramo allergeni-misti-mare, difetto del giro in produzione 23/12:
# nel Planner rigoroso, escludendo i crostacei, restava «Brodetto all'anconetana» come verificato
# perché «pesce misto 1 kg» dava solo Pesce). Un nome generico o misto NON dimostra l'assenza degli
# allergeni che il misto può contenere: «non trovato» ≠ «verificato» (stesso principio della #831).
# Pesce resta CERTO dove la parola «pesce» c'è (regola di sempre); crostacei e molluschi (e il pesce
# dove non è nominato) diventano POSSIBILI. Nessun allergene certo nuovo, nessuno tolto, nessun
# ingrediente diventa «riconosciuto»: le regole aggiungono solo possibili (_generici).
# Dove si applicano:
# - in un INGREDIENTE: sempre, tranne quando tra parentesi c'è la composizione esplicita CHIUSA
#   (_composizione_esplicita, revisore 26/12): ogni voce riconosciuta dal motore come ingrediente
#   (con o senza allergeni, non solo i «senza allergeni»), nessuna voce a sua volta generica, e per
#   i misti di mare ogni voce è una specie di mare (dà Crostacei, Pesce o Molluschi). Allora decidono
#   le voci, e i loro allergeni restano applicati («pesce misto (gamberetti, calamari, alici)» →
#   Crostacei, Pesce e Molluschi CERTI). «es.», «ecc.», «circa», «e altro», «tra cui», «misto»,
#   «vari», «…» dentro la parentesi = elenco aperto, la regola vale;
# - nel NOME del piatto: famiglia «mare» solo se gli ingredienti non nominano nessuna specie di mare
#   (tolte le parole generiche: «pesce», «pesce misto», «frutti di mare»…): «Spaghetti allo scoglio»
#   con aglio e prezzemolo → possibili; con «cozze, vongole» decidono gli ingredienti (il nome non
#   prevale sulla composizione riconosciuta, revisore 23/12). Le altre famiglie dal nome solo se il
#   piatto non ha ingredienti.
_MOTIVO_MARE = {
    2: ("nome generico o misto di mare: non dice quali specie contiene e può comprendere crostacei; "
        "verificare la ricetta o il prodotto usato"),
    14: ("nome generico o misto di mare: non dice quali specie contiene e può comprendere molluschi; "
         "verificare la ricetta o il prodotto usato"),
    4: ("nome generico o misto di mare: non dice quali specie contiene e può comprendere pesce; "
        "verificare la ricetta o il prodotto usato"),
}
_MARE_CPM = tuple((i, _MOTIVO_MARE[i]) for i in (2, 4, 14))     # crostacei, pesce, molluschi
_MARE_CM = tuple((i, _MOTIVO_MARE[i]) for i in (2, 14))         # crostacei, molluschi
# (famiglia, regex sul testo normalizzato minuscolo, possibili). Il termine nel warning è il testo
# trovato. Regole a liste POSITIVE, a confini di parola («amarena», «Marsala», «maremmana» non sono
# «mare»; «pesca», «pesche» non sono «pesce»). Casi limite dichiarati (revisore 26/12, test in
# tests/test_allergeni_generici_misti.py):
# - «cicale di mare» (Squilla mantis, canocchia) = CROSTACEO certo (_MAPPA[2]), mai mollusco;
# - «ricci di mare» = ECHINODERMI (phylum Echinodermata): non sono crostacei (All. II, punto 2), né
#   pesci (punto 4), né molluschi (punto 14) del Reg. UE 1169/2011, e non sono tra i 14 allergeni.
#   Per il motore: nessuna famiglia di mare, né certa né possibile; l'ingrediente resta «non
#   riconosciuto / da verificare» come prima (riconoscerlo senza allergeni renderebbe meno severe
#   ricette della copia: decisione lasciata al revisore). Nessuna regola «di mare» li prende;
# - «acqua di mare» = acqua e sale: nessun avviso da misto mare (nessuna regola la prende);
# - «paella valenciana» (composizione tipica: riso, pollo, coniglio, fagiolini, garrofó; senza pesce
#   né frutti di mare. Composizione d'uso, senza fonte normativa qui) ≠ paella generica o «marinera»;
#   «riso per paella», «padella per paella» non sono la paella (_RE_NON_GENERICO).
_GENERICI = (
    # pesce misto, misto mare, mix di pesce
    ("mare", re.compile(r"\bpesc[ei]\s+mist[oi]\b|\bmist[oi]\s*(?:di\s+)?(?:mare|pesce|pesci)\b|"
                        r"\bmix\s+(?:di\s+)?(?:mare|pesce)\b"), _MARE_CPM),
    # pescato del giorno / locale / fresco (non «branzino appena pescato»: lì decide il branzino)
    ("mare", re.compile(r"^\s*pescato\b|\bil\s+pescato\b|\bpescato\s+(?:del|della|di|locale|fresco|misto)\b"),
     _MARE_CPM),
    # zuppa, brodo, fumetto, fondo, sugo, crema, vellutata di pesce o di mare; fumetto da solo (in
    # cucina = brodo di pesce)
    ("mare", re.compile(r"\b(?:zupp[ae]|brod[oi]|fumett[oi]|fond[oi]|sugh?[oi]|ragù|crem[ae]|vellutat[ae])"
                        r"\s+di\s+(?:pesce|pesci|mare)\b|"
                        r"\bfumett[oi]\b(?!\s+di\s+(?:carne|verdur\w*|funghi|pollo|manzo|vitello))"),
     _MARE_CPM),
    # zuppe di pesce col loro nome. «brodetto» non nel senso romano: «abbacchio/agnello AL brodetto»,
    # «brodetto pasquale» sono carne e uova
    ("mare", re.compile(r"(?<!\bal )\bbrodett[oi]\b(?!\s+(?:pasquale|di\s+carne|d'agnello|di\s+agnello|"
                        r"di\s+abbacchio))|\bcacciucc\w*|\bbouillabaisse\b|\bcioppino\b|\bcaldeirada\b|"
                        r"\bzarzuela\b"), _MARE_CPM),
    # paella (non la valenciana, di carne) e «a la marinera»
    ("mare", re.compile(r"\bpaella\b(?!\s+(?:alla\s+)?valencian[ao])|\bmarinera\b"), _MARE_CPM),
    # fritto misto senza specificazione (non piemontese/ascolano/di terra/di verdure), fritto o
    # frittura di mare/di pesce/di paranza
    ("mare", re.compile(r"\bfritt(?:o|i|ura|ure|urina)\s+mist[oaie]\b(?!\s+(?:alla\s+piemontese|piemontese|"
                        r"all'ascolana|ascolan\w*|di\s+terra|di\s+verdur\w*|vegetal\w*|di\s+carne|dolce))|"
                        r"\bfritt(?:o|i|ura|ure|urina)\s+(?:mist[oaie]\s+)?di\s+(?:mare|pesce|paranza)\b|"
                        r"\bparanza\b"), _MARE_CPM),
    # «… di mare» per piatti e preparazioni (insalata, antipasto, crudo, risotto, spaghetti…),
    # «allo scoglio», «alla pescatora», «seafood»
    ("mare", re.compile(r"\b(?:insalat|antipast|crud|carpacc|tartare|grigliat|tris|degustazion|risott|"
                        r"spaghett|linguin|paccher|tagliolin|scialatiell|fregol|pasta|piatt|plateau|"
                        r"tagliere|sapori)\w*\s+di\s+mare\b|\bscogli[oe]\b|\bpescator[ae]\b|\bseafood\b"),
     _MARE_CPM),
    # frutti di mare, fruits de mer, mariscos, bisque: molluschi e crostacei, non pesce («frutti di
    # mare» aveva già Molluschi certi e Crostacei possibili: invariato)
    ("mare", re.compile(r"\bfrutt[oi]\s+di\s+mare\b|\bfruits?\s+de\s+mer\b|\bmariscos?\b|\bbisque\b"),
     _MARE_CM),
    # frutta secca: le arachidi sono un allergene distinto (Allegato II, punto 5) e nei misti possono
    # esserci; «frutta secca» nell'uso comune indica anche la frutta essiccata (uvetta, albicocche e
    # fichi secchi), che l'app già considera con Solfiti certi quando è nominata
    ("frutta_secca", re.compile(r"\bfrutta\s+secca\b|\bfrutti\s+secchi\b|\bnoci\s+mist\w*|"
                                r"\bfrutta\s+a\s+guscio\s+mist\w*|\bmixed\s+nuts\b"),
     ((5, "nome generico: un misto di frutta secca può comprendere arachidi, allergene distinto dalla "
          "frutta a guscio; verificare la ricetta o l'etichetta"),
      (12, "nome generico: «frutta secca» indica anche la frutta essiccata (uvetta, albicocche o fichi "
           "secchi), che può essere trattata con solfiti; verificare la ricetta o l'etichetta"))),
    # cereali senza nome: possono essere frumento, orzo, avena, segale, farro (Allegato II, punto 1)
    ("cereali", re.compile(r"\bcereal[ie]\b(?!\s+senza\s+glutine)|\bmulticereal\w*"),
     ((1, "nome generico: i cereali possono comprendere frumento, orzo, avena, segale o farro; "
          "verificare la ricetta o l'etichetta"),)),
    # semi misti: il sesamo (Allegato II, punto 11) è tra i semi più usati nei misti
    ("semi", re.compile(r"\bsemi\s+mist\w*|\bmix\s+(?:di\s+)?semi\b|\bsemi\s+assortit\w*"),
     ((11, "nome generico: un misto di semi può comprendere sesamo; verificare la ricetta o "
           "l'etichetta"),)),
)
# parole generiche di mare (per decidere se gli ingredienti nominano una specie): le regole «mare»
# sopra più «pesce/pesci» da soli (non «pesce spada», «pesce persico»…: sono specie)
_RE_MARE_GENERICO = re.compile(
    "|".join(rx.pattern for fam, rx, _v in _GENERICI if fam == "mare")
    + r"|\bpesc[ei]\b(?!\s+(?:spada|persico|san\s+pietro|gatto|sciabola|serra|balestra|pilota|prete|lupo))")
# PARENTESI (verifica interna #871, A2, SEC): era la regex «\(([^)]*)\)», che da master scandisce fino in fondo
# per ogni «(» senza «)» dopo: costo quadratico (99.000 «(» in un ingrediente = 92 s su /v1/allergeni/deduci,
# rotta senza autenticazione; 20.000 dal procedimento = 3,7 s). Ora una scansione lineare con lo STESSO
# risultato della regex: da sinistra, ogni «(» con la prima «)» che la segue; se dopo una «(» non c'è nessuna
# «)», non ce n'è neanche dopo le «(» successive e la scansione finisce.
def _parentesi(testo):
    """[(inizio, fine, contenuto)] dei gruppi «(…)», come la regex di prima con re.finditer, ma lineare."""
    out, i = [], 0
    while True:
        a = testo.find("(", i)
        if a < 0:
            break
        b = testo.find(")", a + 1)
        if b < 0:
            break
        out.append((a, b + 1, testo[a + 1:b]))
        i = b + 1
    return out


def _gruppi_parentesi(testo):
    """I contenuti delle parentesi (come _RE_PARENTESI.findall di prima)."""
    return [g for _a, _b, g in _parentesi(testo)]


def _sostituisci_parentesi(testo, funzione):
    """Ogni gruppo «(…)» sostituito da funzione(contenuto, gruppo intero) (come _RE_PARENTESI.sub di prima)."""
    pezzi, i = [], 0
    for a, b, g in _parentesi(testo):
        pezzi.append(testo[i:a])
        pezzi.append(funzione(g, testo[a:b]))
        i = b
    pezzi.append(testo[i:])
    return "".join(pezzi)


# separatori delle voci tra parentesi. A2 (#871): «\s+(?:e|o…)\s+» provava da OGNI spazio di una fila e
# scandiva la fila fino in fondo: 100.000 spazi in una parentesi = 100 s (da master). Con (?<!\s) la prova parte
# solo dal primo spazio della fila: stesse divisioni (se fallisce dal primo spazio fallisce anche dai seguenti),
# costo lineare.
_RE_VOCI_PARENTESI = re.compile(r",|;|/|(?<!\s)\s+(?:e|o|oppure|ed)\s+")
# A2 (#871): un elenco tra parentesi con più di _MAX_VOCI_PARENTESI voci (in tutte le parentesi della voce) non
# chiude il misto: resta aperto e i possibili del nome generico restano (prudente). Ogni voce costa un
# riconoscimento completo: senza tetto, 10.000 voci in un ingrediente o in una frase del procedimento costavano
# secondi. Tra i 1641 ingredienti di produzione il nome più lungo ha 62 caratteri: 30 voci non si raggiungono.
_MAX_VOCI_PARENTESI = 30
# elenco tra parentesi APERTO: non è la composizione
# revisore 26/12: «misto/vari» dentro la parentesi, «tra cui», «incluso», «soprattutto», i puntini
# = elenco APERTO (le voci sono esempi, non la composizione)
_RE_ELENCO_APERTO = re.compile(r"\b(?:es|ad\s+es|esempio|esempi|p\s*es|tipo|come|simil\w*|scelta|ecc|"
                               r"eccetera|etc|vari\w*|mist\w*|assortit\w*|altr[oiae]|qualsiasi|qualunque|"
                               r"stagione|disponibil\w*|mercato|giorno|piacere|secondo|circa|qb|q|"
                               r"tra\s+cui|fra\s+cui|inclus\w*|compres\w*|soprattutto|principalmente|"
                               r"prevalentemente|anche|più|cos[iì]\s+via)\b|…|\.\.")
# preparazioni o attrezzi che nominano un piatto generico senza esserlo: si tolgono prima delle
# regole («riso per paella» è riso bomba, non una paella)
_RE_NON_GENERICO = re.compile(r"\b(?:riso|padell\w*|pentol\w*|tegam\w*|paellera)\s+(?:per|da)\s+"
                              r"(?:la\s+)?paella\b")


# AMBIGUI (revisore 19/12 notte): termini che in italiano possono voler dire allergeni DIVERSI.
# Nessun allergene viene affermato: tutti vanno tra i possibili, chiedendo di specificare.
_MOTIVO_NOCCIOLINE = "termine ambiguo: specificare arachidi o frutta a guscio"
_AMBIGUI = (
    (r"\bnocciolin[ae]\b(?!\s+americ)", "noccioline",
     ((5, _MOTIVO_NOCCIOLINE), (8, _MOTIVO_NOCCIOLINE))),
)

# ALLERGENI IMPLICITI dal nome del piatto (un professionista li dà per scontati, il menu deve dirli)
_PIATTI_GLUTINE = ("pizza", "margherita", "marinara", "focaccia", "pane", "pasta", "carbonara",
                   "amatriciana", "gricia", "cacio e pepe", "lasagn", "gnocchi", "tortellin",
                   "ravioli", "spaghetti", "bucatini", "penne", "risott", "arancin", "brioche",
                   "cornetto", "crostata", "torta", "biscott", "babà", "sfogliatell", "cannol")
_PIATTI_UOVA = ("carbonara", "tiramisù", "tiramisu", "zabaion", "maionese", "meringa", "pasta all'uovo",
                "tagliatell", "fettuccin", "crema pasticc", "pan di spagna")
_PIATTI_LATTE = ("carbonara", "margherita", "parmigiana", "besciamell", "tiramisù", "tiramisu",
                 "gelato", "panna", "burro", "formagg", "mozzarell", "ricotta", "amatrician",
                 "gricia", "cacio e pepe")

# INFORMAZIONE INSUFFICIENTE (revisore 19/12 notte: «non deve essere generato un falso senso di
# sicurezza quando manca l'etichetta del prodotto»). Un ingrediente senza allergeni trovati è
# "riconosciuto" solo se il suo nome principale (la PRIMA parola significativa: in italiano viene
# prima, "pomodori San Marzano", "olio extravergine") è un ingrediente semplice noto, senza
# allergeni dell'Allegato II. Tutto il resto è "informazione insufficiente", non "nessun allergene".
_NOTI_SENZA_ALLERGENI = (
    # ortaggi, erbe, legumi, cereali senza glutine
    "pomodor", "passata", "pelati", "concentrato di pomodoro", "basilic", "prezzemol", "origano",
    "rosmarin", "salvia", "timo", "menta", "alloro", "maggiorana", "erba cipollina",
    "erbe aromatiche", "aneto", "coriandol", "dragoncello", "cipoll", "aglio", "scalogn", "porr",
    "carot", "patat", "zucchin", "zucca", "melanzan", "peperon", "insalat", "lattug", "rucola",
    # verifica interna #871, giro 3 (N5): forme di produzione che prima passavano solo come prefisso di un'altra
    # radice («pomodorini» da «pomodor» + «ini»); ognuna è lo stesso ortaggio o frutto, in forma piccola o
    # novella (le altre forme, come «patatine», «limoncello», «risoni», restano da verificare)
    "pomodorin", "cipollott", "cipollin", "fagiolin", "finocchiett", "cavolfior", "datterin", "ciliegin",
    "fragolina", "fragoline",
    "spinac", "bietol", "cavol", "verza", "broccol", "cime di rapa", "friariell", "carciof",
    "asparag", "fagiol", "lenticch", "ceci", "pisell", "fave", "funghi", "fungo", "porcin",
    "champignon", "tartufo", "finocch", "ravanell", "radicch", "cetriol", "olive", "oliva",
    "capperi", "mais", "polenta", "riso", "quinoa", "amaranto", "miglio", "semi di girasole",
    "semi di lino", "semi di papavero", "semi di zucca", "semi di chia",
    "pinol", "castagn", "marron",   # NON frutta a guscio per l'Allegato II, punto 8
    # frutta
    "limon", "aranc", "lime", "pompelm", "mandarin", "bergamott", "cedro", "mela", "mele", "pera",
    "pere", "banan", "fragol", "lampon", "mirtill", "more", "ciliegi", "pesca", "pesche",
    "albicocc", "prugn", "fico", "fichi", "uva", "kiwi", "ananas", "mango", "papaya",
    "passion fruit", "maracuj", "frutto della passione", "cocco", "avocado", "melon", "anguria",
    "cocomer", "frutti di bosco", "frutto", "datter", "litchi", "cachi", "kaki",
    # carni semplici
    "carne", "manzo", "vitell", "maiale", "suino", "pollo", "tacchin", "agnell", "coniglio",
    "cervo",            # giro 3 (prezzo di N1): carne di cervo, già in _CARNE delle diete
    "anatra", "guancial", "pancett", "lardo", "speck", "bresaol", "prosciutto crudo",
    # spezie e basi
    "sale", "pepe", "peperoncin", "cannella", "vaniglia", "chiodi di garofano", "zafferan",
    "curcuma", "zenzer", "cumino", "paprika", "cardamomo", "anice", "ginepro", "pimento",
    "zuccher", "zollett", "miele", "acqua", "ghiaccio", "olio", "aceto", "lievito", "bicarbonato",
    "cremor tartaro", "agar", "gelatina", "amido di mais", "fecola", "tapioca", "cacao", "caff",
    "espresso", "tè", "the", "tea", "tisana", "camomilla", "sciroppo di zucchero", "sciroppo di glucosio", "acero",
    "melassa", "glucosio", "destrosio",
    # bevande semplici e distillati (esenti: Allegato II punto 1 d)
    "tonica", "soda", "seltz", "cola", "ginger", "succo", "spremuta", "purea", "rum", "gin",
    "vodka", "tequila", "mezcal", "whisky", "whiskey", "irish whiskey", "rye whiskey", "bourbon", "scotch", "cognac", "brandy",
    "grappa", "pisco", "cachaca", "cachaça", "calvados", "armagnac", "aguardiente", "assenzio",
)

# RICONOSCIUTI IL 23/12 SENZA ALLERGENI (dai 30 ingredienti non riconosciuti più frequenti nella
# misura del Planner). Ogni voce: (radice, esito, fonte del ragionamento). Le radici si aggiungono a
# _NOTI_SENZA_ALLERGENI (stesso confronto: il nome, saltate le quantità, COMINCIA con la radice).
# Allergeni = i 14 del Reg. UE 1169/2011, Allegato II. Solo ingredienti SEMPLICI: i liquori e i
# bitter sono prodotti composti e stanno in _COMPOSTI_DA_VERIFICARE (revisore 23/12, secondo giro).
_FONTE_ALL_II = "Reg. UE 1169/2011, Allegato II: nessuno dei 14 allergeni"
_RICONOSCIUTI_SENZA_ALLERGENI = (
    ("luppol", "nessuno", "luppolo (Humulus lupulus): pianta, non è un cereale né un allergene; "
                          + _FONTE_ALL_II),
    ("saccarosio", "nessuno", "zucchero comune; " + _FONTE_ALL_II),
    ("sciroppo semplice", "nessuno", "zucchero sciolto in acqua (definizione di bar); " + _FONTE_ALL_II),
    ("sciroppo di miele", "nessuno", "miele sciolto in acqua; il miele non è nell'Allegato II"),
    ("barbabietol", "nessuno", "ortaggio; " + _FONTE_ALL_II),
    ("noodles di riso", "nessuno", "composizione tipica: farina di riso e acqua (a volte amido di "
                                   "tapioca o mais); " + _FONTE_ALL_II + ". «noodles» da solo resta "
                                   "da verificare (spesso frumento)"),
)
_NOTI_SENZA_ALLERGENI = _NOTI_SENZA_ALLERGENI + tuple(r for r, _e, _f in _RICONOSCIUTI_SENZA_ALLERGENI)

# TAGLI DI CARNE (difetti noti 23/12: «cosce di pollo», «spalla d'agnello», «grasso d'anatra»
# non riconosciuti). «taglio + di/d' + X»: si toglie il taglio e decide X. Il taglio NON aggiunge e
# NON toglie allergeni: «petto di pollo» vale quanto «pollo», «filetto di salmone» resta Pesce
# (lì decide già la mappa), «coscia di zorbaflex» resta da verificare.
_TAGLI = frozenset((
    "coscia", "cosce", "cosciotto", "cosciotti", "sovracoscia", "sovracosce", "fuso", "fusi",
    "petto", "petti", "ala", "ali", "alette", "spalla", "spalle", "bistecca", "bistecche",
    "filetto", "filetti", "lombo", "lombata", "lonza", "costata", "costate", "costine",
    "costolette", "carré", "fesa", "girello", "guancia", "guance", "stinco", "stinchi", "polpa",
    "pancia", "fegato", "fegatini", "grasso", "macinato", "tagliata", "scamone",
))
# («carne» NON è un taglio qui: «carne …» era già riconosciuta da _NOTI_SENZA_ALLERGENI e resta
# com'era; «fettine» è tra le parole di quantità in testa, _PAROLE_DA_SALTARE.)
_PREPOSIZIONI_TAGLIO = frozenset(("di", "d", "del", "della", "dello", "dell"))
# parole di quantità/unità che non sono il nome dell'ingrediente ("200 g di riso", "foglie di menta")
_PAROLE_DA_SALTARE = frozenset((
    "g", "gr", "grammi", "kg", "mg", "ml", "cl", "dl", "l", "lt", "litro", "litri", "oz", "q", "b",
    "qb", "cucchiaio", "cucchiai", "cucchiaino", "cucchiaini", "pizzico", "pizzichi", "presa",
    "foglia", "foglie", "spicchio", "spicchi", "rametto", "rametti", "ciuffo", "fetta", "fette",
    "fettina", "fettine", "baccello", "baccelli", "bacca", "bacche", "dell", "tazza", "tazzina", "bicchiere", "goccio", "goccia", "gocce", "dash", "spruzzo",
    "scorza", "scorze", "buccia", "pezzo", "pezzi", "mezzo", "mezza", "un", "una", "uno", "di",
    "del", "della", "dello", "dei", "degli", "delle", "d", "il", "lo", "la", "i", "gli", "le", "e",
))
# prodotti COMPOSTI di cui contano gli ingredienti in etichetta (anche se qualcosa si trova)
_RE_COMPOSTO = re.compile(
    r"\b(?:preparat[oi]|mix|miscela|base\s+(?:per|pronta)|dad[oi]|granulare|insaporitor\w*|"
    r"aroma|aromi|topping|pront[oaie]|glassa|ripieno|farci\w*|semilavorat\w*|industrial\w*|"
    r"confezionat\w*|spezie\s+miste|curry)\b")
# 23/12: «stabilizzante» nomina una CLASSE FUNZIONALE di additivi (Reg. CE 1333/2008, Allegato I),
# non una sostanza: dal nome non si ricava la composizione, serve l'etichetta. Vale solo come NOME
# dell'ingrediente (prima parola dopo le quantità): «Senape (opzionale, stabilizzante)» è senape.
_TESTE_COMPOSTO = ("stabilizzant", "maraschino")

# LIQUORI E BITTER = PRODOTTI COMPOSTI DA VERIFICARE (#831, revisore 23/12, secondo giro: «non ho
# trovato allergeni» ≠ «ho verificato che non ne contiene»). Senza la composizione documentata del
# prodotto effettivamente usato restano «informazione insufficiente / prodotto composto», senza
# allergeni possibili inventati. Fonte della categoria: Reg. UE 2019/787, Allegato I (cat. 33
# liquore: alcol + zuccheri + aromi/prodotti agricoli/alimenti QUALSIASI aggiunti; cat. 34
# «crème de»; cat. 37 Maraschino; cat. 30 bitter): la definizione non esclude ingredienti
# allergenici, quindi conta l'etichetta. Campari, Aperol e «bitter»: prima Solfiti CERTI dal solo
# nome commerciale, senza fonte sulla composizione; ora da verificare come gli altri.
# (radice, cosa è, perché da verificare). «maraschino» vale solo come NOME dell'ingrediente
# (_TESTE_COMPOSTO): «ciliegie al maraschino» è un'altra cosa (Solfiti possibili).
_COMPOSTI_DA_VERIFICARE = (
    ("triple sec", "liquore all'arancia, cat. 33", "composizione secondo marca"),
    ("cointreau", "triple sec di marca, cat. 33", "composizione del produttore non documentata qui"),
    ("crème de cassis", "cat. 34 «crème de»", "composizione secondo marca"),
    ("creme de cassis", "come sopra, senza accento", "composizione secondo marca"),
    ("maraschino", "cat. 37 Maraschino (solo come nome dell'ingrediente)", "composizione secondo marca"),
    ("apricot brandy", "liquore all'albicocca, cat. 33", "composizione secondo marca"),
    ("liquore", "ogni liquore, cat. 33 (es. «liquore al caffè»)", "composizione secondo marca"),
    ("angostura", "bitter aromatico di marca (anche «angostura bitters»)",
     "composizione del produttore non documentata qui"),
    ("bitter", "bitter generico, cat. 30 (anche «bitter campari», «Peychaud's bitters»)",
     "composizione secondo marca; prima Solfiti certi senza fonte"),
    ("campari", "bitter di marca", "prima Solfiti certi dal solo nome, senza fonte"),
    ("aperol", "aperitivo di marca", "prima Solfiti certi dal solo nome, senza fonte"),
    # PR allergeni-procedimento (verifica frontend 27/12, FE-02): amari e fernet. «amaro/amari» solo come
    # NOME dell'ingrediente (_RE_TESTA_AMARO): «cacao amaro», «mandorle amare» sono altro.
    ("fernet", "amaro di marca, cat. 33", "composizione del produttore non documentata qui"),
    ("amaro", "amaro, cat. 33 (solo come nome dell'ingrediente: «amaro del Capo», «Amaro»)",
     "composizione secondo marca"),
)
_RE_TESTA_AMARO = re.compile(r"amar[oi]\b")
_RE_COMPOSTO_LIQUORI = re.compile(
    r"\b(?:triple\s+sec|cointreau|cr[eè]me\s+de\s+cassis|apricot\s+brandy|liquor[ei]|angostura|"
    r"bitters?|campari|aperol|fernet)\b")
_MOTIVO_SCONOSCIUTO = "ingrediente non riconosciuto: verificare composizione ed etichetta"
_MOTIVO_COMPOSTO = ("prodotto composto: gli allergeni dipendono dall'etichetta del produttore, "
                    "da verificare")
_MOTIVO_SOLO_NOME = ("solo il nome del piatto, senza ingredienti: la ricetta reale può contenere "
                     "altri allergeni")
# verifica interna #871, giro 3 (N4, N6, A2 bassa)
_MOTIVO_LAVORAZIONE = ("lavorazione che di solito aggiunge ingredienti (panatura, pastella, frittura, gratinatura, "
                       "marinatura, glassatura, mantecatura, spezie): verificare cosa è stato aggiunto")
_MOTIVO_TROPPE_VOCI = ("elenco tra parentesi troppo lungo (oltre 30 voci): non letto come composizione dichiarata, "
                       "verificare a mano")
# Revisione #871 (CI 27/12): un nome di ingrediente si legge al più per _MAX_CARATTERI_INGREDIENTE caratteri.
# Su una macchina lenta (runner di GitHub) un ingrediente ostile da 100.000 caratteri costava 2-4 s su una rotta
# pubblica. Il limite resta largo perché una composizione dichiarata da etichetta può superare i 500 caratteri. Oltre il limite si legge l'inizio e la voce va
# in «informazione insufficiente» (quindi nessun bollino dieta «sì»): mai una perdita silenziosa.
_MAX_CARATTERI_INGREDIENTE = 2000
_MOTIVO_INGREDIENTE_LUNGO = ("nome dell'ingrediente troppo lungo (oltre 2000 caratteri): letto solo l'inizio, "
                             "verificare a mano")
# «lievito per dolci/torte/biscotti…» è il lievito chimico (agenti lievitanti e un amido, che secondo marca può essere
# di frumento): un prodotto composto diverso dal lievito, che la regola «per …» (uso, non composizione) spiegava solo
# in apparenza. «lievito per focaccia/pizza/pane» resta il lievito di birra (decisione D3 della revisione #867),
# «lievito per birra/spumante» un ceppo di lievito.
_RE_LIEVITO_PER = re.compile(
    r"\blievit[oi]\b(?:\s+(?:istantane[oi]|chimic[oi]|in\s+polvere))?\s+(?:per|da)\s+(?:i\s+|il\s+|la\s+|le\s+)?"
    r"(?:dolc|tort|biscott|pasticc|plum|cake|muffin|salat)")
# #831, quinto commit: vedi _pane_senza_glutine
_MOTIVO_PANE_SG = ("pane di farina senza glutine: in commercio è spesso misto con farina di "
                   "frumento; verificare la ricetta o l'etichetta")
# sostituzioni dei falsi amici che NON bastano a dire "ingrediente riconosciuto"
_FF_NON_RICONOSCE = frozenset(("nuov",))


# ── MOTIVI E AVVERTENZE IN INGLESE E SPAGNOLO (revisore 19/12, terzo giro) ──
# «Il disclaimer generale tradotto non basta se il motivo specifico rimane in italiano.»
# I dati restano in italiano (sopra); qui la traduzione di ogni motivo. Un test controlla che
# ogni motivo di _POSSIBILI/_AMBIGUI/_MOTIVO_* abbia la sua traduzione: aggiungendo un motivo
# va aggiunta anche qui. Le parole citate tra «» (il termine dell'ingrediente) restano come
# le ha scritte il ristoratore.
_MOTIVO_MARCA_TR = {
    "en": "varies by brand/recipe: check the label of the product used",
    "es": "varía según el fabricante o la elaboración: comprobar la etiqueta del producto "
          "utilizado",
}
_MOTIVI_TR = {
    _MOTIVO_ACETO:
        ("added sulphites (E220-E228, Reg. EC 1333/2008, cat. 12.3) are allowed in fermentation vinegars and "
         "wine vinegar contains them: check the label",
         "en los vinagres de fermentación se admiten sulfitos añadidos (E220-E228, Reg. CE 1333/2008, "
         "cat. 12.3) y el vinagre de vino los lleva: comprobar la etiqueta"),
    _MOTIVO_RIPIENA:
        ("filled pasta: the dough is often made with egg, other times only flour and water: check the "
         "recipe or the label",
         "pasta rellena: la masa suele llevar huevo, otras veces solo harina y agua: comprobar la "
         "elaboración o la etiqueta"),
    _MOTIVO_RIPIENA_LATTE:
        ("filled pasta: the filling often contains cheese (parmesan, ricotta, pecorino): check the "
         "recipe or the label",
         "pasta rellena: el relleno suele llevar queso (parmesano, ricotta, pecorino): comprobar la "
         "elaboración o la etiqueta"),
    _MOTIVO_FORNO_UOVA:
        ("baked good: usually contains eggs, but egg-free versions exist: check the recipe or the label",
         "producto de horno: suele llevar huevo, pero hay versiones sin: comprobar la elaboración o la "
         "etiqueta"),
    _MOTIVO_FORNO_LATTE:
        ("baked good: usually contains butter or milk, but versions without exist: check the recipe or "
         "the label",
         "producto de horno: suele llevar mantequilla o leche, pero hay versiones sin: comprobar la "
         "elaboración o la etiqueta"),
    _MOTIVO_ARANCINI:
        ("rice with a filling and coating that vary (cheese, meat sauce, egg, breadcrumbs): check the recipe",
         "arroz con relleno y rebozado que varían (queso, ragú, huevo, pan rallado): comprobar la "
         "elaboración"),
    _MOTIVO_SCAROLA:
        ("Neapolitan escarole pizza usually contains anchovies (with olives and capers): check the recipe",
         "la pizza de escarola napolitana suele llevar anchoas (con aceitunas y alcaparras): comprobar la "
         "elaboración"),
    _MOTIVO_PORRIDGE:
        ("porridge is cooked in water or in milk: check the recipe",
         "el porridge se cuece en agua o en leche: comprobar la elaboración"),
    _MOTIVO_GNOCCHI:
        ("potato gnocchi often contain egg, others only potato and flour: check the recipe or the label",
         "los ñoquis de patata suelen llevar huevo, otros solo patata y harina: comprobar la elaboración "
         "o la etiqueta"),
    _MOTIVO_GNOCCHI_ROMANA:
        ("gnocchi alla romana are usually made with semolina cooked in milk, butter and cheese: check "
         "the recipe",
         "los ñoquis a la romana suelen hacerse con sémola cocida en leche, mantequilla y queso: "
         "comprobar la elaboración"),
    "alcune tamari contengono frumento":
        ("some tamari contain wheat", "algunas salsas tamari contienen trigo"),
    "il pesto classico contiene formaggio, ma esistono pesti senza latte: verificare":
        ("classic pesto contains cheese, but there are dairy-free pestos: check",
         "el pesto clásico lleva queso, pero existen pestos sin leche: comprobar"),
    "molti pesti pronti contengono anacardi o noci":
        ("many ready-made pestos contain cashews or walnuts",
         "muchos pestos preparados contienen anacardos o nueces"),
    "molti sciroppi d'orzata contengono mandorle, altri solo aromi: da confermare sull'etichetta":
        ("many orgeat syrups contain almonds, others only flavourings: confirm on the label",
         "muchos siropes de orgeat contienen almendras, otros solo aromas: confirmar en la "
         "etiqueta del producto"),
    "alcune versioni contengono aceto di malto d'orzo: dipende dalla formulazione":
        ("some versions contain barley malt vinegar: it depends on the formulation",
         "algunas versiones llevan vinagre de malta de cebada: depende de la formulación"),
    "la ricetta classica contiene acciughe: verificare l'etichetta":
        ("the classic recipe contains anchovies: check the label",
         "la receta clásica lleva anchoas: comprobar la etiqueta del producto"),
    "la maggior parte contiene frumento, alcune no: verificare l'etichetta":
        ("most contain wheat, some do not: check the label",
         "la mayoría lleva trigo, algunas no: comprobar la etiqueta del producto"),
    "si fa con salsa di soia, che spesso contiene frumento":
        ("made with soy sauce, which often contains wheat",
         "se hace con salsa de soja, que a menudo lleva trigo"),
    "composizione variabile: gli amaretti si fanno con mandorle, con armelline (noccioli di "
    "albicocca, che non sono frutta a guscio) o con entrambe, quindi le mandorle possono "
    "mancare: verificare l'etichetta":
        ("variable composition: amaretti are made with almonds, with apricot kernels (which are "
         "not tree nuts) or with both, so almonds may be absent: check the label",
         "composición variable: los amaretti se hacen con almendras, con huesos de albaricoque "
         "(que no son frutos de cáscara) o con ambos, así que las almendras pueden faltar: "
         "comprobar la etiqueta del producto"),
    "spesso amido di frumento": ("often wheat starch", "a menudo almidón de trigo"),
    "a volte estratto di crostacei": ("sometimes crustacean extract", "a veces extracto de crustáceos"),
    "spesso albume d'uovo": ("often egg white", "a menudo clara de huevo"),
    "a volte proteine di soia": ("sometimes soy protein", "a veces proteína de soja"),
    "molte pastelle tempura contengono uovo":
        ("many tempura batters contain egg", "muchos rebozados de tempura llevan huevo"),
    "molte creme alla nocciola contengono latte":
        ("many hazelnut spreads contain milk", "muchas cremas de avellana llevan leche"),
    "spesso lecitina di soia": ("often soy lecithin", "a menudo lecitina de soja"),
    "il gianduia al latte contiene latte":
        ("milk gianduja contains milk", "el gianduja con leche lleva leche"),
    "il cioccolato contiene spesso latte o tracce di latte":
        ("chocolate often contains milk or traces of milk",
         "el chocolate a menudo lleva leche o trazas de leche"),
    "il liquore varia per marca; il biscotto ha composizione variabile (mandorle, armelline o "
    "entrambe): verificare l'etichetta":
        ("the liqueur varies by brand; the biscuit has a variable composition (almonds, apricot "
         "kernels or both): check the label",
         "el licor cambia según el fabricante; la galleta tiene composición variable (almendras, "
         "huesos de albaricoque o ambos): comprobar la etiqueta del producto"),
    "il biscotto contiene albume": ("the biscuit contains egg white", "la galleta lleva clara de huevo"),
    "molte maionesi contengono senape":
        ("many mayonnaises contain mustard", "muchas mayonesas llevan mostaza"),
    "a base di maionese, spesso con senape":
        ("mayonnaise-based, often with mustard", "a base de mayonesa, a menudo con mostaza"),
    "molte versioni sono a base di maionese":
        ("many versions are mayonnaise-based", "muchas versiones son a base de mayonesa"),
    "contiene vino Marsala": ("contains Marsala wine", "lleva vino de Marsala"),
    "di solito si fa con vino Marsala":
        ("usually made with Marsala wine", "normalmente se hace con vino de Marsala"),
    "si addensa con farina o con amido: dipende dalla ricetta":
        ("thickened with flour or with starch: it depends on the recipe",
         "se espesa con harina o con almidón: depende de la elaboración"),
    "all'italiana contiene crema pasticcera":
        ("the Italian version contains pastry cream", "a la italiana lleva crema pastelera"),
    "con burro (latte) o con margarina: dipende dalla ricetta":
        ("made with butter (milk) or with margarine: it depends on the recipe",
         "con mantequilla (leche) o con margarina: depende de la elaboración"),
    "di solito contiene uova": ("usually contains eggs", "normalmente lleva huevo"),
    "di solito contiene burro o latte":
        ("usually contains butter or milk", "normalmente lleva mantequilla o leche"),
    "alcune mortadelle contengono pistacchi":
        ("some mortadellas contain pistachios", "algunas mortadelas llevan pistachos"),
    "il soffritto classico contiene sedano":
        ("classic soffritto contains celery", "el sofrito clásico lleva apio"),
    "la salsa Worcestershire contiene acciughe":
        ("Worcestershire sauce contains anchovies", "la salsa Worcestershire lleva anchoas"),
    "spesso sale al sedano o gambo di sedano":
        ("often celery salt or a celery stick", "a menudo sal de apio o tallo de apio"),
    "il misto può contenere crostacei":
        ("the mix may contain crustaceans", "la mezcla puede llevar crustáceos"),
    "la frutta candita è spesso trattata con solfiti":
        ("candied fruit is often treated with sulphites",
         "la fruta confitada a menudo se trata con sulfitos"),
    # prefissi dei motivi «… : " + _MOTIVO_MARCA» (Frangelico, torrone, Nutella)
    "liquore alla nocciola": ("hazelnut liqueur", "licor de avellana"),
    "di solito mandorle, nocciole o pistacchi":
        ("usually almonds, hazelnuts or pistachios", "normalmente almendras, avellanas o pistachos"),
    "di solito contiene albume, ma non tutti i torroni":
        ("usually contains egg white, but not all nougats do",
         "normalmente lleva clara de huevo, pero no todos los turrones"),
    "esistono torroni di arachidi": ("peanut nougats exist", "existen turrones de cacahuete"),
    "crema alla nocciola": ("hazelnut spread", "crema de avellana"),
    "di solito contiene latte, ma esistono versioni senza":
        ("usually contains milk, but there are milk-free versions",
         "normalmente lleva leche, pero existen versiones sin ella"),
    # #831, quinto commit
    _MOTIVO_PANE_SG:
        ("bread made with gluten-free flour: commercial versions are often mixed with wheat flour; "
         "check the recipe or the label",
         "pan de harina sin gluten: en el comercio a menudo se mezcla con harina de trigo; "
         "comprobar la elaboración o la etiqueta"),
    # #831, secondo giro del revisore (ragù distinti per tipo)
    "ragù alla bolognese, ricetta depositata: contiene sedano; verificare la ricetta effettiva":
        ("ragù alla bolognese, registered recipe: contains celery; check the actual recipe",
         "ragù alla bolognese, receta registrada: lleva apio; comprobar la elaboración real"),
    "ragù alla bolognese, ricetta depositata: si sfuma con vino; verificare la ricetta effettiva":
        ("ragù alla bolognese, registered recipe: deglazed with wine; check the actual recipe",
         "ragù alla bolognese, receta registrada: se desglasa con vino; comprobar la elaboración "
         "real"),
    "composizione tipica del ragù napoletano: si cuoce con vino rosso; verificare la ricetta "
    "effettiva":
        ("typical composition of Neapolitan ragù: cooked with red wine; check the actual recipe",
         "composición típica del ragù napolitano: se cuece con vino tinto; comprobar la "
         "elaboración real"),
    "composizione tipica della genovese: carota e sedano con le cipolle; verificare la ricetta "
    "effettiva":
        ("typical composition of genovese: carrot and celery with the onions; check the actual "
         "recipe",
         "composición típica de la genovese: zanahoria y apio con las cebollas; comprobar la "
         "elaboración real"),
    "composizione tipica della genovese: si sfuma con vino bianco; verificare la ricetta effettiva":
        ("typical composition of genovese: deglazed with white wine; check the actual recipe",
         "composición típica de la genovese: se desglasa con vino blanco; comprobar la "
         "elaboración real"),
    "ragù senza specificazione: molti ragù (bolognese, genovese) contengono sedano; verificare la "
    "ricetta effettiva":
        ("unspecified ragù: many ragùs (Bolognese, genovese) contain celery; check the actual "
         "recipe",
         "ragù sin especificar: muchos ragùs (boloñés, genovese) llevan apio; comprobar la "
         "elaboración real"),
    "ragù senza specificazione: di solito si sfuma con vino; verificare la ricetta effettiva":
        ("unspecified ragù: usually deglazed with wine; check the actual recipe",
         "ragù sin especificar: normalmente se desglasa con vino; comprobar la elaboración real"),
    # 23/12 (#831, secondo commit)
    "prodotto composto: le ciliegie da cocktail (al maraschino) e il loro sciroppo sono di solito "
    "conservati con anidride solforosa o solfiti (E220-E228): verificare l'etichetta":
        ("compound product: cocktail (maraschino) cherries and their syrup are usually preserved "
         "with sulphur dioxide or sulphites (E220-E228): check the label",
         "producto compuesto: las cerezas de cóctel (al marrasquino) y su almíbar suelen "
         "conservarse con dióxido de azufre o sulfitos (E220-E228): comprobar la etiqueta"),
    "la frutta disidratata è spesso trattata con anidride solforosa o solfiti (E220-E228): "
    "verificare l'etichetta":
        ("dried fruit is often treated with sulphur dioxide or sulphites (E220-E228): check the "
         "label",
         "la fruta deshidratada a menudo se trata con dióxido de azufre o sulfitos (E220-E228): "
         "comprobar la etiqueta"),
    "il nome «bitter» copre prodotti diversi (aperitivi amari, alcuni a base di vino, e bitter da "
    "cocktail): verificare l'etichetta":
        ("the name «bitter» covers different products (bitter aperitifs, some wine-based, and "
         "cocktail bitters): check the label",
         "el nombre «bitter» abarca productos distintos (aperitivos amargos, algunos a base de "
         "vino, y bitters de cóctel): comprobar la etiqueta"),
    # 23/12
    "composizione tipica: il brodo si fa con carota, cipolla e sedano; verificare la ricetta o "
    "l'etichetta":
        ("typical composition: stock is made with carrot, onion and celery; check the recipe or "
         "the label",
         "composición típica: el caldo se hace con zanahoria, cebolla y apio; comprobar la "
         "elaboración o la etiqueta"),
    "composizione tipica (ragù alla bolognese, ricetta depositata): contiene sedano; verificare la "
    "ricetta":
        ("typical composition (registered ragù alla bolognese recipe): contains celery; check the "
         "recipe",
         "composición típica (receta registrada del ragù alla bolognese): lleva apio; comprobar la "
         "elaboración"),
    "composizione tipica: si sfuma con vino; verificare la ricetta":
        ("typical composition: deglazed with wine; check the recipe",
         "composición típica: se desglasa con vino; comprobar la elaboración"),
    "nella ricetta bolognese depositata il latte è facoltativo: verificare la ricetta":
        ("in the registered Bolognese recipe milk is optional: check the recipe",
         "en la receta boloñesa registrada la leche es opcional: comprobar la elaboración"),
    "il caramello di solo zucchero non ha allergeni; quello mou, salato o in salsa contiene panna o "
    "burro: verificare la ricetta":
        ("caramel made only of sugar has no allergens; toffee, salted or sauce caramel contains "
         "cream or butter: check the recipe",
         "el caramelo hecho solo con azúcar no tiene alérgenos; el toffee, el salado o en salsa "
         "lleva nata o mantequilla: comprobar la elaboración"),
    "prodotto composto: la composizione tipica comprende soia fermentata; verificare l'etichetta":
        ("compound product: the typical composition includes fermented soybeans; check the label",
         "producto compuesto: la composición típica incluye soja fermentada; comprobar la "
         "etiqueta"),
    "prodotto composto: molte versioni contengono frumento o orzo; verificare l'etichetta":
        ("compound product: many versions contain wheat or barley; check the label",
         "producto compuesto: muchas versiones llevan trigo o cebada; comprobar la etiqueta"),
    "molti tonnarelli sono pasta all'uovo, altri solo semola e acqua: verificare la ricetta o "
    "l'etichetta":
        ("many tonnarelli are egg pasta, others only semolina and water: check the recipe or the "
         "label",
         "muchos tonnarelli son pasta al huevo, otros solo sémola y agua: comprobar la elaboración "
         "o la etiqueta"),
    "prodotto composto: le paste di curry thai di solito contengono pasta di gamberetti; "
    "verificare l'etichetta":
        ("compound product: Thai curry pastes usually contain shrimp paste; check the label",
         "producto compuesto: las pastas de curry tailandesas suelen llevar pasta de gambas; "
         "comprobar la etiqueta"),
    "prodotto composto: molte paste di curry contengono salsa di pesce; verificare l'etichetta":
        ("compound product: many curry pastes contain fish sauce; check the label",
         "producto compuesto: muchas pastas de curry llevan salsa de pescado; comprobar la "
         "etiqueta"),
    "prodotto composto: molte miscele di curry contengono senape; verificare l'etichetta":
        ("compound product: many curry blends contain mustard; check the label",
         "producto compuesto: muchas mezclas de curry llevan mostaza; comprobar la etiqueta"),
    # ramo allergeni-misti-mare (_GENERICI)
    _MOTIVO_MARE[2]:
        ("generic name or seafood mix: it does not say which species it contains and may include "
         "crustaceans; check the recipe or the product used",
         "nombre genérico o mezcla de mar: no dice qué especies lleva y puede incluir crustáceos; "
         "comprobar la elaboración o el producto utilizado"),
    _MOTIVO_MARE[14]:
        ("generic name or seafood mix: it does not say which species it contains and may include "
         "molluscs; check the recipe or the product used",
         "nombre genérico o mezcla de mar: no dice qué especies lleva y puede incluir moluscos; "
         "comprobar la elaboración o el producto utilizado"),
    _MOTIVO_MARE[4]:
        ("generic name or seafood mix: it does not say which species it contains and may include "
         "fish; check the recipe or the product used",
         "nombre genérico o mezcla de mar: no dice qué especies lleva y puede incluir pescado; "
         "comprobar la elaboración o el producto utilizado"),
    "nome generico: un misto di frutta secca può comprendere arachidi, allergene distinto dalla "
    "frutta a guscio; verificare la ricetta o l'etichetta":
        ("generic name: a mix of nuts may include peanuts, an allergen distinct from tree nuts; "
         "check the recipe or the label",
         "nombre genérico: una mezcla de frutos secos puede incluir cacahuetes, alérgeno distinto de "
         "los frutos de cáscara; comprobar la elaboración o la etiqueta"),
    "nome generico: «frutta secca» indica anche la frutta essiccata (uvetta, albicocche o fichi "
    "secchi), che può essere trattata con solfiti; verificare la ricetta o l'etichetta":
        ("generic name: in Italian «frutta secca» also means dried fruit (raisins, dried apricots or "
         "figs), which may be treated with sulphites; check the recipe or the label",
         "nombre genérico: en italiano «frutta secca» también indica la fruta desecada (pasas, "
         "orejones o higos secos), que puede tratarse con sulfitos; comprobar la elaboración o la "
         "etiqueta"),
    "nome generico: i cereali possono comprendere frumento, orzo, avena, segale o farro; "
    "verificare la ricetta o l'etichetta":
        ("generic name: cereals may include wheat, barley, oats, rye or spelt; check the recipe or "
         "the label",
         "nombre genérico: los cereales pueden incluir trigo, cebada, avena, centeno o espelta; "
         "comprobar la elaboración o la etiqueta"),
    "nome generico: un misto di semi può comprendere sesamo; verificare la ricetta o l'etichetta":
        ("generic name: a seed mix may include sesame; check the recipe or the label",
         "nombre genérico: una mezcla de semillas puede incluir sésamo; comprobar la elaboración o "
         "la etiqueta"),
    _MOTIVO_NOCCIOLINE:
        ("ambiguous term: specify peanuts or tree nuts",
         "término ambiguo: especificar cacahuetes o frutos de cáscara"),
    _MOTIVO_SCONOSCIUTO:
        ("ingredient not recognised: check composition and label",
         "ingrediente no reconocido: comprobar composición y etiqueta"),
    _MOTIVO_COMPOSTO:
        ("compound product: the allergens depend on the manufacturer's label, to be checked",
         "producto compuesto: los alérgenos dependen de la etiqueta del fabricante, por comprobar"),
    _MOTIVO_LAVORAZIONE:
        ("preparation that usually adds ingredients (breading, batter, frying, au gratin, marinade, glaze, "
         "butter or cheese finish, spices): check what was added",
         "elaboración que suele añadir ingredientes (empanado, rebozado, fritura, gratinado, marinado, glaseado, "
         "mantecado, especias): comprobar qué se ha añadido"),
    _MOTIVO_TROPPE_VOCI:
        ("list in brackets too long (over 30 items): not read as a declared composition, check by hand",
         "lista entre paréntesis demasiado larga (más de 30 elementos): no se lee como composición declarada, "
         "comprobar a mano"),
    _MOTIVO_INGREDIENTE_LUNGO:
        ("ingredient name too long (over 2,000 characters): only the beginning was read, check by hand",
         "nombre del ingrediente demasiado largo (más de 2000 caracteres): solo se ha leído el principio, "
         "comprobar a mano"),
    _MOTIVO_SOLO_NOME:
        ("dish name only, without ingredients: the actual recipe may contain other allergens",
         "solo el nombre del plato, sin ingredientes: la elaboración real puede llevar otros "
         "alérgenos"),
}
# testi fissi del warning, per lingua
_WARNING_TR = {
    "solfiti": {"it": "Contiene solfiti (allergene #12), tipico di vino, spumanti e aperitivi.",
                "en": "Contains sulphites (allergen #12), typical of wine, sparkling wines and "
                      "aperitifs.",
                "es": "Contiene sulfitos (alérgeno #12), típico del vino, los espumosos y los "
                      "aperitivos."},
    "possibile": {"it": "Possibile, da verificare sull'etichetta o sulla ricetta (varia per marca o "
                        "ricetta): ",
                  "en": "Possible, to be checked on the label or the recipe (varies by brand or "
                        "recipe): ",
                  "es": "Posible, por verificar en la etiqueta o en la elaboración (cambia según "
                        "el fabricante o la elaboración): "},
    "per": {"it": "per", "en": "for", "es": "por"},
    "insufficiente": {"it": "Informazione insufficiente, da verificare: ",
                      "en": "Insufficient information, to be checked: ",
                      "es": "Información insuficiente, por verificar: "},
}


def _lingua(lang):
    return lang if lang in ("it", "en", "es") else "it"


def _traduci_motivo(motivo, lang):
    """Motivo italiano → stessa frase in en/es. Senza traduzione resta l'italiano (il test
    `test_ogni_motivo_ha_la_traduzione` impedisce che succeda per i motivi della mappa)."""
    lang = _lingua(lang)
    if lang == "it" or not motivo:
        return motivo
    k = 0 if lang == "en" else 1
    if motivo in _MOTIVI_TR:
        return _MOTIVI_TR[motivo][k]
    coda = ": " + _MOTIVO_MARCA
    if motivo.endswith(coda) and motivo[:-len(coda)] in _MOTIVI_TR:
        return _MOTIVI_TR[motivo[:-len(coda)]][k] + ": " + _MOTIVO_MARCA_TR[lang]
    return motivo


def _nomi_ingredienti(ingredienti):
    nomi = []
    for ing in (ingredienti or []):
        nome = ing.get("nome", "") if isinstance(ing, dict) else str(ing)
        nome = (nome or "").strip()
        if nome:
            nomi.append(nome[:_MAX_CARATTERI_INGREDIENTE])
    return nomi


def _nomi_troppo_lunghi(ingredienti):
    """Nomi di ingrediente oltre _MAX_CARATTERI_INGREDIENTE (già troncati da _nomi_ingredienti)."""
    lunghi = []
    for ing in (ingredienti or []):
        nome = ing.get("nome", "") if isinstance(ing, dict) else str(ing)
        nome = (nome or "").strip()
        if len(nome) > _MAX_CARATTERI_INGREDIENTE:
            lunghi.append(nome)
    return lunghi


_RE_PAROLA_VOCE = re.compile(r"[a-zàâäèéêëìîïòóôöùûüç]+")


def _sub_tracciata(rx, repl, testo, tratti, riconosce, lookahead):
    """Come re.subn(rx, repl, testo) (repl letterale), più i TRATTI [inizio, fine) del testo scritti dalle
    sostituzioni che riconoscono: quelli già presenti vengono spostati (o tolti, se la sostituzione li mangia),
    e si aggiungono la sostituzione appena fatta e, se la regola la richiede con un lookahead, la parola dopo."""
    corrispondenze = list(rx.finditer(testo))
    if not corrispondenze:
        return testo, 0, tratti
    pezzi, nuovi, i, delta = [], [], 0, 0
    spostamenti = []                    # (inizio, fine nel vecchio testo, delta da lì in poi)
    for m in corrispondenze:
        pezzi.append(testo[i:m.start()])
        pezzi.append(repl)
        inizio = m.start() + delta
        if riconosce:
            nuovi.append((inizio, inizio + len(repl)))
        delta += len(repl) - (m.end() - m.start())
        spostamenti.append((m.start(), m.end(), delta))
        i = m.end()
    pezzi.append(testo[i:])
    nuovo = "".join(pezzi)
    if riconosce and lookahead:
        for m, (_s, _e, d) in zip(corrispondenze, spostamenti):
            dopo = _RE_PAROLA_VOCE.match(nuovo, m.end() + d)
            if dopo:
                nuovi.append(dopo.span())
    inizi = [s0 for s0, _e0, _d in spostamenti]
    fini = [e0 for _s0, e0, _d in spostamenti]
    tenuti = []
    for a, b in tratti:                 # per bisezione (A2: un ciclo annidato era quadratico)
        j = bisect.bisect_right(fini, a)        # corrispondenze finite prima del tratto
        if j < len(inizi) and inizi[j] < b:
            continue                            # la sostituzione si mangia il tratto
        d = spostamenti[j - 1][2] if j else 0
        tenuti.append((a + d, b + d))
    return nuovo, len(corrispondenze), tenuti + nuovi


def _normalizza_con_parole(testo_raw, traccia=False):
    """Testo → (testo normalizzato, ambigui, riconosciuto_da_falso_amico, tratti). Con traccia=True, `tratti` sono
    le posizioni [inizio, fine) del testo normalizzato SCRITTE dalle sostituzioni che riconoscono (verifica
    interna #871, N1): «paneer» → «formaggio» copre solo quella «formaggio», non il resto della voce né
    un'altra parola uguale scritta dall'utente («erba acetosa» → «erba erba acidula»: la prima «erba» resta
    da spiegare). Vedi _parole_non_riconosciute. Il testo è lo stesso con e senza traccia."""
    testo = " " + (testo_raw or "").lower() + " "
    ambigui = {}
    for pat, termine, voci in _AMBIGUI:
        if re.search(pat, testo):
            testo = re.sub(pat, " ", testo)
            for aid, motivo in voci:
                ambigui.setdefault(aid, (termine, motivo))
    sostituito, tratti = False, []
    for _pat, _repl in _RE_FALSE_FRIEND:
        riconosce = _pat not in _RE_FF_NON_RICONOSCE
        if traccia:
            # la parola che la sostituzione richiede dopo di sé («farina di (?=carrub…)», «burro di (?=karit…)»)
            # fa parte dei suoi token: resta nel testo e va coperta anche lei
            testo, n, tratti = _sub_tracciata(re.compile(_pat), _repl, testo, tratti, riconosce, "(?=" in _pat)
        else:
            testo, n = re.subn(_pat, _repl, testo)
        sostituito = sostituito or (n > 0 and riconosce)
    for _ff in sorted(_FALSE_FRIEND, key=len, reverse=True):
        if _ff in testo:
            riconosce = _ff not in _FF_NON_RICONOSCE
            if traccia:
                testo, _n, tratti = _sub_tracciata(re.compile(re.escape(_ff)), _FALSE_FRIEND[_ff], testo, tratti,
                                                   riconosce, False)
            else:
                testo = testo.replace(_ff, _FALSE_FRIEND[_ff])
            sostituito = sostituito or riconosce
    return testo, ambigui, sostituito, tratti


def _normalizza(testo_raw):
    """Testo → (testo normalizzato, ambigui {id: (termine, motivo)}, riconosciuto_da_falso_amico)."""
    return _normalizza_con_parole(testo_raw)[:3]


def _testo_normalizzato(ingredienti, nome_piatto=""):
    return _normalizza(" ".join([nome_piatto or ""] + _nomi_ingredienti(ingredienti)))[0]


def _certi_con_termini(testo, piatti=True):
    """{id: [parole del testo che danno l'allergene CERTO]}: stesse regole di sempre (_certi è questa
    funzione senza le parole). Le parole servono al procedimento (_da_procedimento), che non usa le
    regole dei NOMI DI PIATTO (piatti=False: «servi il risotto» non è un nome di piatto)."""
    trovati = {}
    for aid, chiavi in _MAPPA.items():
        for k in chiavi:
            if k in testo:
                trovati.setdefault(aid, []).append(k)
    for aid, pats in _MAPPA_PAROLA.items():
        for p in pats:
            m = re.search(p, testo)
            if m:
                trovati.setdefault(aid, []).append(m.group(0).strip())
    if not piatti:
        return trovati
    piatti_glutine = [p for p in _PIATTI_GLUTINE if p in testo]
    if piatti_glutine:
        # controllo: risotto e arancini hanno riso ma spesso anche impanatura/brodo con glutine;
        # per sicurezza legale il glutine va segnalato (il ristoratore conferma).
        if not any(gf in testo for gf in ("senza glutine", "gluten free", "riso soffiato")):
            trovati.setdefault(1, []).extend(piatti_glutine)  # glutine
    for aid, elenco in ((3, _PIATTI_UOVA), (7, _PIATTI_LATTE)):   # uova, latte
        presenti = [p for p in elenco if p in testo]
        if presenti:
            trovati.setdefault(aid, []).extend(presenti)
    return trovati


def _certi(testo):
    return set(_certi_con_termini(testo))


# PRECEDENZA DEL «PANE» (#831, quinto commit, revisore 23/12: «il nome non può prevalere sulla
# composizione riconosciuta degli ingredienti»). La parola «pane» dà Glutine certo da due regole
# (_MAPPA[1] e _PIATTI_GLUTINE, il nome del piatto). Se il testo indica una farina NATURALMENTE senza
# glutine («pane di cicerchia», o un ingrediente «farina di cicerchia/ceci/riso…»), la sola parola
# «pane» non basta più per il CERTO: il Glutine resta certo solo se c'è un'altra parola che lo dà
# (frumento, farro, orzo, segale, kamut, avena, «farina 0/00», semola…). Se nessun ingrediente
# indica la farina usata (es. l'ingrediente «pane di cicerchia» da solo) → Glutine POSSIBILE.
# Un «pane» senza indicazione di farina resta com'era: Glutine certo.
_RE_PANE_SG = re.compile(r"\bpan[ei]\s+(?:di\s+|d'|al\s+|alla\s+|ai\s+|alle\s+)(?:farina\s+(?:di\s+|d'))?"
                         + _SEMI_DI + r"(?:" + _FARINE_SENZA_GLUTINE + r")\w*")
_RE_FARINA_SG = re.compile(r"\b(?:farina|semola|amido)\s+(?:di\s+|d')" + _SEMI_DI + r"(?:" + _FARINE_SENZA_GLUTINE + r")")
_RE_PANE = re.compile(r"\bpan[ei]\b")


def _pane_senza_glutine(nome_piatto, nomi, testo, certi):
    """Ritorna (togli_glutine_certo, termine del Glutine POSSIBILE | None). Vedi _RE_PANE_SG.
    Ogni «pane» del testo deve essere spiegato da una farina senza glutine: un ingrediente con
    «pane» che NON è «pane di <farina senza glutine>» («pane grattugiato», «pane raffermo») blocca;
    il «pane» del nome del piatto vale solo se c'è «pane di …» o un ingrediente «farina di …» senza
    glutine. Poi, tolta la parola «pane», nessun'altra parola deve dare Glutine."""
    if 1 not in certi:
        return False, None
    voci = [(" " + n.lower() + " ") for n in nomi]
    nome = " " + (nome_piatto or "").lower() + " "
    if not any(_RE_PANE.search(t) for t in voci + [nome]):
        return False, None
    if any(_RE_PANE.search(t) and not _RE_PANE_SG.search(t) for t in voci):
        return False, None
    farina_sg = any(_RE_FARINA_SG.search(t) for t in voci)
    pane_sg = next((m for m in (_RE_PANE_SG.search(t) for t in voci + [nome]) if m), None)
    # giro 4 (revisore 23/12): un «pane di …» presente come VOCE degli ingredienti è un prodotto
    # autonomo (spesso comprato): la farina senza glutine di un'altra voce non ne dimostra la
    # composizione, quindi resta Glutine POSSIBILE. Solo il pane PREPARATO nella ricetta (il «pane»
    # è nel nome del piatto e gli ingredienti indicano la farina senza glutine) perde il Glutine.
    pane_ingrediente = next((m for m in (_RE_PANE_SG.search(t) for t in voci) if m), None)
    if _RE_PANE.search(nome) and not (pane_sg or farina_sg):
        return False, None
    if 1 in _certi(_RE_PANE.sub(" ", testo)):      # c'è un'altra parola che dà glutine: resta certo
        return False, None
    if pane_ingrediente:
        return True, pane_ingrediente.group(0).strip()
    return True, (None if farina_sg else pane_sg.group(0).strip())


def _possibili(testo):
    trovati = {}
    for chiave, voci in _POSSIBILI.items():
        if chiave in testo:
            for aid, motivo in voci:
                trovati.setdefault(aid, (_ETICHETTE.get(chiave, chiave), motivo))
    return trovati


def _n_da_saltare(parole):
    """Quante parole di quantità/unità ci sono in testa. A2 (#871): prima un ciclo di list.pop(0), quadratico
    (50.000 «e» in testa a un ingrediente = mezzo secondo, già su master)."""
    i = 0
    while i < len(parole) and parole[i] in _PAROLE_DA_SALTARE:
        i += 1
    return i


def _testa(nome):
    """Il nome dell'ingrediente senza quantità/unità in testa («200 g di riso» → «riso»)."""
    parole = re.findall(r"[a-zàâäèéêëìîïòóôöùûüç]+", (nome or "").lower())
    parole = parole[_n_da_saltare(parole):]
    return " ".join(parole)


# Parole inglesi/spagnole riconosciute SOLO per il loro allergene (revisione interna #867: egg,
# huevo, yolk, yema, clara; bread, breadcrumbs, crumbs). Danno l'allergene, ma non rendono
# «riconosciuto» il resto del nome: «egg noodles», «fideos al huevo», «huevos rotos», «milk bread»
# restano da verificare (prima del controllo: senza glutine / vegetariano / senza lattosio «sì»).
# Anche «glutine»/«gluten» (verifica interna #867, N4): «salsa con glutine», «contiene glutine» danno
# Glutine ma restano da verificare.
_RE_PAROLE_STRANIERE = re.compile(r"\b(?:claras?\s+de\s+huevos?|eggs?|huevos?|yolks?|yemas?|breads?|breadcrumbs?|"
                                  r"crumbs?|glutine|gluten)\b")
# «%» resta (verifica interna #867, N8): «glutine 0%», «0% glutine» non sono negazioni note → da verificare
_RE_CONNETTIVI = re.compile(r"\b(?:de|del|al|of|the|and|y|e|di|d)\b|[^a-zàâäèéêëìîïòóôöùûüç' %]")


# PR allergeni-procedimento: «noodles» dà Glutine certo (di solito frumento) ma resta «da verificare»
# come su master (test_noodles_da_soli_restano_da_verificare, 23/12): possono avere uova, soia, altro.
_RE_NOODLES = re.compile(r"\bnoodles?\b")


# PR allergeni-procedimento: la parola «aceto/vinegar/vinagre» dà Solfiti POSSIBILI ma da sola non rende
# «riconosciuto» un nome che su master non lo era («madre di aceto», «rice vinegar» restano da
# verificare). «aceto …» resta riconosciuto come prima (radice «aceto» in _NOTI_SENZA_ALLERGENI).
_RE_SOLO_ACETO = re.compile(r"acet|vinegar|vinagre")
_POSSIBILI_NON_RICONOSCE_AID = frozenset((12,))


# Revisione interna #871 (A1): «paneer» è riconosciuto SOLO per il suo allergene (Latte), come «egg» e
# «bread» (_RE_PAROLE_STRANIERE): il resto della voce decide se la voce è riconosciuta.
_RE_PANEER = re.compile(_RE_PANEER_FF)


def _resto_senza_paneer(nome):
    """La voce senza la parola «paneer» e i connettivi («naan al paneer» → «naan»), "" se resta niente,
    None se la voce non contiene «paneer»."""
    basso = " " + (nome or "").lower() + " "
    if not _RE_PANEER.search(basso):
        return None
    return _RE_CONNETTIVI.sub(" ", _RE_PANEER.sub(" ", basso)).strip()


def _paneer_con_parola_ignota(nome):
    """Vero se la voce (o il nome del piatto) contiene «paneer» e il resto NON è riconosciuto («naan al
    paneer», «paneer tikka con naan», «paneer paratha»). Su master 0c3626d «paneer» dava Glutine certo (la
    sottostringa «pane»): accanto a una parola che il motore non conosce (spesso un pane: naan, roti,
    paratha, kulcha, samosa, wrap) quel Glutine RESTA certo, perché togliere un certo senza sapere cosa c'è
    accanto sarebbe meno prudente di master (ALL-2, ALL-8). Si toglie solo con il resto riconosciuto
    («paneer», «paneer e spinaci»)."""
    resto = _resto_senza_paneer(nome)
    return bool(resto) and not _riconosciuto(resto)


# ── OGNI PAROLA CONTA (verifica interna #871, N1) ──────────────────────────────────────────────────
# Prima una voce era «riconosciuta» (niente «da verificare», bollini dieta possibili) se DA QUALCHE PARTE
# c'era un allergene certo o possibile, un termine ambiguo o una sostituzione di falso amico, oppure se
# COMINCIAVA con un ingrediente semplice noto: «orata con naan» (Pesce certo) → «senza glutine: sì» già su
# master; «naan all'acetosa», «pita con acetosa» (sostituzione) → «senza glutine: sì»; «barolo naan»,
# «scorfano zorbaflex», «limone e naan» idem. Ora una voce è riconosciuta solo se OGNI parola significativa
# è spiegata da qualcosa che il motore conosce, ciascuna per conto suo:
#   - una radice che dà un allergene certo o possibile (_MAPPA, _MAPPA_PAROLA, _POSSIBILI, _GENERICI,
#     _RE_PAROLE_STRANIERE, i nomi di piatto _PIATTI_*): copre la SUA parola, non le altre;
#   - una sostituzione che riconosce: copre solo le parole che scrive («paneer» → «formaggio»);
#   - un ingrediente semplice noto (_NOTI_SENZA_ALLERGENI) che comincia la parola;
#   - una parola che non nomina un ingrediente: articoli, preposizioni, quantità e unità
#     (_PAROLE_DA_SALTARE), tagli di carne (_TAGLI), stato, forma, colore, taglia, uso e grado
#     (_PAROLE_NON_INGREDIENTE). Un elenco chiuso: un aggettivo che manca rende la voce «da verificare»,
#     mai il contrario.
# Una parola che non rientra in nessuno di questi casi («naan», «zrqxv», «salsiccia», «cascade») rende la
# voce da verificare: può nominare un ingrediente con glutine, carne, latte. Le regole di prima restano
# tutte (si aggiunge solo una condizione necessaria), quindi nessuna voce diventa riconosciuta se prima
# non lo era: il cambio va solo nel senso prudente. Un punto solo: _riconosciuto, che decide il «da
# verificare» degli allergeni, la chiusura degli elenchi tra parentesi e quindi i bollini dieta.
_RE_LETTERA = re.compile(r"[a-zàâäèéêëìîïòóôöùûüç]")
_RE_USO_VOCE = re.compile(r"\b(?:per|for)\b[^,;()/\[\]]*")
# verifica interna #871, giro 3 (N6): le parole si leggono con TUTTE le lettere latine (ñ, á, ú, ß, ø…: «mazapán»,
# «zamburiñas» sono una parola, non «mazap» + «n»); una parola con una lettera NON latina (cirillico, cinese,
# lettere a larghezza piena «ｎａａｎ») non è mai spiegata: «riso хлеб» resta da verificare.
_LETTERE_LATINE_ESTESE = "".join(c for c in map(chr, list(range(0xDF, 0x250)) + list(range(0x1E00, 0x1F00)))
                                 if c.isalpha() and c.islower())
_RE_PAROLA_CONTROLLO = re.compile("[a-z" + re.escape(_LETTERE_LATINE_ESTESE) + "]+")
_RE_PAROLA_UNICODE = re.compile(r"[^\W\d_]+")


def _parole_non_latine(testo):
    """Le parole del testo con almeno una lettera non latina (alfabetica e fuori da a-z e Latin-1/Extended)."""
    return [w for w in _RE_PAROLA_UNICODE.findall(testo)
            if any(c.isalpha() and not ("a" <= c <= "z" or c in _LETTERE_LATINE_ESTESE) for c in w)]


def _flessioni(*radici):
    """«fresc» → fresco, fresca, freschi, fresche; «tritat» → tritato, tritata, tritati, tritate."""
    out = set()
    for r in radici:
        if r.endswith(("c", "g")):
            out |= {r + "o", r + "a", r + "hi", r + "he"}
        else:
            out |= {r + "o", r + "a", r + "i", r + "e"}
    return out


# articoli, preposizioni, congiunzioni, negazioni (it, en, es). Giro 3 (X5): ogni parola si controlla, anche di
# una o due lettere; passano solo queste (e le unità di _PAROLE_DA_SALTARE): «se» («acqua (se salamoia)»), «è»,
# «s» del genitivo inglese («Peychaud's»), «po» («un po' di»), «no» («no gluten»).
_PAROLE_FUNZIONE = frozenset(
    {"a", "ad", "al", "allo", "alla", "ai", "agli", "alle", "all", "col", "coi", "con", "da", "dal", "dallo",
     "dalla", "dai", "dagli", "dalle", "dall", "in", "nel", "nello", "nella", "nei", "negli", "nelle", "nell",
     "su", "sul", "sullo", "sulla", "sui", "sugli", "sulle", "sull", "per", "tra", "fra", "o", "od", "ed",
     "oppure", "ovvero", "senza", "non", "come", "tipo", "es", "circa", "simile", "simili", "più", "meno",
     "ben", "molto", "poco", "anche", "solo", "sott", "sotto", "of", "and", "or", "with", "for", "to",
     "de", "del", "el", "los", "las", "y", "sin", "en", "con", "le", "les", "et", "au", "aux",
     "se", "è", "s", "po", "no"})

# QUALIFICATORI NEUTRI (verifica interna #871, giro 3, N4). Una parola sta qui SOLO se, accanto a qualunque
# ingrediente (anche a una verdura: «zucchine …»), non può sottintendere un altro ingrediente: descrive lo stato,
# la forma, il colore, la taglia, il ruolo o la denominazione di ciò che è nominato. Ogni gruppo ha il suo
# perché. Le parole che possono sottintendere un ingrediente (gratinato, dorato, fritto, croccante, marinato,
# speziato, impanato, glassato, mantecato, in pastella, caramellato, laccato…) NON sono qui: vedi
# _RE_LAVORAZIONE_DA_VERIFICARE più sotto e _QUALIFICATORI_TOLTI (con il perché di ognuna).
_GRUPPI_QUALIFICATORI = (
    ("stato", "stato fisico, temperatura, freschezza o maturazione dello stesso ingrediente: nessuna aggiunta "
              "(«misto»: miscela di ciò che è nominato, la categoria decide; «pesce misto», «fritto misto» hanno le "
              "regole dei generici)",
     _flessioni("fresc", "freschissim", "secc", "crud", "matur", "novell", "fredd", "cald", "tiepid",
                "liquid", "morbid", "intier", "intat", "ghiacciat", "dens", "fus", "sciolt", "pastorizzat",
                "gassat", "tond", "neutr", "estiv", "glutinos", "corpos", "ristrett", "sferic", "classic", "amar", "mist",
                "pur", "semplic", "pregiat", "selezionat")
     | {"intero", "intera", "interi", "intere", "liscio", "liscia", "frizzante", "naturale", "naturali",
        "tenero", "tenera", "duro", "dura", "giovane", "raffermo", "raffermi", "sodo", "sodi", "sode",
        "dolce", "dolci", "brut", "spalmabile",
        # «uva appassita»; non «appassito», che contiene «passito» (il vino: Solfiti certi)
        "appassita", "appassite", "appassiti"}),
    ("lavorazione_meccanica", "taglio, macinatura, pulizia o separazione dello stesso ingrediente: si toglie, "
                              "non si aggiunge",
     _flessioni("tritat", "macinat", "grattugiat", "sgusciat", "spezzat", "pestat", "schiacciat", "sbucciat",
                "tagliat", "rimacinat", "spezzettat", "sbriciolat", "affettat", "spellat", "sfilettat",
                "eviscerat", "deliscat", "decorticat", "disossat", "sbattut", "lavat", "pulit", "scolat",
                "drenat", "filtrat", "trafilat", "perlat", "scremat", "magr", "raffinat", "grezz", "montat")
     | {"pelato", "pelata", "pelate", "grossolanamente", "integrale", "integrali"}),
    ("trattamento", "calore, acqua, fumo, aria o tempo, senza un ingrediente in più (un liquido diverso "
                    "dall'acqua o un grasso vanno dichiarati)",
     _flessioni("cott", "tostat", "affumicat", "bollit", "less", "grigliat", "sbollentat", "dissalat",
                "ammollat", "disidratat", "essiccat", "stagionat", "invecchiat", "torbat", "nixtamalizzat",
                "condensat", "salat", "iodat", "trattat", "imbottigliat", "attiv", "diastasic")
     | {"lessato", "pregelatinizzati", "pregelatinizzato", "tostatura", "minerale", "mineralizzata",
        "clorata", "washed"}),
    ("colore", "colore naturale della varietà o grado di tostatura; un colorante o un inchiostro si nomina "
               "(«nero di seppia» dà i Molluschi da sé)",
     _flessioni("scur", "chiar", "ambrat", "biond", "giall", "ross", "ner", "bianc")
     | {"verde", "verdi", "rosa", "blu"}),
    ("forma", "forma, taglia o pezzatura",
     _flessioni("sottil", "spess", "lung", "cort", "gross")
     | {"grande", "grandi", "fine", "fini", "fino", "mini", "extra", "extrafine", "piccolo", "piccola",
        "piccoli", "piccole", "media", "medio", "medi", "medie", "doppio", "doppia", "alto", "alta", "mezzi",
        "mezze", "cubetti", "cubetto", "cubi", "cubo", "dadini", "julienne", "listarelle", "rondelle",
        "striscioline", "pezzetti", "pezzettini", "scaglie", "fiocchi", "polvere", "grani", "chicchi",
        "granella", "trancio", "tranci", "bastoncini", "spicchi", "fettina", "pezzatura", "lamelle", "ritagli",
        "gambi", "riccia", "fogli", "foglio", "pellet", "brick", "camicia", "scatola", "velo", "semi",
        "stellato", "estratto", "sciroppo", "bronzo"}),
    ("grado", "grado, categoria, forza o classe dello stesso ingrediente",
     {"forte", "debole", "forza", "categoria", "qualità", "extravergine", "vergine", "evo", "oleico", "alfa",
      "overproof", "proof", "single", "origin", "specialty", "vsop", "vs", "ii", "iii", "hm", "lm"}),
    ("ruolo", "ruolo o uso dell'ingrediente nominato nella ricetta, non un ingrediente («stabilizzante» da solo "
              "resta un prodotto composto, _TESTE_COMPOSTO)",
     _flessioni("facoltativ", "opzional", "abbondant")
     | {"guarnizione", "decorazione", "finitura", "friggere", "ungere", "spolverare", "servire", "gusto",
        "piacere", "temperatura", "ambiente", "variante", "giornata", "supporto", "dose", "indicativa",
        "ricetta", "ricettario", "picco", "taglio", "muscolo", "stabilizzante", "addensante",
        "emulsionante"}),
    ("misura", "misura, tempo o fase di lavorazione (anche della birra)",
     {"anni", "mesi", "giorni", "min", "minuti", "ore", "cm", "diametro", "peso", "vol", "tds", "km", "zero",
      "w", "appena", "almeno", "riposo", "ammostamento", "risciacquo", "birrificazione", "sparging",
      "diluizione", "tourage", "tourrage", "sodio", "potassio"}),
    ("origine", "origine, certificazione, metodo di allevamento o specie del latte (il latte resta Latte)",
     _flessioni("biologic", "allevat", "selvatic", "cors")
     | {"bio", "dop", "igp", "doc", "docg", "stg", "allevamento", "terra", "aperto", "marino", "vaccino",
        "vaccina", "vaccini", "vaccine", "reggiano", "padano", "romano", "sardo", "siciliano", "sicilia",
        "calabrese", "toscano", "napoletano", "belga", "irlandese", "greco", "bronte", "digione", "modena",
        "pantelleria", "cetara", "mazara", "castelluccio", "piennolo", "london", "islay", "fossa", "cinese",
        "americano", "belgian", "german", "american", "romaneschi", "east", "kent", "styrian", "us",
        "reposado", "blended", "lbg", "botanico", "spada", "nobile"}),
    ("varieta", "varietà, cultivar, razza o ceppo dell'ingrediente nominato (luppoli e lieviti: nessun "
                "allergene)",
     {"taggiasche", "gaeta", "arborio", "carnaroli", "basmati", "cannellini", "borlotti", "shiitake",
      "sultanina", "chianina", "podolico", "veraci", "arabica", "cascade", "citra", "saaz",
      "mosaic", "amarillo", "fuggles", "hallertau", "hallertauer", "mittelfrüh", "goldings", "special",
      "wyeast", "wlp", "brettanomyces", "saccharomyces", "pastorianus"}),
    ("cottura_senza_aggiunte", "modo di cottura che non aggiunge un ingrediente (forno, griglia, piastra, brace, "
                               "vapore): «Patate al forno» "
                               "con patate, olio e rosmarino non è «da verificare» per «al forno» (28/12, dopo #871). Le "
                               "lavorazioni che aggiungono (gratinato, fritto, impanato, arrosto…) restano fuori; la pasta "
                               "«al forno» resta non determinabile per le diete (_pezzi_ignoti_pasta)",
     # NON «della casa», «dello chef», «del giorno»: dicono che la ricetta è del locale, cioè composizione ignota
     {"forno", "griglia", "piastra", "brace", "vapore"}),
    ("pianta", "pianta da cui viene un olio, uno zucchero o un miele, solo come qualificatore (da sola resta da "
               "verificare)",
     {"girasole", "canna", "palma", "agave", "millefiori", "fior", "fiori"}),
    ("sostituzione", "parole scritte da sostituzioni che NON riconoscono (_RE_FF_NON_RICONOSCE, "
                     "_FF_NON_RICONOSCE): provenienza, annata, granulometria",
     {"scozia", "nv", "granulato"}),
    ("estero", "gli stessi gruppi in inglese e spagnolo",
     {"fresh", "dried", "dry", "ground", "whole", "raw", "smoked", "sweet", "virgin", "dark", "white", "red",
      "black", "green", "small", "large", "chopped", "minced", "sliced", "unsalted", "salted", "seco", "seca",
      "molido", "molida", "entero", "entera", "blanco", "blanca", "negro", "negra", "rojo", "roja"}),
)
_QUALIFICATORI = frozenset(p for _g, _m, parole in _GRUPPI_QUALIFICATORI for p in parole)
# Tolte dall'elenco neutro nel giro 3 (N4), ognuna con il perché: possono sottintendere un ingrediente. Ora sono
# parole da spiegare come le altre (la voce resta «da verificare»); quelle di _RE_LAVORAZIONE_DA_VERIFICARE
# rendono la voce da verificare anche se un'altra regola le copre («melanzane impanate»: Glutine certo e da
# verificare, l'impanatura ha spesso uovo).
_QUALIFICATORI_TOLTI = {
    "gratinat": "gratinatura: formaggio, pangrattato, burro, besciamella",
    "dorat": "dorato in padella o al forno: burro, panatura, uovo («cipolla dorata» resta da verificare)",
    "fritt": "fritto: pastella o infarinatura, olio di frittura condiviso",
    "frittura": "frittura: pastella o infarinatura",
    "croccant": "croccante: panatura, granella, zucchero; «croccante» è anche un dolce (mandorle, arachidi)",
    "marinat": "marinatura: vino, salsa di soia, yogurt, senape",
    "speziat": "miscela di spezie: senape, sedano, glutine secondo marca",
    "aromatizzat": "aroma non dichiarato",
    "dolcificat": "dolcificante non dichiarato (latte condensato, miele)",
    "strapazzat": "strapazzato: uova, burro, latte",
    "frullat": "frullato: latte o yogurt («frullato» è anche la bevanda)",
    "chiarificat": "chiarifica dei brodi con albume; vini chiarificati con albume, caseina, colla di pesce",
    "fermentat": "fermentato: salamoie con salsa di pesce o gamberi (kimchi), koji",
    "rinfrescat": "lievito madre rinfrescato con farina",
    "precott": "prodotto industriale precotto: composizione da etichetta",
    "arrostit": "arrostito: burro, strutto, grasso di cottura",
    "arrosto": "arrosto: burro, strutto, fondo di cottura, vino",
    "cremos": "cremoso: panna, burro, formaggio",
    "piccant": "piccante: senape, salse piccanti composte",
    "light": "versione alleggerita: composizione da etichetta",
    "solubile": "solubile (caffè, cacao): spesso con latte in polvere o lecitina di soia",
    "istantaneo": "prodotto istantaneo: composizione da etichetta (purè con latte)",
    "vegetale": "versione vegetale di un prodotto animale: soia, frutta a guscio, avena",
    "vegetali": "come «vegetale»",
    "vegan": "prodotto vegano: soia, frutta a guscio, glutine secondo marca",
    "grassi": "grassi non dichiarati (burro, strutto)",
    "fondente": "da solo è il cioccolato fondente (latte e soia secondo marca) o la glassa fondente",
    "mare": "«di mare» sottintende pesce o molluschi («sale/acqua di mare» restano spiegati)",
    "pale": "malto (orzo) o birra «pale ale»: Glutine",
    "pilsner": "malto pilsner o birra: Glutine",
    "crystal": "malto crystal: Glutine",
    "monaco": "malto Monaco: Glutine",
    "munich": "malto Munich: Glutine",
    "vienna": "malto Vienna: Glutine",
    "carafa": "malto Carafa: Glutine",
    "caramunich": "malto Caramunich: Glutine",
    "carapils": "malto Carapils: Glutine",
    "weyermann": "malteria: da solo nomina un malto (Glutine)",
    "ale": "birra ale: Glutine",
    "lager": "birra lager: Glutine",
    "saison": "birra saison: Glutine",
    "weizen": "birra di frumento: Glutine",
    "witbier": "birra di frumento: Glutine",
    "tawny": "Porto tawny: vino, Solfiti",
    "magnum": "anche un gelato di marca (Latte) o un formato di bottiglia di vino",
}
# lavorazioni che di solito AGGIUNGONO ingredienti: la voce che le nomina resta «da verificare» anche se un'altra
# regola copre la parola («impanat» e «pastell» danno già il Glutine: l'uovo dell'impanatura no). «al burro»
# non serve qui: «burro» dà già il Latte certo.
_RE_LAVORAZIONE_DA_VERIFICARE = re.compile(
    r"\b(?:gratin\w*|dorat[oaie]|fritt[oaie]|frittur\w*|croccant[ei]|marinat\w*|speziat\w*|impanat\w*|"
    r"panat\w*|infarinat\w*|pastell\w*|glassat\w*|mantecat\w*|caramellat\w*|caramellizzat\w*|laccat\w*|"
    r"aromatizzat\w*|dolcificat\w*|strapazzat\w*|arrost\w*)\b")
# N1 (prezzo, giro 3): parole che il motore spiega SOLO in un contesto che ne chiarisce il senso
#   - «schiuma/germogli/stecca di X», «X in stecca»: forma dell'ingrediente nominato (da soli no: «germogli»
#     possono essere di soia, «stecca» di cioccolato);
#   - «(impasto)» da solo tra parentesi: il ruolo («zucchero (impasto)»); «vecchio impasto» resta da verificare;
#   - «vaniglia di Tahiti»: origine della vaniglia;
#   - «latte/ricotta/yogurt di pecora»: la specie del latte (il Latte resta certo); «formaggio di pecora» resta da
#     verificare come «formaggio di capra» (caglio);
#   - «sale/acqua di mare», «brodo vegetale» (vedi _QUALIFICATORI_TOLTI: «mare», «vegetale»).
_RE_CONTESTO_SPIEGATO = re.compile(
    r"\b(?:schium[ae]|germogl[io]|stecc(?:a|he))\s+(?:di|d')\s*(?=[a-zàâäèéêëìîïòóôöùûüç])|\bin\s+stecc(?:a|he)\b|"
    r"\(\s*impasto\s*\)|\bvaniglia\s+(?:di\s+|del\s+)?tahiti\b|"
    r"\b(?:latte|ricotta|yogurt)\s+(?:di\s+)?pecora\b|\b(?:sale|acqua)\s+(?:di\s+)?mare\b|"
    # «brodo vegetale» (sedano possibile da «brodo»): qui «vegetale» dice di cosa è fatto il brodo, non sostituisce
    # un prodotto animale come in «latte/panna/burro vegetale»
    r"\bbrod[oi]\s+vegetal[ei]\b")
_TESTE_DI = frozenset(("schiuma", "schiume", "germoglio", "germogli", "stecca", "stecche"))
# parole tolte dai neutri che, nella STESSA voce di un ingrediente che le spiega, non sottintendono altro: i nomi di
# malti, stili e ceppi accanto a «malto/lievito/birra» («Malto Pilsner», «Lievito Lager», «Lievito Weizen»: il
# Glutine viene dal malto), «magnum» accanto a «luppolo», «rinfrescato» accanto a «lievito madre» (la farina c'è
# già: Glutine certo), «fondente» accanto a «cioccolato/cacao/copertura» (le regole del cioccolato restano),
# «chiarificato» accanto a «burro» (burro fuso senza siero, nessuna aggiunta), «tawny» accanto a «porto».
_SPIEGATE_ACCANTO = (
    (frozenset(("malto", "malti", "lievito", "lieviti", "birra", "birre")),
     frozenset(("pale", "pilsner", "crystal", "monaco", "munich", "vienna", "carafa", "caramunich", "carapils",
                "weyermann", "ale", "lager", "saison", "weizen", "witbier"))),
    (frozenset(("luppolo", "luppoli")), frozenset(("magnum",))),
    (frozenset(("madre",)), frozenset(("rinfrescato", "rinfrescata", "rinfrescati", "rinfrescate"))),
    (frozenset(("cioccolato", "cioccolata", "cioccolati", "cacao", "copertura")), frozenset(("fondente", "fondenti"))),
    (frozenset(("burro",)), frozenset(("chiarificato",))),
    (frozenset(("porto",)), frozenset(("tawny",))),
)
_PAROLE_NON_INGREDIENTE = _PAROLE_FUNZIONE | _QUALIFICATORI


def _noti_per_iniziale():
    """{prima lettera: radici di _NOTI_SENZA_ALLERGENI dalla più lunga}: la prima che combacia è la più lunga."""
    out = {}
    for r in sorted(_NOTI_SENZA_ALLERGENI, key=len, reverse=True):
        out.setdefault(r[0], []).append(r)
    return {k: tuple(v) for k, v in out.items()}


_NOTI_PER_INIZIALE = _noti_per_iniziale()
_CHIAVI_COPERTURA = tuple(dict.fromkeys([k for ks in _MAPPA.values() for k in ks] + list(_POSSIBILI)
                                        + list(_PIATTI_GLUTINE + _PIATTI_UOVA + _PIATTI_LATTE)))
_REGEX_COPERTURA = tuple(re.compile(p) for ps in _MAPPA_PAROLA.values() for p in ps) \
    + (_RE_PAROLE_STRANIERE,) + tuple(r for _f, r, _v in _GENERICI)


# verifica interna #871, giro 3 (N5): un ingrediente noto spiega una parola solo se la parola è la sua radice più
# una DESINENZA FLESSIVA (elenco chiuso: italiano o/a/i/e, -hi/-he dopo c e g, -io/-ia/-ie, à/è accentate;
# inglese -s/-es; spagnolo -s/-es/-as/-os). Tutto il resto («risoni», «gingerbread», «coccoli», «fragolino»,
# «pollock», «teaspoon») è una parola diversa: ignota, salvo che un'altra regola la spieghi.
_DESINENZE_FLESSIVE = frozenset(("", "o", "a", "i", "e", "hi", "he", "io", "ia", "ie", "à", "è", "s", "es", "as",
                                 "os"))


def _forma_flessa(testo, fine):
    """Vero se le lettere che seguono la radice (che finisce a `fine`) fino alla fine della parola sono una
    desinenza flessiva."""
    m = _RE_PAROLA_CONTROLLO.match(testo, fine)
    return (m.group(0) if m else "") in _DESINENZE_FLESSIVE


def _parole_non_riconosciute(nome):
    """Le parole significative della voce che il motore NON spiega (vedi sopra), nell'ordine; [] = ogni parola
    è spiegata. Lavora sul testo normalizzato (dopo ambigui e sostituzioni), parola per parola. Costo lineare
    nella lunghezza (A2): ogni corrispondenza segna le parole che tocca, trovate per bisezione."""
    testo, _ambigui, _sost, tratti = _normalizza_con_parole(nome, traccia=True)
    parole = [(m.start(), m.end(), m.group(0)) for m in _RE_PAROLA_CONTROLLO.finditer(testo)]
    inizi = [a for a, _b, _p in parole]
    coperta = bytearray(len(parole))

    def _copri(a, b):                   # segna le parole che toccano i caratteri [a, b)
        i = bisect.bisect_right(inizi, a) - 1
        if i < 0 or parole[i][1] <= a:
            i += 1
        while i < len(parole) and parole[i][0] < b:
            coperta[i] = 1
            i += 1

    for chiave in _CHIAVI_COPERTURA:
        i = testo.find(chiave)
        while i >= 0:
            _copri(i, i + len(chiave))
            i = testo.find(chiave, i + 1)
    for rx in _REGEX_COPERTURA:
        for m in rx.finditer(testo):
            _copri(m.start(), m.end())
    for a, _b, p in parole:             # ingrediente semplice noto che comincia a questa parola
        noto = next((r for r in _NOTI_PER_INIZIALE.get(p[0], ()) if testo.startswith(r, a)
                     and _forma_flessa(testo, a + len(r))), None)
        if noto:
            _copri(a, a + len(noto))
    for m in _RE_CONTESTO_SPIEGATO.finditer(testo):     # parole spiegate solo in un contesto (giro 3)
        _copri(m.start(), m.end())
    presenti = {p for _a, _b, p in parole}
    for teste, spiegate in _SPIEGATE_ACCANTO:
        if teste & presenti and (teste != {"madre"} or "lievito madre" in testo):
            for i, (_a, _b, p) in enumerate(parole):
                if p in spiegate:
                    coperta[i] = 1
    # «per …»: l'uso, non la composizione («sale per la salsa», «farina per l'impasto», «olio per friggere»),
    # fino alla prima virgola, parentesi o barra
    for m in _RE_USO_VOCE.finditer(testo):
        _copri(m.start(), m.end())
    for a, b in tratti:                 # le parole scritte da una sostituzione che riconosce (solo quelle)
        _copri(a, b)
    # giro 3 (X5): nessun limite di lunghezza, passano solo le parole degli elenchi chiusi; (N6) le parole con
    # lettere non latine non sono mai spiegate
    return [p for i, (_a, _b, p) in enumerate(parole)
            if not coperta[i] and p not in _PAROLE_NON_INGREDIENTE and p not in _PAROLE_DA_SALTARE
            and p not in _TAGLI] + _parole_non_latine(testo)


def _riconosciuto(nome):
    if _pasta_da_verificare(nome):
        return False
    basso = " " + (nome or "").lower() + " "
    if _RE_NOODLES.search(_normalizza(basso)[0]):
        return False
    # revisione interna #871 (A6): formato nuovo di farina senza glutine («fusilli di riso»): da verificare
    # come su master (la farina è dichiarata, il resto dell'impasto no)
    if re.search(_RE_FORMATI_NUOVI_SG, basso):
        return False
    # verifica interna #871 (N1): ogni parola significativa deve essere spiegata (sostituisce la regola
    # «paneer + resto» della A1, che ne era un caso)
    if _parole_non_riconosciute(nome):
        return False
    # giro 3 (N4): una lavorazione che di solito aggiunge ingredienti lascia la voce da verificare; (N6) «lievito
    # per dolci/pizza…» è un prodotto diverso dal lievito, spiegato dalla regola «per …» solo in apparenza
    if _RE_LAVORAZIONE_DA_VERIFICARE.search(_RE_USO_VOCE.sub(" ", basso)) or _RE_LIEVITO_PER.search(basso):
        return False
    if _RE_PAROLE_STRANIERE.search(basso):
        resto = _RE_CONNETTIVI.sub(" ", _RE_PAROLE_STRANIERE.sub(" ", basso)).strip()
        if resto and re.search(r"\b(?:glutine|gluten)\b", basso):
            return False        # giro 3 (P2-b): «glutine di mais/riso», «glutine di frumento» da verificare
        if resto and _RE_FORMATI_NUOVI.search(resto):
            return False        # PR allergeni-procedimento: «egg noodles» resta da verificare come su master
        return True if not resto else _riconosciuto(resto)
    testo, ambigui, sostituito = _normalizza(nome)
    if ambigui or sostituito or _certi(testo) or (set(_possibili(testo)) - _POSSIBILI_NON_RICONOSCE_AID
                                                  if _RE_SOLO_ACETO.search(testo) else _possibili(testo)):
        return True
    # sul testo NORMALIZZATO (23/12): «pasta di peperoncino» → «peperoncino»
    parole = re.findall(r"[a-zàâäèéêëìîïòóôöùûüç]+", testo)
    parole = parole[_n_da_saltare(parole):]             # solo quantità/unità IN TESTA
    # taglio di carne in testa (23/12): «cosce di pollo» → «pollo», «spalla d'agnello» → «agnello»
    if len(parole) >= 3 and parole[0] in _TAGLI and parole[1] in _PREPOSIZIONI_TAGLIO:
        parole = parole[2:]
    # giro 3: «stecca di cannella», «germogli di ravanello» → decide quello che segue (_RE_CONTESTO_SPIEGATO)
    elif len(parole) >= 3 and parole[0] in _TESTE_DI and parole[1] in _PREPOSIZIONI_TAGLIO:
        parole = parole[2:]
    if not parole:
        return False
    # revisore 26/12 (PR #841): un nome generico di mare non è un ingrediente semplice noto, anche se
    # comincia con una radice dei «senza allergeni» («pescato» con «pesca» frutta, «insalata di
    # mare» con «insalat», «pomodorini allo scoglio» con «pomodor»): resta da verificare
    if any(rx.search(_RE_NON_GENERICO.sub(" ", testo)) for fam, rx, _v in _GENERICI if fam == "mare"):
        return False
    resto = " ".join(parole)
    return any(resto.startswith(r) for r in _NOTI_SENZA_ALLERGENI)


def _specie_di_mare(testo):
    """Vero se il testo (normalizzato) nomina una specie di mare: tolte le parole generiche
    (_RE_MARE_GENERICO: «pesce» da solo, «pesce misto», «frutti di mare»…), resta qualcosa che dà
    Crostacei, Pesce o Molluschi. Stesso criterio per il nome del piatto e per le voci tra parentesi."""
    return bool(_certi(_RE_MARE_GENERICO.sub(" ", testo)) & {2, 4, 14})


def _n_voci_parentesi(testo):
    """Quante voci ci sono, in tutto, nelle parentesi del testo (minuscolo); si ferma appena supera il tetto."""
    n = 0
    for gruppo in _gruppi_parentesi(testo):
        n += sum(1 for v in _RE_VOCI_PARENTESI.split(gruppo) if v.strip())
        if n > _MAX_VOCI_PARENTESI:
            break
    return n


def _composizione_esplicita(nome, famiglia=None):
    """Vero se OGNI parentesi dell'ingrediente è un elenco CHIUSO che dichiara la composizione
    (revisore 26/12, PR #841). Allora per la `famiglia` decidono le voci, non la parola generica; gli
    allergeni delle voci restano applicati (le voci fanno parte del testo analizzato da _certi e
    _possibili). Condizioni, tutte necessarie:
      1. c'è almeno una parentesi, e nessuna parentesi ha un segno di elenco aperto («es.», «circa»,
         «ecc.», «e altro», «tra cui», «misto», «vari», «…»: _RE_ELENCO_APERTO);
      2. ogni voce è RICONOSCIUTA dal motore come ingrediente (_riconosciuto: con allergeni, come
         «gamberetti», o senza, come «limone»): una voce ignota («zorbaflex») o una quantità
         («1 kg») = elenco non chiuso;
      3. nessuna voce è a sua volta un nome generico (_GENERICI: «pescato del giorno», «insalata di
         mare», «frutta secca»…);
      4. per i misti di mare (famiglia «mare») ogni voce è una specie di mare (_specie_di_mare): una
         voce che il motore conosce solo come cibo di terra («datteri» = frutto) non chiude un misto
         di pesce («pesce misto (gamberi, datteri)» resta con i Molluschi possibili)."""
    testo = (nome or "").lower()
    gruppi = _gruppi_parentesi(testo)
    if not gruppi:
        return False
    n_voci = 0
    for gruppo in gruppi:
        if _RE_ELENCO_APERTO.search(gruppo):
            return False
        voci = [v.strip() for v in _RE_VOCI_PARENTESI.split(gruppo) if v.strip()]
        if not voci:
            return False
        n_voci += len(voci)
        if n_voci > _MAX_VOCI_PARENTESI:       # A2 (#871): oltre, l'elenco non è una composizione dichiarata
            return False
        for voce in voci:
            norm = _RE_NON_GENERICO.sub(" ", _normalizza(voce)[0])
            if not _riconosciuto(voce):
                return False
            if any(rx.search(norm) for _f, rx, _v in _GENERICI):
                return False
            if famiglia == "mare" and not _specie_di_mare(norm):
                return False
    return True


def _generici(nome_piatto, nomi):
    """Allergeni POSSIBILI da ingredienti generici o misti (_GENERICI): {id: (termine, motivo)}.
    Non tocca i certi: aggiunge solo possibili."""
    trovati = {}

    def _aggiungi(testo, famiglie):
        for fam, rx, voci in _GENERICI:
            m = rx.search(testo) if fam in famiglie else None
            if m:
                for aid, motivo in voci:
                    trovati.setdefault(aid, (m.group(0).strip(), motivo))

    tutte = {fam for fam, _rx, _v in _GENERICI}
    testi = [_RE_NON_GENERICO.sub(" ", _normalizza(n)[0]) for n in nomi]
    for n, t in zip(nomi, testi):
        _aggiungi(t, {fam for fam in tutte if not _composizione_esplicita(n, fam)})
    nome = _RE_NON_GENERICO.sub(" ", _normalizza(nome_piatto or "")[0])
    if nome.strip():
        # il nome conta solo se gli ingredienti non nominano nessuna specie di mare. Le specie di un
        # elenco APERTO tra parentesi («pesce crudo (es. branzino, gamberi)») sono esempi, non la
        # composizione: non contano
        def _senza_esempi(t):
            return _sostituisci_parentesi(t, lambda g, tutto: " " if _RE_ELENCO_APERTO.search(g) else tutto)
        specie = any(_specie_di_mare(_senza_esempi(t)) for t in testi)
        _aggiungi(nome, tutte if not nomi else (set() if specie else {"mare"}))
    return trovati


# ── PROCEDIMENTO (PR allergeni-procedimento, audit 27/12, causa C1) ──────────────────────────────
# Prima l'allergene di una ricetta si calcolava solo dai NOMI degli ingredienti: «Accompagna con pane
# tostato», «aggiungi i gamberetti», «ricopri con la pasta di mandorle» restavano fuori. Ora, se il
# chiamante passa il procedimento, ogni frase passa dalle stesse regole degli ingredienti (_normalizza,
# _certi, _possibili, ambigui, _generici) e un allergene trovato lì e non dagli ingredienti entra SOLO tra
# i POSSIBILI, con il motivo «citato nel procedimento: "<frase>"». Il procedimento non toglie mai nulla:
# non cambia certi, possibili e «da verificare» degli ingredienti.
# Due filtri, tutti e due nel senso di non aggiungere un «da verificare» falso (nel dubbio resta):
#  1. negazioni in forma stretta e chiusa (_togli_negazioni; verifica interna #871, giro 3, N2bis): «senza X» a
#     fine frase o prima di punteggiatura («Servi senza burro.», «Senza burro, ma con olio»), «al posto di/del X»,
#     «invece di/del X», «anziché X», «se vuoi evitare X», «versione senza X» (e gli equivalenti en/es). Mai se la
#     stessa frase contiene un verbo che reintroduce l'ingrediente (aggiungi, unisci, incorpora, versa, metti…),
#     una condizione di tempo (finché, quando, prima, dopo, poi…), un «se … non» o un'altra negazione: «Non
#     aggiungere le uova finché…, poi uniscile», «Senza burro la salsa non lega: aggiungine» lasciano l'allergene
#     possibile. «non aggiungere/usare/mettere X», «niente X», «privo di X» non sono più negazioni. Il tratto negato
#     è UN nome (con articolo e «di …»: «senza farina di frumento») e prosegue solo con «né» («senza burro né
#     latte»); si ferma alla punteggiatura e a ogni altra parola. «senza» seguito da un verbo («senza bruciare il
#     burro») non è una negazione dell'ingrediente. La negazione vale solo per l'ingrediente INTERO (verifica
#     interna #871, N2): la parola negata deve dare lei l'allergene («senza grumi di farina», «senza l'aggiunta di
#     burro» non lo tolgono) e non deve essere seguita da un qualificatore o da un modo («servi senza panna
#     montata»: l'allergene resta possibile). «non serve» NON è una negazione (revisione interna #871, A3);
#  2. parole del procedimento che non nominano un ingrediente (_RE_FF_PROCEDIMENTO): «sale a grana
#     grossa», «lascia frollare», «grande come una noce», «impasta», «panetti».
# Revisione interna #871 (A4): tolto il terzo filtro («rimando a un ingrediente già in lista» per parola o
# prefisso). Sopprimeva l'allergene anche quando la voce in lista era una variante SENZA quell'allergene:
# «farina 00» con «farina di riso», «latte intero» con «latte di cocco», «ungi lo stampo con il burro» con
# «burro di cacao». Confrontato per famiglia dell'allergene (la voce in lista porta già quell'allergene) il
# filtro non serve: l'allergene è già tra i certi o i possibili degli ingredienti e il procedimento non lo
# aggiunge due volte (analizza_allergeni). Quindi una parola del procedimento che dà un allergene assente
# dagli ingredienti lo aggiunge sempre come possibile, anche se rimanda a una voce in lista («la farina» con
# «farina di ceci»): falso «da verificare» accettato, nessun falso negativo.
# Limite di lunghezza (A2): si leggono al più _MAX_CARATTERI_PROCEDIMENTO caratteri e _MAX_FRASI_PROCEDIMENTO
# frasi; oltre, la risposta lo dice tra le «informazioni insufficienti» (_frasi_procedimento).
# Limite (TEST-5): è un controllo lessicale; il lessico è quello degli ingredienti, quasi tutto italiano.
_MOTIVO_PROCEDIMENTO = {"it": 'citato nel procedimento: "{frase}"',
                        "en": 'mentioned in the method: "{frase}"',
                        "es": 'citado en el procedimiento: "{frase}"'}
_RE_FRASI = re.compile(r"(?<=[.!?;])\s+|\n+")
# Verifica interna #871, giro 3 (N2bis): nel procedimento una menzione toglie l'allergene SOLO con forme strette e
# chiuse. Gruppi:
#   senza      «senza X», «without X», «sin X»: solo se dopo X la frase finisce o c'è punteggiatura («Servi senza
#              burro.», «Senza burro, ma con olio.»). «Senza burro la salsa non lega» NON toglie;
#   sostituisci «al posto di/del X», «invece di/del X», «anziché X», «instead of X», «en lugar/vez de X»;
#   evita      «se vuoi/preferisci/desideri/devi evitare X», «if you want/need to avoid X»;
#   versione   «versione senza X», «version without X», «versión sin X».
# «non aggiungere/usare/mettere/unire X», «niente X», «privo di X» non tolgono più nulla («Non aggiungere le uova
# finché…, poi uniscile»).
_RE_INIZIO_NEGAZIONE = re.compile(
    r"\b(?:(?P<versione>versione\s+senza|version\s+without|versi[oó]n\s+sin)|"
    r"(?P<sostituisci>(?:al\s+posto|invece)\s+(?:dell'|d'|del|dello|della|dei|degli|delle|di)|anzich[eé]|"
    r"instead\s+of|en\s+lugar\s+de|en\s+vez\s+de)|"
    r"(?P<evita>se\s+(?:vuoi|preferisci|desideri|devi)\s+evitare|if\s+you\s+(?:want|need)\s+to\s+avoid)|"
    r"(?P<senza>senza|without|sin))(?:(?<=')|(?=\s))")
# ... e mai se la STESSA frase contiene un verbo che reintroduce l'ingrediente o una condizione di tempo. Verbi
# di aggiunta (it, en, es), in ogni forma e con i pronomi attaccati: aggiungi/aggiunta, unisci/unire, incorpora,
# versa (non «versione»), metti/messo, add, stir/fold/mix in, pour, put, combine, añade, agrega, echa, vierte,
# pon. Condizioni: finché, fino, quando, prima, dopo, poi, mentre, appena, until, when, before, after, then,
# once, while, hasta, cuando, antes, después, luego, mientras. «se … non», «if … not/n't», «si … no» sono coperti
# dalla regola più larga qui sotto: QUALUNQUE altra negazione nella frase blocca.
_RE_VERBO_AGGIUNTA = re.compile(
    r"\b(?:ri)?(?:aggiung\w*|aggiunt\w*|unisc\w*|unir\w*|unit[eoai]|uniam\w*|incorpor\w*|vers(?!ion)\w*|mett\w*|"
    r"mess[oaie]|add\w*|pour\w*|puts?|combin\w*|añad\w*|anad\w*|agreg\w*|ech[aeo]\w*|vert\w*|viert\w*|"
    r"pon|pone\w*|poner\w*)\b|\b(?:stir|fold|mix)\s+(?:\w+\s+)?in\b")
_RE_CONDIZIONE = re.compile(
    r"\b(?:finch[eé]|fino|quando|prima|dopo|poi|mentre|appena|until|when|before|after|then|once|while|hasta|"
    r"cuando|antes|despu[eé]s|luego|mientras)\b")
# più prudente della richiesta: una seconda negazione nella frase dice che l'ingrediente serve («Il soffritto non è
# lo stesso senza sedano», «Mai servire senza parmigiano», «Senza uova la carbonara non è carbonara»)
_RE_ALTRA_NEGAZIONE = re.compile(r"\b(?:non|not|no|nunca|mai|never|nemmeno|neanche|neppure)\b|n't\b")
# «senza X» seguito da una virgola toglie solo se dopo la virgola c'è un'alternativa («Senza burro, ma con olio»,
# «senza farina di frumento, solo con amido di mais»): «Senza sedano, carota e cipolla il soffritto è povero» no
_RE_DOPO_VIRGOLA_SENZA = re.compile(r"(?:ma|solo|soltanto|con|usando|usa|but|only|with|using|use|pero|sólo)\b")
_PUNTI_FINE_SENZA = frozenset(".!;)")       # «Senza burro?» è una domanda, non toglie


def _dopo_spazi(testo, i):
    """La prima posizione da `i` che non è uno spazio (al più 40 caratteri avanti: costo limitato, A2)."""
    pezzo = testo[i:i + 40]
    return i + len(pezzo) - len(pezzo.lstrip())


def _frase_reintroduce(testo):
    """Vero se la frase (minuscolo) contiene un verbo di aggiunta, una condizione di tempo o un'altra negazione
    (che copre anche «se … non»)."""
    return bool(_RE_VERBO_AGGIUNTA.search(testo) or _RE_CONDIZIONE.search(testo) or _RE_ALTRA_NEGAZIONE.search(testo))
_ARTICOLI_NEG = frozenset(("il", "lo", "la", "i", "gli", "le", "l'", "un", "una", "uno", "un'", "the", "any",
                           "el", "los", "las", "a"))
_PREPOSIZIONI_NEG = frozenset(("di", "d'", "del", "della", "dello", "dei", "degli", "delle", "dell'", "of", "de"))
# solo «né» prosegue la negazione (A3): «o», «e», «ma», «poi» la fermano («senza ghiaccio o latte»: il latte conta)
_CONTINUA_NEG = frozenset(("né", "ne", "nor", "ni"))
_NON_NOMI_NEG = frozenset(("finché", "finche", "quando", "se", "con", "in", "per", "fino", "until", "with", "when"))
_RE_VERBO = re.compile(r"(?:are|ere|ire|arl[aoie]|erl[aoie]|irl[aoie]|ando|endo|ing)$")
_RE_PAROLA_NEG = re.compile(r"[a-zàâäèéêëìîïòóôöùûüçñ0-9%-]+'?|[,.;:!?()\[\]«»\"]")
# N2 (verifica interna #871): la negazione vale solo per l'ingrediente INTERO. Se subito dopo il nome negato c'è
# una parola che lo qualifica (un qualificatore dell'elenco chiuso _QUALIFICATORI, un participio, «tutto»: «il
# burro freddo», «il latte tutto in una volta», «la farina tutta insieme», «la panna montata»), si nega una
# variante o un modo e l'allergene resta possibile. Anche «in una (sola) volta», «di colpo», «insieme» subito
# dopo indicano il modo. Un verbo dopo il nome («al posto del burro usa l'olio») chiude il tratto: la negazione
# resta.
_RE_QUALIFICA_NEG = re.compile(r"^(?:tutt[oaie]|intier[oaie]|\w+(?:at|it|ut)[oaie])$")
_RE_MODO_NEG = re.compile(r"(?:in\s+una\s+(?:sola\s+)?volta|in\s+un\s+(?:sol\s+)?colpo|di\s+colpo|"
                          r"tutt[oaie]\b|insieme\b|all'improvviso)")


def _nega_ingrediente_intero(testa, seguito, dopo):
    """Vero se il tratto negato è un ingrediente intero: la parola principale (`testa`) dà da sola un allergene
    («burro», «farina», «uova»; non «grumi», «pezzi», «aggiunta») e dopo il tratto c'è un confine (`seguito`
    None = punteggiatura o fine), non un qualificatore né un modo (`dopo` = il testo che segue)."""
    t = _normalizza(" " + testa + " ")[0]
    if not (_certi(t) or _possibili(t) or _normalizza(" " + testa + " ")[1]):
        return False
    if seguito is not None and (seguito in _QUALIFICATORI or _RE_QUALIFICA_NEG.search(seguito)):
        return False
    return not _RE_MODO_NEG.match(dopo.lstrip())


def _togli_negazioni(testo):
    """Il testo (minuscolo) senza i tratti negati (vedi sopra, filtro 1). Tratto negato: articolo
    facoltativo, UN nome, eventuali «di/del…» + nome («senza farina di frumento»), e i «né …» che
    seguono. Si ferma a tutto il resto: «senza glutine la farina» nega solo «glutine». Ogni tratto si toglie solo
    se nega l'ingrediente intero (N2, _nega_ingrediente_intero)."""
    togli, pos = [], 0
    testo = testo.replace("’", "'")         # una volta sola (A2: prima a ogni negazione, costo quadratico)
    inizi = list(_RE_INIZIO_NEGAZIONE.finditer(testo))
    if not inizi or _frase_reintroduce(testo):
        return testo                        # giro 3 (N2bis): verbo di aggiunta o condizione → nessun tratto tolto
    for m in inizi:
        if m.start() < pos:
            continue
        tratti, stato, inizio, fine, testa = [], "inizio", None, None, None
        seguito, chiuso, punto, dopo_punto = None, False, None, None
        for w in _RE_PAROLA_NEG.finditer(testo, m.end()):
            t = w.group(0)
            if not t[0].isalnum():
                punto, dopo_punto = t, w.end()
                break                                  # punteggiatura: il tratto negato finisce
            if t in _CONTINUA_NEG and stato == "nome":  # «senza burro né latte»
                tratti.append((inizio, fine, testa, t))
                stato = "inizio"
                continue
            if stato == "inizio" and (t in _ARTICOLI_NEG or t in _PREPOSIZIONI_NEG):
                continue
            if stato == "nome" and t in _PREPOSIZIONI_NEG:
                stato = "prep"
                continue
            if stato in ("inizio", "prep") and not (t in _ARTICOLI_NEG or t in _PREPOSIZIONI_NEG):
                if stato == "inizio" and (_RE_VERBO.search(t) or t in _NON_NOMI_NEG):
                    break                              # «senza bruciare il burro», «o finché»: non nega altro
                if stato == "inizio":
                    inizio, testa = w.start(), t
                stato, fine = "nome", w.end()
                continue
            seguito = t                                # la parola dopo il tratto (confine o qualificatore)
            break
        if stato == "nome":
            tratti.append((inizio, fine, testa, seguito))
            chiuso = True
        elif stato == "prep" and inizio is not None:
            tratti.append((inizio, fine, testa, None))
            chiuso = True
        # giro 3 (N2bis): «senza X» toglie solo se dopo X c'è punteggiatura o la fine della frase
        chiusa = not m.group("senza") or (bool(tratti) and tratti[-1][3] is None and (
            punto is None or punto in _PUNTI_FINE_SENZA
            or (punto == "," and _RE_DOPO_VIRGOLA_SENZA.match(testo, _dopo_spazi(testo, dopo_punto)))))
        for a, b, testa_t, seg in (tratti if chiusa else ()):
            if _nega_ingrediente_intero(testa_t, seg, testo[b:b + 40]):
                togli.append((a, b))
        if chiuso or tratti:
            pos = max(b for _a, b, _t, _s in tratti)
    out, i = [], 0
    for a, b in togli:
        out.append(testo[i:a])
        out.append(" ")
        i = b
    out.append(testo[i:])
    return "".join(out)


_RE_FF_PROCEDIMENTO = (
    # misurato sulle 1027 ricette (prima versione: 141 possibili, rilette una per una)
    (r"\b(?:una|in una|a una)\s+pasta\b(?!\s+(?:di\s+(?:semola|grano|farina)|fresca|secca|all'uovo|corta|lunga|"
     r"ripiena))", " una purea "),                                             # «frulla fino a una pasta liscia»
    (r"\bscolapasta\b", " colino "),
    (r"\b\w+grano\b", " "),                                                    # integrano, migrano
    (r"\b\w*appann\w*", " "),        # il bicchiere si appanna; \b: senza ancora costo quadratico (A2, #871)
    (r"\b(?:s|de)nocciol\w*", " "),                                              # snocciola le olive
    (r"\bnoccio(?:lo|li)\b", " seme "),                                          # il nocciolo dell'avocado
    (r"\b(?:colore|color|tono|profum\w*|sentor\w*|sapore|aroma|note)\s+(?:di\s+)?nocciola\b", " colore "),
    (r"\b(?:coppa|coppetta|bicchiere|calice)\s+(?:da\s+)?martini\b", " coppa "),  # il bicchiere, non il vermouth
    (r"\bforzat\w*", " "),                                                      # «forzata» contiene «orzata»
    (r"\bs?pennell\w*", " spazzola "),                                          # «spennella» contiene «penne»
    (r"\bsgran\w*", " "),                                                       # «sgrana» contiene «grana»
    (r"\b\w+gelat\w*", " freddo "),                                              # congelatore, surgelato
    (r"\b(?:sia|è|resta|rimane|diventa|ben)\s+gelat[oaie]\b", " freddo "),          # «il tin sia gelato al tatto»
    (r"\bpasta\s+(?:di\s+|d')(?=spezie|erbe|finocch|aromi|aglio|zenzer|peperoncin)", " "),   # pasta di spezie
    (r"\bcrepe\b(?=\s+(?:in|sulla|sulle|superficial))|\bformano\s+(?:delle\s+)?crepe\b", " crepa "),
    (r"\b(?:rosa|colore|color)\b[^.;]{0,20}?\bsalmone\b", " colore "),           # «rosa cipria-salmone»
    (r"\bgran[ae]\s+(?:grossa|grosso|fine|media|medio)\b", " grani "),        # sale a grana grossa
    (r"\bfroll(?:are|arla|arlo|atur\w*|at[aoie]|ando)\b", " riposare "),       # frollare la carne
    (r"\b(?:grande|grandi|grossa|grosse|grosso|grossi|dimensioni?|misura)\s+(?:come|di)\s+(?:una?\s+)?noc[ei]\b",
     " dimensione "),
    (r"\bimpast\w*", " lavora "),                                               # «impasta» contiene «pasta»
    (r"\bpanett[oi]\b", " palline "),                                           # panetti di impasto
)


# composizioni TIPICHE di preparazioni che nel procedimento sono quasi sempre quelle della ricetta stessa,
# fatte con gli ingredienti in lista («filtra il brodo», «fai un soffritto», «il ragù deve essere denso»):
# dal procedimento non si deducono (un brodo o un ragù pronti come ingrediente stanno nella lista)
_RE_POSSIBILI_NON_PROC = re.compile(r"\b(?:brodo|brodi|soffritt\w*|rag(?:ù|u'|u)|ragubolognese|ragunapoletano|ragugenovese)\b")


# Limiti del procedimento letto (revisione interna #871, A2). Sulle 1027 ricette di produzione il
# procedimento più lungo (JSON) ha 5.317 caratteri e 37 frasi: i limiti sono quasi 4 e 8 volte tanto. Oltre,
# si leggono i primi e la risposta lo dice («informazione insufficiente» sul procedimento): niente 400 sulla
# scheda o sul menu per una ricetta lunga, e nessun allergene presentato come cercato dove non lo è.
_MAX_CARATTERI_PROCEDIMENTO = 20_000
_MAX_FRASI_PROCEDIMENTO = 300
_MAX_PASSI_PROCEDIMENTO = 1_000
_PROCEDIMENTO_TRONCATO = {
    "it": ("procedimento", "procedimento troppo lungo: letti solo i primi {c} caratteri ({f} frasi); gli "
                           "allergeni citati nel resto non sono stati cercati, verificare a mano"),
    "en": ("method", "method too long: only the first {c} characters ({f} sentences) were read; allergens "
                     "mentioned in the rest were not checked, verify by hand"),
    "es": ("procedimiento", "procedimiento demasiado largo: solo se leyeron los primeros {c} caracteres ({f} "
                            "frases); los alérgenos citados en el resto no se buscaron, verificar a mano"),
}


def _testi_procedimento(procedimento):
    """I testi dei passi, nell'ordine: un testo, una lista di testi o di {testo|text}, e un solo livello di
    liste annidate (it + en/es concatenati dal client). Un livello più profondo dà None (non letto)."""
    passi = procedimento if isinstance(procedimento, (list, tuple)) else [procedimento]
    for passo in passi:
        for p in (passo if isinstance(passo, (list, tuple)) else (passo,)):
            if isinstance(p, dict):
                p = p.get("testo") or p.get("text") or ""
            if isinstance(p, (list, tuple, dict)):
                yield None
            elif isinstance(p, str):
                yield p


def _frasi_procedimento(procedimento):
    """Procedimento (lista di testi o di {testo}, oppure un testo; anche i campi en/es se il chiamante li
    passa) → (frasi nell'ordine senza doppioni, troncato). Si taglia il testo PRIMA di dividerlo in frasi
    (costo limitato anche con un testo enorme); troncato = parte del procedimento non letta."""
    frasi, viste, resto, troncato = [], set(), _MAX_CARATTERI_PROCEDIMENTO, False
    if procedimento is None:
        return frasi, troncato
    for n, passo in enumerate(_testi_procedimento(procedimento)):
        if passo is None:
            troncato = True
            continue
        if not passo.strip():
            continue
        if n >= _MAX_PASSI_PROCEDIMENTO or resto <= 0 or len(frasi) >= _MAX_FRASI_PROCEDIMENTO:
            troncato = True
            break
        if len(passo) > resto:
            passo, troncato = passo[:resto], True
        resto -= len(passo)
        for f in _RE_FRASI.split(passo):
            f = " ".join(f.split())
            if f and f.lower() not in viste:
                if len(frasi) >= _MAX_FRASI_PROCEDIMENTO:
                    troncato = True
                    break
                viste.add(f.lower())
                frasi.append(f)
    return frasi, troncato


def _da_procedimento(procedimento):
    """({id: (termine, frase)}, troncato): allergeni citati nel procedimento (vedi sopra), dalla prima frase
    che li nomina; troncato come in _frasi_procedimento."""
    trovati = {}
    frasi, troncato = _frasi_procedimento(procedimento)
    for frase in frasi:
        pulita = _togli_negazioni(" " + frase.lower() + " ")
        for pat, repl in _RE_FF_PROCEDIMENTO:
            pulita = re.sub(pat, repl, pulita)
        testo, ambigui, _ = _normalizza(pulita)
        termini = {aid: list(dict.fromkeys(ks)) for aid, ks in _certi_con_termini(testo, piatti=False).items()}
        poss = {aid: v for aid, v in _possibili(_RE_POSSIBILI_NON_PROC.sub(" ", testo)).items()}
        for aid, (termine, _motivo) in (list(ambigui.items()) + list(poss.items())
                                        + list(_generici("", [pulita]).items())):
            termini.setdefault(aid, []).append(termine)
        for aid, parole in termini.items():
            if aid not in trovati:
                trovati[aid] = (parole[0].strip(), frase)
    return trovati, troncato


def _frase_breve(frase, n=200):
    return frase if len(frase) <= n else frase[:n - 1].rstrip() + "…"


def analizza_allergeni(ingredienti, nome_piatto="", lang="it", procedimento=None):
    """Deduzione allergeni in TRE categorie (revisore 19/12 notte):
      - allergeni: presenza CERTA (per definizione o per legge) — è la lista di sempre;
      - possibili: presenza POSSIBILE (composizione che cambia per marca/ricetta, o termine
        ambiguo) — [{id, motivo, termine}];
      - informazione_insufficiente: ingrediente non riconosciuto o prodotto composto di cui
        serve l'etichetta — [{ingrediente, motivo}].
    `lang` (it|en|es, default it): lingua dei motivi e del warning (revisore 19/12, terzo giro).
    `procedimento` (facoltativo, PR allergeni-procedimento): se c'è, gli allergeni citati nei passi e non
    dagli ingredienti si aggiungono ai POSSIBILI (vedi _da_procedimento). Senza, esito identico a prima.
    Deterministica (non AI). È una PROPOSTA: la verifica finale spetta al ristoratore."""
    lang = _lingua(lang)
    # misura e taglio sulla STESSA stringa (verifica tetto #871: prima si misurava senza spazi in testa e si
    # tagliava con gli spazi, e un allergene dopo il taglio spariva senza dichiararlo)
    nome_piatto_intero = (nome_piatto or "").strip()
    piatto_lungo = len(nome_piatto_intero) > _MAX_CARATTERI_INGREDIENTE
    nome_piatto = nome_piatto_intero[:_MAX_CARATTERI_INGREDIENTE]
    nomi = _nomi_ingredienti(ingredienti)
    troncati = {n[:_MAX_CARATTERI_INGREDIENTE].lower() for n in _nomi_troppo_lunghi(ingredienti)}
    testo, ambigui, _ = _normalizza(" ".join([nome_piatto or ""] + nomi))
    certi = _certi(testo)
    possibili = {}
    togli, termine_pane = _pane_senza_glutine(nome_piatto, nomi, testo, certi)
    if togli:
        certi.discard(1)
        if termine_pane:
            possibili[1] = (termine_pane, _MOTIVO_PANE_SG)
    # revisione interna #871 (A1): «paneer» accanto a una parola ignota non perde il Glutine certo di master
    if any(_paneer_con_parola_ignota(t) for t in nomi + [nome_piatto or ""]):
        certi.add(1)
        possibili.pop(1, None)
    for aid, (termine, motivo) in (list(ambigui.items()) + list(_possibili(testo).items())
                                   + list(_generici(nome_piatto, nomi).items())):
        if aid not in certi and aid not in possibili:
            possibili[aid] = (termine, motivo)
    # verifica interna #867, giro 2 (N6): formato di pasta + «ripien…/farcit…» = pasta ripiena: Uova e
    # Latte possibili come tortellini e ravioli
    for nome in nomi:
        norm = _normalizza(nome)[0]
        m = _RE_RIPIENO.search(norm) if _RE_FORMATO_PASTA.search(norm) else None
        if m:
            for aid, motivo in ((3, _MOTIVO_RIPIENA), (7, _MOTIVO_RIPIENA_LATTE)):
                if aid not in certi and aid not in possibili:
                    possibili[aid] = (nome.strip(), motivo)
    insufficiente, visti = [], set()
    for nome in nomi:
        chiave = nome.lower()
        if chiave in visti or chiave in troncati:   # una voce troncata ha la sua riga dedicata, sotto
            continue
        visti.add(chiave)
        norm = _normalizza(chiave)[0]
        if (_RE_COMPOSTO.search(" " + chiave + " ") or _RE_COMPOSTO_LIQUORI.search(" " + chiave + " ")
                or _testa(chiave).startswith(_TESTE_COMPOSTO) or _RE_TESTA_AMARO.match(_testa(chiave))
                # N6: pasta ripiena (il ripieno non è dichiarato) e «crumbs» da solo = prodotto composto
                or _composto_ignoto(chiave)
                or (_RE_FORMATO_PASTA.search(norm) and _RE_RIPIENO.search(norm))):
            insufficiente.append({"ingrediente": nome, "motivo": _traduci_motivo(_MOTIVO_COMPOSTO, lang)})
        elif _RE_LIEVITO_PER.search(" " + chiave + " "):        # giro 3 (N6)
            insufficiente.append({"ingrediente": nome, "motivo": _traduci_motivo(_MOTIVO_COMPOSTO, lang)})
        elif _n_voci_parentesi(chiave) > _MAX_VOCI_PARENTESI:   # giro 3 (A2 bassa): oltre il tetto lo si dice
            insufficiente.append({"ingrediente": nome, "motivo": _traduci_motivo(_MOTIVO_TROPPE_VOCI, lang)})
        elif (_RE_LAVORAZIONE_DA_VERIFICARE.search(_RE_USO_VOCE.sub(" ", " " + chiave + " "))
              and not _riconosciuto(nome)):                     # giro 3 (N4)
            insufficiente.append({"ingrediente": nome, "motivo": _traduci_motivo(_MOTIVO_LAVORAZIONE, lang)})
        elif not _riconosciuto(nome):
            insufficiente.append({"ingrediente": nome,
                                  "motivo": _traduci_motivo(_MOTIVO_SCONOSCIUTO, lang)})
    if not nomi and (nome_piatto or "").strip():
        insufficiente.append({"ingrediente": nome_piatto.strip(),
                              "motivo": _traduci_motivo(_MOTIVO_SOLO_NOME, lang)})
    for lungo in _nomi_troppo_lunghi(ingredienti):      # #871: oltre il limite lo si dice, sempre
        insufficiente.append({"ingrediente": _frase_breve(lungo, 60),
                              "motivo": _traduci_motivo(_MOTIVO_INGREDIENTE_LUNGO, lang)})
    if piatto_lungo:                                    # verifica tetto #871: anche il nome del piatto
        insufficiente.append({"ingrediente": _frase_breve(nome_piatto_intero, 60),
                              "motivo": _traduci_motivo(_MOTIVO_INGREDIENTE_LUNGO, lang)})
    possibili = {aid: (termine, _traduci_motivo(motivo, lang))
                 for aid, (termine, motivo) in possibili.items()}
    if procedimento:
        dal_procedimento, troncato = _da_procedimento(procedimento)
        for aid, (termine, frase) in dal_procedimento.items():
            if aid not in certi and aid not in possibili:
                possibili[aid] = (termine, _MOTIVO_PROCEDIMENTO[lang].format(frase=_frase_breve(frase)))
        if troncato:        # A2 (#871): parte del procedimento non letta → lo si dice
            voce, motivo = _PROCEDIMENTO_TRONCATO[lang]
            insufficiente.append({"ingrediente": voce, "motivo": motivo.format(
                c=f"{_MAX_CARATTERI_PROCEDIMENTO:,}".replace(",", "." if lang != "en" else ","),
                f=_MAX_FRASI_PROCEDIMENTO)})

    warning = None
    if 12 in certi and any(k in testo for k in ("vino", "prosecco", "spumante", "champagne", "aperol", "campari", "vermouth", "martini", "bitter")):
        warning = _WARNING_TR["solfiti"][lang]
    _nomi = {a["id"]: a[lang] for a in ALLERGENI_UE}
    if possibili:
        per = _WARNING_TR["per"][lang]
        righe = "; ".join(f"{_nomi[aid]} (#{aid}) {per} «{termine}»: {motivo}"
                          for aid, (termine, motivo) in sorted(possibili.items()))
        avviso = _WARNING_TR["possibile"][lang] + righe + "."
        warning = (warning + " " + avviso) if warning else avviso
    if insufficiente:
        righe = "; ".join(f"«{v['ingrediente']}» ({v['motivo']})" for v in insufficiente)
        avviso = _WARNING_TR["insufficiente"][lang] + righe + "."
        warning = (warning + " " + avviso) if warning else avviso
    return {
        "allergeni": sorted(certi),
        "possibili": [{"id": aid, "motivo": motivo, "termine": termine}
                      for aid, (termine, motivo) in sorted(possibili.items())],
        "informazione_insufficiente": insufficiente,
        "warning": warning,
    }


def deduci_allergeni(ingredienti, nome_piatto=""):
    """Dato un elenco di ingredienti (stringhe o dict con 'nome') + opzionale il nome del piatto,
    deduce gli allergeni UE. Ritorna (allergeni_ids, warning): gli id sono SOLO i CERTI; i
    possibili e l'informazione insufficiente sono nel testo del warning (dettaglio completo in
    analizza_allergeni). Firma invariata: la usano menu builder, nutrizionale e deduci_dieta.
    IMPORTANTE: deduce anche dal NOME DEL PIATTO (una pizza HA glutine anche se 'farina' non è
    scritta negli ingredienti). È una PROPOSTA: la verifica finale spetta al ristoratore."""
    r = analizza_allergeni(ingredienti, nome_piatto=nome_piatto)
    return r["allergeni"], r["warning"]


# Avvertenza: la deduzione è una PROPOSTA, la verifica finale spetta al ristoratore.
# Il testo base italiano è quello già restituito da /v1/allergeni/deduci (ora anche en/es).
_DISCLAIMER = {
    "it": "Deduzione automatica dagli ingredienti. Il ristoratore deve verificare e "
          "confermare: la responsabilità legale della dichiarazione allergeni è sua.",
    "en": "Automatic deduction from the ingredients. The restaurateur must check and "
          "confirm: the legal responsibility for the allergen declaration is theirs.",
    "es": "Deducción automática a partir de los ingredientes. El restaurador debe verificar y "
          "confirmar: la responsabilidad legal de la declaración de alérgenos es suya.",
}
# Aggiunte (revisore 19/12 notte): un client che legge solo `allergeni` non deve scambiare una
# lista vuota o parziale per "sicuro".
_DISCLAIMER_VUOTO = {
    "it": "Nessun allergene individuato: non vuol dire che il piatto ne sia privo.",
    "en": "No allergen found: this does not mean the dish is free of allergens.",
    "es": "No se ha encontrado ningún alérgeno: no significa que el plato no los contenga.",
}
# revisore 26/12 (PR #841): «un avviso di possibile presenza non equivale a una dichiarazione legale
# di presenza o di assenza; la fonte decisiva resta la composizione reale e documentata»
_DISCLAIMER_INCOMPLETO = {
    "it": "Attenzione: «allergeni» elenca solo quelli certi; ci sono allergeni possibili o "
          "ingredienti da verificare (vedi «warning»). Controllare le etichette prima di dichiarare. "
          "Un allergene possibile non è una dichiarazione di presenza né di assenza: decide la "
          "composizione reale e documentata del prodotto usato.",
    "en": "Warning: «allergeni» lists only the certain ones; there are possible allergens or "
          "ingredients to check (see «warning»). Check the labels before declaring. "
          "A possible allergen is not a declaration of presence or absence: the actual, documented "
          "composition of the product used decides.",
    "es": "Atención: «allergeni» solo enumera los seguros; hay alérgenos posibles o ingredientes "
          "por verificar (ver «warning»). Comprobar las etiquetas antes de declarar. "
          "Un alérgeno posible no es una declaración de presencia ni de ausencia: decide la "
          "composición real y documentada del producto utilizado.",
}
_DISCLAIMER_NON_CALCOLATI = {
    "it": "Allergeni non calcolati: non vuol dire che non ce ne siano. Il ristoratore deve "
          "verificare e confermare.",
    "en": "Allergens not calculated: this does not mean there are none. The restaurateur must "
          "check and confirm.",
    "es": "Alérgenos no calculados: no significa que no los haya. El restaurador debe verificar "
          "y confirmar.",
}


def _disclaimer(lang, r):
    testo = _DISCLAIMER[lang]
    if r["possibili"] or r["informazione_insufficiente"]:
        return testo + " " + _DISCLAIMER_INCOMPLETO[lang]
    if not r["allergeni"]:
        return testo + " " + _DISCLAIMER_VUOTO[lang]
    return testo


def _risposta_allergeni(r, lang):
    """Chiavi di sempre (allergeni = solo certi, dettaglio, warning) + le due nuove."""
    _map = {a["id"]: a for a in ALLERGENI_UE}
    return {
        "allergeni": r["allergeni"],
        "dettaglio": [{"id": i, "nome": _map[i][lang], "icona": _map[i]["icona"]}
                      for i in r["allergeni"] if i in _map],
        "allergeni_possibili": [{"id": p["id"], "nome": _map[p["id"]][lang],
                                 "icona": _map[p["id"]]["icona"], "motivo": p["motivo"],
                                 "termine": p["termine"]} for p in r["possibili"]],
        "informazione_insufficiente": r["informazione_insufficiente"],
        "warning": r["warning"],
    }


@bp_allergeni.route("/v1/allergeni/lista", methods=["GET"])
def lista_allergeni():
    """I 14 allergeni UE con nome nella lingua richiesta e icona. ?lang=it|en|es"""
    lang = (request.args.get("lang") or "it").strip().lower()
    if lang not in ("it", "en", "es"):
        lang = "it"
    return jsonify({"allergeni": [{"id": a["id"], "nome": a[lang], "icona": a["icona"]} for a in ALLERGENI_UE],
                    "fonte": "Regolamento UE 1169/2011 - Allegato II"})


# caratteri del JSON del procedimento in /v1/allergeni/deduci: oltre, 400 (un corpo così non è una ricetta: 19
# volte il procedimento più lungo delle 1027). Sotto, il motore legge al più _MAX_CARATTERI_PROCEDIMENTO
# caratteri e dice se ha tagliato (revisione interna #871, A2): stessa regola della GET ricetta e del menu.
_MAX_PROCEDIMENTO = 100_000


def _procedimento_della_riga(riga):
    """Procedimento della ricetta (it, e en/es se le colonne ci sono e sono piene): JSONB su Postgres,
    testo JSON su SQLite. Un testo che non è JSON vale come testo."""
    passi = []
    for campo in ("procedimento", "procedimento_en", "procedimento_es"):
        v = riga.get(campo)
        if isinstance(v, str):
            try:
                v = json.loads(v)
            except ValueError:
                pass
        if v:
            passi.extend(v if isinstance(v, list) else [v])
    return passi


@bp_allergeni.route("/v1/allergeni/deduci", methods=["POST"])
def deduci():
    """Deduce gli allergeni da una lista di ingredienti. Body: {ingredienti:[...], lang?, procedimento?}
    Il vantaggio competitivo: deduzione dagli INGREDIENTI reali, non da una foto del menu.
    `procedimento` (facoltativo, PR allergeni-procedimento): lista di passi (testi o {testo}) o un testo.
    Chi non lo passa (Cifra, contratto matter-cifra/v0) riceve esattamente la risposta di prima.
    Oltre 20.000 caratteri si leggono i primi e la risposta lo segnala in `informazione_insufficiente`;
    oltre 100.000 (JSON) 400."""
    body = request.json or {}
    ingredienti = body.get("ingredienti", [])
    nome_piatto = body.get("nome_piatto", "") or body.get("nome", "")
    # lingua it/en/es, altrimenti it (come /nodo dopo #795); un valore non testuale vale it
    lang = body.get("lang")
    lang = lang.strip().lower() if isinstance(lang, str) else "it"
    if lang not in ("it", "en", "es"):
        lang = "it"
    # LEGALE: se 'ingredienti' arriva come stringa, iterare sui caratteri produce allergeni
    # spuri/mancanti in silenzio. Su una funzione di legge va rifiutato esplicitamente.
    if ingredienti and not isinstance(ingredienti, list):
        return jsonify({"errore": "'ingredienti' deve essere una lista"}), 400
    if not ingredienti and not nome_piatto:
        return jsonify({"errore": "ingredienti mancanti"}), 400
    procedimento = body.get("procedimento")
    if procedimento is not None and not isinstance(procedimento, (list, str)):
        return jsonify({"errore": "'procedimento' deve essere una lista o un testo"}), 400
    if procedimento is not None and len(json.dumps(procedimento, ensure_ascii=False)) > _MAX_PROCEDIMENTO:
        return jsonify({"errore": "'procedimento' troppo lungo"}), 400
    r = analizza_allergeni(ingredienti, nome_piatto=nome_piatto, lang=lang, procedimento=procedimento)
    # `allergeni` resta = SOLO i certi (compatibilità: Cifra, frontend, menu). Le chiavi nuove
    # `allergeni_possibili` e `informazione_insufficiente` si aggiungono; il disclaimer dice
    # esplicitamente quando la lista non basta, nella lingua richiesta (revisore 19/12 sera).
    risposta = _risposta_allergeni(r, lang)
    risposta["disclaimer"] = _disclaimer(lang, r)
    return jsonify(risposta)


@bp_allergeni.route("/v1/ricetta/<rid>/allergeni", methods=["GET"])
def allergeni_ricetta(rid):
    """Allergeni dedotti dagli ingredienti di una ricetta e dal suo procedimento. ?lang="""
    from db import carica_grafo
    import json as _j
    lang = (request.args.get("lang") or "it").strip().lower()
    if lang not in ("it", "en", "es"):
        lang = "it"
    db = carica_grafo()
    try:
        # SELECT *: procedimento_en/_es ci sono solo dove la migrazione delle lingue è passata
        row = db.execute("SELECT * FROM ricette WHERE id=?", (rid,)).fetchone()
        if not row:
            # anche qui l'avvertenza: nessun calcolo non vuol dire nessun allergene
            return jsonify({"errore": "ricetta non trovata",
                            "disclaimer": _DISCLAIMER_NON_CALCOLATI[lang]}), 404
        riga = {k: row[k] for k in row.keys()} if hasattr(row, "keys") else {"ingredienti": row[0]}
        ing_raw = riga.get("ingredienti")
        ings = ing_raw if isinstance(ing_raw, list) else (_j.loads(ing_raw) if ing_raw else [])
        # PR allergeni-procedimento: anche il procedimento (solo possibili in più, mai tolto nulla)
        r = analizza_allergeni(ings, lang=lang, procedimento=_procedimento_della_riga(riga))
        # SEMPRE l'avvertenza (decisione del revisore 19/12): anche con lista vuota.
        risposta = {"ricetta_id": rid}
        risposta.update(_risposta_allergeni(r, lang))
        risposta["disclaimer"] = _disclaimer(lang, r)
        return jsonify(risposta)
    except Exception as e:
        # LEGALE (Reg. UE 1169/2011): un errore NON deve mai sembrare "nessun allergene".
        # Il frontend legge il 200 come lista vuota -> un guasto DB nasconderebbe gli allergeni.
        # Allergene omesso per un errore = responsabilita' legale. Mai 200 senza allergeni dedotti.
        return jsonify({"stato": "error",
                        "errore": "impossibile dedurre gli allergeni (errore interno): riprova",
                        "dettaglio": _testo_errore(e),
                        "disclaimer": _DISCLAIMER_NON_CALCOLATI[lang]}), 500


# ── FILTRI DIETETICI (come One2One: vegano/vegetariano/senza glutine/senza lattosio) ──
# Dedotti dagli ingredienti. Ingredienti "esclusori" per ogni regime.
# stem condivisi: carne/selvaggina e pesce/mare. Usati sia per vegano sia per vegetariano.
# Marcare con stem (es. "cozz" prende cozza/cozze) e abbondare: una sovra-esclusione è
# conservativa (al massimo si perde un badge), il pericolo è solo il falso-vegano sul pesce.
_CARNE = ("carne", "manzo", "vitello", "vitella", "bovin", "maiale", "suin", "pollo", "pollame",
    "tacchino", "agnello", "abbacchio", "capretto", "montone", "coniglio", "lepre", "cinghial",
    "cervo", "capriol", "daino", "quaglia", "faraona", "anatra", "anatr", "oca", "piccion",
    "struzzo", "guancial", "pancett", "prosciutt", "salame", "salsicc", "nduja", "'nduja", "lardo",
    "speck", "strutto", "trippa", "fegat", "rognon", "animell", "cotechin", "zampon", "mortadell",
    "bresaol", "culatell", "wurstel", "wurstl", "hamburger", "bolognese", "ragu di carne",
    "ragù di carne", "brodo di carne", "fondo di carne", "gelatina", "sugna", "ciccioli")
_PESCE = ("pesce", "pescat", "acciug", "alici", "salmone", "tonno", "gamber", "cozz", "vongol",
    "calamar", "polpo", "polipo", "seppi", "mollusc", "crostace", "frutti di mare", "branzin",
    "spigola", "orata", "ricciol", "merluzz", "baccal", "stoccafiss", "sgombr", "sardin", "sardell",
    "ostric", "scamp", "astic", "aragost", "granch", "riccio di mare", "ricci di mare", "totano",
    "moscardin", "cannolicch", "tellin", "fasolar", "pesce spada", "cerni", "dentic", "sarag",
    "triglia", "rombo", "sogliol", "nasell", "anguill", "capiton", "aringa", "trota", "persico",
    "storion", "cavial", "bottarga", "surimi", "colatura", "garum", "fumetto", "brodo di pesce",
    "lumac", "chiocciol", "rana pescatr")
_LATTICINI_UOVA = ("uovo", "uova", "tuorlo", "albume", "latte", "burro", "panna", "formagg",
    "parmigian", "pecorino", "mozzarella", "fiordilatte", "fior di latte", "ricotta", "mascarpone",
    "gorgonzola", "yogurt", "miele", "provolone", "caciocavallo", "scamorza", "fontina", "grana",
    "burrata", "stracciatella", "taleggio", "asiago", "emmental", "groviera", "robiola", "crescenza",
    "squacquer", "feta", "halloumi", "ghee", "kefir", "stracchino", "caciotta", "toma")
_NON_VEGANO = _CARNE + _PESCE + _LATTICINI_UOVA
# 27/12 (registro del revisore): radici corte che a sottostringa negli ingredienti toglievano il
# bollino per una parola che le contiene: «oca» in avocado, focaccia, tapioca, caciocavallo, tocai;
# «pollo» in cipollotto; «astic» in pasticcera; «cozz» in scozzese; «grana» in melagrana;
# «uova»/«uovo» in nuova/nuovo. NON «tellin» (revisione interna #867, D1): a inizio parola i
# «tortellini in brodo/ai funghi/di zucca» diventavano vegani; resta a sottostringa come su master
# (Valtellina perde il bollino come prima). Queste valgono solo a inizio parola («petto d'oca»,
# «brodo di pollo» restano). Per le radici di pesce e uova resta comunque la rete degli allergeni
# certi (astice, cozze, uova, grana danno l'allergene). NON «orata» («dorata»,
# «decorata»): a inizio parola «torta decorata» e «panatura dorata» diventerebbero vegane, ma la
# loro composizione non è nota (uova, burro): resta a sottostringa, il bollino resta tolto.
_RADICI_A_INIZIO_PAROLA = frozenset(("oca", "pollo", "astic", "cozz", "grana", "uova", "uovo"))
_NON_VEGETARIANO = _CARNE + _PESCE

# NOMI GENERICI O DI MARCA (revisore 19/12, corsia veloce): dal solo nome non si conosce la
# composizione del prodotto usato, quindi NON si afferma «vegano». La Nutella contiene latte;
# il torrone di solito albume e miele; le creme di nocciole spesso latte; gli amaretti albume.
# Regole a confini di parola: «torrontés» (vitigno) e «amaretto» (liquore) non sono toccati.
# Tocca solo il bollino vegano: vegetariano, senza glutine e senza lattosio restano come prima.
_COMPOSIZIONE_IGNOTA_VEGANO = (
    (re.compile(r"\bnutella\b"), "nutella"),
    (re.compile(r"\btorron(?:e|i|cino|cini)\b"), "torrone"),
    (re.compile(r"\bcrem[ae]\s+(?:di|alla|alle)\s+nocciol[ae]\b"), "crema di nocciole"),
    (re.compile(r"\bamaretti\b"), "amaretti"),
)


def _nomi_composizione_ignota(testo):
    """Nomi generici/di marca presenti nel testo (minuscolo) per cui il vegano non è affermabile."""
    return [nome for rx, nome in _COMPOSIZIONE_IGNOTA_VEGANO if rx.search(testo)]


# NOMI GENERICI O DI PIATTI COMPOSTI (#807, revisore 19/12, stessa prudenza del bollino vegano):
# dal solo nome alcuni badge dieta NON si affermano se il prodotto/piatto tipicamente contiene
# quell'elemento. Nel dubbio il badge non si dà. Tocca SOLO i badge dieta, non gli allergeni.
# Ogni riga dice quali badge nega e perché; il «vegano» si nega solo dove la composizione tipica
# lo giustifica (nessuna regola generale, revisore 19/12 notte). Tenute solo le righe che cambiano
# qualcosa rispetto alla mappa allergeni della #797 (nutella, tiramisù, cannolo: già coperti).
# Regole a confini di parola: «cannolicchi», «baba ganoush», «colombaccio» non sono toccati.
_COMPOSIZIONE_IGNOTA_DIETA = (
    # creme spalmabili: spesso latte, composizione secondo marca (la #797 copre «crema di/alla
    # nocciola/e»: qui anche «creme di», «crema alle»)
    (re.compile(r"\bcrem[ae]\s+(?:di|alla|alle)\s+nocciol[ae]\b"), ("senza_lattosio",)),
    # guanciale o pancetta, uova, pecorino. Il vegano va negato esplicitamente: altrimenti
    # «vegetariano or vegano» rimetterebbe il vegetariano a vero
    (re.compile(r"\bcarbonar[ae]\b"), ("vegetariano", "vegano")),
    # besciamella (latte, burro) e parmigiano
    (re.compile(r"\blasagn[ae]\b"), ("senza_lattosio", "vegano")),
    # impasto con uova e burro (la #797 non dà uova per «baba» senza accento)
    (re.compile(r"\bbab[aà]\b(?!\s+gh?anou)"), ("vegano",)),
    # strutto nell'impasto tradizionale; ricotta nel ripieno. Vegano negato esplicitamente per
    # tenere negato il vegetariano anche se cambiasse la mappa allergeni
    (re.compile(r"\bsfogliatell[ae]\b"), ("vegetariano", "vegano")),
    # ricotta e uova
    (re.compile(r"\bpastier[ae]\b"), ("vegano",)),
    # farina; burro (e spesso uova) nell'impasto
    (re.compile(r"\bcornett[oi]\b"), ("senza_glutine", "vegano")),
    (re.compile(r"\bcroissants?\b"), ("vegano",)),
    # lievitati con burro e uova per legge (DM 22/7/2005)
    (re.compile(r"\bpanetton(?:e|i|cin[oi])\b"), ("senza_lattosio", "vegano")),
    (re.compile(r"\bpandor[oi]\b"), ("vegano",)),
    (re.compile(r"\bcolomb[ae]\b"), ("vegano",)),
    # pesto classico: parmigiano e/o pecorino
    (re.compile(r"\bpest[oi]\b"), ("vegano",)),
)


def _regimi_non_affermabili(testo):
    """Regimi (chiavi di deduci_dieta) che dal solo nome nel testo (minuscolo) non si affermano."""
    negati = set()
    for rx, regimi in _COMPOSIZIONE_IGNOTA_DIETA:
        if rx.search(testo):
            negati.update(regimi)
    return negati


# ── DIETE CONSERVATIVE (ramo diete-conservative, difetto trovato con la #841) ─────────────────
# Prima «vegano/vegetariano» si davano per ESCLUSIONE: bastava che nel testo non ci fosse una radice
# delle liste qui sopra. Così «insalata di mare» (riconosciuta come «insalat»), «paella», «cacciucco»
# (non riconosciuti) e qualunque ingrediente ignoto risultavano vegani. Una dieta dichiarata deve
# essere conservativa come gli allergeni: «non trovato» ≠ «vegano». Regole nuove, che possono solo
# TOGLIERE un bollino (mai darne uno che prima non c'era):
#  1. ogni ingrediente deve essere riconosciuto (nessuna voce in «informazione_insufficiente» di
#     analizza_allergeni: non riconosciuto o prodotto composto) → altrimenti «non determinabile»;
#  2. un allergene POSSIBILE di origine animale toglie il bollino come già fa il certo: 2, 3, 4, 7,
#     14 per il vegano; crostacei (2), pesce (4), molluschi (14) anche per il vegetariano (prima il
#     vegetariano non guardava gli allergeni: «cacciucco» con Pesce certo restava vegetariano);
#  3. nomi generici di mare (stesso elenco della #841, qui senza eccezioni: la paella valenciana e
#     il brodetto romano sono di carne), di carne e salumi, di formaggio (solo vegano) escludono;
#  4. il nome del piatto, se passato, conta come gli ingredienti (radici, generici, allergeni).
# Stato per regime: «si» | «no» (escluso da un ingrediente, un allergene o un nome) | «non
# determinabile» (manca un dato). Il bollino (booleano, forma di sempre) è vero solo con «si».
_RE_DIETA_MARE = re.compile(
    r"\bpesc[ei]\s+mist[oi]\b|\bmist[oi]\s*(?:di\s+)?(?:mare|pesce|pesci)\b|\bmix\s+(?:di\s+)?(?:mare|pesce)\b|"
    r"\bpescat[oi]\b|\bbrodett[oi]\b|\bcacciucc\w*|\bbouillabaisse\b|\bcioppino\b|\bcaldeirada\b|"
    r"\bzarzuela\b|\bpaella\b|\bmarinera\b|\bparanza\b|"
    r"\bfritt(?:o|i|ura|ure|urina)\s+mist[oaie]\b(?!\s+(?:di\s+verdur\w*|vegetal\w*|dolce))|"
    r"\b(?:insalat|antipast|crud|carpacc|tartare|grigliat|tris|degustazion|risott|spaghett|linguin|"
    r"paccher|tagliolin|scialatiell|fregol|pasta|piatt|plateau|tagliere|sapori|zupp|brod|sugh?|ragù|"
    r"crem|vellutat|fond)\w*\s+di\s+mare\b|\bscogli[oe]\b|\bpescator[ae]\b|\bseafood\b|"
    r"\bfrutt[oi]\s+di\s+mare\b|\bfruits?\s+de\s+mer\b|\bmariscos?\b|\bbisque\b|"
    r"\b(?:tartuf|datter)[oi]\s+di\s+mare\b|\bbagoong\b")
# preparazioni senza composizione dichiarata il cui ripieno/condimento tipico è carne o pesce:
# valgono solo se NON seguite da «di/al/con…» (lì decide quello che segue: «polpette di melanzane»)
_DIETA_SPEC = r"(?!\s+(?:di|d'|al|alla|alle|ai|agli|allo|con|in)\b)"
_RE_DIETA_CARNE = re.compile(
    r"\bragù\b|\bragu\b|\bsalum[ie]\b|\baffettat[io]\b|\binsaccat\w*|\bcapocoll\w*|\bsoppressat\w*|"
    r"\bfinocchiona\b|\bsalamin[oi]\b|\bchorizo\b|\bjam[oó]n\b|\bpata\s+negra\b|\bporchett\w*|"
    r"\bciauscol\w*|\bcacciatorin\w*|\bcoppa\s+(?:di\s+testa|piacentin\w*|stagionat\w*)|\blonza\b|"
    r"\bossobuc\w*|\bossibuch\w*|\bsaltimbocca\b|\bbrasato\b|\bbollito\s+misto\b|\barrosticin\w*|"
    r"\bkebab\b|\bgyros\b|\bshawarma\b|\bd[oö]ner\b|\bfondo\s+bruno\b|\bdemi[- ]?glace\b|"
    r"\bglace\s+de\s+viande\b|\bjus\b|\bmidollo\b|\bfrattaglie\b|\bnervett\w*|\blampredott\w*|"
    r"\bpajata\b|\bcoten\w*|\bcotic[ah]\w*|\bcassoeula\b|\bcasoeula\b|\bamatrician\w*|\bgricia\b|\bputtanesc\w*|"
    r"\bascolan\w*|\bnizzard\w*|\bcaesar\b|\bmilanese\b|"
    r"\b(?:ziti|paccheri|mezzani|candele|pasta|ragù|sugo|salsa)\s+(?:alla\s+)?genovese\b|"
    r"\bcocciniglia\b|\bcarminio\b|\be\s?120\b|"
    # revisione interna #867: uova alla scozzese / Scotch egg (salsiccia); tortellini in brodo
    # (ricetta depositata a Bologna: maiale, prosciutto, mortadella, vedi _RE_COMPOSIZIONE_IGNOTA_VOCE)
    + _RE_UOVA_SCOZZESI + r"|\btortellin\w*\s+in\s+brodo\b|"
    r"\b(?:polpett|cotolett|scaloppin|spezzatin|tortellin|cappellett|agnolott|anolin|ripien)\w*\b"
    + _DIETA_SPEC + r"|\b(?:ham)?burger\b" + _DIETA_SPEC + r"(?<!veg burger)(?<!veggie burger)")
# formaggi e altri prodotti animali che non sono carne né pesce: tolgono solo il vegano
_RE_DIETA_NON_VEGANO = re.compile(
    r"\bcacio\b|\bcaprino\b|\bbrie\b|\bcamembert\b|\bcheddar\b|\bphiladelphia\b|\bquartirolo\b|"
    r"\bmontasio\b|\bcastelmagno\b|\bprovol\w*|\bbufala\b|\bprimosale\b|\btomin[oi]\b|\braclette\b|"
    r"\bgruy[eè]re\b|\bparmesan\b|\bmanchego\b|\bpaneer\b|\blabneh\b|\bquark\b|\bskyr\b|"
    r"\bcheese\b|\bqueso\b|\bfonduta\b|\bbesciamell\w*|\bformaggin\w*|\bsottilett\w*|\blatticin\w*|"
    r"\bcasear\w*|\bpappa\s+reale\b|\bpropoli\b|\bcera\s+d'api\b")
# FOCACCIA COME VOCE (revisore 27/12, PR #867): una focaccia comprata o già fatta può contenere strutto,
# latte o burro. Su master risultava «non vegana» solo per sbaglio (la radice «oca» dentro la parola).
# Corretta la radice, la regola diventa esplicita, come per il cornetto: tra gli INGREDIENTI vegano e
# vegetariano non si affermano («non determinabile»), per «focaccia», «focaccia barese/genovese/di
# Recco»… Non vale per il nome del piatto: se la focaccia si prepara, decidono gli ingredienti
# dichiarati («Focaccia alle olive» con farina, acqua, olio, sale). Non vale per «farina/semola/
# lievito per (da) focaccia», che non sono la focaccia; «impasto/pasta/base/preparato per focaccia»
# invece sì, è la focaccia stessa (revisione interna #867, D3).
# PASTA RIPIENA come voce (revisione interna #867, D1): senza il ripieno dichiarato non si sa cosa
# c'è dentro (carne, formaggio, uova nella sfoglia). Tortellini, cappelletti, agnolotti, anolini,
# cappellacci, ravioli, tortelli/tortelloni, mezzelune, culurgiones, casoncelli/casunziei, pansoti →
# vegano e vegetariano «non determinabile», qualunque parola segua («in brodo», «ai funghi», «di
# zucca»). I tortellini restano anche «no» (radice «tellin», _RE_DIETA_CARNE): il ripieno della
# ricetta depositata a Bologna (Dotta Confraternita del Tortellino e Accademia Italiana della Cucina,
# atto notarile 1974; Camera di Commercio di Bologna 2008) è lombo di maiale, prosciutto crudo,
# mortadella, Parmigiano Reggiano, uova (fonte: focus.it, «Tortellini: dal mito dell'ombelico di
# Venere alla vera ricetta depositata con atto notarile»).
# UNA SOLA LISTA (verifica interna #867, giro 6): ogni radice di prodotto a composizione ignota
# (focaccia, pasta ripiena, prodotti da forno, pizza, taralli, arancini…), con un esempio. Il codice
# costruisce da qui sia la regola dieta (_RE_COMPOSIZIONE_IGNOTA_VOCE) sia quella «da verificare»
# (_RE_COMPOSTO_PASTA); il test di principio legge la stessa lista. Le radici valgono anche DENTRO la
# parola (minifocaccia, superpansoti, miniravioli, minipizza, cialdine…), come in _MAPPA/_POSSIBILI.
# Confini mantenuti solo dove servono: «plin» (dentro «discipline»), «crumbs» non dopo «bread»,
# «toast» a fine parola («toasted» no), «supplì» non «supplizio», «cialde» non di caffè, «pizza/pizze»
# a fine parola perché «pizzaiola» è il sugo (pomodoro, aglio, origano), non una pizza. «torta» vale
# anche con suffisso (giro 7: tortano, tortaccia, tortata).
_RADICI_COMPOSTE = (
    (r"focacc\w*", "focaccia"),
    # pasta ripiena (D1)
    (r"tortell\w*", "tortellini"), (r"cappellett\w*", "cappelletti"), (r"cappellacc\w*", "cappellacci"),
    (r"agnolott\w*", "agnolotti"), (r"anolin\w*", "anolini"), (r"raviol\w*", "ravioli"),
    (r"mezzelun\w*", "mezzelune"), (r"culurgion\w*", "culurgiones"), (r"casoncell\w*", "casoncelli"),
    (r"casunzie\w*", "casunziei"), (r"pansot\w*", "pansoti"), (r"cannellon\w*", "cannelloni"),
    (r"\bplin\b", "plin"),
    # briciole (N5)
    (r"(?<!bread )(?<!bread)crumbs?\b", "crumbs"),
    # prodotti da forno generici, porridge, toast (giro 3-5)
    (r"biscott\w*", "biscotti"), (r"tort[ae]\w*", "torta"), (r"toasts?\b", "toast"),
    (r"ciambell\w*", "ciambella"), (r"muffin\w*", "muffin"), (r"waffle\w*", "waffle"),
    (r"cr[eê]pe\w*", "crêpe"), (r"cookie\w*", "cookie"), (r"shortbread\w*", "shortbread"),
    (r"frollin\w*", "frollini"), (r"porridge\w*", "porridge"), (r"tarallucc\w*", "tarallucci"),
    (r"castagnol\w*", "castagnole"), (r"cake\w*", "cake"),
    # pizza, taralli, arancini/supplì, piadina, pancarrè, wafer, cialde, crackers (giro 4)
    (r"pizz[ae]\b", "pizza"), (r"taral\w*", "taralli"), (r"arancin\w*", "arancini"),
    (r"suppl[iì](?!zi)\w*", "supplì"), (r"piadin\w*", "piadina"), (r"pan\s?carr\w*", "pancarrè"),
    (r"pane\s+in\s+cassett\w*", "pane in cassetta"), (r"wafer\w*", "wafer"),
    (r"(?<!caffè in )(?<!caffe in )ciald\w*\b(?!\s+(?:di\s+|da\s+)?caff)", "cialde"),
    (r"cracker\w*", "crackers"),
)
_RE_COMPOSIZIONE_IGNOTA_VOCE = re.compile("|".join(rx for rx, _e in _RADICI_COMPOSTE))
_RE_NON_LA_FOCACCIA = re.compile(r"\b(?:farina|farine|semola|lievito)\s+(?:per|da)\s+$")


def _composto_ignoto(testo):
    """La prima radice di _RADICI_COMPOSTE nel testo (minuscolo), o None. «farina/semola/lievito per
    (da) focaccia» non è la focaccia (D3)."""
    t = " " + (testo or "").lower() + " "
    for m in _RE_COMPOSIZIONE_IGNOTA_VOCE.finditer(t):
        if m.group(0).startswith("focacc") and _RE_NON_LA_FOCACCIA.search(t[:m.start()]):
            continue
        return m.group(0)
    return None


# FORMATO DI PASTA + ALTRO (verifica interna #867, N1 e N2). Il formato dà il Glutine certo e rendeva
# «riconosciuto» tutto il nome: «paccheri ripieni al forno», «spaghetti alla Nerano» (provolone),
# «paccheri alla sorrentina» (mozzarella) risultavano vegani. Sul testo NORMALIZZATO dell'ingrediente
# (così «pasta di mandorle», «wasabi in pasta» non sono formati):
#  N1  formato + «ripien…/farcit…» = pasta ripiena: vegano, vegetariano, senza lattosio non determinabili;
#  N2  tolti il formato e le sole parole che descrivono l'impasto o la forma (_RE_QUALIFICATORI_PASTA),
#      ogni pezzo che resta (separato da «al/alla/con/e/in/…» o da virgole) deve essere un ingrediente
#      riconosciuto; altrimenti («Nerano», «al forno», «sorrentina», «chitarra», «arrabbiata») gli
#      stessi tre bollini non si affermano. Nessun elenco di preparazioni «vegane»: nel dubbio no.
# formati aggiunti dalla PR allergeni-procedimento (audit 27/12, C5): come linguine e paccheri (#867)
_FORMATI_PR_PROCEDIMENTO = _FORMATI_NUOVI_PASTA + r"|noodles?"
_RE_FORMATO_PASTA = re.compile(
    r"\b(?:mezz[ei]\s+)?(?:pasta|spaghett\w*|penne|pennette|rigaton\w*|tonnarell\w*|linguin\w*|paccher\w*|"
    r"gnocc\w*|lasagn\w*|tagliatell\w*|fettuccin\w*|pappardell\w*|tagliolin\w*|tajarin|stellin\w*|"
    r"bucatin\w*|vermicell\w*|capellin\w*|conchiglion\w*|" + _FORMATI_PR_PROCEDIMENTO + r")\b")
_RE_RIPIENO = re.compile(r"\b(?:ripien|farcit)\w*")
_RE_QUALIFICATORI_PASTA = re.compile(
    r"\btrafilat\w*\s+al\s+bronzo\b|\bintegral[ei]\b|\bsecc[ahie]\b|\bdi\s+semola(?:\s+di\s+grano\s+duro)?\b|"
    r"\bdi\s+grano\s+duro\b|\bcort[aei]\b|\blungh?[aei]\b")
_RE_SEPARATORI_PASTA = re.compile(
    r"[,;/()]|\s(?:e|ed|con|al|alla|alle|allo|ai|agli|in|a)\s|\b(?:all|d)'")


def _pezzi_pasta(voce):
    """I pezzi accanto a un formato di pasta (tolti il formato e i qualificatori dell'impasto), oppure
    None se il testo normalizzato non contiene un formato."""
    testo = _normalizza(voce)[0]
    if not _RE_FORMATO_PASTA.search(testo):
        return None
    resto = _RE_QUALIFICATORI_PASTA.sub(" ", _RE_FORMATO_PASTA.sub(" ", testo))
    pezzi = []
    for pezzo in _RE_SEPARATORI_PASTA.split(" " + resto + " "):
        parole = [w for w in re.findall(r"[a-zàâäèéêëìîïòóôöùûüç]+", pezzo or "") if w not in _PAROLE_DA_SALTARE]
        if parole:
            pezzi.append(" ".join(parole))
    return pezzi


def _pezzi_ignoti_pasta(voce):
    """Pezzi non riconosciuti accanto a un formato di pasta (N2), [] se tutto è riconosciuto."""
    return [p for p in (_pezzi_pasta(voce) or []) if not _riconosciuto(p)]


# verifica interna #867, giro 2 (N6): l'esito ALLERGENI non deve essere più «sicuro» di master. Un
# formato di pasta con ripieno, o con pezzi non riconosciuti («alla Nerano», «al forno», «alla
# genovese»…), resta «da verificare» (informazione insufficiente), come su master quando il formato non
# era riconosciuto. Per i due formati nuovi di questa PR (linguine, paccheri: su master sempre «da
# verificare») resta sufficiente SOLO il formato da solo o con i qualificatori dell'impasto: «paccheri
# al pomodoro», «linguine al limone», «paccheri e patate» restano da verificare come su master.
_RE_FORMATI_NUOVI = re.compile(r"\b(?:mezz[ei]\s+)?(?:linguin\w*|paccher\w*|" + _FORMATI_PR_PROCEDIMENTO + r")\b")


def _pasta_da_verificare(voce):
    pezzi = _pezzi_pasta(voce)
    if pezzi is None:
        return False
    norm = _normalizza(voce)[0]
    if _RE_RIPIENO.search(norm) or (pezzi and _RE_FORMATI_NUOVI.search(norm)):
        return True
    return any(not _riconosciuto(p) for p in pezzi)


_RE_COMPOSTO_PASTA = _RE_COMPOSIZIONE_IGNOTA_VOCE     # stessa lista (giro 6), vedi _RADICI_COMPOSTE
_DIETA_MOTIVI = {
    "sconosciuto": "ingrediente non riconosciuto o prodotto composto: composizione da verificare",
    "solo_nome": "solo il nome del piatto, senza ingredienti",
    "vuoto": "nessun ingrediente",
    "possibile": "allergene possibile",
    "certo": "allergene presente",
    "nome": "nome di piatto composto: dal solo nome non si afferma",
    "mare": "nome generico di mare",
    "carne": "nome generico di carne, salumi o ripieno non dichiarato",
    "formaggio": "formaggio o altro prodotto di origine animale",
    "radice": "ingrediente di origine animale",
}


def analizza_dieta(ingredienti, nome_piatto="", procedimento=None):
    """Regimi con stato e motivi: {"dieta": {vegano, vegetariano, senza_glutine, senza_lattosio},
    "stato": {regime: "si"|"no"|"non_determinabile"}, "motivi": {regime: [motivo, …]}}.
    Il bollino è vero SOLO con stato «si». Vedi DIETE CONSERVATIVE qui sopra."""
    nome_piatto_intero = nome_piatto or ""          # analizza_allergeni tronca e DICHIARA il taglio
    nome_piatto = nome_piatto_intero.strip()[:_MAX_CARATTERI_INGREDIENTE]   # stessa misura di analizza_allergeni
    nomi = _nomi_ingredienti(ingredienti)
    testo_ing = " " + " ".join(n.lower() for n in nomi) + " "
    nome_low = " " + (nome_piatto or "").lower() + " "
    testo = nome_low + testo_ing
    # procedimento (PR allergeni-procedimento): i suoi allergeni sono solo POSSIBILI, quindi al più
    # rendono un regime «non determinabile»; senza procedimento esito identico a prima
    r = analizza_allergeni(ingredienti, nome_piatto=nome_piatto_intero, procedimento=procedimento)
    certi = set(r["allergeni"])
    possibili = {p["id"] for p in r["possibili"]}
    negati = _regimi_non_affermabili(testo)
    stato = {k: "si" for k in ("vegano", "vegetariano", "senza_glutine", "senza_lattosio")}
    motivi = {k: [] for k in stato}

    def _segna(regime, nuovo, chiave, dettaglio=""):
        if nuovo == "no" or stato[regime] == "si":
            stato[regime] = nuovo
        m = _DIETA_MOTIVI[chiave] + (f" («{dettaglio}»)" if dettaglio else "")
        if m not in motivi[regime]:
            motivi[regime].append(m)

    # manca un dato → nessun regime è determinabile
    if not nomi and not (nome_piatto or "").strip():
        for k in stato:
            _segna(k, "non_determinabile", "vuoto")
    for v in r["informazione_insufficiente"]:
        chiave = "solo_nome" if not nomi else "sconosciuto"
        for k in stato:
            _segna(k, "non_determinabile", chiave, "" if chiave == "solo_nome" else v["ingrediente"])
    for k in negati:
        _segna(k, "non_determinabile", "nome")
    for m in (x for x in _RE_COMPOSIZIONE_IGNOTA_VOCE.finditer(testo_ing)
              if not (x.group(0).startswith("focacc") and _RE_NON_LA_FOCACCIA.search(testo_ing[:x.start()]))):
        regimi = ("vegetariano", "vegano") + (("senza_lattosio",) if m.group(0).startswith("crumb") else ())
        for k in regimi:                    # briciole di torta/biscotto: spesso con burro (N5)
            _segna(k, "non_determinabile", "nome", m.group(0).strip())
    for voce in nomi:
        norm = _normalizza(voce)[0]
        if not _RE_FORMATO_PASTA.search(norm):
            continue
        motivi_pasta = ([_RE_RIPIENO.search(norm).group(0)] if _RE_RIPIENO.search(norm) else []) \
            + _pezzi_ignoti_pasta(voce)
        for dettaglio in motivi_pasta:
            for k in ("vegetariano", "vegano", "senza_lattosio"):
                _segna(k, "non_determinabile", "nome", dettaglio)
    # vegano / vegetariano: radici, generici, allergeni animali
    # radici: negli ingredienti a sottostringa (come da sempre: nessun bollino torna vero); nel
    # NOME solo a inizio parola, perché il nome non c'era e a sottostringa darebbe «oca» in
    # «focaccia», «astic» in «pasticcera», «tellin» in «tortellini»
    def _radice(r):
        if r in _RADICI_A_INIZIO_PAROLA:
            return re.search(r"(?<![a-zàâäèéêëìîïòóôöùûüç])" + re.escape(r), testo)
        return r in testo_ing or re.search(r"(?<![a-zàâäèéêëìîïòóôöùûüç])" + re.escape(r), nome_low)
    for radice in _CARNE + _PESCE:
        if _radice(radice):
            _segna("vegetariano", "no", "radice", radice)
            _segna("vegano", "no", "radice", radice)
    for radice in _LATTICINI_UOVA:
        if _radice(radice):
            _segna("vegano", "no", "radice", radice)
    for nome_gen in _nomi_composizione_ignota(testo):
        _segna("vegano", "non_determinabile", "nome", nome_gen)
    for rx, chiave, regimi in ((_RE_DIETA_MARE, "mare", ("vegetariano", "vegano")),
                               (_RE_DIETA_CARNE, "carne", ("vegetariano", "vegano")),
                               (_RE_DIETA_NON_VEGANO, "formaggio", ("vegano",))):
        m = rx.search(testo)
        if m:
            for k in regimi:
                _segna(k, "no", chiave, m.group(0).strip())
    for aid in sorted(certi & {2, 3, 4, 7, 14}):
        _segna("vegano", "no", "certo", f"#{aid}")
        if aid in (2, 4, 14):
            _segna("vegetariano", "no", "certo", f"#{aid}")
    for aid in sorted((possibili - certi) & {2, 3, 4, 7, 14}):
        _segna("vegano", "non_determinabile", "possibile", f"#{aid}")
        if aid in (2, 4, 14):
            _segna("vegetariano", "non_determinabile", "possibile", f"#{aid}")
    # senza glutine / senza lattosio: come prima (certo → no, possibile → non determinabile)
    for aid, k in ((1, "senza_glutine"), (7, "senza_lattosio")):
        if aid in certi:
            _segna(k, "no", "certo", f"#{aid}")
        elif aid in possibili:
            _segna(k, "non_determinabile", "possibile", f"#{aid}")
    # un regime non vegetariano non è vegano (e il vegano, se «si», implica il vegetariano)
    if stato["vegetariano"] != "si" and stato["vegano"] == "si":
        stato["vegano"] = stato["vegetariano"]
        motivi["vegano"] = list(motivi["vegetariano"])
    return {"dieta": {k: v == "si" for k, v in stato.items()}, "stato": stato, "motivi": motivi}


def deduci_dieta(ingredienti, nome_piatto="", procedimento=None):
    """Deduce i regimi compatibili: vegano, vegetariano, senza glutine, senza lattosio.
    Forma di sempre (4 booleani). Vero = affermabile; falso = escluso OPPURE non determinabile
    (il dettaglio è in analizza_dieta). `nome_piatto` facoltativo: se c'è, conta anche lui."""
    return analizza_dieta(ingredienti, nome_piatto=nome_piatto, procedimento=procedimento)["dieta"]


@bp_allergeni.route("/v1/dieta/deduci", methods=["POST"])
def dieta_deduci():
    """Deduce i regimi dietetici da una lista di ingredienti. Body: {ingredienti:[...], nome_piatto?}
    Come One2One ma dagli ingredienti reali. Per i filtri 'Senza glutine/lattosio', 'Vegano'.
    `dieta` = booleani di sempre; `stato_dieta` = si/no/non_determinabile, `motivi_dieta` = perché."""
    body = request.json or {}
    ingredienti = body.get("ingredienti", [])
    if ingredienti and not isinstance(ingredienti, list):
        return jsonify({"errore": "'ingredienti' deve essere una lista"}), 400
    if not ingredienti:
        return jsonify({"errore": "ingredienti mancanti"}), 400
    nome_piatto = body.get("nome_piatto", "")
    a = analizza_dieta(ingredienti, nome_piatto=nome_piatto if isinstance(nome_piatto, str) else "")
    return jsonify({"dieta": a["dieta"], "stato_dieta": a["stato"], "motivi_dieta": a["motivi"],
                    "disclaimer": "Deduzione automatica. Il ristoratore verifica e conferma. "
                                  "Un regime non determinabile non è affermato."})
