"""Allergeni — Regolamento UE 1169/2011 (obbligo di legge, sanzioni fino a 24.000€).
Deduzione DETERMINISTICA dagli ingredienti (non AI: su una cosa legale non si può "dimenticare"
un allergene). Vantaggio su One2One: deduciamo dagli ingredienti reali, non da una foto del menu.
I 14 allergeni sono un ENUM FISSO UE, non modificabile."""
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
        "pastell", "impanat", "panatura", "tempura", "lievito madre", "salsa di soia", "shoyu",
        "teriyaki", "worcester"),
    # 2 crostacei
    2: ("gamber", "scampi", "scampo", "aragost", "granch", "mazzancoll", "canocchi", "crostace",
        "cicala di mare", "cicale di mare", "krill"),
    # 3 uova
    3: ("uovo", "uova", "tuorl", "album", "maionese", "frittat", "omelette", "zabaione", "mering",
        "pasta all'uovo", "carbonara", "tiramis", "crema pasticcera", "pan di spagna", "savoiard",
        "pappardell", "tagliolin", "tajarin", "tonnat", "salsa tartara", "salsa rosa", "advocaat",
        "vov", "bign", "profiterol", "pastiera", "colomba", "panettone", "pandoro", "brioche",
        "babà", "sfogliatell", "amaretti", "torron", "frangipan", "cantucc", "frolla", "crostat",
        "crème caramel", "creme caramel", "crema catalana", "crème brûl", "creme brul"),
    # 4 pesce
    4: ("pesce", "acciug", "salmone", "tonno", "tonnat", "branzino", "spigola", "merluzzo",
        "baccal", "sgombro", "sardin", "sardell", "colatura", "bottarga", "nasello", "cernia",
        "rombo", "sogliola", "trota", "aring", "anguill", "capiton", "dentic", "ricciol", "triglia",
        "stoccafiss", "cavial", "garum", "dashi", "bonito", "katsuobushi", "pescatric", "surimi",
        "worcester"),
    # 5 arachidi
    5: ("arachid", "peanut", "noccioline", "satay"),
    # 6 soia
    6: ("soia", "tofu", "edamame", "tempeh", "miso", "tamari", "shoyu", "teriyaki", "hoisin",
        "ponzu", "nutella"),
    # 7 latte (e prodotti a base di latte, incluso il lattosio)
    7: ("latte", "burro", "panna", "formagg", "parmigian", "pecorino", "mozzarell", "ricotta",
        "mascarpone", "gorgonzola", "grana", "stracchino", "yogurt", "yoghurt", "cacio",
        "provolone", "provola", "scamorza", "fontina", "taleggio", "caprino", "burrata",
        "stracciatell", "feta", "emmental", "emmenthal", "asiago", "robiola", "crescenza",
        "squacquer", "camembert", "cheddar", "halloumi", "montasio", "ghee", "kefir", "lattos",
        "caseina", "caseinat", "latticin", "crème fraîche", "creme fraiche", "chantilly",
        "besciamella", "gelato", "crema di latte", "crema pasticcera", "crème caramel",
        "creme caramel", "crema catalana", "crème brûl", "creme brul", "tiramis", "bign",
        "profiterol", "pastiera", "colomba", "panettone", "pandoro", "brioche", "babà",
        "sfogliatell", "cannol", "frangipan", "frolla", "crostat", "pesto", "baileys",
        "crema di whisky", "nutella", "cioccolato bianco"),
    # 8 frutta a guscio (Allegato II punto 8; NON pinoli, castagne, cocco, noce moscata)
    8: ("mandorl", "nocciol", "noci", "noce", "anacard", "acagi", "pistacch", "pecan",
        "macadamia", "pralin", "giandu", "frutta secca", "nutella", "orzata", "frangipan",
        "torron", "cantucc", "frangelico", "amaretti", "colomba"),
    # 9 sedano
    9: ("sedano", "sedano rapa"),
    # 10 senape
    10: ("senape", "mostarda", "dijon"),
    # 11 sesamo
    11: ("sesamo", "tahin", "gomasio", "hummus", "za'atar", "zaatar"),
    # 12 solfiti (VINO/spumanti/aperitivi quasi sempre, frutta secca, aceto)
    12: ("vino", "vin santo", "vinsanto", "vin brul", "passito", "prosecco", "spumante",
         "champagne", "franciacorta", "lambrusco", "moscato", "aperol", "campari", "bitter",
         "vermouth", "vermut", "martini", "sherry", "porto", "marsala", "spritz", "negroni",
         "bellini", "sangria", "aceto balsamico", "aceto di vino", "solfiti", "frutta essiccata",
         "albicocche secche", "uvetta", "prugne secche", "fichi secchi"),
    # 13 lupini
    13: ("lupin",),
    # 14 molluschi
    14: ("cozz", "vongol", "ostric", "calamar", "seppi", "polpo", "polip", "moscardini", "lumache",
         "lumaca", "totan", "cannolicchi", "fasolar", "capesant", "capasant", "cappesant",
         "cappasant", "escargot", "frutti di mare", "mollusch"),
}

