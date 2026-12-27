# -*- coding: utf-8 -*-
# ============================================================
# routes/persone_locale.py — HACCP T1: locale, membri, ruoli, inviti (direzione HACCP v2, §5-§6).
#
# Identità: NESSUN sistema nuovo. L'account è quello della sessione Matter esistente
# (Authorization: Bearer <matter_token> → sessioni/utenti.attivo, auth._utente_da_token), letta con
# la stessa funzione delle pagine Account → Collegamenti (routes/collegamento_rotte._sessione, che
# rifiuta anche i token mtc1_ di Cifra). X-Device-Id non è un'identità (SEC-8): qui non si usa.
#
# Regole (CODICE-REGOLE-MATTER):
#  - ogni lettura e scrittura controlla lato server locale + ruolo; chi non è membro attivo del
#    locale riceve 404, uguale a «locale inesistente» (A8, nessun IDOR). Un membro senza il ruolo
#    giusto riceve 403 (sa già che il locale esiste);
#  - GET senza scritture (SEC-5); POST solo JSON, stesso sito e X-CSRF-Token legato ad account e
#    sessione (stessa costruzione HMAC di /v1/collegamento/conferma, SEC-6), dato da GET /v1/locali;
#  - account disattivato o cancellato = 401 (SEC-23): la sessione non vale, e dentro la transazione
#    della scrittura auth.blocca_account() è la prima istruzione (corsa con la cancellazione);
#  - limiti in Postgres, UPSERT atomico con il limite dentro (SEC-9): 429 senza incremento;
#  - nessun errore interno, email o token nelle risposte e nei log (SEC-11, SEC-12): l'email
#    dell'invito si salva solo come HMAC + forma mascherata, e si mostra solo mascherata;
#  - il codice non crea tabelle: se la migrazione sql/haccp_t1_locale.sql non è stata eseguita
#    le rotte rispondono 503 (nessun DDL nel codice in esercizio);
#  - M8: il locale non si cancella da qui, e nemmeno quando un membro cancella l'account
#    (cancellazione_account.py anonimizza le righe di appartenenza, il locale resta).
# ============================================================
import hashlib
import hmac
import html
import logging
import os
import re
import secrets
import unicodedata

from flask import Blueprint, jsonify, make_response, render_template, request

import db as _db
from errori_interni import errore_con_rif, lingua_richiesta

bp_persone_locale = Blueprint("persone_locale", __name__)
_log = logging.getLogger(__name__)

RUOLI = ("titolare_osa", "responsabile_haccp", "operatore", "verificatore", "consulente_lettura")
TIPI_ATTIVITA = ("bar", "ristorante", "pizzeria", "panificio_pasticceria", "gelateria", "gastronomia", "altro")
_RUOLI_BASE = frozenset({"operatore", "verificatore", "consulente_lettura"})

# Matrice dei permessi (unica fonte, usata dalle rotte e restituita alla pagina).
#   invitare / rimuovere: quali ruoli può dare o togliere chi ha questo ruolo;
#   cambiare ruolo: solo il titolare (OSA); vedere gli inviti aperti: titolare e responsabile.
PUO_INVITARE = {"titolare_osa": frozenset(RUOLI), "responsabile_haccp": _RUOLI_BASE}
PUO_RIMUOVERE = {"titolare_osa": frozenset(RUOLI), "responsabile_haccp": _RUOLI_BASE}
PUO_CAMBIARE_RUOLO = frozenset({"titolare_osa"})
VEDE_INVITI = frozenset({"titolare_osa", "responsabile_haccp"})

DURATA_INVITO_GIORNI = 7
PREFISSO_INVITO = "minv1_"
_RE_INVITO = re.compile(r"minv1_[A-Za-z0-9_-]{43}")
_RE_EMAIL = re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]{1,63}(\.[A-Za-z0-9-]{1,63})+")
MAX_LOCALI_ELENCO = 100
MAX_MEMBRI_ELENCO = 200

# (limite, finestra in secondi). Chiave «nome:id» (id dell'account o del locale).
LIMITI = {
    "azione": (120, 900),     # ogni scrittura, per account
    "crea": (10, 86400),      # locali creati, per account
    "invita": (30, 86400),    # inviti, per locale (consumato solo dopo il controllo di ruolo)
    "accetta": (10, 900),     # tentativi di accettare un invito, per account (anche quelli falliti)
}

ATTIVA_EMAIL_INVITI = "HACCP_INVITI_EMAIL"   # interruttore: invio vero solo con valore "1" (spento di default)

