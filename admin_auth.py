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
#
# PR sicurezza-admin (02/01/2027, audit sicurezza §10): attivazione GRADUALE, nulla cambia al deploy.
#   - CRON_SECRET (variabile nuova): se impostata, le rotte /cron/* accettano SOLO l'header
#     X-Cron-Secret con quel valore; ADMIN_SECRET smette di valere per i cron. Finché non è
#     impostata (transizione) i cron accettano ancora ADMIN_SECRET come prima. CRON_SECRET non apre
#     nessun'altra rotta. Vedi cron_ok().
#   - ADMIN_TOTP_SEGRETO (variabile nuova): se impostata, la sessione admin del browser richiede
#     chiave + codice a 6 cifre (TOTP, RFC 6238: SHA-1, 30 s, finestra ±1 passo, un codice vale una
#     volta sola, limite tentativi). L'header X-Admin-Secret da solo resta valido SOLO per le rotte
#     di ROTTE_SOLO_CHIAVE (strumenti che mandano la chiave da sé): tutte le altre si usano con la
#     sessione. Senza la variabile: tutto come prima. Togliere la variabile = tornare alla sola chiave
#     (via d'uscita se si perde il telefono).
# ============================================================
import base64
import hashlib
import hmac
import os
import re
import secrets
import struct
import time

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


# ── Chiave separata per i cron (CRON_SECRET) ─────────────────────────────────────────────────
HEADER_CRON = "X-Cron-Secret"
CRON_MIN_CARATTERI = 32


def _segreto_cron():
    return os.environ.get("CRON_SECRET") or ""


def cron_configurato():
    return bool(_segreto_cron())


def cron_ok(req=None):
    """Controllo delle rotte /cron/*.
    - CRON_SECRET impostata: passa SOLO l'header X-Cron-Secret con quel valore (tempo costante).
      ADMIN_SECRET (header o sessione) NON vale più per i cron. Fail-closed se CRON_SECRET è più
      corta di 32 caratteri o uguale ad ADMIN_SECRET (sarebbe di nuovo la chiave admin presso terzi).
    - CRON_SECRET non impostata (transizione): come prima, header X-Admin-Secret con ADMIN_SECRET o
      sessione admin. L'header vale anche col secondo fattore attivo, altrimenti all'attivazione
      del TOTP i cron si fermerebbero prima del passaggio a CRON_SECRET.
    Non legge mai l'indirizzo né il corpo. Non scrive chiavi nei log."""
    if req is None:
        from flask import request as req
    atteso = _segreto_cron()
    if atteso:
        if len(atteso) < CRON_MIN_CARATTERI:
            print("[cron] CRON_SECRET troppo corta (meno di 32 caratteri): cron rifiutati", flush=True)
            return False
        admin = _segreto()
        if admin and hmac.compare_digest(atteso.encode("utf-8"), admin.encode("utf-8")):
            print("[cron] CRON_SECRET uguale ad ADMIN_SECRET: cron rifiutati, serve una chiave diversa",
                  flush=True)
            return False
        dato = req.headers.get(HEADER_CRON, "")
        if not dato:
            return False
        return hmac.compare_digest(dato.encode("utf-8"), atteso.encode("utf-8"))
    if totp_attivo() and req.headers.get(HEADER_SEGRETO):
        return segreto_giusto(req.headers.get(HEADER_SEGRETO, ""))
    return admin_ok(req)          # senza TOTP: identico a prima della PR


# ── Secondo fattore per l'admin: TOTP (RFC 6238 sopra HOTP RFC 4226), solo libreria standard ──
ENV_TOTP = "ADMIN_TOTP_SEGRETO"
TOTP_PASSO = 30          # secondi per codice
TOTP_CIFRE = 6
TOTP_FINESTRA = 1        # passi accettati prima e dopo quello corrente (orologio del telefono)
TOTP_MIN_CARATTERI = 16  # base32: 16 caratteri = 80 bit (minimo); consigliati 32 (160 bit, RFC 4226)
LIMITE_CODICI_GLOBALE = 10     # codici provati (giusti o sbagliati) con la chiave giusta, da TUTTI gli IP, in 15 minuti
CHIAVE_LIMITE_TOTP = "totp-globale"
EMITTENTE_TOTP = "Matter"

