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
#    (cancellazione_account.py anonimizza le righe di appartenenza, il locale resta);
#  - invariante «almeno un titolare» (revisione interna #873, P1): OGNI operazione che può togliere
#    un titolare (esci, rimuovi, cambia ruolo, chiudi, cancellazione dell'account) prende lo STESSO
#    lucchetto, la riga del locale FOR UPDATE (blocca_locali: più locali sempre in ordine di id), e
#    controlla l'invariante dentro la transazione. Seconda difesa in DB: il trigger di vincolo
#    locale_membro_titolare_tg (sql/haccp_t1_locale.sql) rifiuta il COMMIT con zero titolari;
#  - un invito vale solo finché chi l'ha creato può ancora concederlo (revisione interna #873, P1):
#    all'accettazione si ricontrolla; rimozione, uscita, declassamento e cancellazione dell'account
#    revocano i suoi inviti aperti;
#  - chiavi: HMAC dell'email e CSRF da una chiave PROPRIA (HACCP_LOCALE_CHIAVE), non da ADMIN_SECRET,
#    con rotazione a due chiavi (HACCP_LOCALE_CHIAVE_PRECEDENTE): vedi _chiavi_radice(). Senza la
#    chiave (o corta) tutte le rotte /v1/locali*, GET comprese, rispondono 503;
#  - DECISIONE DEL TITOLARE 28/12 (regola 2, nuova): un titolare NON rimuove né declassa un ALTRO
#    titolare (403 «altro_titolare»), su ogni rotta che cambia ruolo o toglie (_cambia_ruolo,
#    _rimuovi; le altre rotte non toccano l'appartenenza di un altro titolare: _chiudi vale solo per
#    l'unico titolare, regola 1). Può uscire lui o cambiare il PROPRIO ruolo (mai zero titolari), e
#    può promuovere altri a titolare. Le liti fra titolari vanno all'assistenza. Il fondatore
#    (locale.creato_da) non ha privilegi: la regola vale per ogni titolare;
#  - DECISIONE DEL TITOLARE 28/12 (regola 3, decisione (b) della verifica interna #873) — titolare con
#    l'account BLOCCATO (utenti.attivo = FALSE): resta titolare sulla carta (conta per l'invariante
#    «almeno un titolare» e per la chiusura, vedi _chiudi); lui riceve 401 su ogni rotta (SEC-23,
#    auth.blocca_account / sessione); il locale continua a funzionare per gli altri membri, ciascuno
#    nei limiti del suo ruolo; i suoi inviti aperti non si accettano finché è bloccato
#    (_creatore_puo_ancora). Se era l'UNICO titolare, le operazioni da titolare (inviti e revoche di
#    titolare/responsabile, cambi di ruolo, rimozione di titolare/responsabile, chiusura) non le può
#    fare nessuno: per quelle il locale è in sola lettura. Se ci sono altri titolari, nemmeno loro
#    lo tolgono (regola 2). La riassegnazione del titolo è riservata all'assistenza, a mano, fuori da
#    questo modulo: in questa PR NESSUNA rotta admin nuova.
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
#   Regola 2 (decisione del titolare 28/12): il titolare rimuove tutti TRANNE un titolare (per sé c'è
#   «Esci», per gli altri titolari nessuna via); così la pagina non offre il bottone. Il controllo
#   con il messaggio spiegato è in _tocca_altro_titolare (rimuovi e cambia ruolo).
PUO_INVITARE = {"titolare_osa": frozenset(RUOLI), "responsabile_haccp": _RUOLI_BASE}
PUO_RIMUOVERE = {"titolare_osa": frozenset(RUOLI) - {"titolare_osa"}, "responsabile_haccp": _RUOLI_BASE}
PUO_CAMBIARE_RUOLO = frozenset({"titolare_osa"})
VEDE_INVITI = frozenset({"titolare_osa", "responsabile_haccp"})

