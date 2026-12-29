"""Banco di prova dei modelli — pagina e rotta admin (richiesta del titolare, 29/12/2026).
Stesso schema di /admin/collaudo-esteso:
- chiave admin accettata SOLO dall'header X-Admin-Secret (mai dall'indirizzo, mai dal cookie);
- con un header Origin di un altro sito la richiesta è rifiutata;
- database in sola lettura (connessione dedicata), nessun registro costi, nessuna scrittura;
- i casi arrivano dalla pagina (JSON incollato): non stanno nel repository.
Logica in banco_prova.py."""
import os
from urllib.parse import urlparse

import psycopg2
from flask import Blueprint, Response, jsonify, render_template, request

import banco_prova as B

bp_banco_prova = Blueprint("banco_prova", __name__)


def _admin(req):
    import admin_auth
    return admin_auth.header_ok(req)


def _origine_ammessa(req):
    """Senza Origin (script, curl) passa; con Origin deve essere lo stesso host della richiesta."""
    o = req.headers.get("Origin")
    if not o:
        return True
    return urlparse(o).netloc == req.host


def _db_sola_lettura():
    """Connessione dedicata in sola lettura: una scrittura fallirebbe nel database stesso."""
    from db import _PgCompat
    conn = psycopg2.connect(os.environ["DATABASE_URL"])
    conn.set_session(readonly=True, autocommit=True)
    return _PgCompat(conn), conn.close


@bp_banco_prova.route("/admin/banco-prova")
def pagina():
    """La pagina non contiene dati: senza chiave l'esecuzione risponde 403."""
    r = Response(render_template("admin-banco-prova.html", modelli=B.NOMI_MODELLI, compiti=B.COMPITI,
                                 max_per_chiamata=B.MAX_PER_CHIAMATA, tempo_per_caso=B.TEMPO_PER_CASO))
    r.headers["X-Robots-Tag"] = "noindex, nofollow"
    r.headers["Cache-Control"] = "no-store"
    return r


@bp_banco_prova.route("/admin/banco-prova/esegui", methods=["POST"])
def esegui():
    if not _admin(request):
        return jsonify({"errore": "non autorizzato"}), 403
    if not _origine_ammessa(request):
        return jsonify({"errore": "origine non ammessa"}), 403
    body = request.get_json(silent=True)
    if not isinstance(body, dict):                # JSON malformato, lista, numero, testo: 400 (P2-2)
        return jsonify({"errore": "il corpo deve essere un oggetto JSON con «modello» e «casi»"}), 400
    modello = body.get("modello")
    casi = body.get("casi")
    if modello not in B.NOMI_MODELLI:
        return jsonify({"errore": f"modello: uno tra {list(B.NOMI_MODELLI)}"}), 400
    if not isinstance(casi, list) or not casi or len(casi) > B.MAX_PER_CHIAMATA:
        return jsonify({"errore": f"da 1 a {B.MAX_PER_CHIAMATA} casi per chiamata"}), 400
    validi = []
    for i, c in enumerate(casi):
        try:
            validi.append(B.valida_caso(c))
        except B.CasoNonValido as e:
            cid = c.get("id") if isinstance(c, dict) and isinstance(c.get("id"), str) else f"#{i + 1}"
            return jsonify({"errore": "caso non valido", "caso": cid[:40], "motivo": e.args[0]}), 400
    db, chiudi = _db_sola_lettura()
    try:
        risultati = [B.esegui_caso(db, c, modello) for c in validi]
    finally:
        chiudi()
    return jsonify({"config": {"commit": (os.environ.get("RAILWAY_GIT_COMMIT_SHA") or "")[:40],
                               "deploy": os.environ.get("RAILWAY_DEPLOYMENT_ID") or "",
                               "modello": modello, "modello_id": B.modello_id(modello),
                               "prezzo_usd_per_milione": B.prezzo(B.modello_id(modello))[0],
                               "fonte_prezzo": B.prezzo(B.modello_id(modello))[1],
                               "costo": "stima per eccesso: token di cache al prezzo pieno d'ingresso",
                               "tempo_per_caso_s": B.TEMPO_PER_CASO,
                               "database": "sola lettura", "registro_costi": "non scritto"},
                    "risultati": risultati})
