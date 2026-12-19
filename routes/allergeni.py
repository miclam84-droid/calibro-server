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
# Costruita con cura sulle insidie note (pinoli NON sono frutta a guscio; il vino ha solfiti).
_MAPPA = {
    # 1 glutine (cereali)
    1: ("farina", "grano", "frumento", "pane", "pasta", "spaghetti", "penne", "orzo", "segale",
        "avena", "farro", "kamut", "semola", "pangrattato", "cous cous", "couscous", "bulgur",
        "seitan", "birra", "malto", "biscott", "pizza", "focaccia", "gnocc", "lasagn", "tagliatell",
        "brioche", "cracker", "grissini", "pandoro", "panettone", "besciamella", "roux", "crostini",
        "savoiard", "pan di spagna"),
    # 2 crostacei
    2: ("gamber", "scampi", "aragosta", "astice", "granchio", "mazzancoll", "canocchi", "crostace"),
    # 3 uova
    3: ("uovo", "uova", "tuorl", "album", "maionese", "frittata", "zabaione", "meringa", "pasta all'uovo",
        "carbonara", "tiramis", "crema pasticcera", "pan di spagna", "savoiard"),
    # 4 pesce
    4: ("pesce", "acciug", "alici", "salmone", "tonno", "branzino", "orata", "spigola", "merluzzo",
        "baccal", "sgombro", "sardine", "colatura", "bottarga", "nasello", "cernia", "rombo", "sogliola"),
    # 5 arachidi
    5: ("arachid", "burro di arachidi", "peanut"),
    # 6 soia
    6: ("soia", "tofu", "edamame", "tempeh", "salsa di soia", "miso"),
    # 7 latte
    7: ("latte", "burro", "panna", "formagg", "parmigian", "pecorino", "mozzarella", "ricotta",
        "mascarpone", "gorgonzola", "grana", "stracchino", "yogurt", "caciocavallo", "provolone",
        "scamorza", "fontina", "taleggio", "caprino", "burrata", "besciamella", "gelato", "crema di latte"),
    # 8 frutta a guscio (NON i pinoli)
    8: ("mandorl", "nocciol", "noci", "noce", "anacard", "pistacch", "pecan", "macadamia", "castagn",
        "marroni", "pralin", "gianduia", "frutta secca"),
    # 9 sedano
    9: ("sedano", "sedano rapa"),
    # 10 senape
    10: ("senape", "mostarda"),
    # 11 sesamo
    11: ("sesamo", "tahin", "gomasio"),
    # 12 solfiti (VINO/spumanti/aperitivi quasi sempre, frutta secca, aceto)
    12: ("vino", "prosecco", "spumante", "champagne", "franciacorta", "lambrusco", "moscato",
         "aperol", "campari", "bitter", "vermouth", "vermut", "martini", "sherry", "porto", "marsala",
         "aceto balsamico", "aceto di vino", "solfiti", "frutta essiccata", "albicocche secche",
         "uvetta", "prugne secche", "fichi secchi"),
    # 13 lupini
    13: ("lupini", "farina di lupino"),
    # 14 molluschi
    14: ("cozze", "vongole", "ostriche", "calamar", "seppie", "polpo", "moscardini", "lumache",
         "totani", "cannolicchi", "tellin", "mollusch"),
}