DURATA_INVITO_GIORNI = 7
PULIZIA_INVITI_BLOCCO = 200     # inviti scaduti cancellati per ogni scrittura (vedi pulisci_inviti_scaduti)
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
    # HACCP T2, PDF/CSV del registro (revisione interna #876, P2-6 e secondo giro): ogni persona ha il
    # suo tetto (10/ora, per account); il tetto del locale (30/ora) conta solo i ruoli SENZA quota
    # riservata, così operatori, verificatori e consulenti insieme non bloccano mai titolare e
    # responsabile HACCP (routes/registri_haccp.QUOTA_RISERVATA_EXPORT)
    "espersona": (10, 3600),  # per account
    "esporta": (30, 3600),    # per locale, solo ruoli senza quota riservata
}

ATTIVA_EMAIL_INVITI = "HACCP_INVITI_EMAIL"   # interruttore: invio vero solo con valore "1" (spento di default)
VAR_CHIAVE = "HACCP_LOCALE_CHIAVE"                    # chiave propria (≥ 32 caratteri) per HMAC email e CSRF
VAR_CHIAVE_PRECEDENTE = "HACCP_LOCALE_CHIAVE_PRECEDENTE"   # solo durante una rotazione
LUNGHEZZA_MINIMA_CHIAVE = 32
VINCOLO_TITOLARE = "locale_almeno_un_titolare"         # nome del vincolo del trigger in DB

_STATI = {"autenticazione_richiesta": 401, "origine_non_ammessa": 403, "csrf_non_valido": 403,
          "ruolo_insufficiente": 403, "dati_non_validi": 400, "non_trovato": 404, "ultimo_titolare": 409,
          "gia_membro": 409, "invito_chiuso": 409, "troppi_tentativi": 429, "servizio_non_disponibile": 503,
          "conferma_mancante": 400, "conflitto": 409, "altri_titolari": 409, "altro_titolare": 403}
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
    "conferma_mancante": {"it": "Per chiudere il locale scrivi il suo nome esatto.",
                          "en": "To close the business, type its exact name.",
                          "es": "Para cerrar el local, escribe su nombre exacto."},
    "conflitto": {"it": "Un'altra modifica allo stesso locale era in corso: niente è stato cambiato. Riprova.",
                  "en": "Another change to the same business was in progress: nothing was changed. Try again.",
                  "es": "Otro cambio en el mismo local estaba en curso: no se ha cambiado nada. Inténtalo de nuevo."},
    "altri_titolari": {"it": "Il locale ha altri titolari: può chiuderlo solo l'unico titolare rimasto. Prima gli altri "
                             "titolari escono dal locale o passano a un altro ruolo; poi potrai chiuderlo.",
                       "en": "The business has other owners: it can be closed only by its only remaining owner. First "
                             "the other owners leave the business or move to another role; then you can close it.",
                       "es": "El local tiene otros titulares: solo puede cerrarlo el único titular que queda. Primero "
                             "los demás titulares salen del local o pasan a otro rol; después podrás cerrarlo."},
    "altro_titolare": {"it": "Un titolare non può togliere o declassare un altro titolare: può uscire o passare il "
                             "proprio ruolo; per le controversie contatta l'assistenza.",
                       "en": "An owner cannot remove or demote another owner: they can leave or hand over their own "
                             "role; for disputes, contact support.",
                       "es": "Un titular no puede quitar ni degradar a otro titular: puede salir o ceder su propio rol; "
                             "para las disputas, contacta con la asistencia."},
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


def registra_codici(stati, testi):
    """HACCP T2 (routes/registri_haccp.py): codici di rifiuto di un altro modulo che usa la stessa
    cornice (_scrittura/_lettura). Un codice già presente con uno stato diverso è un errore."""
    for k, v in stati.items():
        if _STATI.get(k, v) != v or k not in testi or not all(testi[k].get(l) for l in ("it", "en", "es")):
            raise ValueError("codice di rifiuto non valido: %s" % k)
    _STATI.update(stati)
    _TESTI.update({k: testi[k] for k in stati})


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


