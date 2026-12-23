# ============================================================
# MODELLO QUANTITA — densita' (g<->ml) e calo peso (crudo->cotto)
# Le due omissioni critiche F&B (revisori): i liquidi non hanno densita' 1,0
# (miele/olio/sciroppi), e il peso cotto != peso crudo. Senza, food-cost per
# porzione e allergeni sul piatto finito sono falsati.
# Tutto DETERMINISTICO e DICHIARATO: valori di riferimento da tabelle standard,
# approssimati, correggibili al banco (stato 'riferimento'/'stima', mai 'misurato').
# Fonti: pesi specifici standard di food-science; cottura = ordine di grandezza da
# tabelle di resa (USDA cooking yields e pratica professionale) — da affinare.
# ============================================================
import re
import unicodedata

from flask import Blueprint, request, jsonify

import regole_uniche as R

bp_quantita = Blueprint("misura_quantita", __name__)

# --- DENSITA' / peso specifico (g per 1 ml) — valori di riferimento standard ---
# I LIQUIDI sono il punto critico (densita' != 1,0). Gli aridi variano molto col
# confezionamento: segnati come stima grossolana.
DENSITA = {
    # liquidi (riferimento)
    "acqua": 1.00, "latte": 1.03, "panna": 1.01, "panna liquida": 1.01,
    "olio": 0.91, "olio di oliva": 0.91, "olio d'oliva": 0.91, "burro fuso": 0.91,
    # CAL13: lo sciroppo di zucchero dipende dal rapporto. Prima un solo «1,30» senza dire quale.
    # Ora 1:1 (50 °Bx) e 2:1 (66,7 °Bx) in peso, dalla tabella del saccarosio USDA (regole_uniche).
    "miele": 1.42, "sciroppo d'acero": 1.32,
    "sciroppo di zucchero 1:1": round(R.densita_sciroppo(50.0), 2),
    "sciroppo di zucchero 2:1": round(R.densita_sciroppo(200 / 3), 2),
    "sciroppo di glucosio": 1.43, "melassa": 1.40, "aceto": 1.01, "aceto balsamico": 1.13,
    "vino": 0.99, "succo di limone": 1.03, "succo di lime": 1.03, "salsa di soia": 1.20,
    "yogurt": 1.04, "uovo": 1.03, "albume": 1.04, "tuorlo": 1.03,
    # distillati ~40% vol
    "distillato": 0.95, "gin": 0.94, "vodka": 0.95, "rum": 0.94,
    # aridi (STIMA grossolana, varia col confezionamento)
    "farina": 0.53, "zucchero": 0.85, "zucchero a velo": 0.56, "sale fino": 1.20,
    "cacao": 0.52, "riso": 0.85,
}
_LIQUIDI_RIFERIMENTO = set(["acqua", "latte", "panna", "panna liquida", "olio", "olio di oliva",
    "olio d'oliva", "burro fuso", "miele", "sciroppo d'acero", "sciroppo di zucchero 1:1", "sciroppo di zucchero 2:1",
    "sciroppo di glucosio", "melassa", "aceto", "aceto balsamico", "vino", "succo di limone",
    "succo di lime", "salsa di soia", "yogurt", "uovo", "albume", "tuorlo",
    "distillato", "gin", "vodka", "rum"])

# --- CALO PESO: resa = peso finale / peso crudo (tecniche di PERDITA) ---
# Ordine di grandezza da tabelle standard; da affinare (USDA cooking yields / banco).
# NB: pasta/riso/legumi ASSORBONO acqua (resa > 1): caso separato, non qui.
CALO = {
    "arrosto": 0.70, "griglia": 0.70, "brasato": 0.65, "bollito carne": 0.65,
    "stufato": 0.68, "forno carne": 0.72, "pesce al forno": 0.80, "pesce in padella": 0.82,
    "frittura": 0.80, "saltato": 0.85, "verdure arrosto": 0.75, "verdure bollite": 0.90,
    "pane": 0.88, "dolci al forno": 0.90, "focaccia": 0.87,
}
# assorbimento (resa > 1) — dichiarato a parte
ASSORBIMENTO = {"pasta": 2.4, "riso": 2.6, "legumi secchi": 2.5}

_NOTA = ("Valore di riferimento da tabelle standard, approssimato: e' un ordine di grandezza "
         "dichiarato, non una misura. Correggilo con la tua prova al banco.")


def _norm(s):
    s = (s or "").strip().lower()
    s = "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")
    return s


# CAL13: prima la ricerca prendeva un PEZZO di parola in tutte e due le direzioni: «ginger beer»
# trovava «gin» (0,94), «latte di cocco» trovava «latte», «sciroppo» trovava il primo sciroppo.
# Ora: nome uguale, oppure la voce è all'INIZIO del nome come parole intere e il resto è solo una
# precisazione («olio extravergine» → olio, «rum scuro» → rum), mai «X di Y» o «X e Y», che è un
# altro prodotto. Se più voci vanno bene vince la più lunga; se nessuna, «non nota» (onesto).
_LEGAMI_ALTRO_PRODOTTO = {"di", "de", "del", "della", "dello", "dei", "delle", "d", "al", "alla", "allo",
                          "e", "ed", "con", "beer", "ale", "tonic"}