def deduci_allergeni(ingredienti, nome_piatto=""):
    """Dato un elenco di ingredienti (stringhe o dict con 'nome') + opzionale il nome del piatto,
    deduce gli allergeni UE. Ritorna (allergeni_ids, warning). Deterministica e conservativa.
    IMPORTANTE: deduce anche dal NOME DEL PIATTO (una pizza HA glutine anche se 'farina' non è
    scritta negli ingredienti). Sicurezza legale: meglio segnalare in più che in meno."""
    trovati = set()
    testo = " " + (nome_piatto or "").lower()
    for ing in (ingredienti or []):
        nome = ing.get("nome", "") if isinstance(ing, dict) else str(ing)
        testo += " " + nome.lower()
    # FALSE-FRIEND: nomi composti che contengono una sottostringa-allergene ma NON sono quell'allergene
    # (Reg. UE 1169/2011 Allegato II). Neutralizzati PRIMA del match a sottostringa, preservando
    # l'allergene vero dove c'è ("latte di mandorla" resta frutta a guscio; "noce moscata" = spezia).
    _FALSE_FRIEND = {
        "noce moscata": " spezia ", "noce di cocco": " cocco ", "latte di cocco": " cocco ",
        "acqua di cocco": " cocco ", "latte di mandorla": " mandorla ", "latte di mandorle": " mandorle ",
        "latte di soia": " soia ", "latte di avena": " avena ", "latte di riso": " riso ",
        "latte di nocciola": " nocciola ", "burro di arachidi": " arachidi ", "burro di cacao": " cacao ",
        "burro di karite": " karite ", "burro di karité": " karite ",
    }
    for _ff, _repl in _FALSE_FRIEND.items():
        testo = testo.replace(_ff, _repl)
    for aid, chiavi in _MAPPA.items():
        if any(k in testo for k in chiavi):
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
    _PIATTI_LATTE = ("carbonara", "margherita", "parmigiana", "besciamell", "tiramisù", "gelato",
                     "panna", "burro", "formagg", "mozzarell", "ricotta")
    if any(p in testo for p in _PIATTI_LATTE):
        trovati.add(7)  # latte
    warning = None
    if 12 in trovati and any(k in testo for k in ("vino", "prosecco", "spumante", "champagne", "aperol", "campari", "vermouth", "martini", "bitter")):
        warning = "Contiene solfiti (allergene #12), tipico di vino, spumanti e aperitivi."
    return sorted(trovati), warning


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
        "disclaimer": "Deduzione automatica dagli ingredienti. Il ristoratore deve verificare e "
                      "confermare: la responsabilità legale della dichiarazione allergeni è sua.",
    })


@bp_allergeni.route("/v1/ricetta/<rid>/allergeni", methods=["GET"])
def allergeni_ricetta(rid):
    """Allergeni dedotti dagli ingredienti di una ricetta. ?lang="""
    from db import carica_grafo
    import json as _j
    lang = (request.args.get("lang") or "it").strip().lower()
    db = carica_grafo()
    try:
        row = db.execute("SELECT ingredienti FROM ricette WHERE id=?", (rid,)).fetchone()
        if not row:
            return jsonify({"errore": "ricetta non trovata"}), 404
        ing_raw = row["ingredienti"] if hasattr(row, "keys") else row[0]
        ings = ing_raw if isinstance(ing_raw, list) else (_j.loads(ing_raw) if ing_raw else [])
        ids, warning = deduci_allergeni(ings)
        _map = {a["id"]: a for a in ALLERGENI_UE}
        if lang not in ("it", "en", "es"): lang = "it"
        dettaglio = [{"id": i, "nome": _map[i][lang], "icona": _map[i]["icona"]} for i in ids if i in _map]
        return jsonify({"ricetta_id": rid, "allergeni": ids, "dettaglio": dettaglio, "warning": warning})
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