def _chiavi_radice():
    """[chiave corrente, chiave precedente?] da HACCP_LOCALE_CHIAVE e HACCP_LOCALE_CHIAVE_PRECEDENTE.

    Revisione interna #873 (P2): NON derivata da ADMIN_SECRET, così ruotare la chiave admin non
    chiude in silenzio gli inviti né scollega la cancellazione dell'account dai suoi inviti.
    Ripiego sicuro (documentato): senza HACCP_LOCALE_CHIAVE, o se è più corta di 32 caratteri,
    _ChiaveMancante → le rotte rispondono 503 e non scrivono niente (fail-closed); nessun ripiego
    su ADMIN_SECRET o su una chiave fissa.
    ROTAZIONE: la chiave vecchia va in HACCP_LOCALE_CHIAVE_PRECEDENTE, la nuova in HACCP_LOCALE_CHIAVE.
    Gli inviti nuovi usano la corrente; accettazione, revoca dei doppioni e cancellazione dell'account
    riconoscono l'email con tutte e due, quindi gli inviti aperti restano validi. Dopo la durata
    massima di un invito (7 giorni; CHECK in DB ≤ 30) la precedente si toglie: da quel momento un
    invito ancora aperto fatto con la vecchia chiave non si può più accettare (404 neutro) e la
    pulizia lo cancella alla scadenza. Anche il CSRF vale con le due chiavi (una pagina aperta prima
    della rotazione non si rompe)."""
    corrente = os.environ.get(VAR_CHIAVE) or ""
    if len(corrente) < LUNGHEZZA_MINIMA_CHIAVE:
        raise _ChiaveMancante()
    chiavi = [corrente.encode("utf-8")]
    precedente = os.environ.get(VAR_CHIAVE_PRECEDENTE) or ""
    if len(precedente) >= LUNGHEZZA_MINIMA_CHIAVE and precedente != corrente:
        chiavi.append(precedente.encode("utf-8"))
    return chiavi


def _chiavi(etichetta):
    """Sottochiavi per un uso (etichetta separata per CSRF ed email), corrente per prima."""
    return [hmac.new(k, etichetta, hashlib.sha256).digest() for k in _chiavi_radice()]


def _csrf_con(chiave, uid, sessione):
    dati = "%d|%s" % (int(uid), hashlib.sha256(sessione.encode("utf-8")).hexdigest())
    return hmac.new(chiave, dati.encode("utf-8"), hashlib.sha256).hexdigest()


def csrf_per(uid, sessione):
    """Token CSRF legato ad account e sessione (64 cifre esadecimali), con la chiave corrente."""
    return _csrf_con(_chiavi(b"matter-locale-csrf-v2")[0], uid, sessione)


def csrf_valido(uid, sessione, ricevuto):
    """True se `ricevuto` è il CSRF di questo account e sessione con una delle chiavi configurate."""
    r = str(ricevuto or "").encode()
    esiti = [hmac.compare_digest(r, _csrf_con(k, uid, sessione).encode()) for k in _chiavi(b"matter-locale-csrf-v2")]
    return any(esiti)


def _email_hmac_con(chiave, email):
    return hmac.new(chiave, _norm_email(email).encode("utf-8"), hashlib.sha256).hexdigest()


def email_hmac(email):
    """HMAC dell'email con la chiave corrente (si scrive negli inviti nuovi)."""
    return _email_hmac_con(_chiavi(b"matter-locale-email-v2")[0], email)


def email_hmac_tutte(email):
    """HMAC dell'email con ogni chiave configurata (corrente e, in rotazione, precedente)."""
    return [_email_hmac_con(k, email) for k in _chiavi(b"matter-locale-email-v2")]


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


