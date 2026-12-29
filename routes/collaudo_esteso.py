"""Strumento admin di COLLAUDO ESTESO della chat con l'AI vera (Q3+Q4, revisore 19/12/2026).
Fa girare le domande di un insieme autorizzato (data/collaudo_esteso_domande.json) su Haiku o Sonnet (i modelli
della chat) o, per il collaudo COMPARATIVO (titolare 29/12 14:40, solo qui), su Opus 5.5 o Fable 5.2,
con le istruzioni «attuale» o «candidata» (PR #786), e restituisce per ogni risposta prompt, grounding,
risposta, modello e controllo dei numeri.
- Protetto dalla chiave admin, accettata SOLO dall'header X-Admin-Secret.
- Accetta solo id dell'insieme autorizzato: nessun testo libero, nessun'altra domanda.
- Database in sola lettura (nessuna scrittura nel grafo), nessun registro costi, nessun log su database.
- Non tocca la chat pubblica: nessun modulo della chat importa questo strumento (c'è un test)."""
import hashlib
import hmac
import json
import os
from pathlib import Path

import psycopg2
from flask import Blueprint, Response, jsonify, render_template, request

import collaudo_esteso as C

bp_collaudo_esteso = Blueprint("collaudo_esteso", __name__)
DOMANDE_FILE = Path(__file__).resolve().parent.parent / "data" / "collaudo_esteso_domande.json"
MAX_PER_CHIAMATA = 2      # domande per chiamata; ognuna fino a ai_gateway.CHIAMATE_MASSIME_PER_DOMANDA (5) chiamate al
                          # modello: 2 nel primo giro + 3 nella continuazione dopo «calcola»


def _domande():
    raw = DOMANDE_FILE.read_bytes()
    return json.loads(raw.decode("utf-8")), hashlib.sha256(raw).hexdigest()


def _admin(req):
    # Solo header X-Admin-Secret (la pagina lo manda da sé): confronto del controllo centrale.
    import admin_auth
    return admin_auth.header_ok(req)


def _db_sola_lettura():
    """Connessione dedicata in sola lettura: una scrittura fallirebbe nel database stesso."""
    from db import _PgCompat
    conn = psycopg2.connect(os.environ["DATABASE_URL"])
    conn.set_session(readonly=True, autocommit=True)
    return _PgCompat(conn), conn.close


@bp_collaudo_esteso.route("/admin/collaudo-esteso")
def pagina():
    """La pagina contiene solo le domande autorizzate (già pubbliche): senza chiave l'esecuzione risponde 403."""
    dati, sha = _domande()
    r = Response(render_template("admin-collaudo-esteso.html", dati=dati, sha=sha,
                                 max_per_chiamata=MAX_PER_CHIAMATA))
    r.headers["X-Robots-Tag"] = "noindex, nofollow"
    r.headers["Cache-Control"] = "no-store"
    return r


@bp_collaudo_esteso.route("/admin/collaudo-esteso/esegui", methods=["POST"])
def esegui():
    if not _admin(request):
        return jsonify({"errore": "non autorizzato"}), 403
    body = request.get_json(silent=True) or {}
    ids = body.get("ids") or []
    modello = body.get("modello")
    variante = body.get("variante")
    ripetizioni = 2 if body.get("ripetizioni") == 2 else 1
    if modello not in C.MODELLI:
        return jsonify({"errore": f"modello: uno tra {list(C.MODELLI)}"}), 400
    if variante not in C.VARIANTI:
        return jsonify({"errore": f"variante: una tra {list(C.VARIANTI)}"}), 400
    if not isinstance(ids, list) or not ids or len(ids) > MAX_PER_CHIAMATA:
        return jsonify({"errore": f"da 1 a {MAX_PER_CHIAMATA} domande per chiamata"}), 400
    dati, sha = _domande()
    per_id = {d["id"]: d for d in dati["domande"]}
    fuori = [i for i in ids if not isinstance(i, str) or i not in per_id]
    if fuori:
        return jsonify({"errore": "id non presenti nell'insieme autorizzato", "id": [str(i)[:20] for i in fuori]}), 400
    db, chiudi = _db_sola_lettura()
    try:
        risultati = []
        for i in ids:
            giri = [C.esegui_domanda(db, per_id[i], modello, variante) for _ in range(ripetizioni)]
            risultati.append({"id": i, "giri": giri})
    finally:
        chiudi()
    return jsonify({"config": {"commit": (os.environ.get("RAILWAY_GIT_COMMIT_SHA") or "")[:40],
                               "deploy": os.environ.get("RAILWAY_DEPLOYMENT_ID") or "",
                               "domande_sha256": sha, "varianti_sha256": C.VARIANTI_SHA256,
                               "candidata_gia_in_uso": C.candidata_gia_in_uso(),
                               "impronta_testo_sha256": C.impronta_testo_sha256(variante),
                               "modello": modello, "variante": variante, "ripetizioni": ripetizioni,
                               "orchestratore_pagina": os.environ.get("MATTER_ORCHESTRATORE_PAGINA", "off"),
                               "database": "sola lettura", "registro_costi": "non scritto",
                               # PR chat-seguito-877: costo stimato in memoria (ogni giro ha il suo «costo»)
                               "costo_usd_stimato": round(sum((g.get("costo") or {}).get("costo_usd_stimato") or 0
                                                              for r in risultati for g in r["giri"]), 6)},
                    "risultati": risultati})
