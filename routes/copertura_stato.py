# ============================================================
# COPERTURA-STATO — numero di copertura ONESTO e vivo del grafo (SOLA LETTURA).
# Risponde a una domanda semplice: quanto è coperto davvero il grafo?
#   - quanti ingredienti hanno un valore su ciascun asse del gusto
#     (dolce/salato/grasso/acido/umami/amaro);
#   - di questi, quanti sono MISURATI (hanno un grezzo compositivo + una fonte
#     citata in proprieta_meta) e non solo una stima AI;
#   - quanti hanno il pannello nutrizionale completo (campo `nutrienti`);
#   - da quali fonti arrivano i dati (USDA / CIQUAL / glutammato / banco / ...).
#
# ONESTÀ: i numeri sono quelli veri del grafo. Dove un conteggio è 0, si mostra 0
# (è informazione: dice che quell'asse/fonte non è ancora coperto). Nessuna
# percentuale gonfiata: le percentuali sono sempre sul totale reale degli
# ingredienti. Zero scritture — solo SELECT name, data FROM nodes.
# ============================================================
from errori_interni import testo_errore as _testo_errore  # PR errori-generici: errori interni mai al client
import json

from flask import Blueprint, jsonify, render_template

from db import connessione

bp_cop_stato = Blueprint("copertura_stato", __name__)

# Assi del gusto nell'ordine canonico (SCALE-SENSORIALI).
# amaro è incluso: il grafo può averlo (stima AI) anche se nessuna pipeline di
# derivazione lo misura ancora — se il conteggio misurato è 0, lo diciamo.
ASSI = ("dolce", "salato", "grasso", "acido", "umami", "amaro")

NOTA = (
    "Numero di copertura onesto, sola lettura. «per_asse» conta gli ingredienti "
    "che hanno un valore su quell'asse (inclusa la stima AI). "
    "«per_asse_misurato» conta quelli con un grezzo + fonte citata; si scompone in "
    "«per_asse_sensoriale» (misura al banco: test gustativo diretto, stato misurato/"
    "verificato) e «per_asse_composizione» (valore DERIVATO da un dato compositivo — "
    "USDA/CIQUAL/glutammato: quantitativamente fondato ma NON una misura della percezione). "
    "La distinzione conta: la quantità di una sostanza non è l'intensità percepita del sapore. "
    "«per_asse_presenza_marcatori» conta a parte l'amaro stimato dalla PRESENZA di composti amari "
    "noti (indice ordinale, non un'intensità misurata). "
    "«per_asse_derivato_generico» conta a "
    "parte i valori che una varietà eredita dal suo generico (es. San Marzano←pomodoro): "
    "sono dichiarati, utili, ma NON misure di quel nodo, quindi fuori da «misurato» per non "
    "gonfiarlo. «con_pannello_nutrienti» conta gli "
    "ingredienti col pannello nutrizionale completo. «per_fonte» conta quanti "
    "ingredienti portano almeno un dato da quella famiglia di fonti (un ingrediente "
    "può comparire in più fonti). Dove un conteggio è 0, 0 è la risposta vera."
)


# Clausola SQL per escludere le scorie `solo_motore` dall'universo: voci tecniche
# del flavor network (es. "bell_pepper") che hanno composti ma mai gusto. Tenute
# dentro gonfiano il denominatore e diluiscono la %. Stessa clausola usata ovunque
# nel codice (misc.py, api.py, admin.py). Esclude se il campo è valorizzato (anche
# false): si tiene solo quando è NULL (= chiave assente o valore JSON null).
COND_NO_SOLO_MOTORE = "(data->>'solo_motore') IS NULL"

NOTA_DENOMINATORE = (
    "esclusi i nodi solo_motore (voci tecniche del flavor network non consultabili "
    "come ingredienti): non entrano nel denominatore, così la % è onesta."
)


def _e_solo_motore(dd):
    """True se il nodo è una scoria `solo_motore` (campo valorizzato, anche false).
    Rispecchia la semantica SQL di COND_NO_SOLO_MOTORE: valorizzato -> fuori universo,
    NULL/assente -> dentro. Funzione pura, nessun DB."""
    if not isinstance(dd, dict):
        return False
    return dd.get("solo_motore") is not None