def _unico_titolare(cur, locale_id, uid):
    """True se `uid` è l'UNICO titolare attivo del locale (appartenenze attive, account bloccati
    compresi). Va chiamata col lucchetto del locale già preso."""
    cur.execute("SELECT count(*) FILTER (WHERE user_id <> %s), count(*) FILTER (WHERE user_id = %s) "
                "FROM locale_membro WHERE locale_id = %s AND stato = 'attivo' AND ruolo = 'titolare_osa'",
                (int(uid), int(uid), int(locale_id)))
    altri, io = cur.fetchone()
    return io == 1 and altri == 0


def _tocca_altro_titolare(uid, utente_bersaglio, ruolo_bersaglio):
    """Regola 2, DECISIONE DEL TITOLARE 28/12: True se il bersaglio è un titolare attivo DIVERSO da
    chi agisce → la rotta risponde 403 «altro_titolare» (un titolare non rimuove né declassa un altro
    titolare; può uscire o cambiare il proprio ruolo; liti all'assistenza). Vale per ogni titolare,
    fondatore compreso, e anche se il bersaglio ha l'account bloccato (regola 3). Il bersaglio va
    letto con _bersaglio (riga bloccata, lucchetto del locale già preso)."""
    return ruolo_bersaglio == "titolare_osa" and int(utente_bersaglio) != int(uid)


def blocca_locali(cur, ids):
    """IL lucchetto dell'invariante «almeno un titolare»: righe dei locali FOR UPDATE, sempre in
    ordine di id (chi ne blocca più di uno, come la cancellazione dell'account, non va in stallo con
    chi ne blocca uno). Restituisce gli id bloccati (quelli che esistono)."""
    ids = sorted({int(i) for i in ids})
    if not ids:
        return []
    cur.execute("SELECT id FROM locale WHERE id = ANY(%s) ORDER BY id FOR UPDATE", (ids,))
    return [r[0] for r in cur.fetchall()]


def revoca_inviti_di(cur, locale_id, user_id, ruolo_rimasto=None):
    """Revoca gli inviti APERTI creati da `user_id` nel locale che con `ruolo_rimasto` non potrebbe
    più concedere (None = tutti: rimosso, uscito, locale chiuso). Va chiamata col lucchetto del
    locale. L'email si svuota come in ogni revoca."""
    ammessi = sorted(PUO_INVITARE.get(ruolo_rimasto, ()))
    cur.execute("UPDATE locale_invito SET revocato_il = now(), email_hmac = NULL, email_mascherata = NULL "
                "WHERE locale_id = %s AND creato_da = %s AND usato_il IS NULL AND revocato_il IS NULL "
                "AND NOT (ruolo = ANY(%s::text[]))", (int(locale_id), int(user_id), ammessi))
    return cur.rowcount


def pulisci_inviti_scaduti(cur, limite=PULIZIA_INVITI_BLOCCO):
    """Cancella gli inviti mai usati e già scaduti (con il loro HMAC dell'email e la forma
    mascherata), a blocchi, saltando quelli che un'altra transazione sta toccando. Gli inviti usati
    restano (li cita locale_membro.invito_id) ma hanno già l'email svuotata.
    Si esegue a ogni POST delle rotte Persone (dentro la transazione, DOPO il corpo e prima del
    COMMIT, anche quando il corpo rifiuta: verifica interna #873, P3-a), nella
    cancellazione di un account e con `flask pulisci-inviti-locale` (a mano o da un job: oggi
    NESSUN cron lo lancia). Le GET non scrivono (SEC-5): fra la scadenza e la prima scrittura
    l'invito scaduto resta, e la pagina lo mostra come «scaduto»."""
    cur.execute("DELETE FROM locale_invito WHERE id IN (SELECT id FROM locale_invito WHERE usato_il IS NULL "
                "AND scade_il <= now() ORDER BY id LIMIT %s FOR UPDATE SKIP LOCKED)", (int(limite),))
    return cur.rowcount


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
            "cambia_ruolo": ruolo in PUO_CAMBIARE_RUOLO, "vede_inviti": ruolo in VEDE_INVITI,
            "chiude": ruolo == "titolare_osa"}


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