# NOMI GENERICI, DI MARCA O DI PIATTI COMPOSTI (revisore 19/12, priorità alta, stessa prudenza
# del bollino vegano): dal solo nome «senza glutine», «senza lattosio» e «vegetariano» NON si
# affermano se la composizione è ignota o se il prodotto/piatto tipicamente contiene
# quell'elemento. Nel dubbio il badge non si dà. Tocca SOLO i badge dieta, non gli allergeni.
# Regole a confini di parola: «cannolicchi», «baba ganoush», «colombaccio» non sono toccati.
_COMPOSIZIONE_IGNOTA_DIETA = (
    # latte scremato in polvere; prodotto di marca
    (re.compile(r"\bnutella\b"), ("senza_lattosio",)),
    # creme spalmabili: spesso latte, composizione secondo marca
    (re.compile(r"\bcrem[ae]\s+(?:di|alla|alle)\s+nocciol[ae]\b"), ("senza_lattosio",)),
    # savoiardi (farina) e mascarpone
    (re.compile(r"\btiramis[uù]\b"), ("senza_glutine", "senza_lattosio")),
    # guanciale o pancetta
    (re.compile(r"\bcarbonar[ae]\b"), ("vegetariano",)),
    # besciamella e parmigiano
    (re.compile(r"\blasagn[ae]\b"), ("senza_lattosio",)),
    # ripieno di ricotta
    (re.compile(r"\bcannol[oi]\b"), ("senza_lattosio",)),
    # impasto con farina e burro
    (re.compile(r"\bbab[aà]\b(?!\s+gh?anou)"), ("senza_glutine", "senza_lattosio")),
    # ricotta nel ripieno; strutto nell'impasto tradizionale
    (re.compile(r"\bsfogliatell[ae]\b"), ("senza_lattosio", "vegetariano")),
    # frolla e grano; ricotta
    (re.compile(r"\bpastier[ae]\b"), ("senza_glutine", "senza_lattosio")),
    # farina; burro o latte nell'impasto
    (re.compile(r"\bcornett[oi]\b"), ("senza_glutine", "senza_lattosio")),
    (re.compile(r"\bcroissants?\b"), ("senza_glutine", "senza_lattosio")),
    # lievitati con farina di frumento e burro per legge (DM 22/7/2005)
    (re.compile(r"\bpanetton(?:e|i|cin[oi])\b"), ("senza_glutine", "senza_lattosio")),
    (re.compile(r"\bpandor[oi]\b"), ("senza_glutine", "senza_lattosio")),
    (re.compile(r"\bcolomb[ae]\b"), ("senza_glutine", "senza_lattosio")),
    # pesto classico: parmigiano e/o pecorino
    (re.compile(r"\bpest[oi]\b"), ("senza_lattosio",)),
)


def _regimi_non_affermabili(testo):
    """Regimi (chiavi di deduci_dieta) che dal solo nome nel testo (minuscolo) non si affermano."""
    negati = set()
    for rx, regimi in _COMPOSIZIONE_IGNOTA_DIETA:
        if rx.search(testo):
            negati.update(regimi)
    return negati


def deduci_dieta(ingredienti):
    """Deduce i regimi compatibili: vegano, vegetariano, senza glutine, senza lattosio."""
    testo = ""
    for ing in (ingredienti or []):
        nome = ing.get("nome", "") if isinstance(ing, dict) else str(ing)
        testo += " " + nome.lower()
    ids_all, _ = deduci_allergeni(ingredienti)
    negati = _regimi_non_affermabili(testo)
    # Coerenza (corsia veloce 19/12): se il sistema stesso deduce un allergene di origine
    # animale (2 crostacei, 3 uova, 4 pesce, 7 latte, 14 molluschi), «vegano» non si afferma.
    # Allo stesso modo, se dal nome non si afferma «senza lattosio» o «vegetariano», niente
    # «vegano» (altrimenti «vegetariano or vegano» riaffermerebbe il vegetariano negato).
    vegano = (not any(k in testo for k in _NON_VEGANO)
              and not _nomi_composizione_ignota(testo)
              and not (set(ids_all) & {2, 3, 4, 7, 14})
              and not (negati & {"senza_lattosio", "vegetariano"}))
    vegetariano = not any(k in testo for k in _NON_VEGETARIANO) and "vegetariano" not in negati
    senza_glutine = 1 not in ids_all and "senza_glutine" not in negati
    senza_lattosio = 7 not in ids_all and "senza_lattosio" not in negati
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