# Con il secondo fattore attivo, l'header X-Admin-Secret DA SOLO vale SOLO qui. Sono gli strumenti
# che mandano la chiave da sé e che per scelta (CSRF) NON accettano la sessione del browser:
#   /admin/ip-client                       verifica dell'IP dietro l'edge, sola lettura (curl,
#                                          docs/sprint2/VERIFICA-PROXY-PRODUZIONE.md)
#   /admin/verifica-selezione/esegui       strumento Q1: DB in sola lettura + chiamate al modello
#   /admin/collaudo-esteso/esegui          collaudo: DB in sola lettura + chiamate al modello
#   /admin/banco-prova/esegui              banco di prova dei modelli: chiamate al modello
# Compromesso: chi ha SOLO la chiave può ancora far spendere chiamate AI con questi tre strumenti e
# leggere l'IP calcolato; non può scrivere nel grafo, né leggere dati degli utenti, né toccare il
# resto dell'admin. I /cron/* sono a parte (cron_ok): ADMIN_SECRET vale lì solo finché manca CRON_SECRET.
ROTTE_SOLO_CHIAVE = frozenset({
    "/admin/ip-client",
    "/admin/verifica-selezione/esegui",
    "/admin/collaudo-esteso/esegui",
    "/admin/banco-prova/esegui",
})

MSG_SERVE_MFA = (
    "Il secondo fattore admin è attivo: la chiave da sola nell'header X-Admin-Secret vale solo per "
    "pochi strumenti (ip-client, verifica-selezione, collaudo-esteso, banco-prova). Per il resto entra "
    "da /admin/accesso con chiave + codice dell'app Authenticator e usa la sessione."
)


def _totp_grezzo():
    return os.environ.get(ENV_TOTP) or ""


def totp_attivo():
    """True se ADMIN_TOTP_SEGRETO è impostata (anche se non valida: in quel caso si nega tutto,
    mai si ripiega sulla sola chiave)."""
    return bool(_totp_grezzo().strip())


def _totp_normalizzato():
    return re.sub(r"[\s\-]", "", _totp_grezzo()).upper().rstrip("=")


def _totp_chiave():
    """Byte del segreto TOTP (base32), o None se non valido."""
    s = _totp_normalizzato()
    if len(s) < TOTP_MIN_CARATTERI or not re.fullmatch(r"[A-Z2-7]+", s):
        return None
    try:
        return base64.b32decode(s + "=" * (-len(s) % 8))
    except Exception:
        return None


def totp_valido():
    return _totp_chiave() is not None


def codice_totp(chiave, passo):
    """HOTP (RFC 4226 §5.3) sul contatore `passo`: 6 cifre, HMAC-SHA-1, troncamento dinamico."""
    h = hmac.new(chiave, struct.pack(">Q", int(passo)), hashlib.sha1).digest()
    o = h[-1] & 0x0F
    n = struct.unpack(">I", h[o:o + 4])[0] & 0x7FFFFFFF
    return str(n % (10 ** TOTP_CIFRE)).zfill(TOTP_CIFRE)