def _parole(s):
    return [p for p in re.split(r"[^a-z0-9:]+", _norm(s)) if p]


def _cerca(d, nome, legami=_LEGAMI_ALTRO_PRODOTTO):
    """legami: parole che, subito dopo la voce, indicano un altro prodotto (densità). Per le tecniche
    di cottura nessuna: «arrosto di vitello» è sempre un arrosto."""
    n = _parole(nome)
    if not n:
        return None, None
    for k in d:
        if _parole(k) == n:
            return k, d[k]
    candidati = []
    for k in d:
        pk = _parole(k)
        if len(pk) < len(n) and n[:len(pk)] == pk and n[len(pk)] not in legami:
            candidati.append((len(pk), k))
    if candidati:
        k = max(candidati)[1]
        return k, d[k]
    return None, None


@bp_quantita.route("/v1/converti-quantita", methods=["GET"])
def converti_quantita():
    """g<->ml per un ingrediente. ?valore=&da=g|ml&a=ml|g&ingrediente=miele"""
    try:
        valore = float(request.args.get("valore", ""))
    except Exception:
        return jsonify({"errore": "valore non numerico"}), 400
    da = (request.args.get("da", "g") or "g").lower()
    a = (request.args.get("a", "ml") or "ml").lower()
    ingr = request.args.get("ingrediente", "")
    if da == a:
        return jsonify({"valore_in": valore, "unita_in": da, "valore_out": round(valore, 2), "unita_out": a})
    k, dens = _cerca(DENSITA, ingr)
    if dens is None:
        simili = [x for x in DENSITA if _parole(x)[:len(_parole(ingr))] == _parole(ingr)] if _parole(ingr) else []
        return jsonify({"errore": "densita' non nota per questo ingrediente" +
                        (": scegli tra " + ", ".join(simili) if simili else ""),
                        "ingrediente": ingr, "simili": simili, "nota": "aggiungibile alla tabella densita'"}), 404
    # g -> ml : ml = g / densita ; ml -> g : g = ml * densita
    if da == "g" and a == "ml":
        out = valore / dens
    elif da == "ml" and a == "g":
        out = valore * dens
    else:
        return jsonify({"errore": "conversione supportata solo tra g e ml"}), 400
    stato = "riferimento" if k in _LIQUIDI_RIFERIMENTO else "stima"
    saccarosio = k.startswith("sciroppo di zucchero")
    fonte = R.FONTE_SACCAROSIO if saccarosio else "tabella densita' standard"
    # giro 2: la tabella USDA vale per il SOLO saccarosio in acqua; altre preparazioni non ne prendono il numero
    nota_sacc = (" Vale per una soluzione di solo saccarosio in acqua a 20 °C: con miele, glucosio, zucchero "
                 "di canna integrale o altri ingredienti è un'approssimazione.") if saccarosio else ""
    return jsonify({
        "ingrediente": k, "densita_g_ml": dens,
        "valore_in": valore, "unita_in": da,
        "valore_out": round(out, 2), "unita_out": a,
        "provenienza": {"stato": stato, "fonte": fonte, "formula": "ml=g/d ; g=ml*d"},
        "nota": _NOTA + (" Densita' arida: varia molto col confezionamento." if stato == "stima" else "") + nota_sacc,
    })


@bp_quantita.route("/v1/calo-peso", methods=["GET"])
def calo_peso():
    """Peso cotto da peso crudo. ?crudo=<g>&tecnica=arrosto  (anche assorbimento per pasta/riso)"""
    try:
        crudo = float(request.args.get("crudo", ""))
    except Exception:
        return jsonify({"errore": "crudo non numerico"}), 400
    tecnica = request.args.get("tecnica", "")
    k, fatt = _cerca(CALO, tecnica, legami=set())
    tipo = "calo"
    if fatt is None:
        k, fatt = _cerca(ASSORBIMENTO, tecnica, legami=set())
        tipo = "assorbimento"
    if fatt is None:
        return jsonify({"errore": "tecnica non nota", "tecnica": tecnica,
                        "tecniche_note": sorted(list(CALO.keys()) + list(ASSORBIMENTO.keys()))}), 404
    cotto = crudo * fatt
    return jsonify({
        "tecnica": k, "tipo": tipo, "resa": fatt,
        "peso_crudo_g": round(crudo, 1), "peso_cotto_g": round(cotto, 1),
        "variazione_pct": round((fatt - 1) * 100, 1),
        "provenienza": {"stato": "stima", "fonte": "tabelle di resa standard (USDA cooking yields / pratica)",
                        "formula": "cotto = crudo * resa"},
        "nota": _NOTA,
    })


@bp_quantita.route("/v1/quantita/tabelle", methods=["GET"])
def tabelle():
    """Le tabelle, per trasparenza e per la UI."""
    return jsonify({"densita_g_ml": DENSITA, "calo_resa": CALO, "assorbimento_resa": ASSORBIMENTO,
                    "nota": _NOTA})
