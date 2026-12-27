# -*- coding: utf-8 -*-
# ============================================================
# PAGINA FAMIGLIE — gli ingredienti raggruppati per CATEGORIA DI CUCINA
# (ortaggi, latte e formaggi, erbe e spezie…), non per famiglia botanica.
#
# Decisione di Michele (22-12): la famiglia botanica (data.tassonomia, da Wikidata)
# è vuota su tutti i nodi e a un cuoco o a un barista serve poco. La categoria di
# cucina invece c'è quasi ovunque (data.categoria), ma è disordinata: la ripulisce
# categorie_cucina.categoria_cucina(), che qui usiamo e basta.
#
# SOLA LETTURA: un solo SELECT sui nodi, nessuna scrittura, nessuna AI, nessuna rete.
# Esclusi: i nodi tecnici solo_motore (voci del flavor network) e le voci che non
# sono alimenti (categorie_cucina.NON_ALIMENTI); nascosti, non cancellati, le famiglie e i
# generi botanici, le razze di api e le essenze da profumeria
# (categorie_cucina.NASCOSTI_DALLE_CATEGORIE, regola di Michele 23-12).
# Le funzioni pure (_righe_ingredienti, _aggrega_categorie, _ingredienti_di_categoria)
# lavorano su nodi (nome, data) finti nei test: niente DB.
# ============================================================
from errori_interni import testo_errore as _testo_errore  # PR errori-generici: errori interni mai al client
import json

from flask import Blueprint, render_template, make_response, jsonify, request

from db import connessione
from categorie_cucina import (
    ALTRO, CATEGORIE, categoria_cucina, categoria_da_etichetta, e_non_alimento,
    e_nascosto_dalle_categorie, nome_categoria,
)

bp_famiglia = Blueprint("pagina_famiglia", __name__)

_TIPI_INGREDIENTE = ("Ingrediente", "Prodotto")
_LINGUE = ("it", "en", "es")
_ORDINE = {slug: i for i, slug in enumerate(CATEGORIE)}

NOTA = ("Categorie di cucina ricavate dal campo «categoria» dei nodi con una tabella "
        "fissa (categorie_cucina.py). Esclusi i nodi tecnici solo_motore. Dove la "
        "categoria non è chiara l'ingrediente sta in «Altro»: non ne inventiamo una.")


# ─────────────────────────────────────────────────────────────────────────────
# FUNZIONI PURE
# ─────────────────────────────────────────────────────────────────────────────

def _data_dict(data):
    if isinstance(data, dict):
        return data
    if isinstance(data, str) and data:
        try:
            d = json.loads(data)
            return d if isinstance(d, dict) else {}
        except Exception:
            return {}
    return {}


def _e_solo_motore(dd):
    """Stessa regola di COND_NO_SOLO_MOTORE: campo valorizzato (anche false) -> fuori."""
    return dd.get("solo_motore") is not None


def _righe_ingredienti(nodi):
    """nodi: iterabile di (nome, data). Ritorna un dict {nome minuscolo: riga} con UNA riga
    per ingrediente consultabile: {nome, categoria, data}.
    - salta i nodi solo_motore, le voci non alimentari e quelle nascoste dalle categorie
      (famiglie e generi botanici, razze di api, essenze da profumeria);
    - due nodi con lo stesso nome (Ingrediente + Prodotto) contano una volta sola: vince
      quello con una categoria vera rispetto ad «Altro», poi il primo incontrato.
    Così i conteggi e gli elenchi tornano sempre uguali."""
    righe = {}
    for nome, data in nodi:
        if not isinstance(nome, str) or not nome.strip():
            continue
        dd = _data_dict(data)
        if _e_solo_motore(dd) or e_non_alimento((nome, dd)) or e_nascosto_dalle_categorie((nome, dd)):
            continue
        slug = categoria_cucina((nome, dd))
        k = nome.strip().lower()
        gia = righe.get(k)
        if gia is None or (gia["categoria"] == ALTRO and slug != ALTRO):
            righe[k] = {"nome": nome.strip(), "categoria": slug, "data": dd}
    return righe


def _aggrega_categorie(nodi):
    """Elenco delle categorie con il numero di ingredienti, nell'ordine fisso di
    CATEGORIE (Altro in fondo). Le categorie vuote non compaiono.
    Ogni voce: {slug, nome:{it,en,es}, conteggio}."""
    conta = {}
    for r in _righe_ingredienti(nodi).values():
        conta[r["categoria"]] = conta.get(r["categoria"], 0) + 1
    out = [{"slug": s, "nome": dict(CATEGORIE[s]), "conteggio": n} for s, n in conta.items()]
    out.sort(key=lambda r: _ORDINE.get(r["slug"], 999))
    return out


