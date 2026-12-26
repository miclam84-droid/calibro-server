# ============================================================
# errori_interni.py — gli errori INTERNI non si mostrano agli utenti (PR errori-generici, 23/12).
#
# Regola: un'eccezione inattesa (DB, rete, bug, servizio esterno) non arriva MAI al client
# come testo dell'eccezione, traceback, nome della classe o SQL. Il client riceve:
#   - un messaggio generico nella lingua della richiesta (it/en/es);
#   - un codice di riferimento breve e casuale (8 caratteri, es. "7F3A09C2").
# Il dettaglio (tipo, messaggio, traceback) va SOLO nel log del server, con lo stesso codice,
# dopo una ripulitura che toglie email, token, chiavi, password e i valori che Postgres
# riporta nei DETAIL ("Key (email)=(...)"). Chi assiste l'utente cerca il codice nei log.
#
# I messaggi di VALIDAZIONE scritti apposta per l'utente («deve essere un numero finito»,
# «email già registrata», ...) NON passano di qui: restano come sono. Questo modulo serve
# solo per i rami `except Exception` (e simili) che prima restituivano str(e).
#
# Uso:
#   from errori_interni import testo_errore as _testo_errore
#   except Exception as e:
#       return jsonify({"errore": _testo_errore(e)}), 500
#   oppure:  return risposta_errore(e)            # jsonify con "errore" + "rif", status 500
# ============================================================
import logging
import re
import secrets
import traceback

_log = logging.getLogger("matter.errori")

LINGUE = ("it", "en", "es")

MESSAGGI = {
    "it": "Si è verificato un problema interno. Riprova tra poco. Codice di riferimento: {rif}",
    "en": "An internal problem occurred. Please try again shortly. Reference code: {rif}",
    "es": "Se ha producido un problema interno. Inténtalo de nuevo en breve. Código de referencia: {rif}",
}


def nuovo_rif():
    """Codice di riferimento: 8 caratteri esadecimali maiuscoli, casuali (32 bit).
    Non deriva da nulla dell'utente né dell'eccezione: serve solo a ritrovare la riga di log."""
    return secrets.token_hex(4).upper()


def _norm_lingua(v):
    if not isinstance(v, str):
        return ""
    v = v.strip().lower()[:2]
    return v if v in LINGUE else ""


def lingua_richiesta(lang=None):
    """Lingua del messaggio: quella passata, altrimenti quella della richiesta in corso
    (?lang= / ?lingua=, poi lang/lingua nel corpo JSON o nel modulo, poi Accept-Language),
    altrimenti italiano. Fuori da una richiesta (thread di lavoro) → italiano."""
    l = _norm_lingua(lang)
    if l:
        return l
    try:
        from flask import has_request_context, request
        if not has_request_context():
            return "it"
        for k in ("lang", "lingua"):
            l = _norm_lingua(request.args.get(k))
            if l:
                return l
        corpo = request.get_json(silent=True) if request.is_json else None
        if isinstance(corpo, dict):
            for k in ("lang", "lingua"):
                l = _norm_lingua(corpo.get(k))
                if l:
                    return l
        if request.form:
            for k in ("lang", "lingua"):
                l = _norm_lingua(request.form.get(k))
                if l:
                    return l
        acc = request.headers.get("Accept-Language") or ""
        l = _norm_lingua(acc.split(",")[0].split("-")[0])
        if l:
            return l
    except Exception:
        pass
    return "it"


# ── ripulitura del dettaglio prima del log: niente dati personali né segreti ──
_RE_RIPULISCI = [
    # credenziali dentro un URL (postgres://utente:password@host)
    (re.compile(r"([a-z][a-z0-9+.-]*://)[^/\s:@]+:[^/\s@]+@", re.I), r"\1[credenziali]@"),
    # email
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "[email]"),
    # Authorization: Bearer xxx / token=xxx / password=xxx / secret=xxx / key=xxx
    (re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]+"), r"\1 [token]"),
    (re.compile(r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|apikey|key|s)\s*([=:])\s*['\"]?[^\s'\",;&]+"),
     r"\1\2[nascosto]"),
    # chiavi API note (sk-..., sk-ant-...) e stringhe lunghe tipo token (≥24 caratteri senza spazi)
    (re.compile(r"\bsk-[A-Za-z0-9_-]{8,}"), "[chiave]"),
    (re.compile(r"\b[A-Za-z0-9_-]{32,}\b"), "[token]"),
    # Postgres DETAIL: Key (email)=(mario@x.it) already exists → valori tolti
    (re.compile(r"(Key \([^)]*\))=\([^)]*\)"), r"\1=([valore])"),
    (re.compile(r"(?i)(DETAIL:\s*Failing row contains )\(.*?\)"), r"\1([riga])"),
]


def ripulisci(testo, max_len=4000):
    """Toglie dal testo email, token, chiavi, password e valori dei DETAIL di Postgres.
    Usata per OGNI dettaglio che finisce nei log."""
    if testo is None:
        return ""
    t = str(testo)
    for rx, sost in _RE_RIPULISCI:
        t = rx.sub(sost, t)
    return t[-max_len:] if len(t) > max_len else t


def _percorso():
    try:
        from flask import has_request_context, request
        if has_request_context():
            return f"{request.method} {request.path}"   # path SENZA query string
    except Exception:
        pass
    return "-"


def registra(e, rif, contesto=""):
    """Scrive il dettaglio nel log del server (stderr → Railway), ripulito, col codice."""
    try:
        if isinstance(e, BaseException):
            tipo = type(e).__name__
            msg = str(e)
            tb = "".join(traceback.format_exception(type(e), e, e.__traceback__))
        else:
            tipo, msg, tb = "-", ("" if e is None else str(e)), traceback.format_exc()
        _log.error("[ERRORE rif=%s] %s %s %s: %s\n%s", rif, _percorso(),
                   ripulisci(contesto, 200), tipo, ripulisci(msg, 600), ripulisci(tb))
    except Exception:
        pass
    try:
        import sentry_sdk
        if isinstance(e, BaseException):
            sentry_sdk.set_tag("rif_errore", rif)
            sentry_sdk.capture_exception(e)
    except Exception:
        pass


def errore_con_rif(e=None, lang=None, contesto=""):
    """(messaggio generico nella lingua giusta, codice). Registra il dettaglio nel log."""
    rif = nuovo_rif()
    registra(e, rif, contesto)
    return MESSAGGI[lingua_richiesta(lang)].format(rif=rif), rif


def testo_errore(e=None, lang=None, contesto=""):
    """Solo il messaggio generico (col codice dentro): da usare al posto di str(e)."""
    return errore_con_rif(e, lang, contesto)[0]


def risposta_errore(e=None, status=500, lang=None, contesto="", **extra):
    """Risposta JSON pronta: {..extra, "errore": <messaggio generico>, "rif": <codice>}, status."""
    from flask import jsonify
    msg, rif = errore_con_rif(e, lang, contesto)
    corpo = dict(extra)
    corpo["errore"] = msg
    corpo["rif"] = rif
    return jsonify(corpo), status
