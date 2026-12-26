"""Strumento admin di VERIFICA della selezione del fenomeno (Q1, approvato dal revisore il 17/12/2026).
Solo lettura: connessione al database read-only, nessuna scrittura (nemmeno il registro costi),
nessun effetto sulla chat pubblica. Protetto dalla chiave admin nell'header X-Admin-Secret."""
from errori_interni import testo_errore as _testo_errore  # PR errori-generici: errori interni mai al client
import hmac
import json
import os
import time
from pathlib import Path

import psycopg2
from flask import Blueprint, Response, jsonify, render_template, request

import verifica_selezione as V

bp_verifica = Blueprint("verifica_selezione", __name__)
_DOMANDE = Path(__file__).resolve().parent.parent / "data" / "verifica_selezione_domande.json"
MAX_PER_CHIAMATA = 4


def _admin(req):
    # Solo header X-Admin-Secret (la pagina lo manda da sé): confronto del controllo centrale.
    import admin_auth
    return admin_auth.header_ok(req)


def _conn_sola_lettura():
    conn = psycopg2.connect(os.environ["DATABASE_URL"])
    conn.set_session(readonly=True, autocommit=True)
    return conn


@bp_verifica.route("/admin/verifica-selezione")
def pagina():
    """La pagina non contiene dati del database: senza chiave l'esecuzione risponde 403."""
    r = Response(render_template("admin-verifica-selezione.html",
                                 domande=json.loads(_DOMANDE.read_text(encoding="utf-8"))))
    r.headers["X-Robots-Tag"] = "noindex, nofollow"
    r.headers["Cache-Control"] = "no-store"
    return r


@bp_verifica.route("/admin/verifica-selezione/esegui", methods=["POST"])
def esegui():
    if not _admin(request):
        return jsonify({"errore": "non autorizzato"}), 403
    body = request.get_json(silent=True) or {}
    domande = body.get("domande") or []
    ripetizioni = 2 if body.get("ripetizioni") == 2 else 1
    if not isinstance(domande, list) or not domande or len(domande) > MAX_PER_CHIAMATA:
        return jsonify({"errore": f"da 1 a {MAX_PER_CHIAMATA} domande per chiamata"}), 400
    conn = _conn_sola_lettura()
    try:
        fen = V.carica_fenomeni(conn)
    finally:
        conn.close()
    risultati = []
    for d in domande:
        q = str(d.get("q", ""))[:500]
        giri = []
        for _ in range(ripetizioni):
            t0 = time.time()
            try:
                r = V.verifica_domanda(fen, q)
            except Exception as e:  # l'errore si riporta, non si nasconde
                r = {"errore": _testo_errore(e)}
            r["secondi"] = round(time.time() - t0, 2)
            giri.append(r)
        risultati.append({"id": d.get("id"), "q": q, "giri": giri})
    return jsonify({"config": dict(V.CONFIG, commit=(os.environ.get("RAILWAY_GIT_COMMIT_SHA") or "")[:40],
                                   fenomeni_letti=len(fen), ripetizioni=ripetizioni),
                    "risultati": risultati})