_SQLSTATE_RIPROVA = ("40P01", "40001")   # stallo rilevato, serializzazione: transazione annullata per intero
_SQLSTATE_ATTESA = "55P03"                # lock_timeout (5 s): niente riprova, 409 pulito


def _scrittura(corpo_fn, *args, limiti_prima=()):
    """Cornice unica dei POST: sessione → stesso sito + JSON → CSRF → transazione con
    blocca_account come prima istruzione → limiti → corpo → pulizia degli inviti scaduti → COMMIT.
    I limiti (azione + limiti_prima) restano consumati anche se il corpo rifiuta (punto di
    salvataggio): i tentativi falliti contano.

    Verifica interna #873 (P3-a, stallo): se Postgres annulla la transazione per uno stallo (40P01) o
    per serializzazione (40001), si riprova UNA volta da capo (la transazione è stata annullata per
    intero, limiti compresi: nessun doppio effetto); al secondo fallimento, come per un lock_timeout
    (55P03), risposta 409 «conflitto», niente scritto. Mai un 500 per la concorrenza."""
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
        csrf_ok = csrf_valido(uid, sessione, request.headers.get("X-CSRF-Token"))
    except _ChiaveMancante:
        return _errore("servizio_non_disponibile")
    if not csrf_ok:
        return _errore("csrf_non_valido")
    for tentativo in (1, 2):
        try:
            esito = _transazione_di_scrittura(corpo_fn, uid, d, args, limiti_prima)
        except Exception as e:
            codice = getattr(e, "pgcode", None)
            if codice in _SQLSTATE_RIPROVA or codice == _SQLSTATE_ATTESA:
                if codice in _SQLSTATE_RIPROVA and tentativo == 1:
                    _log.warning("persone_locale: transazione annullata (SQLSTATE %s), riprovo una volta", codice)
                    continue
                _log.warning("persone_locale: conflitto (SQLSTATE %s, tentativo %d): 409, niente scritto",
                             codice, tentativo)
                return _errore("conflitto")
            if _tabelle_mancanti(e):
                _log.error("persone_locale: tabelle HACCP mancanti (sql/haccp_t1_locale.sql o "
                           "sql/haccp_t2_registri.sql non eseguito)")
                return _errore("servizio_non_disponibile")
            if e_vincolo_titolare(e):
                # seconda difesa: il trigger in DB ha rifiutato il COMMIT (una via che ha saltato il
                # controllo applicativo). Tutto annullato, anche i contatori.
                _log.error("persone_locale: COMMIT rifiutato dal vincolo %s", VINCOLO_TITOLARE)
                return _errore("ultimo_titolare")
            return _interno(e)
        if not isinstance(esito, tuple):
            return esito                                        # rifiuto già pronto (401, 4xx del corpo, 429)
        esito, stato, dopo = esito
        if dopo:
            esito.update(dopo())
        return _ok(esito, stato)


def _transazione_di_scrittura(corpo_fn, uid, d, args, limiti_prima):
    """Una transazione intera. Restituisce una risposta di rifiuto oppure (esito, stato, dopo).
    Le eccezioni di Postgres risalgono a _scrittura (riprova, 409, 503 o 500)."""
    import auth
    with _db.connessione() as conn:
        cur = conn.cursor()
        try:
            if not auth.blocca_account(cur, uid):              # prima istruzione (SEC-23, corsa con la cancellazione)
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
            pulisci_inviti_scaduti(cur)                         # DATI: anche dopo un rifiuto
            conn.commit()                                       # restano il consumo dei limiti e la pulizia
            return _errore(r.codice, r.attesa)
        # DATI: niente HMAC di inviti scaduti. DOPO il corpo (verifica interna #873, P3-a): il corpo
        # ha già preso il lucchetto del locale e fatto le sue scritture, quindi questa transazione
        # non aspetta più nessuno mentre tiene le righe cancellate (SKIP LOCKED: non aspetta
        # nemmeno qui). Prima, la pulizia PRIMA del corpo cancellava un invito che un'altra
        # transazione, già titolare del lucchetto del locale, stava per revocare → stallo.
        pulisci_inviti_scaduti(cur)
        stato = esito.pop("_stato", 200)
        dopo = esito.pop("_dopo", None)
        conn.commit()
    return esito, stato, dopo


