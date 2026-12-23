# ============================================================
# admin_auth.py — controllo admin CENTRALE (criterio di lancio C7, 23/12/2026).
#
# La chiave admin (ADMIN_SECRET) si accetta SOLO in due modi:
#   1. header X-Admin-Secret (script, cron, curl: non finisce nell'indirizzo);
#   2. sessione admin nel browser: cookie firmato che si ottiene incollando la chiave
#      nel modulo di /admin/accesso (POST). Cookie HttpOnly, Secure, SameSite=Strict, 8 ore.
#
# MAI dall'indirizzo: ?s= è rifiutato su tutte le rotte (rifiuta_segreto_in_url, registrato
# in app.py come primo before_request) con un messaggio che indica la pagina di accesso.
# Un segreto nell'URL finisce nei log di Railway, nella cronologia del browser e nel Referer.
#
# GET con la sessione: passano SOLO le rotte in sola lettura elencate in admin_get_sola_lettura.py.
# Ogni altra operazione admin (scrive, cancella, lancia thread/processi, chiama AI o servizi esterni)
# con il cookie va fatta in POST con il token CSRF; la GET riceve 405 con un bottone di conferma
# (spiega_serve_post). SameSite=Strict resta, ma non è la protezione: lo è POST + token.
#
# CSRF: con la sessione (cookie) le richieste che cambiano dati (POST/PUT/PATCH/DELETE)
# devono portare anche il token CSRF (header X-CSRF-Token o campo csrf_token del modulo),
# uguale a quello scritto nella sessione firmata. Il token sta anche in un secondo cookie
# leggibile da JavaScript (matter_admin_csrf, stesso dominio, SameSite=Strict): le pagine
# admin lo rimandano nell'header (static/admin-sessione.js). Con l'header X-Admin-Secret
# il CSRF non serve: un sito terzo non può far mandare quell'header al browser.
#
# Nessuna funzione di questo modulo scrive la chiave nei log.
# ============================================================
import hashlib
import hmac
import os
import secrets

NOME_COOKIE = "matter_admin"
NOME_COOKIE_CSRF = "matter_admin_csrf"
DURATA_SESSIONE = 8 * 3600          # secondi: la sessione admin scade dopo 8 ore
HEADER_SEGRETO = "X-Admin-Secret"
HEADER_CSRF = "X-CSRF-Token"
CAMPO_CSRF = "csrf_token"
PAGINA_ACCESSO = "/admin/accesso"
PAGINA_USCITA = "/admin/uscita"
METODI_SICURI = frozenset({"GET", "HEAD", "OPTIONS"})

# Unica eccezione al rifiuto di ?s=: /admin/context NON usa ADMIN_SECRET ma PANEL_SECRET,
# condiviso col Galileo Control Panel e con Cifra, che lo chiamano dall'esterno con ?s=.
# DEBITO APERTO — migrazione futura, coordinata con Cifra e Galileo (PR separata):
#   1. qui e in routes/admin_panel.admin_context accettare ANCHE l'header X-Panel-Secret;
#   2. aggiornare Cifra e il pannello Galileo a mandare l'header (niente più ?s=);
#   3. verificato che nessun client usa più ?s=, togliere /admin/context da questo elenco:
#      da quel momento ?s= è rifiutato ovunque, senza eccezioni.
ESENTI_SEGRETO_URL = frozenset({"/admin/context"})

MSG_SEGRETO_IN_URL = (
    "La chiave admin non si passa più nell'indirizzo (?s=): finirebbe nei log, nella cronologia "
    "del browser e negli header Referer. Entra da /admin/accesso con il modulo, oppure manda la "
    "chiave nell'header X-Admin-Secret."
)

# ── limite tentativi su /admin/accesso: GLOBALE e persistente, in Postgres ──
LIMITE_TENTATIVI = 5                # tentativi per IP (rete /64 per IPv6), su tutti i processi...
FINESTRA_TENTATIVI = 15 * 60        # ...in una finestra di 15 minuti dal primo tentativo
_TABELLA_TENTATIVI_PRONTA = False


def _segreto():
    return os.environ.get("ADMIN_SECRET") or ""


def segreto_giusto(dato):
    """True se `dato` è la chiave admin. Confronto a tempo costante; falso se la chiave
    non è configurata (fail-closed) o se il dato è vuoto."""
    atteso = _segreto()
    if not atteso or not isinstance(dato, str) or not dato:
        return False
    return hmac.compare_digest(dato.encode("utf-8"), atteso.encode("utf-8"))