_STATI = {"autenticazione_richiesta": 401, "origine_non_ammessa": 403, "csrf_non_valido": 403,
          "ruolo_insufficiente": 403, "dati_non_validi": 400, "non_trovato": 404, "ultimo_titolare": 409,
          "gia_membro": 409, "invito_chiuso": 409, "troppi_tentativi": 429, "servizio_non_disponibile": 503}
_TESTI = {
    "autenticazione_richiesta": {"it": "Accedi con il tuo account.", "en": "Sign in with your account.",
                                 "es": "Inicia sesión con tu cuenta."},
    "origine_non_ammessa": {"it": "Richiesta non ammessa.", "en": "Request not allowed.", "es": "Solicitud no permitida."},
    "csrf_non_valido": {"it": "Sessione della pagina scaduta: ricarica la pagina.",
                        "en": "Page session expired: reload the page.", "es": "Sesión de la página caducada: recarga la página."},
    "ruolo_insufficiente": {"it": "Il tuo ruolo in questo locale non permette questa operazione.",
                            "en": "Your role in this business does not allow this operation.",
                            "es": "Tu rol en este local no permite esta operación."},
    "dati_non_validi": {"it": "Dati non validi.", "en": "Invalid data.", "es": "Datos no válidos."},
    "non_trovato": {"it": "Non trovato.", "en": "Not found.", "es": "No encontrado."},
    "ultimo_titolare": {"it": "Il locale deve avere almeno un titolare: nomina prima un altro titolare.",
                        "en": "The business must keep at least one owner: appoint another owner first.",
                        "es": "El local debe tener al menos un titular: nombra antes a otro titular."},
    "gia_membro": {"it": "Fai già parte di questo locale.", "en": "You are already a member of this business.",
                   "es": "Ya formas parte de este local."},
    "invito_chiuso": {"it": "L'invito è già stato usato o revocato.", "en": "The invitation was already used or revoked.",
                      "es": "La invitación ya se usó o se revocó."},
    "troppi_tentativi": {"it": "Troppe richieste. Riprova più tardi.", "en": "Too many requests. Try again later.",
                         "es": "Demasiadas solicitudes. Inténtalo más tarde."},
    "servizio_non_disponibile": {"it": "Servizio non disponibile in questo momento.",
                                 "en": "Service not available right now.", "es": "Servicio no disponible en este momento."},
}


class _Rifiuto(Exception):
    """Esito di rifiuto deciso dentro una transazione (si annulla fino al punto di salvataggio)."""
    def __init__(self, codice, attesa=None):
        super().__init__(codice)
        self.codice, self.attesa = codice, attesa


class _ChiaveMancante(Exception):
    pass


def _no_store(r):
    r.headers["Cache-Control"] = "no-store"
    return r


def _errore(codice, attesa=None):
    lingua = lingua_richiesta()
    r = jsonify({"errore": _TESTI[codice].get(lingua, _TESTI[codice]["it"]), "codice": codice})
    r.status_code = _STATI[codice]
    if attesa:
        r.headers["Retry-After"] = str(int(attesa))
    elif r.status_code == 503:
        r.headers["Retry-After"] = "30"
    return _no_store(r)


def _ok(dati, stato=200):
    r = jsonify(dati)
    r.status_code = stato
    return _no_store(r)


def _interno(e):
    """Errore inatteso: messaggio generico + codice di riferimento; il dettaglio (ripulito) solo nel log."""
    msg, rif = errore_con_rif(e, contesto="persone_locale")
    return _no_store(make_response(jsonify({"errore": msg, "rif": rif}), 500))


def _tabelle_mancanti(e):
    return getattr(e, "pgcode", None) in ("42P01", "42703")   # tabella / colonna inesistente


# ── identità, CSRF, chiavi ─────────────────────────────────────────────────────────────

def _sessione():
    """(user_id, token di sessione) dalla sola intestazione Authorization: Bearer. Stessa funzione
    delle pagine Account → Collegamenti: nessuna seconda autenticazione."""
    from routes.collegamento_rotte import _sessione as sessione_matter
    return sessione_matter()


def _stesso_sito():
    from routes.collegamento_rotte import _stesso_sito as stesso_sito
    return stesso_sito()


def _chiave(etichetta):
    """Chiave derivata da ADMIN_SECRET con un'etichetta propria (come collegamento.ip_hmac e il CSRF
    del consenso). Senza ADMIN_SECRET: _ChiaveMancante → 503."""
    segreto = os.environ.get("ADMIN_SECRET") or ""
    if not segreto:
        raise _ChiaveMancante()
    return hmac.new(segreto.encode("utf-8"), etichetta, hashlib.sha256).digest()