def e_vincolo_titolare(e):
    """True se l'eccezione di Postgres viene dal trigger di vincolo «almeno un titolare»."""
    diag = getattr(e, "diag", None)
    return getattr(diag, "constraint_name", None) == VINCOLO_TITOLARE


def _lettura(corpo_fn, *args):
    """Cornice unica dei GET: solo sessione e SELECT, nessuna scrittura (SEC-5).

    Senza chiave propria valida → 503 anche qui (verifica interna #873, nota): il servizio Persone è
    acceso o spento per intero (fail-closed, SEC-3). Prima il dettaglio rispondeva 200 e l'elenco
    503 (gli serve la chiave per il CSRF): una pagina a metà, e la PR diceva «503 su tutte le rotte»."""
    uid, sessione = _sessione()
    if not uid:
        return _errore("autenticazione_richiesta")
    from config import DATABASE_URL
    if not DATABASE_URL:
        return _errore("servizio_non_disponibile")
    try:
        _chiavi_radice()
    except _ChiaveMancante:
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
            _log.error("persone_locale: tabelle HACCP mancanti (sql/haccp_t1_locale.sql o sql/haccp_t2_registri.sql "
                       "non eseguito)")
            return _errore("servizio_non_disponibile")
        return _interno(e)
    if hasattr(esito, "status_code"):        # HACCP T2: file già pronto (PDF/CSV del registro)
        return _no_store(esito)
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
    # un solo invito aperto per persona e locale: i precedenti si revocano (anche quelli fatti con la
    # chiave precedente, durante una rotazione)
    cur.execute("UPDATE locale_invito SET revocato_il = now(), email_hmac = NULL, email_mascherata = NULL "
                "WHERE locale_id = %s AND email_hmac = ANY(%s) AND usato_il IS NULL AND revocato_il IS NULL",
                (locale_id, email_hmac_tutte(email)))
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
    # lucchetto del locale (lo stesso di rimuovi/esci/cambia ruolo/cancellazione): l'appartenenza di
    # chi ha creato l'invito non può cambiare fra il controllo e l'ingresso
    cur.execute("SELECT id FROM locale WHERE id = %s AND chiuso_il IS NULL FOR UPDATE", (locale_id,))
    if cur.fetchone() is None:
        raise _Rifiuto("non_trovato")
    cur.execute("SELECT id, ruolo, email_hmac, creato_da FROM locale_invito WHERE token_sha256 = %s "
                "AND usato_il IS NULL AND revocato_il IS NULL AND scade_il > now() FOR UPDATE", (sha,))
    inv = cur.fetchone()
    cur.execute("SELECT email FROM utenti WHERE id = %s", (uid,))
    mia = cur.fetchone()
    # scaduto, già usato, revocato o per un'altra email: stessa risposta di un token inesistente,
    # e l'invito NON si consuma (chi l'ha ricevuto davvero può ancora usarlo)
    if inv is None or mia is None or not any(hmac.compare_digest(inv[2] or "", h) for h in email_hmac_tutte(mia[0])):
        raise _Rifiuto("non_trovato")
    # revisione interna #873 (P1, «autorizzazione verificata solo alla creazione»): l'invito vale
    # solo se chi l'ha creato è ANCORA membro attivo, con l'account attivo e con un ruolo che può
    # concedere quel ruolo. Altrimenti è nullo: 404 neutro, uguale a un token inesistente.
    if not _creatore_puo_ancora(cur, locale_id, inv[3], inv[1]):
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


