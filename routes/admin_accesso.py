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
#
# Secondo fattore (PR sicurezza-admin, 02/01/2027), SOLO se ADMIN_TOTP_SEGRETO è impostata:
#   - il modulo chiede chiave + codice a 6 cifre dell'app Authenticator;
#   - primo avvio (nessun codice mai accettato per QUESTO segreto): chiave giusta e codice vuoto ->
#     pagina con il QR da inquadrare con Google Authenticator + campo per il primo codice. Il QR
#     si vede solo dopo la chiave giusta e solo finché il primo codice non è stato accettato; poi mai
#     più (finché il segreto non cambia). La pagina ha Cache-Control no-store; il segreto non va
#     nei log;
#   - codice giusto entro ±30 s, usabile una volta sola (anti-riuso in Postgres, fra i processi);
#   - limiti: 5 tentativi ogni 15 minuti per IP (come prima, contano anche i codici) e 10 codici
#     provati (giusti o sbagliati) con la chiave giusta ogni 15 minuti in tutto (chi ha la chiave
#     non può provare il milione di codici cambiando IP). Database giù -> 503 (fail-closed), mai accesso con la sola chiave.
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


_CAMPO_CODICE = (
    "<label for='codice'>Codice a 6 cifre dell'app Authenticator</label>"
    "<input id='codice' type='text' name='codice' inputmode='numeric' pattern='[0-9 ]{{6,7}}' "
    "maxlength='7' autocomplete='one-time-code'{extra}>"
)


def _modulo(prossima, errore=""):
    err = f"<p class='err'>{escape(errore)}</p>" if errore else ""
    totp = AA.totp_attivo()
    codice = ""
    if totp:
        codice = (_CAMPO_CODICE.format(extra="")
                  + "<p class='nota'>Solo al primissimo accesso con il secondo fattore lascia il codice "
                    "vuoto: dopo la chiave vedrai il QR da inquadrare.</p>")
    return (
        "<h1>Accesso admin</h1>"
        "<p class='nota'>Incolla la chiave admin"
        + (" e il codice dell'app Authenticator" if totp else "")
        + ". Resti dentro per 8 ore su questo browser.</p>"
        f"{err}"
        f"<form method='post' action='{AA.PAGINA_ACCESSO}' autocomplete='on'>"
        # campo utente fisso: aiuta il gestore di password del browser a salvare la chiave
        "<input type='text' name='utente' value='admin' autocomplete='username' hidden>"
        "<label for='chiave'>Chiave admin</label>"
        "<input id='chiave' type='password' name='chiave' autocomplete='current-password' required autofocus>"
        f"{codice}"
        f"<input type='hidden' name='prossima' value='{escape(prossima)}'>"
        "<button type='submit'>Entra</button></form>"
    )


def _qr_svg(testo):
    """QR come SVG in linea (libreria qrcode, già nelle dipendenze): niente file, niente richieste
    esterne, niente log."""
    import qrcode
    import qrcode.image.svg
    img = qrcode.make(testo, image_factory=qrcode.image.svg.SvgPathImage, box_size=8, border=2)
    svg = img.to_string(encoding="unicode")
    return svg[svg.find("<svg"):] if "<svg" in svg else svg


def _pagina_qr(prossima, errore=""):
    """Primo avvio del secondo fattore: QR + segreto in chiaro (per l'inserimento a mano) + primo
    codice. Si arriva qui solo dopo la chiave giusta (gettone firmato di 10 minuti nel modulo)."""
    pre = AA.crea_pre_accesso()
    err = f"<p class='err'>{escape(errore)}</p>" if errore else ""
    corpo = (
        "<h1>Attiva il secondo fattore</h1>"
        "<p class='nota'>Questa pagina compare una volta sola. Apri Google Authenticator (o il tuo "
        "gestore di password), tocca <b>+</b> → <b>Scansiona un codice QR</b> e inquadra il codice. "
        "Poi scrivi qui sotto il codice a 6 cifre che vedi nell'app.</p>"
        f"<div style='background:#fff;padding:12px;display:inline-block'>{_qr_svg(AA.uri_totp())}</div>"
        "<p class='nota'>Se non puoi inquadrare: nell'app scegli «Inserisci una chiave di configurazione», "
        "nome <b>Matter admin</b>, chiave (basata sul tempo):</p>"
        f"<p><code style='font-size:16px;word-break:break-all'>{escape(AA.segreto_totp_a_gruppi())}</code></p>"
        f"{err}"
        f"<form method='post' action='{AA.PAGINA_ACCESSO}' autocomplete='off'>"
        f"<input type='hidden' name='pre' value='{escape(pre or '')}'>"
        + _CAMPO_CODICE.format(extra=" required autofocus")
        + f"<input type='hidden' name='prossima' value='{escape(prossima)}'>"
        "<button type='submit'>Conferma ed entra</button></form>"
    )
    r = _pagina("Attiva il secondo fattore", corpo, 401 if errore else 200)
    r.headers["Content-Security-Policy"] = "frame-ancestors 'none'"
    return r