def _coerce_data(row):
    """Estrae il `data` del nodo da una riga, tollerante al formato.
    row può essere il data diretto (dict o stringa JSON) oppure una tupla/lista
    (name, data) come la ritorna SELECT name, data. Mai solleva: data strano -> {}."""
    campo = row[-1] if isinstance(row, (tuple, list)) else row
    if isinstance(campo, dict):
        return campo
    if not campo:
        return {}
    try:
        return json.loads(campo)
    except (ValueError, TypeError):
        return {}


def _famiglia_fonte(fonte):
    """Normalizza una stringa 'fonte' nella sua famiglia di provenienza.
    None/vuoto -> None (nessun dato). Fonte non riconosciuta -> 'altro'
    (onesto: non la nascondiamo, ma non fingiamo di sapere quale sia)."""
    if not isinstance(fonte, str):
        return None
    t = fonte.strip().lower()
    if not t:
        return None
    if "usda" in t or "fdc" in t:
        return "USDA"
    if "ciqual" in t or "anses" in t:
        return "CIQUAL"
    if "glutammato" in t or "umami" in t or "ninomiya" in t:
        return "glutammato"
    if "banco" in t or "misura" in t:
        return "banco"
    if "ricetta" in t:
        return "ricetta"
    if "etichetta" in t:
        return "etichetta"
    return "altro"


def _pct(n, tot):
    """Percentuale sul totale reale, 1 decimale. tot=0 -> 0.0 (niente divisione gonfiata)."""
    return round(100.0 * n / tot, 1) if tot else 0.0


def aggrega_copertura(nodi):
    """Funzione PURA (nessun DB): dato un iterabile di righe dei nodi
    (ognuna è il `data` del nodo, dict o JSON, oppure una tupla (name, data)),
    ritorna il numero di copertura onesto. Testabile offline senza connessione."""
    tot = 0
    per_asse = {a: 0 for a in ASSI}
    per_asse_misurato = {a: 0 for a in ASSI}       # somma compatibilità = sensoriale + composizione
    per_asse_sensoriale = {a: 0 for a in ASSI}     # misura SENSORIALE diretta (banco/verificato)
    per_asse_composizione = {a: 0 for a in ASSI}   # valore sensoriale DERIVATO da misura compositiva (USDA/CIQUAL/glutammato)
    per_asse_generico = {a: 0 for a in ASSI}       # derivato DA GENERICO (varietà←specie): contato a parte
    per_asse_marcatori = {a: 0 for a in ASSI}      # PRESENZA di marcatori amari (indice ordinale, no grezzo)
    con_pannello = 0
    per_fonte = {}
    # distinzione del revisore: la composizione chimica misurata NON è una misura della
    # percezione. "sensoriale" = test al banco (stato misurato/verificato); "composizione" =
    # valore derivato da un dato compositivo (USDA/CIQUAL/glutammato), quantitativamente
    # fondato ma non una misura sensoriale diretta.
    _STATI_SENSORIALE = {"misurato", "verificato", "banco", "consolidato"}

    for row in nodi:
        dd = _coerce_data(row)
        # fuori universo: scorie solo_motore (voci tecniche, mai gusto) — non contano
        # nel denominatore. Onestà: tolgono rumore, non gonfiano la %.
        if _e_solo_motore(dd):
            continue
        tot += 1

        prop = dd.get("proprieta")
        prop = prop if isinstance(prop, dict) else {}
        meta = dd.get("proprieta_meta")
        meta = meta if isinstance(meta, dict) else {}

        famiglie = set()
        for a in ASSI:
            if prop.get(a) is not None:
                per_asse[a] += 1
            m = meta.get(a)
            m = m if isinstance(m, dict) else {}
            stato = (m.get("stato") or "").strip().lower()
            if m.get("grezzo") is not None and m.get("fonte"):
                # un valore ereditato dal generico NON è una misura di questo nodo:
                # conta nella sua riga, mai dentro "misurato", e non entra in per_fonte.
                if stato == "derivato-da-generico":
                    per_asse_generico[a] += 1
                else:
                    per_asse_misurato[a] += 1   # compat: sensoriale + composizione
                    if stato in _STATI_SENSORIALE:
                        per_asse_sensoriale[a] += 1
                    else:
                        per_asse_composizione[a] += 1
                    fam = _famiglia_fonte(m.get("fonte"))
                    if fam:
                        famiglie.add(fam)
            elif stato == "presenza-marcatori" and m.get("fonte"):
                # amaro da marcatori molecolari: PRESENZA documentata, non intensità misurata.
                # Riga propria, fuori da misurato/composizione.
                per_asse_marcatori[a] += 1

        # pannello nutrizionale: presente se c'è almeno un valore reale, non scaffolding vuoto
        nutr = dd.get("nutrienti")
        if isinstance(nutr, dict) and any(
            isinstance(v, dict) and v.get("valore") is not None for v in nutr.values()
        ):
            con_pannello += 1

        nmeta = dd.get("nutrienti_meta")
        nmeta = nmeta if isinstance(nmeta, dict) else {}
        fam = _famiglia_fonte(nmeta.get("fonte"))
        if fam:
            famiglie.add(fam)

        for fam in famiglie:
            per_fonte[fam] = per_fonte.get(fam, 0) + 1

    # per_fonte ordinato per conteggio decrescente, poi nome (lettura a colpo d'occhio)
    per_fonte_ord = dict(sorted(per_fonte.items(), key=lambda kv: (-kv[1], kv[0])))

    return {
        "totale_ingredienti": tot,
        "per_asse": per_asse,
        "per_asse_misurato": per_asse_misurato,
        "per_asse_sensoriale": per_asse_sensoriale,
        "per_asse_composizione": per_asse_composizione,
        "per_asse_derivato_generico": per_asse_generico,
        "per_asse_presenza_marcatori": per_asse_marcatori,
        "con_pannello_nutrienti": con_pannello,
        "per_fonte": per_fonte_ord,
        "percentuali": {
            "per_asse": {a: _pct(per_asse[a], tot) for a in ASSI},
            "per_asse_misurato": {a: _pct(per_asse_misurato[a], tot) for a in ASSI},
            "per_asse_sensoriale": {a: _pct(per_asse_sensoriale[a], tot) for a in ASSI},
            "per_asse_composizione": {a: _pct(per_asse_composizione[a], tot) for a in ASSI},
            "per_asse_derivato_generico": {a: _pct(per_asse_generico[a], tot) for a in ASSI},
            "per_asse_presenza_marcatori": {a: _pct(per_asse_marcatori[a], tot) for a in ASSI},
            "con_pannello_nutrienti": _pct(con_pannello, tot),
        },
        "assi": list(ASSI),
        "nota": NOTA,
        "nota_denominatore": NOTA_DENOMINATORE,
    }