def _creatore_puo_ancora(cur, locale_id, creato_da, ruolo_invito):
    """True se `creato_da` è oggi membro attivo del locale (account attivo) e il suo ruolo può
    concedere `ruolo_invito` (PUO_INVITARE). Va chiamata col lucchetto del locale."""
    if creato_da is None:
        return False                       # account del creatore cancellato
    cur.execute("SELECT m.ruolo FROM locale_membro m JOIN utenti u ON u.id = m.user_id AND u.attivo = TRUE "
                "WHERE m.locale_id = %s AND m.user_id = %s AND m.stato = 'attivo'", (int(locale_id), int(creato_da)))
    r = cur.fetchone()
    return r is not None and _permesso(r[0], PUO_INVITARE, ruolo_invito)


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
    if _tocca_altro_titolare(uid, utente, attuale):
        raise _Rifiuto("altro_titolare")              # regola 2: declassare SÉ stessi sì, un altro titolare no
    if not _resta_un_titolare(cur, locale_id, attuale):
        raise _Rifiuto("ultimo_titolare")
    # periodo chiuso + periodo nuovo: chi aveva quale ruolo e quando resta scritto
    cur.execute("UPDATE locale_membro SET stato = 'ruolo_cambiato', al = now(), chiuso_da = %s WHERE id = %s",
                (uid, membro_id))
    cur.execute("INSERT INTO locale_membro (locale_id, user_id, ruolo) VALUES (%s, %s, %s) RETURNING id",
                (locale_id, utente, nuovo))
    nuovo_id = cur.fetchone()[0]
    revoca_inviti_di(cur, locale_id, utente, nuovo)    # declassato: via gli inviti che non può più concedere
    return {"ok": True, "membro_id": nuovo_id, "ruolo": nuovo}


@bp_persone_locale.route("/v1/locali/<int:locale_id>/membri/<int:membro_id>/ruolo", methods=["POST"])
def cambia_ruolo(locale_id, membro_id):
    """Cambia il ruolo di un membro (solo il titolare). Mai senza almeno un titolare. Un altro
    titolare non si declassa (regola 2, decisione del titolare 28/12); sé stessi sì, promuovere sì."""
    return _scrittura(_cambia_ruolo, locale_id, membro_id)


def _rimuovi(cur, uid, d, locale_id, membro_id):
    mio = _membro_o_404(cur, locale_id, uid, blocca=True)
    utente, ruolo = _bersaglio(cur, locale_id, membro_id)
    if utente == uid:
        raise _Rifiuto("dati_non_validi")     # per sé stessi c'è «Esci dal locale»
    if mio == "titolare_osa" and _tocca_altro_titolare(uid, utente, ruolo):
        raise _Rifiuto("altro_titolare")      # regola 2 (il responsabile riceve «ruolo_insufficiente» qui sotto)
    if not _permesso(mio, PUO_RIMUOVERE, ruolo):
        raise _Rifiuto("ruolo_insufficiente")
    if not _resta_un_titolare(cur, locale_id, ruolo):
        raise _Rifiuto("ultimo_titolare")
    cur.execute("UPDATE locale_membro SET stato = 'rimosso', al = now(), chiuso_da = %s WHERE id = %s",
                (uid, membro_id))
    revoca_inviti_di(cur, locale_id, utente)          # rimosso: via tutti i suoi inviti aperti
    return {"ok": True}


@bp_persone_locale.route("/v1/locali/<int:locale_id>/membri/<int:membro_id>/rimuovi", methods=["POST"])
def rimuovi_membro(locale_id, membro_id):
    """Toglie un membro (titolare: chiunque tranne un altro titolare, regola 2; responsabile: solo
    ruoli base). Mai l'ultimo titolare."""
    return _scrittura(_rimuovi, locale_id, membro_id)