def _stato_protezioni():
    """Cosa è attivo, senza mostrare nessun segreto: serve a Michele per controllare dal telefono
    che le variabili su Railway siano state prese."""
    totp = ("attivo" if AA.totp_attivo() and AA.totp_valido() else
            "configurato male (ADMIN_TOTP_SEGRETO non valido)" if AA.totp_attivo() else
            "NON attivo (manca ADMIN_TOTP_SEGRETO)")
    cron = ("chiave separata attiva (CRON_SECRET)" if AA.cron_configurato() else
            "usano ancora la chiave admin (manca CRON_SECRET)")
    return (f"<p class='nota'>Secondo fattore: <b>{escape(totp)}</b><br>"
            f"Cron: <b>{escape(cron)}</b></p>")


def _dentro():
    voci = "".join(f"<li><a href='{escape(u)}'>{escape(t)}</a></li>" for u, t in _PAGINE)
    return (
        "<h1>Sei dentro</h1>"
        "<p class='nota'>La sessione admin dura 8 ore su questo browser.</p>"
        f"{_stato_protezioni()}"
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
    if AA.totp_attivo():
        return _accesso_con_totp(prossima)
    if not AA.segreto_giusto(request.form.get("chiave", "")):
        print("[admin-accesso] chiave sbagliata", flush=True)
        return _pagina("Accesso", _modulo(prossima, "Chiave sbagliata."), 401)
    return _entra(prossima)


def _non_disponibile(motivo):
    r = _pagina("Accesso non disponibile",
                f"<h1>Accesso non disponibile</h1><p>{escape(motivo)}</p>", 503)
    r.headers["Retry-After"] = "60"
    return r


def _accesso_con_totp(prossima):
    """Chiave + codice. Il limite per IP è già stato contato dal chiamante."""
    if not AA.totp_valido():
        print("[admin-accesso] ADMIN_TOTP_SEGRETO non valido: accesso col modulo chiuso", flush=True)
        return _non_disponibile("Il secondo fattore è configurato male (ADMIN_TOTP_SEGRETO non valido: "
                                "servono almeno 16 lettere A-Z o cifre 2-7, consigliate 32). Correggila "
                                "su Railway, oppure toglila per tornare alla sola chiave.")
    pre = request.form.get("pre", "")
    if pre:
        chiave_ok = AA.pre_accesso_ok(pre)
        if not chiave_ok:
            return _pagina("Accesso", _modulo(prossima, "Pagina scaduta: rimetti la chiave."), 401)
    else:
        chiave_ok = AA.segreto_giusto(request.form.get("chiave", ""))
        if not chiave_ok:
            print("[admin-accesso] chiave sbagliata", flush=True)
            return _pagina("Accesso", _modulo(prossima, "Chiave o codice sbagliati."), 401)
    stato = AA.stato_totp()
    if stato is None:
        return _non_disponibile("Il controllo del secondo fattore non risponde (database). Per "
                                "sicurezza l'accesso col modulo è chiuso: riprova fra poco.")
    codice = (request.form.get("codice") or "").strip()
    if not codice:
        if stato == "da_confermare":
            print("[admin-accesso] primo avvio del secondo fattore: QR mostrato", flush=True)
            return _pagina_qr(prossima)
        return _pagina("Accesso", _modulo(prossima, "Serve anche il codice a 6 cifre."), 401)
    # limite GLOBALE sui codici provati con la chiave giusta (tutti gli IP insieme)
    ammesso, attesa = AA.conta_tentativo_accesso(AA.CHIAVE_LIMITE_TOTP, limite=AA.LIMITE_CODICI_GLOBALE)
    if attesa is None:
        return _non_disponibile("Il controllo dei tentativi non risponde (database): riprova fra poco.")
    if not ammesso:
        print("[admin-accesso] ATTENZIONE: troppi codici TOTP con la chiave giusta (la chiave potrebbe "
              "essere in mano ad altri: valuta di cambiarla)", flush=True)
        r = _pagina("Troppi tentativi", f"<h1>Troppi tentativi</h1><p>Riprova fra "
                    f"{max(1, (attesa + 59) // 60)} minuti.</p>", 429)
        r.headers["Retry-After"] = str(attesa)
        return r
    passo = AA.verifica_totp(codice)
    if passo is None:
        print("[admin-accesso] codice TOTP sbagliato", flush=True)
        if stato == "da_confermare":
            return _pagina_qr(prossima, "Codice sbagliato: controlla l'ora del telefono e riprova.")
        return _pagina("Accesso", _modulo(prossima, "Chiave o codice sbagliati."), 401)
    nuovo = AA.consuma_passo_totp(passo)
    if nuovo is None:
        return _non_disponibile("Il controllo del secondo fattore non risponde (database): riprova fra poco.")
    if not nuovo:
        print("[admin-accesso] codice TOTP già usato: rifiutato", flush=True)
        return _pagina("Accesso", _modulo(prossima, "Codice già usato: aspetta il prossimo (30 secondi)."), 401)
    return _entra(prossima)


def _entra(prossima):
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