@bp_cop_stato.route("/v1/copertura-stato", methods=["GET"])
def copertura_stato_json():
    """JSON SOLA LETTURA: numero di copertura del grafo.
    {totale_ingredienti, per_asse, per_asse_misurato, con_pannello_nutrienti,
     per_fonte, percentuali}. Solo SELECT name, data FROM nodes — zero scritture."""
    try:
        with connessione() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT name, data FROM nodes WHERE type IN ('Ingrediente','Prodotto') "
                "AND " + COND_NO_SOLO_MOTORE
            )
            righe = cur.fetchall()
            cur.close()
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)}), 500
    return jsonify(aggrega_copertura(righe))


@bp_cop_stato.route("/copertura-stato")
def copertura_stato_page():
    """Pagina interna (ops) col numero di copertura. Gate server-side: controllo admin centrale (header X-Admin-Secret o sessione admin); senza, rimanda a /admin/accesso."""
    import os as _os, hmac as _hmac
    from flask import request as _req, make_response
    import admin_auth as _aa
    if not _aa.admin_ok(_req):
        return _aa.vai_ad_accesso()
    resp = make_response(render_template("copertura-stato.html"))
    resp.headers["Cache-Control"] = "no-store"
    return resp


@bp_cop_stato.route("/admin/fenomeni-stato")
def fenomeni_stato():
    """READ-ONLY. Stato di sorgentazione dei fenomeni/tecniche: per ciascuno dice
    se ha causalita_fonte (fonte verificata), causalita (AI), un numero-bersaglio,
    e la disciplina. Serve a scegliere con criterio quali fenomeni ad alto impatto
    dei tre fronti (cucina/lievitati/bar) sorgentare. Nessuna scrittura."""
    import os as _os, hmac as _hmac, json as _json
    from flask import request as _req
    import admin_auth as _aa
    if not _aa.admin_ok(_req):
        return jsonify({"errore": "non autorizzato"}), 403
    solo_non = _req.args.get("solo_non_sorgentati") == "1"
    disc_filtro = (_req.args.get("disciplina") or "").strip().lower()
    try:
        with connessione() as conn:
            cur = conn.cursor()
            cur.execute("SELECT id, name, type, data FROM nodes WHERE type IN ('Fenomeno','Tecnica')")
            righe = cur.fetchall()
            cur.close()
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)}), 500
    fen = []
    n_fonte = n_causalita = n_nulla = 0
    for nid, nome, tipo, data in righe:
        dd = data if isinstance(data, dict) else (_json.loads(data) if data else {})
        ha_fonte = bool(dd.get("causalita_fonte"))
        ha_caus = bool(dd.get("causalita"))
        disc = (dd.get("disciplina") or "").strip()
        bers = dd.get("bersaglio") or {}
        num = bers.get("valore") if isinstance(bers, dict) else None
        if ha_fonte:
            n_fonte += 1
        elif ha_caus:
            n_causalita += 1
        else:
            n_nulla += 1
        if solo_non and ha_fonte:
            continue
        if disc_filtro and disc.lower() != disc_filtro:
            continue
        fen.append({"id": nid, "nome": nome, "tipo": tipo, "disciplina": disc,
                    "causalita_fonte": ha_fonte, "causalita_ai": ha_caus,
                    "numero_bersaglio": num})
    fen.sort(key=lambda x: (x["causalita_fonte"], not x["causalita_ai"], x["disciplina"], x["nome"]))
    return jsonify({
        "read_only": True,
        "totale_fenomeni": len(righe),
        "sorgentati_con_fonte": n_fonte,
        "solo_causalita_ai": n_causalita,
        "senza_nulla": n_nulla,
        "mostrati": len(fen),
        "filtri": {"solo_non_sorgentati": solo_non, "disciplina": disc_filtro or None},
        "fenomeni": fen,
    })