def _esci(cur, uid, d, locale_id):
    mio = _membro_o_404(cur, locale_id, uid, blocca=True)
    if not _resta_un_titolare(cur, locale_id, mio):
        raise _Rifiuto("ultimo_titolare")
    cur.execute("UPDATE locale_membro SET stato = 'uscito', al = now(), chiuso_da = %s "
                "WHERE locale_id = %s AND user_id = %s AND stato = 'attivo'", (uid, locale_id, uid))
    revoca_inviti_di(cur, locale_id, uid)             # uscito: via tutti i suoi inviti aperti
    return {"ok": True}


@bp_persone_locale.route("/v1/locali/<int:locale_id>/esci", methods=["POST"])
def esci(locale_id):
    """Esce dal locale. L'ultimo titolare non può uscire."""
    return _scrittura(_esci, locale_id)


def _chiudi(cur, uid, d, locale_id):
    """DECISIONE DEL TITOLARE 28/12 (decisione M8-bis, raccomandazione della revisione interna #873):
    il titolare chiude il locale. È l'altra via, oltre a nominare un altro titolare, per poter poi
    cancellare il proprio account (l'unico titolare non può cancellarlo, cancellazione_account.py).
    Il locale NON si cancella (M8: la riga e il suo storico restano): chiuso_il/chiuso_da, tutte le
    appartenenze attive chiuse con stato 'locale_chiuso', inviti aperti revocati. Da quel momento
    nessuno ne è membro (404 per tutti) e non si riapre (in T1 non c'è una via per riaprirlo).
    Conferma: il nome esatto del locale nel corpo (conferma_nome).

    DECISIONE DEL TITOLARE 28/12 (regola 1, decisione (a) della verifica interna #873): chiude SOLO
    l'unico titolare attivo rimasto. Con più titolari → 409 «altri_titolari»: prima gli altri escono
    o passano a un altro ruolo (da sé: regola 2, nessun titolare toglie un altro). Contano le
    appartenenze attive, anche di un titolare con l'account bloccato (regola 3: resta titolare
    sulla carta), quindi in quel caso la chiusura passa dall'assistenza. Così un cotitolare appena
    entrato non chiude per sempre il locale: né con un gesto solo (regola 1) né togliendo prima gli
    altri titolari (regola 2)."""
    mio = _membro_o_404(cur, locale_id, uid, blocca=True)
    if mio != "titolare_osa":
        raise _Rifiuto("ruolo_insufficiente")
    cur.execute("SELECT nome FROM locale WHERE id = %s AND chiuso_il IS NULL", (int(locale_id),))
    r = cur.fetchone()
    if r is None:
        raise _Rifiuto("non_trovato")
    if not _unico_titolare(cur, locale_id, uid):
        raise _Rifiuto("altri_titolari")
    conferma = d.get("conferma_nome")
    if not isinstance(conferma, str) or conferma.strip() != r[0]:
        raise _Rifiuto("conferma_mancante")
    cur.execute("UPDATE locale SET chiuso_il = now(), chiuso_da = %s WHERE id = %s", (uid, int(locale_id)))
    cur.execute("UPDATE locale_membro SET stato = 'locale_chiuso', al = now(), chiuso_da = %s "
                "WHERE locale_id = %s AND stato = 'attivo'", (uid, int(locale_id)))
    cur.execute("UPDATE locale_invito SET revocato_il = now(), email_hmac = NULL, email_mascherata = NULL "
                "WHERE locale_id = %s AND usato_il IS NULL AND revocato_il IS NULL", (int(locale_id),))
    return {"ok": True}


@bp_persone_locale.route("/v1/locali/<int:locale_id>/chiudi", methods=["POST"])
def chiudi_locale(locale_id):
    """Chiude il locale (solo l'unico titolare, con il nome esatto come conferma). Decisione del titolare 28/12."""
    return _scrittura(_chiudi, locale_id)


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