def _serializzatore():
    """Firma della sessione. La chiave di firma è DERIVATA da ADMIN_SECRET (HMAC con un'etichetta
    fissa), quindi: niente variabile d'ambiente nuova, e se la chiave admin cambia tutte le
    sessioni aperte decadono da sole."""
    s = _segreto()
    if not s:
        return None
    from itsdangerous import URLSafeTimedSerializer
    chiave = hmac.new(s.encode("utf-8"), b"matter-admin-sessione-v1", hashlib.sha256).digest()
    return URLSafeTimedSerializer(chiave, salt="matter-admin-sessione")


def crea_sessione():
    """(valore del cookie firmato, token CSRF). None se ADMIN_SECRET manca."""
    ser = _serializzatore()
    if ser is None:
        return None
    csrf = secrets.token_urlsafe(32)
    return ser.dumps({"v": 1, "csrf": csrf}), csrf


def leggi_sessione(req):
    """Dati della sessione admin se il cookie è valido, firmato e non scaduto; altrimenti None."""
    ser = _serializzatore()
    valore = req.cookies.get(NOME_COOKIE) if ser is not None else None
    if not valore:
        return None
    try:
        dati = ser.loads(valore, max_age=DURATA_SESSIONE)
    except Exception:
        return None
    if not isinstance(dati, dict) or dati.get("v") != 1 or not isinstance(dati.get("csrf"), str):
        return None
    return dati


def csrf_ok(req, sessione):
    atteso = (sessione or {}).get("csrf") or ""
    dato = req.headers.get(HEADER_CSRF, "")
    if not dato and req.mimetype in ("application/x-www-form-urlencoded", "multipart/form-data"):
        dato = req.form.get(CAMPO_CSRF, "")
    if not atteso or not dato:
        return False
    return hmac.compare_digest(str(dato).encode("utf-8"), atteso.encode("utf-8"))


def header_ok(req):
    return segreto_giusto(req.headers.get(HEADER_SEGRETO, ""))


def get_sola_lettura(req):
    """True se l'endpoint di questa richiesta è una rotta admin in sola lettura (vedi
    admin_get_sola_lettura.py): solo queste si aprono in GET con la sessione."""
    from admin_get_sola_lettura import GET_SOLA_LETTURA
    return (req.endpoint or "") in GET_SOLA_LETTURA


def _segna_serve_post():
    try:
        from flask import g
        g.admin_serve_post = True
    except Exception:
        pass


def admin_ok(req=None):
    """IL controllo admin. True se la richiesta porta:
    - l'header X-Admin-Secret giusto (qualunque metodo, come prima), oppure
    - (senza header) una sessione admin valida, e inoltre:
        GET/HEAD/OPTIONS -> solo se la rotta è in sola lettura (admin_get_sola_lettura.py);
        POST/PUT/PATCH/DELETE -> solo con il token CSRF giusto.
    Un header presente ma sbagliato nega SEMPRE, anche con una sessione valida.
    Non legge MAI request.args."""
    if req is None:
        from flask import request as req
    if req.headers.get(HEADER_SEGRETO):
        return header_ok(req)
    sessione = leggi_sessione(req)
    if sessione is None:
        return False
    if (req.method or "GET").upper() in METODI_SICURI:
        if get_sola_lettura(req):
            return True
        _segna_serve_post()      # operazione con effetti chiesta in GET col cookie: serve POST
        return False
    return csrf_ok(req, sessione)


def segreto_in_url(req):
    return "s" in req.args


def prossima_sicura(valore, default=PAGINA_ACCESSO):
    """Percorso interno dove tornare dopo l'accesso. Solo percorsi relativi allo stesso sito
    (niente //host, niente schema), e senza il parametro s."""
    v = (valore or "").strip()
    if not v.startswith("/") or v.startswith("//") or "\\" in v or any(ord(c) < 32 for c in v):
        return default
    from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
    parti = urlsplit(v)
    if parti.scheme or parti.netloc:
        return default
    query = urlencode([(k, x) for k, x in parse_qsl(parti.query, keep_blank_values=True) if k != "s"])
    return urlunsplit(("", "", parti.path, query, ""))


def link_accesso(req=None):
    """/admin/accesso?prossima=<pagina corrente senza ?s=>."""
    if req is None:
        from flask import request as req
    from urllib.parse import urlencode
    qs = urlencode([(k, x) for k, x in req.args.items(multi=True) if k != "s"])
    prossima = req.path + ("?" + qs if qs else "")
    return PAGINA_ACCESSO + "?" + urlencode({"prossima": prossima})


def vai_ad_accesso(req=None):
    """Per le PAGINE admin (HTML) senza sessione: rimanda al modulo di accesso."""
    from flask import redirect
    r = redirect(link_accesso(req), code=302)
    r.headers["Cache-Control"] = "no-store"
    return r