@bp_cop_stato.route("/admin/nucleo-stato")
def nucleo_stato():
    """READ-ONLY. Il NUCLEO: gli ingredienti davvero usati nei protocolli (archi
    usa_reagente), non i 4.261 totali (che includono la coda esotica del dataset
    aromatico). Per il nucleo dice quanti hanno i gusti MISURATI (assi 'derivato',
    non stima AI) e/o il pannello nutrizionale, e quanti restano da misurare — con
    l'elenco. È il numero vero e il buco vero del fossato. Nessuna scrittura."""
    import os as _os, hmac as _hmac, json as _json
    from flask import request as _req
    import admin_auth as _aa
    if not _aa.admin_ok(_req):
        return jsonify({"errore": "non autorizzato"}), 403
    ASSI_BASE = ("dolce", "salato", "grasso")  # i tre con derivazione reale (CIQUAL/USDA)
    try:
        with connessione() as conn:
            cur = conn.cursor()
            cur.execute("""SELECT DISTINCT n.id, n.name, n.data
                           FROM nodes n
                           JOIN edges e ON e.to_id = n.id AND e.relation = 'usa_reagente'
                           WHERE n.type IN ('Ingrediente','Prodotto')""")
            righe = cur.fetchall()
            cur.execute("SELECT COUNT(*) FROM nodes WHERE type IN ('Ingrediente','Prodotto')")
            totale_ing = cur.fetchone()[0]
            cur.close()
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)}), 500

    core = len(righe)
    con_nutrienti = con_assi_base = solidi = 0
    da_misurare = []
    for nid, nome, data in righe:
        dd = data if isinstance(data, dict) else (_json.loads(data) if data else {})
        meta = dd.get("proprieta_meta", {}) or {}
        ha_nutri = bool(dd.get("nutrienti"))
        assi_ok = sum(1 for a in ASSI_BASE if (meta.get(a, {}) or {}).get("stato") == "derivato")
        base_ok = assi_ok == len(ASSI_BASE)
        if ha_nutri: con_nutrienti += 1
        if base_ok: con_assi_base += 1
        if ha_nutri or base_ok:
            solidi += 1
        elif len(da_misurare) < 120:
            da_misurare.append(nome)
    da_misurare.sort()
    return jsonify({
        "read_only": True,
        "totale_ingredienti_grafo": totale_ing,
        "nucleo_usato_in_protocolli": core,
        "coda_non_usata": totale_ing - core,
        "nucleo_solidi_misurati_o_nutrienti": solidi,
        "nucleo_con_assi_base_misurati": con_assi_base,
        "nucleo_con_pannello_nutrienti": con_nutrienti,
        "nucleo_da_misurare": core - solidi,
        "percentuale_nucleo_solido": round(100.0 * solidi / core, 1) if core else 0,
        "esempi_da_misurare": da_misurare,
        "nota": "Nucleo = ingredienti con almeno un arco usa_reagente (usati davvero). "
                "'solido' = pannello nutrienti o i tre assi base derivati da misura, non stima AI.",
    })
