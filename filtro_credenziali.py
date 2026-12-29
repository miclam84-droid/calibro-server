# ============================================================
# filtro_credenziali.py — D0 M3: credenziali MAI nell'indirizzo (D0 v2 §2.8, D0-5; addendum 2).
#
# 1) FiltroCredenzialiURL: middleware WSGI che avvolge app.wsgi_app (app.py, in fondo).
#    Esamina PATH_INFO, QUERY_STRING e RAW_URI/REQUEST_URI grezzi, decodificati più volte
#    (%XX e «+», fino a stabilità, al massimo MAX_DECODIFICHE), senza distinguere maiuscole:
#      - «mtc1_» → 400 con un testo fisso, senza ripetere niente della richiesta; ogni token
#        intero trovato si considera COMPROMESSO e il suo collegamento viene revocato (tutti i
#        token: testa e grazia, addendum 6), con una riga nel registro (non_autorizzato,
#        motivo token_in_url). Il rifiuto NON dipende dall'estrazione: basta il prefisso;
#      - la chiave di servizio (corrente o precedente) → 400; non si può revocare da sé: va
#        ruotata a mano (cifra_utils, rotazione con due chiavi);
#      - «minv1_» (token d'invito a un locale, HACCP T1; revisione interna #873, P2) → stesso 400.
#        Il link d'invito porta il token nel frammento (#), che il browser non manda: se arriva
#        nell'indirizzo qualcuno l'ha incollato male ed è finito nel log dell'edge, quindi ogni
#        token intero trovato si considera compromesso e il suo invito, se ancora aperto, si revoca.
#    Il filtro risponde PRIMA di Flask: niente routing, before_request, after_request, app_logs
#    (oss.log_write), gestori di errore o hook Flask di Sentry.
#    DOVE STA, e il suo LIMITE (dichiarato): Railway avvia «gunicorn app:app» dal pannello e il
#    Procfile non si usa (gunicorn.conf.py). Il filtro avvolge quindi app.wsgi_app, DENTRO
#    gunicorn e dentro il middleware WSGI che l'integrazione Flask di Sentry mette attorno a
#    Flask.__call__. Non copre:
#      - il log HTTP dell'edge/proxy di Railway (scheda «Network Logs»), scritto prima che la
#        richiesta arrivi a gunicorn: per questo il token trovato si revoca;
#      - il log di accesso di gunicorn, oggi spento (nessun --access-logfile); se acceso,
#        gunicorn.conf.py oscura solo ?s=, ?secret=, ?token=, ?key=, ?admin_secret=;
#      - il middleware WSGI di Sentry, che vede la richiesta prima del filtro: una risposta 400
#        non genera un evento d'errore; una transazione campionata (10%) passa dallo scrubber
#        qui sotto, che toglie query string e credenziali.
# 2) Scrubber di Sentry (before_send, before_send_transaction): via la query string, via le
#    intestazioni con credenziali, e in ogni testo dell'evento (anche le variabili locali dei frame)
#    «mtc1_…», «minv1_…», le chiavi di servizio, le chiavi HACCP dei locali (HACCP_LOCALE_CHIAVE e
#    HACCP_LOCALE_CHIAVE_PRECEDENTE) e le email diventano [OSCURATO]. Una transazione con
#    «mtc1_» o «minv1_» nell'indirizzo viene scartata.
# ============================================================
import re
from urllib.parse import unquote_plus

PREFISSO = "mtc1_"
MAX_DECODIFICHE = 5
PREFISSO_INVITO = "minv1_"        # routes/persone_locale.PREFISSO_INVITO (stesso valore, testato)
_RE_TOKEN = re.compile(r"mtc1_[A-Za-z0-9_-]{43}")
_RE_INVITO = re.compile(r"minv1_[A-Za-z0-9_-]{43}")
_RE_PREFISSO = re.compile(r"mtc1_|minv1_", re.I)
_RE_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
TESTO_RIFIUTO = b'{"codice":"credenziale_nell_indirizzo","errore":"credenziale nell\'indirizzo, rifiutata"}'


def decodifiche(testo):
    """Il testo e le sue decodifiche successive (%XX e «+»), fino a stabilità."""
    forme = [testo]
    for _ in range(MAX_DECODIFICHE):
        dopo = unquote_plus(forme[-1], errors="replace")
        if dopo == forme[-1]:
            break
        forme.append(dopo)
    return forme