def csrf_per(uid, sessione):
    """Token CSRF legato ad account e sessione (64 cifre esadecimali)."""
    dati = "%d|%s" % (int(uid), hashlib.sha256(sessione.encode("utf-8")).hexdigest())
    return hmac.new(_chiave(b"matter-locale-csrf-v1"), dati.encode("utf-8"), hashlib.sha256).hexdigest()


def email_hmac(email):
    return hmac.new(_chiave(b"matter-locale-email-v1"), _norm_email(email).encode("utf-8"),
                    hashlib.sha256).hexdigest()


def _norm_email(email):
    return (email or "").strip().lower()


def maschera_email(email):
    """«mario.rossi@example.com» → «m***@e***.com». Mai l'email intera in risposte o log."""
    e = _norm_email(email)
    if "@" not in e:
        return "***"
    locale_part, dominio = e.rsplit("@", 1)
    parti = dominio.split(".")
    tld = parti[-1] if len(parti) > 1 else ""
    return "%s***@%s***%s" % (locale_part[:1] or "*", parti[0][:1] or "*", ("." + tld) if tld else "")


# ── limiti (SEC-9) ─────────────────────────────────────────────────────────────────────

_SQL_CONSUMA = """
    INSERT INTO locale_limiti AS l (chiave, finestra, conteggio)
    VALUES (%(k)s, to_timestamp(floor(extract(epoch FROM now()) / %(f)s) * %(f)s), 1)
    ON CONFLICT (chiave, finestra) DO UPDATE SET conteggio = l.conteggio + 1
        WHERE l.conteggio + 1 <= %(lim)s
    RETURNING l.conteggio"""
_SQL_ATTESA = "SELECT GREATEST(1, CEIL(%(f)s - mod(extract(epoch FROM now())::numeric, %(f)s)))::int"


def _consuma(cur, nome, ident):
    """Un'unica istruzione: la riga è bloccata da ON CONFLICT, quindi richieste simultanee non
    superano il limite dentro la finestra (finestre fisse: a cavallo del confine fino a 2×, come
    collegamento.consuma). Oltre il limite: _Rifiuto 429, contatore invariato."""
    limite, finestra = LIMITI[nome]
    cur.execute(_SQL_CONSUMA, {"k": "%s:%d" % (nome, int(ident)), "f": int(finestra), "lim": int(limite)})
    if cur.fetchone() is not None:
        return
    cur.execute(_SQL_ATTESA, {"f": int(finestra)})
    raise _Rifiuto("troppi_tentativi", cur.fetchone()[0])


# ── controlli di locale e ruolo ────────────────────────────────────────────────────────

def _mio_ruolo(cur, locale_id, uid):
    """Ruolo ATTIVO dell'account in QUEL locale, oppure None. È il controllo del locale: senza il
    filtro su locale_id un membro di un altro locale passerebbe (IDOR)."""
    cur.execute("SELECT ruolo FROM locale_membro WHERE locale_id = %s AND user_id = %s AND stato = 'attivo'",
                (int(locale_id), int(uid)))
    r = cur.fetchone()
    return r[0] if r else None


def _permesso(mio_ruolo, tabella, ruolo_bersaglio=None):
    """Controllo del ruolo. tabella = PUO_INVITARE / PUO_RIMUOVERE (dict ruolo → ruoli bersaglio)
    oppure un insieme di ruoli ammessi."""
    if isinstance(tabella, dict):
        return mio_ruolo in tabella and ruolo_bersaglio in tabella[mio_ruolo]
    return mio_ruolo in tabella


def _membro_o_404(cur, locale_id, uid, blocca=False):
    """Ruolo dell'account nel locale; con blocca=True prende il lucchetto sulla riga del locale
    (FOR UPDATE: serializza le modifiche ai membri dello stesso locale, es. due titolari che si
    tolgono a vicenda) e ricontrolla. Non membro o locale inesistente: stesso 404."""
    ruolo = _mio_ruolo(cur, locale_id, uid)
    if ruolo is None:
        raise _Rifiuto("non_trovato")
    if blocca:
        cur.execute("SELECT id FROM locale WHERE id = %s FOR UPDATE", (int(locale_id),))
        if cur.fetchone() is None:
            raise _Rifiuto("non_trovato")
        ruolo = _mio_ruolo(cur, locale_id, uid)
        if ruolo is None:
            raise _Rifiuto("non_trovato")
    return ruolo


def _resta_un_titolare(cur, locale_id, ruolo_che_esce):
    """False se togliere (o declassare) un membro con `ruolo_che_esce` lascerebbe il locale senza
    titolare. Va chiamata col lucchetto del locale già preso (_membro_o_404(..., blocca=True))."""
    if ruolo_che_esce != "titolare_osa":
        return True
    cur.execute("SELECT count(*) FROM locale_membro WHERE locale_id = %s AND stato = 'attivo' "
                "AND ruolo = 'titolare_osa'", (int(locale_id),))
    return cur.fetchone()[0] > 1


