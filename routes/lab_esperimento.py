# -*- coding: utf-8 -*-
# LAB ESPERIMENTO — perno "forma-esperimento" (PROTOTIPO, isolato).
#
# Serve SOLO /lab/<ingrediente>: l'ingrediente apre il suo BANCO DI LAVORO —
# cos'e' (identita' + firma di gusto con provenienza) -> "Cosa ci fai" (gli
# esperimenti/Protocol Hub, raggruppati per rilevanza protagonista/comprimario)
# -> dentro un esperimento (obiettivo, bersaglio, la CAUSALITA' del fenomeno,
# variabile critica, osservazione, correzione, attrezzo nel punto giusto).
#
# Niente logica dati qui: la pagina fa fetch client-side degli endpoint gia'
# esistenti (/v1/ingrediente, /v1/profilo-gusto, /v1/ingrediente/<x>/protocolli,
# /v1/protocollo/<id>). Pagina nuova e isolata (strangler-fig): NON tocca
# nessuna pagina del FE esistente. E' il prototipo da testare prima di estendere.
from flask import Blueprint, render_template, make_response

bp_lab = Blueprint("lab_esperimento", __name__)


def _esiste(ingrediente):
    """L'ingrediente (o la preparazione aperta per nome) esiste? True/False; None se il DB
    non risponde. Stesse letture che fa la pagina dalle sue API: /v1/ingrediente
    (_risolvi_ingrediente, tollerante a plurali e accenti) e /v1/preparazione (nome esatto
    fra le varianti). Solo SELECT, nessuna scrittura (audit 19/12: prima sempre HTTP 200)."""
    try:
        from db import carica_grafo
        from routes.misc import _risolvi_ingrediente, _varianti_nome
        db = carica_grafo()
        def _c(r, key, idx): return r[key] if hasattr(r, "keys") else r[idx]
        if _risolvi_ingrediente(db, ingrediente, _c):
            return True
        varianti = [v.lower() for v in _varianti_nome(ingrediente)] or [(ingrediente or "").lower()]
        _ph = ",".join("%s" for _ in varianti)
        righe = db.execute("SELECT id FROM ricette WHERE LOWER(nome) IN (" + _ph + ") LIMIT 1", tuple(varianti)).fetchall()
        return bool(righe)
    except Exception:
        return None


def _nodo_esatto(chiave):
    """(id, nome) del nodo Ingrediente/Prodotto con quell'id o con quel nome esatto (senza
    differenze di maiuscole); None se non c'e' o se il DB non risponde. Solo SELECT."""
    try:
        from db import carica_grafo
        db = carica_grafo()
        righe = db.execute("SELECT id, name FROM nodes WHERE (id=? OR LOWER(name)=LOWER(?)) "
                           "AND type IN ('Ingrediente','Prodotto') LIMIT 1", (chiave, chiave)).fetchall()
        if not righe:
            return None
        r = righe[0]
        def _c(key, idx): return r[key] if hasattr(r, "keys") else r[idx]
        return (_c("id", 0), _c("name", 1))
    except Exception:
        return None


@bp_lab.route("/lab/<path:ingrediente>", methods=["GET"])
def lab(ingrediente):
    """FRONTEND — perno forma-esperimento: l'ingrediente apre un laboratorio,
    non una pagina. Prototipo su dati veri (Costituzione ART.5 #419).
    Se l'ingrediente non esiste la pagina e' la stessa (col suo stato vuoto e i link utili),
    ma con HTTP 404; se il DB non risponde resta 200 (meglio che un 404 sbagliato).
    Nomi con «/» (71 varieta' del Mondo, collaudo 22-12): <path:> accetta il «/» e la pagina
    lavora con l'id del nodo (le API /v1/ingrediente/<x> non accettano un «/»), mostrando
    il nome vero. Lo stesso se si apre il Lab con l'id di un nodo."""
    ing_api, nome_vista = ingrediente, ingrediente
    nodo = _nodo_esatto(ingrediente) if ("/" in ingrediente or "-" in ingrediente or "_" in ingrediente) else None
    if nodo and ("/" in ingrediente or ingrediente == nodo[0]):
        ing_api, nome_vista = nodo
    stato = 404 if _esiste(ing_api) is False else 200
    resp = make_response(render_template("lab-esperimento.html", ingrediente=ing_api,
                                         nome_vista=nome_vista), stato)
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    resp.headers["Pragma"] = "no-cache"
    resp.headers["Expires"] = "0"
    return resp