def _testo_environ(environ, chiave):
    v = environ.get(chiave) or ""
    if isinstance(v, bytes):
        v = v.decode("latin-1")
    # PEP 3333: PATH_INFO arriva come str latin-1 dei byte originali (già decodificato una volta
    # dal server); si riporta a UTF-8 per non perdere caratteri.
    try:
        return v.encode("latin-1").decode("utf-8", "replace")
    except UnicodeEncodeError:
        return v


def esamina(environ, chiavi_servizio=()):
    """(rifiutare, token interi trovati). Guarda percorso, query string e URI grezzo."""
    forme = []
    for k in ("PATH_INFO", "QUERY_STRING", "RAW_URI", "REQUEST_URI"):
        t = _testo_environ(environ, k)
        if t:
            forme.extend(decodifiche(t))
    rifiuta, token = False, set()
    for f in forme:
        if _RE_PREFISSO.search(f):
            rifiuta = True
            token.update(_RE_TOKEN.findall(f))
            token.update(_RE_INVITO.findall(f))
        if any(k and k in f for k in chiavi_servizio):
            rifiuta = True
    return rifiuta, sorted(token)


def revoca_token_compromessi(token):
    """Revoca il collegamento di ogni token trovato (tutti i suoi token), con una riga nel
    registro. Lucchetti nell'ordine di M1 (collegamento, poi token). Nessun errore verso
    l'esterno: senza database il rifiuto 400 resta, e lo dice una riga fissa nel log."""
    inviti = [t for t in token if t.startswith(PREFISSO_INVITO)]
    token = [t for t in token if not t.startswith(PREFISSO_INVITO)]
    if inviti:
        revoca_inviti_compromessi(inviti)
    if not token:
        return 0
    import config
    if not config.DATABASE_URL:
        print("[filtro-credenziali] credenziale nell'indirizzo: database assente, revoca non eseguita")
        return 0
    import collegamento as C
    import db as _db
    from routes.collegamento_rotte import revoca      # la stessa revoca di M2 (addendum 6)
    revocati = 0
    try:
        with _db.connessione() as conn:
            cur = conn.cursor()
            for t in token:
                h = C.sha256_hex(t)
                riga = C.blocca_per_token(cur, h)          # collegamento FOR UPDATE, poi il token
                if not riga:
                    continue
                cid = riga[1]
                revoca(cur, [cid], "automatica", "token_in_url")
                C.registra_accesso(cur, "non_autorizzato", "nessuno", "rifiutato", codice=400,
                                   motivo="token_in_url", collegamento_id=cid, impronta_token=C.impronta(h))
                revocati += 1
            conn.commit()
    except Exception as e:
        print("[filtro-credenziali] revoca non riuscita: %s" % type(e).__name__)
    return revocati


def revoca_inviti_compromessi(token):
    """Inviti ai locali (minv1_) finiti in un indirizzo: se ancora aperti si revocano (email
    svuotata, come ogni revoca). Senza database o senza tabelle HACCP T1 il rifiuto 400 resta."""
    import config
    if not token or not config.DATABASE_URL:
        return 0
    import hashlib
    import db as _db
    try:
        with _db.connessione() as conn:
            cur = conn.cursor()
            cur.execute("SELECT to_regclass('public.locale_invito') IS NOT NULL")
            if not cur.fetchone()[0]:
                conn.rollback()
                return 0
            cur.execute("UPDATE locale_invito SET revocato_il = now(), email_hmac = NULL, email_mascherata = NULL "
                        "WHERE token_sha256 = ANY(%s) AND usato_il IS NULL AND revocato_il IS NULL",
                        ([hashlib.sha256(t.encode()).hexdigest() for t in token],))
            n = cur.rowcount
            conn.commit()
            return n
    except Exception as e:
        print("[filtro-credenziali] revoca dell'invito non riuscita: %s" % type(e).__name__)
        return 0