# Parole che valgono solo come PAROLA INTERA (o a inizio parola): a sottostringa darebbero
# falsi positivi ("decorata"/"dorata" → orata, "calici" → alici, "sardegna" → sarde,
# "stelline" → telline, "pasticceria" → astice).
_MAPPA_PAROLA = {
    2: (r"\bastic[ei]\b",),
    4: (r"\borat[ae]\b", r"\balici\b", r"\bsarde\b"),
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
_RE_FALSE_FRIEND = (
    (r"\b(?:latte|burro)\s+(?:di\s+|d')(?=" + _VEGETALI + r")", " "),
    (r"\blatte\s+vegetale", " bevanda vegetale"),
    ((r"\b(?:farina|semola|amido)\s+(?:di\s+|d')(?=riso|mais|ceci|mandorl|cocco|castagn|"
      r"grano saraceno|lupin|canapa|tapioca|patat|quinoa|amaranto|teff|sorgo|miglio|nocciol|"
      r"pistacch|carrube|lenticch|piselli|fave|manioca)"), " "),
    ((r"\bpasta\s+(?:di\s+|d')(?=mandorl|pistacch|nocciol|zucchero|olive|acciug|sesamo|arachid|"
      r"cacao|riso|mais|ceci|lenticch)"), " "),
    # uova di pesce: Allegato II punto 3 = uova di volatili; le uova di pesce sono "pesce"
    (r"\buova\s+di\s+(?:lompo|salmone|pesce|trota|storione|aringa)", " pesce "),
    (r"\buova\s+di\s+ricci", " echinoderma "),
)

# POSSIBILI: prodotti composti la cui composizione VARIA per marca o ricetta. L'allergene non
# viene affermato ma segnalato nel warning come "possibile, da verificare sull'etichetta".
# chiave → ((id, motivo), ...)
_POSSIBILI = {
    "tamari": ((1, "alcune tamari contengono frumento"),),
    "pesto": ((8, "molti pesti pronti contengono anacardi o noci"),),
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
    "amaretto": ((8, "il liquore varia per marca; il biscotto contiene mandorle"),
                 (3, "il biscotto contiene albume")),
    "maionese": ((10, "molte maionesi contengono senape"),),
    "salsa tartara": ((10, "a base di maionese, spesso con senape"),),
    "salsa rosa": ((10, "a base di maionese, spesso con senape"),),
    "aioli": ((3, "molte versioni sono a base di maionese"),),
    "aïoli": ((3, "molte versioni sono a base di maionese"),),
    "vov": ((12, "contiene vino Marsala"),),
    "zabaion": ((12, "di solito si fa con vino Marsala"),),
    "crema pasticc": ((1, "si addensa con farina o con amido: dipende dalla ricetta"),),
    "chantilly": ((3, "all'italiana contiene crema pasticcera"),),
    "pasta sfoglia": ((7, "con burro (latte) o con margarina: dipende dalla ricetta"),),
    "cornett": ((3, "di solito contiene uova"), (7, "di solito contiene burro o latte")),
    "croissant": ((3, "di solito contiene uova"), (7, "di solito contiene burro o latte")),
    "mortadell": ((8, "alcune mortadelle contengono pistacchi"),),
    "soffritt": ((9, "il soffritto classico contiene sedano"),),
    "bloody mary": ((4, "la salsa Worcestershire contiene acciughe"),
                    (9, "spesso sale al sedano o gambo di sedano")),
    "frutti di mare": ((2, "il misto può contenere crostacei"),),
    "candit": ((12, "la frutta candita è spesso trattata con solfiti"),),
}

# Nome leggibile della chiave nel warning (le chiavi sono radici: "cornett" → "cornetto").
_ETICHETTE = {
    "crema di nocciol": "crema di nocciole", "crema alla nocciol": "crema alla nocciola",
    "giandu": "gianduia", "cioccolat": "cioccolato", "zabaion": "zabaione",
    "crema pasticc": "crema pasticcera", "cornett": "cornetto", "mortadell": "mortadella",
    "soffritt": "soffritto", "candit": "canditi",
}


def _testo_normalizzato(ingredienti, nome_piatto=""):
    testo = " " + (nome_piatto or "").lower()
    for ing in (ingredienti or []):
        nome = ing.get("nome", "") if isinstance(ing, dict) else str(ing)
        testo += " " + nome.lower()
    testo += " "
    for _pat, _repl in _RE_FALSE_FRIEND:
        testo = re.sub(_pat, _repl, testo)
    for _ff in sorted(_FALSE_FRIEND, key=len, reverse=True):
        testo = testo.replace(_ff, _FALSE_FRIEND[_ff])
    return testo


def deduci_allergeni(ingredienti, nome_piatto=""):
    """Dato un elenco di ingredienti (stringhe o dict con 'nome') + opzionale il nome del piatto,
    deduce gli allergeni UE. Ritorna (allergeni_ids, warning). Deterministica e conservativa.
    IMPORTANTE: deduce anche dal NOME DEL PIATTO (una pizza HA glutine anche se 'farina' non è
    scritta negli ingredienti). Sicurezza legale: meglio segnalare in più che in meno.
    È una PROPOSTA: la verifica finale degli allergeni spetta al ristoratore."""
    trovati = set()
    testo = _testo_normalizzato(ingredienti, nome_piatto)
    for aid, chiavi in _MAPPA.items():
        if any(k in testo for k in chiavi):
            trovati.add(aid)
    for aid, pats in _MAPPA_PAROLA.items():
        if any(re.search(p, testo) for p in pats):
            trovati.add(aid)
    # ALLERGENI IMPLICITI dal nome del piatto (un professionista li dà per scontati, il menu deve dirli)
    _PIATTI_GLUTINE = ("pizza", "margherita", "marinara", "focaccia", "pane", "pasta", "carbonara",
                       "amatriciana", "gricia", "cacio e pepe", "lasagn", "gnocchi", "tortellin",
                       "ravioli", "spaghetti", "bucatini", "penne", "risott", "arancin", "brioche",
                       "cornetto", "crostata", "torta", "biscott", "babà", "sfogliatell", "cannol")
    if any(p in testo for p in _PIATTI_GLUTINE):
        # controllo: risotto e arancini hanno riso ma spesso anche impanatura/brodo con glutine;
        # per sicurezza legale il glutine va segnalato (il ristoratore conferma).
        if not any(gf in testo for gf in ("senza glutine", "gluten free", "riso soffiato")):
            trovati.add(1)  # glutine
    _PIATTI_UOVA = ("carbonara", "tiramisù", "tiramisu", "zabaion", "maionese", "meringa", "pasta all'uovo",
                    "tagliatell", "fettuccin", "crema pasticc", "pan di spagna")
    if any(p in testo for p in _PIATTI_UOVA):
        trovati.add(3)  # uova
    _PIATTI_LATTE = ("carbonara", "margherita", "parmigiana", "besciamell", "tiramisù", "tiramisu",
                     "gelato", "panna", "burro", "formagg", "mozzarell", "ricotta", "amatrician",
                     "gricia", "cacio e pepe")
    if any(p in testo for p in _PIATTI_LATTE):
        trovati.add(7)  # latte
    warning = None
    if 12 in trovati and any(k in testo for k in ("vino", "prosecco", "spumante", "champagne", "aperol", "campari", "vermouth", "martini", "bitter")):
        warning = "Contiene solfiti (allergene #12), tipico di vino, spumanti e aperitivi."
    # POSSIBILI (composizione che varia per marca/ricetta): non affermati, segnalati nel warning.
    _nomi = {a["id"]: a["it"] for a in ALLERGENI_UE}
    possibili = {}
    for chiave, voci in _POSSIBILI.items():
        if chiave in testo:
            for aid, motivo in voci:
                if aid not in trovati and aid not in possibili:
                    possibili[aid] = (chiave, motivo)
    if possibili:
        righe = "; ".join(f"{_nomi[aid]} (#{aid}) per «{_ETICHETTE.get(chiave, chiave)}»: {motivo}"
                          for aid, (chiave, motivo) in sorted(possibili.items()))
        avviso = ("Possibile, da verificare sull'etichetta o sulla ricetta (varia per marca o "
                  "ricetta): " + righe + ".")
        warning = (warning + " " + avviso) if warning else avviso
    return sorted(trovati), warning


# Avvertenza: la deduzione è una PROPOSTA, la verifica finale spetta al ristoratore.
# Il testo italiano è quello già restituito da /v1/allergeni/deduci.
_DISCLAIMER = {
    "it": "Deduzione automatica dagli ingredienti. Il ristoratore deve verificare e "
          "confermare: la responsabilità legale della dichiarazione allergeni è sua.",
    "en": "Automatic deduction from the ingredients. The restaurateur must check and "
          "confirm: the legal responsibility for the allergen declaration is theirs.",
    "es": "Deducción automática a partir de los ingredientes. El restaurador debe verificar y "
          "confirmar: la responsabilidad legal de la declaración de alérgenos es suya.",
}


@bp_allergeni.route("/v1/allergeni/lista", methods=["GET"])
def lista_allergeni():
    """I 14 allergeni UE con nome nella lingua richiesta e icona. ?lang=it|en|es"""
    lang = (request.args.get("lang") or "it").strip().lower()
    if lang not in ("it", "en", "es"):
        lang = "it"
    return jsonify({"allergeni": [{"id": a["id"], "nome": a[lang], "icona": a["icona"]} for a in ALLERGENI_UE],
                    "fonte": "Regolamento UE 1169/2011 - Allegato II"})


@bp_allergeni.route("/v1/allergeni/deduci", methods=["POST"])
def deduci():
    """Deduce gli allergeni da una lista di ingredienti. Body: {ingredienti:[...], lang?}
    Il vantaggio competitivo: deduzione dagli INGREDIENTI reali, non da una foto del menu."""
    body = request.json or {}
    ingredienti = body.get("ingredienti", [])
    nome_piatto = body.get("nome_piatto", "") or body.get("nome", "")
    lang = (body.get("lang") or "it").strip().lower()
    if lang not in ("it", "en", "es"):
        lang = "it"
    # LEGALE: se 'ingredienti' arriva come stringa, iterare sui caratteri produce allergeni
    # spuri/mancanti in silenzio. Su una funzione di legge va rifiutato esplicitamente.
    if ingredienti and not isinstance(ingredienti, list):
        return jsonify({"errore": "'ingredienti' deve essere una lista"}), 400
    if not ingredienti and not nome_piatto:
        return jsonify({"errore": "ingredienti mancanti"}), 400
    ids, warning = deduci_allergeni(ingredienti, nome_piatto=nome_piatto)
    _map = {a["id"]: a for a in ALLERGENI_UE}
    dettaglio = [{"id": i, "nome": _map[i][lang], "icona": _map[i]["icona"]} for i in ids if i in _map]
    return jsonify({
        "allergeni": ids,
        "dettaglio": dettaglio,
        "warning": warning,
        "disclaimer": _DISCLAIMER["it"],
    })


@bp_allergeni.route("/v1/ricetta/<rid>/allergeni", methods=["GET"])
def allergeni_ricetta(rid):
    """Allergeni dedotti dagli ingredienti di una ricetta. ?lang="""
    from db import carica_grafo
    import json as _j
    lang = (request.args.get("lang") or "it").strip().lower()
    if lang not in ("it", "en", "es"):
        lang = "it"
    db = carica_grafo()
    try:
        row = db.execute("SELECT ingredienti FROM ricette WHERE id=?", (rid,)).fetchone()
        if not row:
            return jsonify({"errore": "ricetta non trovata"}), 404
        ing_raw = row["ingredienti"] if hasattr(row, "keys") else row[0]
        ings = ing_raw if isinstance(ing_raw, list) else (_j.loads(ing_raw) if ing_raw else [])
        ids, warning = deduci_allergeni(ings)
        _map = {a["id"]: a for a in ALLERGENI_UE}
        dettaglio = [{"id": i, "nome": _map[i][lang], "icona": _map[i]["icona"]} for i in ids if i in _map]
        # SEMPRE l'avvertenza (decisione del revisore 19/12): anche con lista vuota.
        return jsonify({"ricetta_id": rid, "allergeni": ids, "dettaglio": dettaglio, "warning": warning,
                        "disclaimer": _DISCLAIMER[lang]})
    except Exception as e:
        # LEGALE (Reg. UE 1169/2011): un errore NON deve mai sembrare "nessun allergene".
        # Il frontend legge il 200 come lista vuota -> un guasto DB nasconderebbe gli allergeni.
        # Allergene omesso per un errore = responsabilita' legale. Mai 200 senza allergeni dedotti.
        return jsonify({"stato": "error",
                        "errore": "impossibile dedurre gli allergeni (errore interno): riprova",
                        "dettaglio": str(e)[:120]}), 500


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
_NON_VEGETARIANO = _CARNE + _PESCE


def deduci_dieta(ingredienti):
    """Deduce i regimi compatibili: vegano, vegetariano, senza glutine, senza lattosio."""
    testo = ""
    for ing in (ingredienti or []):
        nome = ing.get("nome", "") if isinstance(ing, dict) else str(ing)
        testo += " " + nome.lower()
    ids_all, _ = deduci_allergeni(ingredienti)
    vegano = not any(k in testo for k in _NON_VEGANO)
    vegetariano = not any(k in testo for k in _NON_VEGETARIANO)
    senza_glutine = 1 not in ids_all
    senza_lattosio = 7 not in ids_all
    return {"vegano": vegano, "vegetariano": vegetariano or vegano,
            "senza_glutine": senza_glutine, "senza_lattosio": senza_lattosio}


@bp_allergeni.route("/v1/dieta/deduci", methods=["POST"])
def dieta_deduci():
    """Deduce i regimi dietetici da una lista di ingredienti. Body: {ingredienti:[...]}
    Come One2One ma dagli ingredienti reali. Per i filtri 'Senza glutine/lattosio', 'Vegano'."""
    body = request.json or {}
    ingredienti = body.get("ingredienti", [])
    if ingredienti and not isinstance(ingredienti, list):
        return jsonify({"errore": "'ingredienti' deve essere una lista"}), 400
    if not ingredienti:
        return jsonify({"errore": "ingredienti mancanti"}), 400
    dieta = deduci_dieta(ingredienti)
    return jsonify({"dieta": dieta,
                    "disclaimer": "Deduzione automatica. Il ristoratore verifica e conferma."})