def _vuole_html(req):
    # HTML solo per la navigazione del browser (Accept con text/html esplicito); script, curl e
    # fetch (Accept */* o JSON) ricevono il JSON.
    return req.method == "GET" and "text/html" in (req.headers.get("Accept") or "")


def rifiuta_segreto_in_url():
    """before_request globale: ?s= rifiutato ovunque (400 chiaro, mai 500). Non esegue la rotta."""
    from flask import request, jsonify, make_response
    if not segreto_in_url(request) or request.path in ESENTI_SEGRETO_URL:
        return None
    from html import escape
    accesso = link_accesso(request)
    if _vuole_html(request):
        corpo = (
            "<!doctype html><html lang='it'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            "<meta name='robots' content='noindex'><title>Chiave nell'indirizzo</title></head>"
            "<body style='font-family:system-ui,sans-serif;max-width:560px;margin:48px auto;padding:0 16px'>"
            "<h1 style='font-size:22px'>La chiave non va nell'indirizzo</h1>"
            f"<p>{escape(MSG_SEGRETO_IN_URL)}</p>"
            f"<p><a href='{escape(accesso)}'>Vai alla pagina di accesso</a></p>"
            "<p style='color:#666;font-size:14px'>Se hai salvato un segnalibro con <code>?s=</code>, "
            "cancellalo: l'indirizzo con la chiave resta nella cronologia.</p>"
            "</body></html>"
        )
        r = make_response(corpo, 400)
        r.headers["Content-Type"] = "text/html; charset=utf-8"
    else:
        r = make_response(jsonify({"errore": "chiave_nell_indirizzo",
                                   "messaggio": MSG_SEGRETO_IN_URL,
                                   "accesso": PAGINA_ACCESSO}), 400)
    r.headers["Cache-Control"] = "no-store"
    # l'indirizzo di QUESTA richiesta contiene la chiave: non deve uscire nel Referer del link
    r.headers["Referrer-Policy"] = "no-referrer"
    return r


def spiega_serve_post(resp):
    """after_request: se il controllo ha negato SOLO perché un'operazione con effetti è stata chiesta
    in GET con la sessione, la risposta di rifiuto della rotta (401/403, o il 302 verso
    /admin/accesso delle pagine HTML: con una sessione valida rimanderebbe in tondo) diventa un 405
    chiaro. Per il browser c'è un bottone che rimanda la stessa richiesta (stessi parametri) in POST
    con il token CSRF; il bottone c'è solo se la rotta accetta POST. Per script e fetch un JSON.
    L'indirizzo non contiene segreti (?s= è già rifiutato)."""
    from flask import g, request, jsonify, make_response
    if not getattr(g, "admin_serve_post", False):
        return resp
    rimando_accesso = (resp.status_code in (301, 302, 303, 307, 308)
                       and (resp.headers.get("Location") or "").startswith(PAGINA_ACCESSO))
    if resp.status_code not in (401, 403) and not rimando_accesso:
        return resp
    accetta_post = bool(request.url_rule is not None and "POST" in (request.url_rule.methods or ()))
    msg = ("Questa operazione admin cambia dati (o lancia lavori/costi): con la sessione del browser "
           "si fa in POST con il token CSRF, non aprendo l'indirizzo. Usa il bottone di conferma, "
           "oppure l'header X-Admin-Secret da script.")
    if _vuole_html(request):
        from html import escape
        sessione = leggi_sessione(request) or {}
        azione = request.full_path if request.query_string else request.path
        corpo = (
            "<!doctype html><html lang='it'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            "<meta name='robots' content='noindex'><title>Conferma operazione</title></head>"
            "<body style='font-family:system-ui,sans-serif;max-width:560px;margin:48px auto;padding:0 16px'>"
            "<h1 style='font-size:22px'>Conferma operazione admin</h1>"
            f"<p>{escape(msg)}</p><p><code>{escape(azione)}</code></p>"
            + (f"<form method='post' action='{escape(azione)}'>"
               f"<input type='hidden' name='{CAMPO_CSRF}' value='{escape(sessione.get('csrf', ''))}'>"
               "<button type='submit' style='min-height:48px;width:100%;font-size:16px'>Esegui (POST)</button>"
               "</form>" if accetta_post else
               "<p>Questa rotta non accetta POST: si usa solo da script con l'header X-Admin-Secret.</p>")
            + "</body></html>"
        )
        nuova = make_response(corpo, 405)
        nuova.headers["Content-Type"] = "text/html; charset=utf-8"
        nuova.headers["X-Frame-Options"] = "DENY"
    else:
        nuova = make_response(jsonify({"errore": "serve_post", "messaggio": msg,
                                       "accetta_post": accetta_post}), 405)
    nuova.headers["Allow"] = "POST" if accetta_post else "GET"   # GET solo con l'header
    nuova.headers["Cache-Control"] = "no-store"
    for h, v in resp.headers.items():     # tiene le intestazioni di sicurezza già messe dall'app
        if h.startswith(("X-", "Strict-", "Referrer-", "Permissions-")) and h not in nuova.headers:
            nuova.headers[h] = v
    return nuova