def _bersaglio(cur, locale_id, membro_id):
    """(user_id, ruolo) del membro ATTIVO `membro_id` di QUESTO locale, bloccato; altrimenti 404
    (un membro di un altro locale non si tocca da qui)."""
    cur.execute("SELECT user_id, ruolo FROM locale_membro WHERE id = %s AND locale_id = %s AND stato = 'attivo' "
                "FOR UPDATE", (int(membro_id), int(locale_id)))
    r = cur.fetchone()
    if r is None:
        raise _Rifiuto("non_trovato")
    return r[0], r[1]


def permessi_di(ruolo):
    return {"invita": sorted(PUO_INVITARE.get(ruolo, ())), "rimuove": sorted(PUO_RIMUOVERE.get(ruolo, ())),
            "cambia_ruolo": ruolo in PUO_CAMBIARE_RUOLO, "vede_inviti": ruolo in VEDE_INVITI}


# ── validazione ────────────────────────────────────────────────────────────────────────

def _testo(valore, massimo, facoltativo=False):
    """Testo dell'utente: stringa, senza caratteri di controllo, 1..massimo dopo lo strip."""
    if valore is None or (facoltativo and isinstance(valore, str) and not valore.strip()):
        if facoltativo:
            return None
        raise _Rifiuto("dati_non_validi")
    if not isinstance(valore, str):
        raise _Rifiuto("dati_non_validi")
    v = valore.strip()
    if not 1 <= len(v) <= massimo or any(unicodedata.category(c) in ("Cc", "Cf") for c in v):
        raise _Rifiuto("dati_non_validi")
    return v


def _intero_id(v):
    if not isinstance(v, int) or isinstance(v, bool) or not 0 < v < 2 ** 62:
        raise _Rifiuto("dati_non_validi")
    return v


# ── esecuzione delle scritture ─────────────────────────────────────────────────────────

def _scrittura(corpo_fn, *args, limiti_prima=()):
    """Cornice unica dei POST: sessione → stesso sito + JSON → CSRF → transazione con
    blocca_account come prima istruzione → limiti → corpo. I limiti (azione + limiti_prima)
    restano consumati anche se il corpo rifiuta (punto di salvataggio): i tentativi falliti contano."""
    d = request.get_json(silent=True) if request.is_json else None
    uid, sessione = _sessione()
    if not uid:
        return _errore("autenticazione_richiesta")
    if not _stesso_sito() or not isinstance(d, dict):
        return _errore("origine_non_ammessa")
    from config import DATABASE_URL
    if not DATABASE_URL:
        return _errore("servizio_non_disponibile")
    try:
        atteso = csrf_per(uid, sessione)
    except _ChiaveMancante:
        return _errore("servizio_non_disponibile")
    if not hmac.compare_digest(str(request.headers.get("X-CSRF-Token") or "").encode(), atteso.encode()):
        return _errore("csrf_non_valido")
    import auth
    dopo = None
    try:
        with _db.connessione() as conn:
            cur = conn.cursor()
            try:
                if not auth.blocca_account(cur, uid):          # prima istruzione (SEC-23, corsa con la cancellazione)
                    conn.rollback()
                    return _errore("autenticazione_richiesta")
                cur.execute("SET LOCAL lock_timeout = '5s'")
                for nome in ("azione",) + tuple(limiti_prima):
                    _consuma(cur, nome, uid)
            except _Rifiuto as r:
                conn.rollback()
                return _errore(r.codice, r.attesa)
            cur.execute("SAVEPOINT corpo")
            try:
                esito = corpo_fn(cur, uid, d, *args)
            except _Rifiuto as r:
                cur.execute("ROLLBACK TO SAVEPOINT corpo")
                conn.commit()                                   # resta solo il consumo dei limiti
                return _errore(r.codice, r.attesa)
            stato = esito.pop("_stato", 200)
            dopo = esito.pop("_dopo", None)
            conn.commit()
    except Exception as e:
        if _tabelle_mancanti(e):
            _log.error("persone_locale: tabelle HACCP T1 mancanti (sql/haccp_t1_locale.sql non eseguito)")
            return _errore("servizio_non_disponibile")
        return _interno(e)
    if dopo:
        esito.update(dopo())
    return _ok(esito, stato)


