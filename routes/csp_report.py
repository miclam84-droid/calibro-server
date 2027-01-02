# ============================================================
# routes/csp_report.py — raccolta dei report della CSP di sola misura (sicurezza_csp.py).
#
#   POST /csp-report        pubblico (lo chiama il browser). Corpo al massimo 16 KB, al massimo
#                           60 report al minuto per IP (oltre: 204 senza contare), al massimo 500
#                           voci diverse in memoria (oltre: conteggio in «altro»). Risponde sempre
#                           204, niente corpo. Non scrive nel database né nei log.
#   GET  /admin/csp-report  admin (sola lettura): i conteggi, dal più frequente.
#
# Cosa si tiene: solo direttiva violata, tipo di risorsa bloccata (inline, eval o l'origine dello
# script esterno), percorso della pagina SENZA query e file:riga dello script quando c'è. Niente
# IP, niente frammenti di codice (script-sample), niente parametri dell'indirizzo.
# I conteggi vivono nella memoria del processo: si azzerano a ogni rilascio e ognuno dei 2 processi
# di gunicorn ha i suoi (la GET mostra quelli del processo che risponde). Per misurare basta.
# ============================================================
import json
import threading
import time
from urllib.parse import urlsplit

from flask import Blueprint, request, jsonify, make_response

import sicurezza_csp

bp_csp_report = Blueprint("csp_report", __name__)

MAX_CORPO = 16 * 1024
MAX_VOCI = 500
LIMITE_PER_IP = 60
FINESTRA = 60

_LOCK = threading.Lock()
_conteggi = {}          # (direttiva, bloccato, pagina, sorgente) -> numero
_per_ip = {}            # chiave ip -> [istanti]
_stato = {"totale": 0, "scartati_limite": 0, "altro": 0, "dal": time.time()}


def _vuoto():
    r = make_response("", 204)
    r.headers["Cache-Control"] = "no-store"
    return r


def _percorso(url):
    try:
        p = urlsplit(str(url or ""))
        return (p.path or "/")[:200]
    except Exception:
        return "?"


def _bloccato(valore):
    v = str(valore or "").strip()
    if v in ("inline", "eval", "wasm-eval", "trusted-types-policy", "trusted-types-sink"):
        return v
    if not v:
        return "inline"
    try:
        p = urlsplit(v)
        if p.scheme in ("http", "https"):
            return f"{p.scheme}://{p.netloc}"[:120]
        return (p.scheme or v)[:40]
    except Exception:
        return "?"


def _voci(dati):
    """Report nel formato report-uri ({"csp-report": {...}}) o Reporting API ([{"type", "body"}])."""
    if isinstance(dati, dict) and isinstance(dati.get("csp-report"), dict):
        r = dati["csp-report"]
        yield (r.get("effective-directive") or r.get("violated-directive") or "?",
               r.get("blocked-uri"), r.get("document-uri"), r.get("source-file"), r.get("line-number"))
    elif isinstance(dati, list):
        for x in dati[:20]:
            if isinstance(x, dict) and x.get("type") == "csp-violation" and isinstance(x.get("body"), dict):
                b = x["body"]
                yield (b.get("effectiveDirective") or "?", b.get("blockedURL"), b.get("documentURL"),
                       b.get("sourceFile"), b.get("lineNumber"))


def _ammesso(chiave_ip, ora):
    t = [x for x in _per_ip.get(chiave_ip, ()) if ora - x < FINESTRA]
    if len(t) >= LIMITE_PER_IP:
        _per_ip[chiave_ip] = t
        return False
    t.append(ora)
    _per_ip[chiave_ip] = t
    if len(_per_ip) > 5000:             # niente memoria che cresce senza limite
        for k in [k for k, v in _per_ip.items() if not v or ora - v[-1] >= FINESTRA]:
            _per_ip.pop(k, None)
        if len(_per_ip) > 5000:
            _per_ip.clear()
    return True


@bp_csp_report.route(sicurezza_csp.PERCORSO_REPORT, methods=["POST"])
def raccogli():
    if (request.content_length or 0) > MAX_CORPO:
        return _vuoto()
    from utils import ip_client, _chiave_ip
    ora = time.time()
    with _LOCK:
        if not _ammesso(_chiave_ip(ip_client()), ora):
            _stato["scartati_limite"] += 1
            return _vuoto()
    grezzo = request.stream.read(MAX_CORPO + 1)     # mai più di 16 KB letti, anche senza Content-Length
    if len(grezzo) > MAX_CORPO:
        return _vuoto()
    try:
        dati = json.loads(grezzo.decode("utf-8"))
    except Exception:
        return _vuoto()
    with _LOCK:
        for direttiva, bloccato, documento, sorgente, riga in _voci(dati):
            src = ""
            if sorgente:
                src = _percorso(sorgente) + (f":{int(riga)}" if isinstance(riga, int) else "")
            chiave = (str(direttiva)[:60], _bloccato(bloccato), _percorso(documento), src[:220])
            _stato["totale"] += 1
            if chiave in _conteggi:
                _conteggi[chiave] += 1
            elif len(_conteggi) < MAX_VOCI:
                _conteggi[chiave] = 1
            else:
                _stato["altro"] += 1
    return _vuoto()


@bp_csp_report.route("/admin/csp-report", methods=["GET"])
def riepilogo():
    import admin_auth
    if not admin_auth.admin_ok(request):
        return jsonify({"errore": "non autorizzato"}), 403
    with _LOCK:
        voci = sorted(_conteggi.items(), key=lambda kv: -kv[1])
        stato = dict(_stato)
    pagine = {}
    for (direttiva, bloccato, pagina, _src), n in voci:
        pagine[pagina] = pagine.get(pagina, 0) + n
    r = jsonify({
        "nota": "Conteggi della CSP di sola misura (script-src 'self'), memoria di questo processo "
                "dall'ultimo avvio. Nessuno script viene bloccato.",
        "politica_misurata": sicurezza_csp.CSP_MISURA,
        "dal": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(stato["dal"])),
        "totale_report": stato["totale"],
        "scartati_per_limite": stato["scartati_limite"],
        "oltre_il_tetto_voci": stato["altro"],
        "per_pagina": dict(sorted(pagine.items(), key=lambda kv: -kv[1])),
        "voci": [{"direttiva": d, "bloccato": b, "pagina": p, "sorgente": s, "n": n}
                 for (d, b, p, s), n in voci],
    })
    r.headers["Cache-Control"] = "no-store"
    return r