def _etichette_non_in_tabella(nodi, limite=30):
    """Le etichette grezze che la tabella fissa non conosce, con quanti ingredienti le
    portano (le più frequenti prima). Serve a Michele per allungare la tabella."""
    conta = {}
    for r in _righe_ingredienti(nodi).values():
        e = r["data"].get("categoria")
        if isinstance(e, str) and e.strip() and categoria_da_etichetta(e) is None:
            conta[e.strip()] = conta.get(e.strip(), 0) + 1
    voci = sorted(conta.items(), key=lambda kv: (-kv[1], kv[0].lower()))[:limite]
    return [{"etichetta": e, "ingredienti": n} for e, n in voci]


def _nome_mostrato(riga, lingua):
    """Nome dell'ingrediente nella lingua chiesta (data.nome_i18n), altrimenti quello italiano."""
    if lingua in ("en", "es"):
        n18 = riga["data"].get("nome_i18n")
        if isinstance(n18, dict):
            t = n18.get(lingua)
            if isinstance(t, str) and t.strip():
                return t.strip()
    return riga["nome"]


def _ingredienti_di_categoria(nodi, slug, lingua="it"):
    """Gli ingredienti di una categoria, in ordine alfabetico del nome mostrato.
    Ogni voce: {nome (italiano, apre /lab/<nome>), mostra (nella lingua chiesta)}."""
    out = []
    for r in _righe_ingredienti(nodi).values():
        if r["categoria"] == slug:
            out.append({"nome": r["nome"], "mostra": _nome_mostrato(r, lingua)})
    out.sort(key=lambda v: (v["mostra"].lower(), v["nome"].lower()))
    return out


def _lingua():
    l = (request.args.get("lang") or "it").lower()[:2]
    return l if l in _LINGUE else "it"


# ─────────────────────────────────────────────────────────────────────────────
# LETTURA GRAFO (sola lettura)
# ─────────────────────────────────────────────────────────────────────────────

def _leggi_nodi_ingrediente():
    """Tutti i nodi ingrediente/prodotto non tecnici, come lista di (nome, data). Sola lettura."""
    from routes.criteri import DATABASE_URL
    from routes.copertura_stato import COND_NO_SOLO_MOTORE
    if not DATABASE_URL:
        return None
    ph = ",".join(["%s"] * len(_TIPI_INGREDIENTE))
    with connessione() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT name, data FROM nodes WHERE type IN (%s) AND %s" % (ph, COND_NO_SOLO_MOTORE),
            _TIPI_INGREDIENTE,
        )
        righe = cur.fetchall()
        cur.close()
    return [(r[0], r[1]) for r in righe]


# ─────────────────────────────────────────────────────────────────────────────
# ENDPOINT
# ─────────────────────────────────────────────────────────────────────────────

@bp_famiglia.route("/v1/famiglie", methods=["GET"])
def v1_famiglie():
    """Le categorie di cucina con il numero di ingredienti. SOLA LETTURA."""
    try:
        nodi = _leggi_nodi_ingrediente()
    except Exception as e:
        return jsonify({"errore": _testo_errore(e), "categorie": []}), 500
    if nodi is None:
        return jsonify({"nota": "DB non disponibile", "categorie": []})
    categorie = _aggrega_categorie(nodi)
    return jsonify({
        "categorie": categorie,
        "totale_categorie": len([c for c in categorie if c["slug"] != ALTRO]),
        "totale_ingredienti": sum(c["conteggio"] for c in categorie),
        "in_altro": next((c["conteggio"] for c in categorie if c["slug"] == ALTRO), 0),
        "etichette_non_in_tabella": _etichette_non_in_tabella(nodi),
        "nota": NOTA,
    })


@bp_famiglia.route("/v1/famiglia/<slug>", methods=["GET"])
def v1_famiglia(slug):
    """Gli ingredienti di una categoria di cucina. ?lang=en|es per i nomi tradotti
    (dove ci sono). Ogni ingrediente porta il nome italiano per aprire /lab/<nome>."""
    slug = (slug or "").strip().lower()
    if slug not in CATEGORIE:
        return jsonify({"errore": "categoria sconosciuta",
                        "categorie": list(CATEGORIE)}), 404
    lingua = _lingua()
    try:
        nodi = _leggi_nodi_ingrediente()
    except Exception as e:
        return jsonify({"errore": _testo_errore(e), "ingredienti": []}), 500
    if nodi is None:
        return jsonify({"nota": "DB non disponibile", "ingredienti": []})
    ingredienti = _ingredienti_di_categoria(nodi, slug, lingua)
    return jsonify({
        "slug": slug,
        "nome": dict(CATEGORIE[slug]),
        "titolo": nome_categoria(slug, lingua),
        "conteggio": len(ingredienti),
        "ingredienti": ingredienti,
    })


@bp_famiglia.route("/famiglie", methods=["GET"])
def pagina_famiglie():
    """Pagina «Ingredienti per categoria»: categorie -> ingredienti -> scheda /lab/<nome>.
    Sistema di design attuale (matter3.css), IT/EN/ES."""
    resp = make_response(render_template("famiglie.html"))
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    resp.headers["Pragma"] = "no-cache"
    resp.headers["Expires"] = "0"
    return resp