def _lettura(corpo_fn, *args):
    """Cornice unica dei GET: solo sessione e SELECT, nessuna scrittura (SEC-5)."""
    uid, sessione = _sessione()
    if not uid:
        return _errore("autenticazione_richiesta")
    from config import DATABASE_URL
    if not DATABASE_URL:
        return _errore("servizio_non_disponibile")
    try:
        with _db.connessione() as conn:
            cur = conn.cursor()
            try:
                esito = corpo_fn(cur, uid, sessione, *args)
            except _Rifiuto as r:
                return _errore(r.codice, r.attesa)
    except _ChiaveMancante:
        return _errore("servizio_non_disponibile")
    except Exception as e:
        if _tabelle_mancanti(e):
            _log.error("persone_locale: tabelle HACCP T1 mancanti (sql/haccp_t1_locale.sql non eseguito)")
            return _errore("servizio_non_disponibile")
        return _interno(e)
    return _ok(esito)


def _iso(t):
    return t.isoformat() if t else None


# ── rotte JSON ─────────────────────────────────────────────────────────────────────────

def _elenco(cur, uid, sessione):
    cur.execute("SELECT l.id, l.nome, l.indirizzo, l.tipo_attivita, l.creato_il, m.id, m.ruolo, m.dal "
                "FROM locale_membro m JOIN locale l ON l.id = m.locale_id "
                "WHERE m.user_id = %s AND m.stato = 'attivo' ORDER BY l.id LIMIT %s", (uid, MAX_LOCALI_ELENCO))
    return {"locali": [{"id": r[0], "nome": r[1], "indirizzo": r[2], "tipo_attivita": r[3],
                        "creato_il": _iso(r[4]), "mio_membro_id": r[5], "ruolo": r[6], "dal": _iso(r[7]),
                        "permessi": permessi_di(r[6])} for r in cur.fetchall()],
            "ruoli": list(RUOLI), "tipi_attivita": list(TIPI_ATTIVITA), "csrf": csrf_per(uid, sessione)}


@bp_persone_locale.route("/v1/locali", methods=["GET"])
def elenca_locali():
    """I locali di cui l'account della sessione è membro attivo (mai altri), con ruolo e permessi,
    più il token CSRF per i POST."""
    return _lettura(_elenco)


def _crea(cur, uid, d):
    nome = _testo(d.get("nome"), 120)
    indirizzo = _testo(d.get("indirizzo"), 300, facoltativo=True)
    tipo = d.get("tipo_attivita")
    if tipo not in TIPI_ATTIVITA:
        raise _Rifiuto("dati_non_validi")
    _consuma(cur, "crea", uid)
    cur.execute("INSERT INTO locale (nome, indirizzo, tipo_attivita, creato_da) VALUES (%s, %s, %s, %s) "
                "RETURNING id, creato_il", (nome, indirizzo, tipo, uid))
    lid, creato = cur.fetchone()
    cur.execute("INSERT INTO locale_membro (locale_id, user_id, ruolo) VALUES (%s, %s, 'titolare_osa') "
                "RETURNING id", (lid, uid))
    mid = cur.fetchone()[0]
    return {"_stato": 201, "locale": {"id": lid, "nome": nome, "indirizzo": indirizzo, "tipo_attivita": tipo,
                                      "creato_il": _iso(creato), "mio_membro_id": mid, "ruolo": "titolare_osa",
                                      "permessi": permessi_di("titolare_osa")}}


@bp_persone_locale.route("/v1/locali", methods=["POST"])
def crea_locale():
    """Crea un locale: chi lo crea ne diventa titolare (OSA)."""
    return _scrittura(_crea)


def _dettaglio(cur, uid, sessione, locale_id):
    ruolo = _mio_ruolo(cur, locale_id, uid)
    if ruolo is None:
        raise _Rifiuto("non_trovato")
    cur.execute("SELECT id, nome, indirizzo, tipo_attivita, creato_il FROM locale WHERE id = %s", (locale_id,))
    l = cur.fetchone()
    if l is None:
        raise _Rifiuto("non_trovato")
    cur.execute("SELECT m.id, m.user_id, m.ruolo, m.dal, u.email FROM locale_membro m "
                "LEFT JOIN utenti u ON u.id = m.user_id "
                "WHERE m.locale_id = %s AND m.stato = 'attivo' ORDER BY m.id LIMIT %s",
                (locale_id, MAX_MEMBRI_ELENCO))
    membri = [{"id": r[0], "ruolo": r[2], "dal": _iso(r[3]), "email_mascherata": maschera_email(r[4]),
               "sei_tu": r[1] == uid} for r in cur.fetchall()]
    inviti = None
    if ruolo in VEDE_INVITI:
        cur.execute("SELECT id, ruolo, email_mascherata, creato_il, scade_il, scade_il <= now() FROM locale_invito "
                    "WHERE locale_id = %s AND usato_il IS NULL AND revocato_il IS NULL ORDER BY id DESC LIMIT 100",
                    (locale_id,))
        inviti = [{"id": r[0], "ruolo": r[1], "email_mascherata": r[2], "creato_il": _iso(r[3]),
                   "scade_il": _iso(r[4]), "scaduto": bool(r[5])} for r in cur.fetchall()]
    return {"locale": {"id": l[0], "nome": l[1], "indirizzo": l[2], "tipo_attivita": l[3], "creato_il": _iso(l[4])},
            "ruolo": ruolo, "permessi": permessi_di(ruolo), "membri": membri, "inviti": inviti}