class FiltroCredenzialiURL:
    """Middleware WSGI: avvolge l'applicazione Flask (app.wsgi_app = FiltroCredenzialiURL(...))."""

    def __init__(self, applicazione):
        self.applicazione = applicazione

    def __call__(self, environ, start_response):
        import cifra_utils
        rifiuta, token = esamina(environ, cifra_utils.chiavi_servizio_configurate())
        if not rifiuta:
            return self.applicazione(environ, start_response)
        revoca_token_compromessi(token)
        start_response("400 Bad Request", [
            ("Content-Type", "application/json"), ("Content-Length", str(len(TESTO_RIFIUTO))),
            ("Cache-Control", "no-store"), ("Referrer-Policy", "no-referrer")])
        return [TESTO_RIFIUTO]


# ── Scrubber di Sentry ────────────────────────────────────────────────────────────────────
_INTESTAZIONI_VIA = {"authorization", "x-user-email", "x-admin-secret", "cookie", "x-csrf-token",
                     "proxy-authorization", "set-cookie"}


def _oscura_testo(s, chiavi):
    s = _RE_TOKEN.sub("[OSCURATO]", s)
    s = _RE_INVITO.sub("[OSCURATO]", s)
    s = re.sub(r"(?i)(mtc1_|minv1_)\S*", "[OSCURATO]", s)
    # dalla chiave più LUNGA (verifica interna #873 rifiniture, nota 4): se una chiave contiene
    # l'altra, sostituire prima la corta lascerebbe in chiaro il resto della lunga
    for k in sorted({k for k in chiavi if k}, key=len, reverse=True):
        s = s.replace(k, "[OSCURATO]")
    return _RE_EMAIL.sub("[OSCURATO]", s)


def _pulisci(v, chiavi):
    if isinstance(v, str):
        return _oscura_testo(v, chiavi)
    if isinstance(v, dict):
        return {k: _pulisci(x, chiavi) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_pulisci(x, chiavi) for x in v]
    return v


def _contiene_token(v):
    if isinstance(v, str):
        return any(_RE_PREFISSO.search(f) for f in decodifiche(v))
    if isinstance(v, dict):
        return any(_contiene_token(x) for x in v.values())
    if isinstance(v, (list, tuple)):
        return any(_contiene_token(x) for x in v)
    return False


VAR_CHIAVI_LOCALE = ("HACCP_LOCALE_CHIAVE", "HACCP_LOCALE_CHIAVE_PRECEDENTE")   # routes/persone_locale (testato)
MIN_CHIAVE_DA_OSCURARE = 8      # sotto, una sostituzione testuale rovinerebbe l'evento (e la rotta è già 503)


def _chiavi_locale_configurate():
    """Valori di HACCP_LOCALE_CHIAVE e HACCP_LOCALE_CHIAVE_PRECEDENTE (verifica interna #873, nota)."""
    import os
    return [v for v in (os.environ.get(n) or "" for n in VAR_CHIAVI_LOCALE) if len(v) >= MIN_CHIAVE_DA_OSCURARE]


def pulisci_evento(evento, hint=None):
    """before_send di Sentry: restituisce l'evento ripulito (mai None per gli errori: si vuole
    sapere che è successo, senza credenziali). Oscura anche le chiavi HACCP dei locali."""
    try:
        import cifra_utils
        chiavi = list(cifra_utils.chiavi_servizio_configurate())
    except Exception:
        chiavi = []
    try:
        chiavi += _chiavi_locale_configurate()
    except Exception:
        return None                                          # nel dubbio, niente evento
    try:
        req = evento.get("request")
        if isinstance(req, dict):
            req.pop("query_string", None)
            req.pop("cookies", None)
            req.pop("data", None)
            if isinstance(req.get("url"), str):
                req["url"] = req["url"].split("?", 1)[0]
            h = req.get("headers")
            if isinstance(h, dict):
                req["headers"] = {k: v for k, v in h.items() if str(k).lower() not in _INTESTAZIONI_VIA}
            elif isinstance(h, list):
                req["headers"] = [p for p in h if not (isinstance(p, (list, tuple)) and p
                                                        and str(p[0]).lower() in _INTESTAZIONI_VIA)]
        return _pulisci(evento, chiavi)
    except Exception:
        return None                                          # nel dubbio, niente evento


def pulisci_transazione(evento, hint=None):
    """before_send_transaction: scarta la transazione se nomina un token (anche %-codificato);
    altrimenti la ripulisce come un evento."""
    try:
        if _contiene_token(evento):
            return None
    except Exception:
        return None
    return pulisci_evento(evento, hint)