_SQL_TABELLA_TENTATIVI = """
    CREATE TABLE IF NOT EXISTS admin_accesso_tentativi (
        chiave     TEXT PRIMARY KEY,                    -- HMAC-SHA256 dell'IP, mai l'IP in chiaro
        inizio     TIMESTAMPTZ NOT NULL DEFAULT NOW(),  -- inizio della finestra corrente
        tentativi  INTEGER NOT NULL DEFAULT 0
    )"""
# UPSERT atomico: un'unica istruzione, riga bloccata da ON CONFLICT. Se la finestra è scaduta
# riparte da 1, altrimenti +1. Restituisce il conteggio e i secondi alla fine della finestra.
_SQL_CONTA_TENTATIVO = """
    INSERT INTO admin_accesso_tentativi AS t (chiave, inizio, tentativi)
    VALUES (%s, NOW(), 1)
    ON CONFLICT (chiave) DO UPDATE SET
        tentativi = CASE WHEN t.inizio <= NOW() - make_interval(secs => %s) THEN 1
                         ELSE t.tentativi + 1 END,
        inizio    = CASE WHEN t.inizio <= NOW() - make_interval(secs => %s) THEN NOW()
                         ELSE t.inizio END
    RETURNING t.tentativi,
              GREATEST(1, CEIL(EXTRACT(EPOCH FROM (t.inizio + make_interval(secs => %s) - NOW()))))::int"""
_SQL_PULISCI_TENTATIVI = "DELETE FROM admin_accesso_tentativi WHERE inizio < NOW() - INTERVAL '1 day'"


def chiave_tentativi(chiave_ip):
    """Hash con chiave (HMAC-SHA256, chiave derivata da ADMIN_SECRET) dell'IP: in tabella non c'è
    l'IP in chiaro, e senza la chiave non si risale all'IP provando tutti gli indirizzi."""
    k = hmac.new(_segreto().encode("utf-8"), b"matter-admin-tentativi-v1", hashlib.sha256).digest()
    return hmac.new(k, str(chiave_ip).encode("utf-8"), hashlib.sha256).hexdigest()


def conta_tentativo_accesso(chiave_ip):
    """Registra un tentativo di accesso e dice se è ammesso.
    Ritorna (ammesso, secondi_di_attesa). FAIL-CLOSED: se il database non risponde (o non è
    configurato) ritorna (False, None) e l'accesso col modulo è negato; l'header resta usabile."""
    global _TABELLA_TENTATIVI_PRONTA
    try:
        from db import connessione
        with connessione() as conn:
            cur = conn.cursor()
            if not _TABELLA_TENTATIVI_PRONTA:
                cur.execute(_SQL_TABELLA_TENTATIVI)
            f = int(FINESTRA_TENTATIVI)
            cur.execute(_SQL_CONTA_TENTATIVO, (chiave_tentativi(chiave_ip), f, f, f))
            tentativi, attesa = cur.fetchone()
            cur.execute(_SQL_PULISCI_TENTATIVI)
            conn.commit()
        _TABELLA_TENTATIVI_PRONTA = True
        return int(tentativi) <= LIMITE_TENTATIVI, int(attesa)
    except Exception as e:
        # niente testo dell'eccezione nel log (può contenere dettagli della connessione)
        print(f"[admin-accesso] limite tentativi non verificabile ({type(e).__name__}): accesso negato",
              flush=True)
        return False, None


def imposta_cookie_sessione(resp, valore, csrf):
    resp.set_cookie(NOME_COOKIE, valore, max_age=DURATA_SESSIONE, path="/",
                    secure=True, httponly=True, samesite="Strict")
    # leggibile da JS (serve per rimandarlo nell'header X-CSRF-Token); da solo non autentica
    resp.set_cookie(NOME_COOKIE_CSRF, csrf, max_age=DURATA_SESSIONE, path="/",
                    secure=True, httponly=False, samesite="Strict")
    return resp


def cancella_cookie_sessione(resp):
    for nome, solo_http in ((NOME_COOKIE, True), (NOME_COOKIE_CSRF, False)):
        resp.set_cookie(nome, "", max_age=0, expires=0, path="/",
                        secure=True, httponly=solo_http, samesite="Strict")
    return resp