@bp_persone_locale.route("/v1/locali/<int:locale_id>", methods=["GET"])
def dettaglio_locale(locale_id):
    """Locale, membri attivi (email mascherata) e, per titolare e responsabile, inviti aperti."""
    return _lettura(_dettaglio, locale_id)


def _link_invito(token):
    base = (os.environ.get("MATTER_BASE_URL") or "").strip().rstrip("/")
    # il token sta nel frammento (#): il browser non lo manda mai al server né nei log del proxy;
    # la pagina lo legge, lo spedisce nel corpo di un POST e lo toglie dall'indirizzo (SEC-18)
    return "%s/account/persone#invito=%s" % (base, token)


def _invita(cur, uid, d, locale_id):
    mio = _membro_o_404(cur, locale_id, uid, blocca=True)
    email = d.get("email")
    ruolo = d.get("ruolo")
    if not isinstance(email, str) or len(email.strip()) > 254 or not _RE_EMAIL.fullmatch(email.strip()) \
            or ruolo not in RUOLI:
        raise _Rifiuto("dati_non_validi")
    if not _permesso(mio, PUO_INVITARE, ruolo):
        raise _Rifiuto("ruolo_insufficiente")
    _consuma(cur, "invita", locale_id)
    eh, masc = email_hmac(email), maschera_email(email)
    # un solo invito aperto per persona e locale: i precedenti si revocano
    cur.execute("UPDATE locale_invito SET revocato_il = now(), email_hmac = NULL, email_mascherata = NULL "
                "WHERE locale_id = %s AND email_hmac = %s AND usato_il IS NULL AND revocato_il IS NULL",
                (locale_id, eh))
    token = PREFISSO_INVITO + secrets.token_urlsafe(32)
    cur.execute("INSERT INTO locale_invito (locale_id, token_sha256, ruolo, email_hmac, email_mascherata, creato_da, "
                "scade_il) VALUES (%s, %s, %s, %s, %s, %s, now() + make_interval(days => %s)) "
                "RETURNING id, scade_il", (locale_id, hashlib.sha256(token.encode()).hexdigest(), ruolo, eh, masc,
                                           uid, DURATA_INVITO_GIORNI))
    iid, scade = cur.fetchone()
    cur.execute("SELECT nome FROM locale WHERE id = %s", (locale_id,))
    nome_locale = cur.fetchone()[0]
    link = _link_invito(token)
    lingua = lingua_richiesta()
    destinatario = _norm_email(email)

    def invia_dopo_il_commit():
        return {"email_inviata": _invia_email_invito(destinatario, nome_locale, ruolo, link, lingua)}
    return {"_stato": 201, "_dopo": invia_dopo_il_commit,
            "invito": {"id": iid, "ruolo": ruolo, "email_mascherata": masc, "scade_il": _iso(scade)},
            "link": link}


_OGGETTO_INVITO = {"it": "Invito a un locale su Matter", "en": "Invitation to a business on Matter",
                   "es": "Invitación a un local en Matter"}
_CORPO_INVITO = {"it": "Sei stato invitato nel locale «%s» su Matter con il ruolo «%s». Apri il link entro %d giorni "
                       "e accedi con questo indirizzo email:",
                 "en": "You have been invited to the business «%s» on Matter with the role «%s». Open the link within "
                       "%d days and sign in with this email address:",
                 "es": "Te han invitado al local «%s» en Matter con el rol «%s». Abre el enlace en %d días e inicia "
                       "sesión con esta dirección de email:"}


