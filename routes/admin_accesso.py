# ============================================================
# routes/admin_accesso.py — entrata e uscita del titolare nelle pagine admin (criterio C7).
#
#   GET  /admin/accesso   modulo con un solo campo (la chiave admin), metodo POST
#   POST /admin/accesso   chiave giusta -> cookie di sessione firmato (8 ore) e ritorno alla pagina
#                         chiesta; chiave sbagliata -> 401; troppi tentativi -> 429 (limite globale
#                         in Postgres, 5 ogni 15 minuti per IP); database giù -> 503 (fail-closed)
#   GET  /admin/uscita    bottone "Esci"
#   POST /admin/uscita    cancella i cookie di sessione
#
# La logica (firma, CSRF, limite tentativi) sta in admin_auth.py. Qui la chiave non viene
# mai stampata né scritta nei log: si registra solo l'esito.
# ============================================================
from html import escape

from flask import Blueprint, request, make_response, redirect

import admin_auth as AA

bp_admin_accesso = Blueprint("admin_accesso", __name__)

# Pagine admin principali, per non dover ricordare gli indirizzi dopo l'accesso.
_PAGINE = [
    ("/hq", "Galileo HQ (stato dell'ecosistema)"),
    ("/atlas-studio", "Atlas Studio (schede scienza)"),
    ("/copertura-stato", "Copertura delle schede"),
    ("/admin/copertura", "Copertura gusto"),
    ("/admin/tassonomia", "Tassonomia Wikidata"),
    ("/admin/gusti-search-runner", "Runner gusti USDA e fonti Atlante"),
    ("/admin/build", "Build (strumenti di costruzione)"),
    ("/health/check", "Salute del sistema"),
]


def _pagina(titolo, corpo, stato=200):
    html = (
        "<!doctype html><html lang='it'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<meta name='robots' content='noindex,nofollow'>"
        f"<title>{escape(titolo)} · Matter admin</title>"
        "<style>body{font-family:system-ui,-apple-system,sans-serif;max-width:480px;margin:40px auto;"
        "padding:0 16px;color:#141d22;background:#ecebe5}h1{font-size:22px;margin:0 0 12px}"
        "input[type=password]{width:100%;box-sizing:border-box;min-height:48px;font-size:16px;"
        "padding:0 12px;border:1.5px solid #141d22;margin:8px 0 12px;background:#fff}"
        "button{min-height:48px;width:100%;font-size:16px;font-weight:700;border:0;background:#0E5A4F;"
        "color:#fff;cursor:pointer}.err{color:#a5272a;font-weight:600}.nota{color:#3d4a50;font-size:14px}"
        "ul{padding-left:18px}li{margin:6px 0}a{color:#0E5A4F}</style></head><body>"
        f"{corpo}</body></html>"
    )
    r = make_response(html, stato)
    r.headers["Content-Type"] = "text/html; charset=utf-8"
    r.headers["Cache-Control"] = "no-store"
    r.headers["Referrer-Policy"] = "no-referrer"
    r.headers["X-Frame-Options"] = "DENY"
    return r


def _modulo(prossima, errore=""):
    err = f"<p class='err'>{escape(errore)}</p>" if errore else ""
    return (
        "<h1>Accesso admin</h1>"
        "<p class='nota'>Incolla la chiave admin. Resti dentro per 8 ore su questo browser.</p>"
        f"{err}"
        f"<form method='post' action='{AA.PAGINA_ACCESSO}' autocomplete='on'>"
        # campo utente fisso: aiuta il gestore di password del browser a salvare la chiave
        "<input type='text' name='utente' value='admin' autocomplete='username' hidden>"
        "<label for='chiave'>Chiave admin</label>"
        "<input id='chiave' type='password' name='chiave' autocomplete='current-password' required autofocus>"
        f"<input type='hidden' name='prossima' value='{escape(prossima)}'>"
        "<button type='submit'>Entra</button></form>"
    )


def _dentro():
    voci = "".join(f"<li><a href='{escape(u)}'>{escape(t)}</a></li>" for u, t in _PAGINE)
    return (
        "<h1>Sei dentro</h1>"
        "<p class='nota'>La sessione admin dura 8 ore su questo browser.</p>"
        f"<ul>{voci}</ul>"
        f"<form method='post' action='{AA.PAGINA_USCITA}'>"
        "<button type='submit' style='background:#5a6c70'>Esci</button></form>"
    )


@bp_admin_accesso.route(AA.PAGINA_ACCESSO, methods=["GET"])
def admin_accesso_pagina():
    prossima = AA.prossima_sicura(request.args.get("prossima"))
    sessione = AA.leggi_sessione(request)
    if sessione is not None:
        return _pagina("Sei dentro", _dentro())
    return _pagina("Accesso", _modulo(prossima))


@bp_admin_accesso.route(AA.PAGINA_ACCESSO, methods=["POST"])
def admin_accesso_invio():
    from utils import ip_client, _chiave_ip
    prossima = AA.prossima_sicura(request.form.get("prossima"))
    # limite GLOBALE in Postgres, contato PRIMA di guardare la chiave; fail-closed se il DB non risponde
    ammesso, attesa = AA.conta_tentativo_accesso(_chiave_ip(ip_client()))
    if attesa is None:
        r = _pagina("Accesso non disponibile",
                    "<h1>Accesso non disponibile</h1><p>Il controllo dei tentativi non risponde "
                    "(database). Per sicurezza l'accesso col modulo è chiuso: riprova fra poco.</p>", 503)
        r.headers["Retry-After"] = "60"
        return r
    if not ammesso:
        print("[admin-accesso] troppi tentativi, bloccato fino a fine finestra", flush=True)
        minuti = max(1, (attesa + 59) // 60)
        r = _pagina("Troppi tentativi",
                    f"<h1>Troppi tentativi</h1><p>Riprova fra {minuti} minuti.</p>", 429)
        r.headers["Retry-After"] = str(attesa)
        return r
    if not AA.segreto_giusto(request.form.get("chiave", "")):
        print("[admin-accesso] chiave sbagliata", flush=True)
        return _pagina("Accesso", _modulo(prossima, "Chiave sbagliata."), 401)
    creata = AA.crea_sessione()
    if creata is None:   # ADMIN_SECRET non configurato: segreto_giusto avrebbe già negato
        return _pagina("Accesso", _modulo(prossima, "Accesso admin non configurato."), 503)
    valore, csrf = creata
    print("[admin-accesso] accesso riuscito", flush=True)
    r = redirect(prossima, code=303)
    r.headers["Cache-Control"] = "no-store"
    r.headers["Referrer-Policy"] = "no-referrer"
    return AA.imposta_cookie_sessione(r, valore, csrf)


@bp_admin_accesso.route(AA.PAGINA_USCITA, methods=["GET"])
def admin_uscita_pagina():
    return _pagina("Esci", (
        "<h1>Esci</h1>"
        f"<form method='post' action='{AA.PAGINA_USCITA}'>"
        "<button type='submit' style='background:#5a6c70'>Esci dalla sessione admin</button></form>"
    ))


@bp_admin_accesso.route(AA.PAGINA_USCITA, methods=["POST"])
def admin_uscita_invio():
    r = _pagina("Uscito", (
        "<h1>Sei uscito</h1>"
        f"<p><a href='{AA.PAGINA_ACCESSO}'>Rientra</a></p>"
    ))
    return AA.cancella_cookie_sessione(r)