def verifica_totp(codice, ora=None):
    """Passo (contatore) del codice se è giusto entro ±TOTP_FINESTRA passi, altrimenti None.
    Confronta tutti i passi della finestra (niente uscita anticipata)."""
    chiave = _totp_chiave()
    c = re.sub(r"\s", "", str(codice or ""))
    if chiave is None or not re.fullmatch(r"\d{%d}" % TOTP_CIFRE, c):
        return None
    t = int((time.time() if ora is None else ora) // TOTP_PASSO)
    trovato = None
    for p in range(t - TOTP_FINESTRA, t + TOTP_FINESTRA + 1):
        if hmac.compare_digest(codice_totp(chiave, p).encode(), c.encode()) and trovato is None:
            trovato = p
    return trovato


def impronta_totp():
    """Impronta (SHA-256) del segreto TOTP: identifica il segreto in tabella senza salvarlo."""
    k = _totp_chiave()
    if k is None:
        return None
    return hashlib.sha256(b"matter-admin-totp-impronta-v1|" + k).hexdigest()


def uri_totp():
    """otpauth:// per Google Authenticator (solo per la pagina del primo avvio, mai nei log)."""
    from urllib.parse import quote, urlencode
    s = _totp_normalizzato()
    etichetta = quote(f"{EMITTENTE_TOTP} admin:admin")
    q = urlencode({"secret": s, "issuer": EMITTENTE_TOTP, "algorithm": "SHA1",
                   "digits": TOTP_CIFRE, "period": TOTP_PASSO})
    return f"otpauth://totp/{etichetta}?{q}"


def segreto_totp_a_gruppi():
    s = _totp_normalizzato()
    return " ".join(s[i:i + 4] for i in range(0, len(s), 4))


_SQL_TABELLA_TOTP = """
    CREATE TABLE IF NOT EXISTS admin_totp_stato (
        impronta      TEXT PRIMARY KEY,           -- SHA-256 del segreto TOTP, mai il segreto
        confermato_il TIMESTAMPTZ,                -- primo codice giusto: da lì il QR non si mostra più
        ultimo_passo  BIGINT NOT NULL DEFAULT -1  -- anti-riuso: si accetta solo un passo successivo
    )"""
# Un'unica istruzione atomica: accetta il passo solo se è successivo all'ultimo usato (anche fra i
# due processi di gunicorn). RETURNING vuoto = codice già usato (o più vecchio di uno già usato).
_SQL_CONSUMA_PASSO = """
    INSERT INTO admin_totp_stato AS s (impronta, confermato_il, ultimo_passo)
    VALUES (%s, NOW(), %s)
    ON CONFLICT (impronta) DO UPDATE SET
        ultimo_passo  = EXCLUDED.ultimo_passo,
        confermato_il = COALESCE(s.confermato_il, NOW())
    WHERE s.ultimo_passo < EXCLUDED.ultimo_passo
    RETURNING 1"""
_SQL_STATO_TOTP = "SELECT confermato_il FROM admin_totp_stato WHERE impronta = %s"
_TABELLA_TOTP_PRONTA = False


def stato_totp():
    """'confermato' | 'da_confermare' (nessun codice mai accettato per QUESTO segreto) | None
    (database che non risponde o segreto non valido: il chiamante nega)."""
    global _TABELLA_TOTP_PRONTA
    imp = impronta_totp()
    if imp is None:
        return None
    try:
        from db import connessione
        with connessione() as conn:
            cur = conn.cursor()
            if not _TABELLA_TOTP_PRONTA:
                cur.execute(_SQL_TABELLA_TOTP)
            cur.execute(_SQL_STATO_TOTP, (imp,))
            riga = cur.fetchone()
            conn.commit()
        _TABELLA_TOTP_PRONTA = True
        return "confermato" if (riga and riga[0] is not None) else "da_confermare"
    except Exception as e:
        print(f"[admin-accesso] stato TOTP non verificabile ({type(e).__name__}): accesso negato", flush=True)
        return None


def consuma_passo_totp(passo):
    """True se il passo è nuovo (e segna il segreto come confermato); False se già usato;
    None se il database non risponde (il chiamante nega: fail-closed)."""
    global _TABELLA_TOTP_PRONTA
    imp = impronta_totp()
    if imp is None:
        return None
    try:
        from db import connessione
        with connessione() as conn:
            cur = conn.cursor()
            if not _TABELLA_TOTP_PRONTA:
                cur.execute(_SQL_TABELLA_TOTP)
            cur.execute(_SQL_CONSUMA_PASSO, (imp, int(passo)))
            riga = cur.fetchone()
            conn.commit()
        _TABELLA_TOTP_PRONTA = True
        return riga is not None
    except Exception as e:
        print(f"[admin-accesso] anti-riuso TOTP non verificabile ({type(e).__name__}): accesso negato",
              flush=True)
        return None


DURATA_PRE_ACCESSO = 10 * 60   # la pagina del QR vale 10 minuti dopo la chiave giusta


def crea_pre_accesso():
    """Gettone firmato «chiave già verificata, manca il codice» per la pagina del QR (primo avvio),
    così la chiave non torna nella pagina. Vale 10 minuti e solo per il segreto TOTP corrente."""
    ser = _serializzatore(salt="matter-admin-pre-accesso")
    if ser is None:
        return None
    return ser.dumps({"v": 1, "pre": 1})   # legato al segreto TOTP dalla chiave di firma


def pre_accesso_ok(valore):
    ser = _serializzatore(salt="matter-admin-pre-accesso")
    if ser is None or not valore:
        return False
    try:
        dati = ser.loads(valore, max_age=DURATA_PRE_ACCESSO)
    except Exception:
        return False
    return isinstance(dati, dict) and dati.get("v") == 1 and dati.get("pre") == 1


def _segna_serve_mfa():
    try:
        from flask import g
        g.admin_serve_mfa = True
    except Exception:
        pass


def _serializzatore(salt="matter-admin-sessione"):
    """Firma della sessione. La chiave di firma è DERIVATA da ADMIN_SECRET (HMAC con un'etichetta
    fissa), quindi se la chiave admin cambia tutte le sessioni aperte decadono da sole.
    Con il secondo fattore attivo la chiave di firma dipende ANCHE dal segreto TOTP: chi conosce
    solo ADMIN_SECRET non può fabbricarsi un cookie «già verificato col codice», e all'attivazione
    (o al cambio del segreto TOTP) le sessioni aperte con la sola chiave decadono.
    None se ADMIN_SECRET manca o se ADMIN_TOTP_SEGRETO è impostata ma non valida (fail-closed)."""
    s = _segreto()
    if not s:
        return None
    from itsdangerous import URLSafeTimedSerializer
    if totp_attivo():
        k = _totp_chiave()
        if k is None:
            return None
        chiave = hmac.new(s.encode("utf-8"), b"matter-admin-sessione-v2-totp|" + k, hashlib.sha256).digest()
    else:
        chiave = hmac.new(s.encode("utf-8"), b"matter-admin-sessione-v1", hashlib.sha256).digest()
    return URLSafeTimedSerializer(chiave, salt=salt)


def crea_sessione():
    """(valore del cookie firmato, token CSRF). None se ADMIN_SECRET manca (o TOTP non valido)."""
    ser = _serializzatore()
    if ser is None:
        return None
    csrf = secrets.token_urlsafe(32)
    dati = {"v": 1, "csrf": csrf}
    if totp_attivo():
        dati["mfa"] = 1
    return ser.dumps(dati), csrf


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
    if totp_attivo() and dati.get("mfa") != 1:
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
    """Chiave giusta nell'header X-Admin-Secret. Con il secondo fattore attivo vale SOLO sulle
    rotte di ROTTE_SOLO_CHIAVE: altrove nega (e la risposta spiega di entrare da /admin/accesso)."""
    if not segreto_giusto(req.headers.get(HEADER_SEGRETO, "")):
        return False
    if totp_attivo() and (getattr(req, "path", "") or "") not in ROTTE_SOLO_CHIAVE:
        _segna_serve_mfa()
        return False
    return True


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
    - l'header X-Admin-Secret giusto (qualunque metodo, come prima; col secondo fattore attivo solo
      sulle rotte di ROTTE_SOLO_CHIAVE, vedi header_ok), oppure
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
        if h.startswith(("X-", "Strict-", "Referrer-", "Permissions-", "Content-Security-Policy")) \
                and h not in nuova.headers:
            nuova.headers[h] = v
    return nuova


def spiega_serve_mfa(resp):
    """after_request: se il controllo ha negato SOLO perché, col secondo fattore attivo, è arrivata la
    chiave nell'header su una rotta fuori da ROTTE_SOLO_CHIAVE, il rifiuto della rotta (401/403)
    diventa un 403 JSON che spiega cosa fare. Non cambia l'esito: nega comunque."""
    from flask import g, jsonify, make_response
    if not getattr(g, "admin_serve_mfa", False) or resp.status_code not in (401, 403):
        return resp
    nuova = make_response(jsonify({"errore": "serve_secondo_fattore", "messaggio": MSG_SERVE_MFA,
                                   "accesso": PAGINA_ACCESSO}), 403)
    nuova.headers["Cache-Control"] = "no-store"
    for h, v in resp.headers.items():
        if h.startswith(("X-", "Strict-", "Referrer-", "Permissions-", "Content-Security-Policy")) \
                and h not in nuova.headers:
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


def conta_tentativo_accesso(chiave_ip, limite=LIMITE_TENTATIVI):
    """Registra un tentativo di accesso e dice se è ammesso (al massimo `limite` nella finestra).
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
        return int(tentativi) <= int(limite), int(attesa)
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