def _invia_email_invito(destinatario, nome_locale, ruolo, link, lingua):
    """Invio con il servizio email esistente (notifiche.py, Resend), SOLO se l'interruttore
    HACCP_INVITI_EMAIL vale "1" (spento di default): altrimenti None e il link si copia a mano.
    Nel log solo l'esito tecnico, mai email, link o testo del provider (SEC-12)."""
    if os.environ.get(ATTIVA_EMAIL_INVITI) != "1" or not link.startswith("https://"):
        return None
    from notifiche import _invia_email_resend_esito, _solo_sigla
    testo = _CORPO_INVITO.get(lingua, _CORPO_INVITO["it"]) % (nome_locale, ruolo, DURATA_INVITO_GIORNI)
    corpo_html = ("<p style='font-family:sans-serif'>%s</p><p><a href='%s'>%s</a></p>"
                  % (html.escape(testo), html.escape(link, quote=True), html.escape(link)))
    try:
        esito = _invia_email_resend_esito(to=destinatario, subject=_OGGETTO_INVITO.get(lingua, _OGGETTO_INVITO["it"]),
                                          body_html=corpo_html, body_text=testo + "\n" + link)
    except Exception as e:
        esito = {"esito": "errore", "categoria": type(e).__name__}
    _log.info("invito_locale email esito=%s categoria=%s", _solo_sigla(esito.get("esito")),
              _solo_sigla(esito.get("categoria")))
    return esito.get("esito") == "inviata"


@bp_persone_locale.route("/v1/locali/<int:locale_id>/inviti", methods=["POST"])
def invita(locale_id):
    """Invito per email con ruolo (solo titolare e responsabile; il responsabile solo ruoli base).
    Risponde con il link da copiare; l'email compare solo mascherata."""
    return _scrittura(_invita, locale_id)


def _revoca_invito(cur, uid, d, locale_id, invito_id):
    mio = _membro_o_404(cur, locale_id, uid, blocca=True)
    if not _permesso(mio, VEDE_INVITI):
        raise _Rifiuto("ruolo_insufficiente")
    cur.execute("SELECT ruolo, usato_il, revocato_il FROM locale_invito WHERE id = %s AND locale_id = %s FOR UPDATE",
                (invito_id, locale_id))
    r = cur.fetchone()
    if r is None:
        raise _Rifiuto("non_trovato")          # invito di un altro locale: come inesistente
    if not _permesso(mio, PUO_INVITARE, r[0]):
        raise _Rifiuto("ruolo_insufficiente")
    if r[1] is not None or r[2] is not None:
        raise _Rifiuto("invito_chiuso")
    cur.execute("UPDATE locale_invito SET revocato_il = now(), email_hmac = NULL, email_mascherata = NULL "
                "WHERE id = %s", (invito_id,))
    return {"ok": True}


@bp_persone_locale.route("/v1/locali/<int:locale_id>/inviti/<int:invito_id>/revoca", methods=["POST"])
def revoca_invito(locale_id, invito_id):
    return _scrittura(_revoca_invito, locale_id, invito_id)


def _accetta(cur, uid, d):
    token = d.get("token")
    if not isinstance(token, str) or not _RE_INVITO.fullmatch(token):
        raise _Rifiuto("non_trovato")
    sha = hashlib.sha256(token.encode()).hexdigest()
    cur.execute("SELECT locale_id FROM locale_invito WHERE token_sha256 = %s", (sha,))
    r = cur.fetchone()
    if r is None:
        raise _Rifiuto("non_trovato")
    locale_id = r[0]
    cur.execute("SELECT id FROM locale WHERE id = %s FOR UPDATE", (locale_id,))
    cur.execute("SELECT id, ruolo, email_hmac FROM locale_invito WHERE token_sha256 = %s AND usato_il IS NULL "
                "AND revocato_il IS NULL AND scade_il > now() FOR UPDATE", (sha,))
    inv = cur.fetchone()
    cur.execute("SELECT email FROM utenti WHERE id = %s", (uid,))
    mia = cur.fetchone()
    # scaduto, già usato, revocato o per un'altra email: stessa risposta di un token inesistente,
    # e l'invito NON si consuma (chi l'ha ricevuto davvero può ancora usarlo)
    if inv is None or mia is None or not hmac.compare_digest(inv[2] or "", email_hmac(mia[0])):
        raise _Rifiuto("non_trovato")
    if _mio_ruolo(cur, locale_id, uid) is not None:
        raise _Rifiuto("gia_membro")
    cur.execute("INSERT INTO locale_membro (locale_id, user_id, ruolo, invito_id) VALUES (%s, %s, %s, %s) "
                "RETURNING id", (locale_id, uid, inv[1], inv[0]))
    mid = cur.fetchone()[0]
    cur.execute("UPDATE locale_invito SET usato_il = now(), usato_da = %s, email_hmac = NULL, email_mascherata = NULL "
                "WHERE id = %s", (uid, inv[0]))
    cur.execute("SELECT nome FROM locale WHERE id = %s", (locale_id,))
    return {"locale": {"id": locale_id, "nome": cur.fetchone()[0]}, "ruolo": inv[1], "mio_membro_id": mid}


@bp_persone_locale.route("/v1/locali/inviti/accetta", methods=["POST"])
def accetta_invito():
    """Accetta un invito: token monouso nel corpo (mai nell'indirizzo), valido solo per l'account
    con l'email invitata."""
    return _scrittura(_accetta, limiti_prima=("accetta",))


def _cambia_ruolo(cur, uid, d, locale_id, membro_id):
    mio = _membro_o_404(cur, locale_id, uid, blocca=True)
    if not _permesso(mio, PUO_CAMBIARE_RUOLO):
        raise _Rifiuto("ruolo_insufficiente")
    nuovo = d.get("ruolo")
    if nuovo not in RUOLI:
        raise _Rifiuto("dati_non_validi")
    utente, attuale = _bersaglio(cur, locale_id, membro_id)
    if nuovo == attuale:
        return {"ok": True, "membro_id": membro_id, "ruolo": attuale, "invariato": True}
    if not _resta_un_titolare(cur, locale_id, attuale):
        raise _Rifiuto("ultimo_titolare")
    # periodo chiuso + periodo nuovo: chi aveva quale ruolo e quando resta scritto
    cur.execute("UPDATE locale_membro SET stato = 'ruolo_cambiato', al = now(), chiuso_da = %s WHERE id = %s",
                (uid, membro_id))
    cur.execute("INSERT INTO locale_membro (locale_id, user_id, ruolo) VALUES (%s, %s, %s) RETURNING id",
                (locale_id, utente, nuovo))
    return {"ok": True, "membro_id": cur.fetchone()[0], "ruolo": nuovo}


@bp_persone_locale.route("/v1/locali/<int:locale_id>/membri/<int:membro_id>/ruolo", methods=["POST"])
def cambia_ruolo(locale_id, membro_id):
    """Cambia il ruolo di un membro (solo il titolare). Mai senza almeno un titolare."""
    return _scrittura(_cambia_ruolo, locale_id, membro_id)


def _rimuovi(cur, uid, d, locale_id, membro_id):
    mio = _membro_o_404(cur, locale_id, uid, blocca=True)
    utente, ruolo = _bersaglio(cur, locale_id, membro_id)
    if utente == uid:
        raise _Rifiuto("dati_non_validi")     # per sé stessi c'è «Esci dal locale»
    if not _permesso(mio, PUO_RIMUOVERE, ruolo):
        raise _Rifiuto("ruolo_insufficiente")
    if not _resta_un_titolare(cur, locale_id, ruolo):
        raise _Rifiuto("ultimo_titolare")
    cur.execute("UPDATE locale_membro SET stato = 'rimosso', al = now(), chiuso_da = %s WHERE id = %s",
                (uid, membro_id))
    return {"ok": True}


@bp_persone_locale.route("/v1/locali/<int:locale_id>/membri/<int:membro_id>/rimuovi", methods=["POST"])
def rimuovi_membro(locale_id, membro_id):
    """Toglie un membro (titolare: chiunque; responsabile: solo ruoli base). Mai l'ultimo titolare."""
    return _scrittura(_rimuovi, locale_id, membro_id)


def _esci(cur, uid, d, locale_id):
    mio = _membro_o_404(cur, locale_id, uid, blocca=True)
    if not _resta_un_titolare(cur, locale_id, mio):
        raise _Rifiuto("ultimo_titolare")
    cur.execute("UPDATE locale_membro SET stato = 'uscito', al = now(), chiuso_da = %s "
                "WHERE locale_id = %s AND user_id = %s AND stato = 'attivo'", (uid, locale_id, uid))
    return {"ok": True}


@bp_persone_locale.route("/v1/locali/<int:locale_id>/esci", methods=["POST"])
def esci(locale_id):
    """Esce dal locale. L'ultimo titolare non può uscire."""
    return _scrittura(_esci, locale_id)


# ── pagina ─────────────────────────────────────────────────────────────────────────────

@bp_persone_locale.route("/account/persone", methods=["GET"])
def pagina_persone():
    """Schermata «Persone»: guscio senza dati (i dati arrivano da /v1/locali con la sessione).
    Nessun collegamento pubblico verso questa pagina (UI-2)."""
    r = make_response(render_template("account-persone.html"))
    r.headers["Cache-Control"] = "no-store"
    r.headers["Referrer-Policy"] = "no-referrer"
    r.headers["X-Frame-Options"] = "DENY"
    r.headers["Content-Security-Policy"] = "frame-ancestors 'none'"
    r.headers["X-Robots-Tag"] = "noindex"
    return r
