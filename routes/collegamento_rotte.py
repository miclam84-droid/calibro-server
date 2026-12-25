# ============================================================
# routes/collegamento_rotte.py — D0 M2: consenso, scambio, rinnovo, revoca.
#
# Fonte: D0 v2 §2.1, §2.2, §2.6, §2.7, §5 e §10 (M2), approvata «per le PR» dal revisore il
# 25/12; addendum D0-v2-ADDENDUM-SEI-CORREZIONI, punti assegnati a M2: 1 (rotta di rinnovo con
# la matrice a–f), 4 (segreto client, lato Matter), 6 (revoca contro rinnovo nella stessa
# transazione). Si appoggia a collegamento.py (M1, PR #855): schema, token, matrice, lucchetti,
# registro e limiti. Valori senza fonte, PROVVISORI (D0 v2 §7): richiesta valida 15 minuti,
# precedente del segreto al massimo 7 giorni.
#
# Rotte:
#   da server a server (Cifra), segreto client nel CORPO della POST, mai nell'indirizzo:
#     POST /v1/collegamento/avvia     apre la richiesta (sfida PKCE S256)
#     POST /v1/collegamento/scambia   richiesta confermata + code_verifier → token (una volta)
#   col token del collegamento (SOLO «Authorization: Bearer mtc1_…»):
#     POST /v1/collegamento/rinnova   matrice a–f dell'addendum 1
#     POST /v1/collegamento/revoca    204; vale anche col token in grazia
#   con la sessione Matter (Authorization: Bearer <sessione>), dal browser:
#     GET  /collega                   pagina di consenso (nessun dato nell'HTML)
#     POST /v1/collegamento/richiesta testo del consenso, versione, impronta e CSRF
#     POST /v1/collegamento/conferma  il «sì» (CSRF, stesso sito, JSON), in una transazione
#     GET  /v1/account/collegamenti                elenco e registro del titolare
#     POST /v1/account/collegamenti/scollega       «Scollega» (404 se non è suo)
#     POST /v1/account/collegamenti/revoca-tutti   «Revoca tutti i collegamenti esterni» (D0-6)
#     POST /v1/account/avviso-reset/visto          avviso dopo il reset visto (riserve di M2)
#     GET  /account/collegamenti, GET /account/sicurezza   le due pagine
# Limiti di avvia e scambia, tre livelli (revisore 25/12): IP largo prima di tutto; per attività
# Cifra e globale di emergenza solo dopo il segreto client (collegamento.py, valori provvisori).
# Niente decoratore sulle rotte di lettura esistenti e niente filtro WSGI: sono M3.
# Ogni errore ha un testo generico (mai str(e)); nei log solo il tipo dell'eccezione.
# ============================================================
import base64
import datetime
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from urllib.parse import urlparse

from flask import Blueprint, jsonify, make_response, render_template, request

import collegamento as C
import db as _db

bp_collegamento = Blueprint("collegamento", __name__)

NOME_SERVIZIO = "Cifra"                # dalla configurazione di Matter, mai dalla richiesta (§2.2)
VERSIONE_TESTO_CORRENTE = "consenso-d0-v1"
DURATA_RICHIESTA_MINUTI = 15           # provvisorio (D0 v2 §7)
MAX_GIORNI_PRECEDENTE = 7              # addendum 4: il segreto precedente vale al massimo 7 giorni
LUNGHEZZA_MINIMA_SEGRETO = 32
LINGUE = ("it", "en", "es")

_RE_ID_CIFRA = re.compile(r"[A-Za-z0-9_.:-]{1,100}")
_RE_RICHIESTA = re.compile(r"[A-Za-z0-9_-]{43}")
_RE_SFIDA = re.compile(r"[A-Za-z0-9_-]{43}")
_RE_VERIFIER = re.compile(r"[A-Za-z0-9._~-]{43,128}")      # RFC 7636 §4.1
_RE_CONTROLLO = re.compile(r"[\x00-\x1f\x7f]")

# ── Risposte: codice fisso, testo generico in it/en/es, no-store ─────────────────────────
_STATI = dict(C._STATO)
_STATI.update({
    "dati_non_validi": 400, "richiesta_non_valida": 400, "ambito_sconosciuto": 400,
    "ambito_non_concedibile": 400, "segreto_non_valido": 401, "verifica_non_valida": 401,
    "origine_non_ammessa": 403, "csrf_non_valido": 403, "non_trovato": 404,
    "gia_rinnovato": 409, "consenso_cambiato": 409,
    # avvia e scambia (revisore 25/12 su #857): «troppe_richieste» = limite IP (prima del segreto);
    # questi due solo dopo il segreto client, quindi detti solo a Cifra autenticata
    "troppe_richieste_attivita": 429, "troppe_richieste_globale": 429,
})
_CODICE_LIVELLO = {"attivita": "troppe_richieste_attivita", "globale": "troppe_richieste_globale"}
_TESTI = {
    "it": {400: "Richiesta non valida o scaduta.", 401: "Autenticazione non valida.",
           403: "Operazione non consentita.", 404: "Non trovato.",
           409: "La situazione è cambiata nel frattempo: ricarica e riprova.",
           429: "Troppe richieste in poco tempo. Riprova più tardi.",
           503: "Servizio momentaneamente non disponibile. Riprova tra poco."},
    "en": {400: "Invalid or expired request.", 401: "Invalid authentication.",
           403: "Operation not allowed.", 404: "Not found.",
           409: "Something changed in the meantime: reload and try again.",
           429: "Too many requests. Try again later.",
           503: "Service temporarily unavailable. Try again shortly."},
    "es": {400: "Petición no válida o caducada.", 401: "Autenticación no válida.",
           403: "Operación no permitida.", 404: "No encontrado.",
           409: "Algo cambió mientras tanto: recarga e inténtalo de nuevo.",
           429: "Demasiadas peticiones. Inténtalo más tarde.",
           503: "Servicio no disponible por el momento. Inténtalo en breve."},
}


def _lingua(d=None):
    v = (d or {}).get("lingua") if isinstance(d, dict) else None
    if not isinstance(v, str) or v not in LINGUE:
        v = (request.headers.get("Accept-Language") or "")[:2].lower()
    return v if v in LINGUE else "it"


def _no_store(r):
    r.headers["Cache-Control"] = "no-store"
    r.headers["Pragma"] = "no-cache"
    return r


def _errore(codice, d=None, attesa=None):
    stato = _STATI[codice]
    r = jsonify({"errore": _TESTI[_lingua(d)][stato], "codice": codice})
    r.status_code = stato
    if attesa:
        r.headers["Retry-After"] = str(int(attesa))
    elif stato == 503:
        r.headers["Retry-After"] = "30"
    return _no_store(r)


def _ok(dati, stato=200):
    r = jsonify(dati)
    r.status_code = stato
    return _no_store(r)


def _json():
    d = request.get_json(silent=True)
    return d if isinstance(d, dict) else None


def _testo_pulito(v, massimo, obbligatorio=True):
    if v is None and not obbligatorio:
        return None
    if not isinstance(v, str):
        return False
    v = v.strip()
    if not v:
        return None if not obbligatorio else False
    if len(v) > massimo or _RE_CONTROLLO.search(v):
        return False
    return v


# ── Segreto client (addendum 4) ──────────────────────────────────────────────────────────
# Solo da variabili d'ambiente: MATTER_CIFRA_SEGRETO, più _PRECEDENTE e _PRECEDENTE_FINO_AL
# durante la rotazione. Mai in repository, database, log, risposte o errori.

def _fino_al_precedente():
    """Istante (UTC) fino a cui vale il precedente, oppure None (assente, illeggibile o oltre
    MAX_GIORNI_PRECEDENTE da adesso: fail-closed)."""
    grezzo = (os.environ.get("MATTER_CIFRA_SEGRETO_PRECEDENTE_FINO_AL") or "").strip()
    if not grezzo:
        return None
    try:
        t = datetime.datetime.fromisoformat(grezzo.replace("Z", "+00:00"))
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=datetime.timezone.utc)
    adesso = datetime.datetime.now(datetime.timezone.utc)
    if t <= adesso or t > adesso + datetime.timedelta(days=MAX_GIORNI_PRECEDENTE):
        return None
    return t


def segreto_client_ok(valore):
    """True se `valore` è il segreto corrente o il precedente ancora ammesso. Confronto a tempo
    costante (hmac.compare_digest) SEMPRE contro tutte e due le versioni, anche se una manca o è
    scaduta: il tempo non rivela quale combacia. Segreto non configurato (o più corto di
    LUNGHEZZA_MINIMA_SEGRETO) = nessun segreto valido."""
    v = (valore if isinstance(valore, str) else "").encode("utf-8")
    corrente = os.environ.get("MATTER_CIFRA_SEGRETO") or ""
    precedente = os.environ.get("MATTER_CIFRA_SEGRETO_PRECEDENTE") or ""
    finto = secrets.token_hex(32)
    ok_c = hmac.compare_digest(v, (corrente or finto).encode("utf-8"))
    ok_p = hmac.compare_digest(v, (precedente or finto).encode("utf-8"))
    c_ok = len(corrente) >= LUNGHEZZA_MINIMA_SEGRETO
    p_ok = len(precedente) >= LUNGHEZZA_MINIMA_SEGRETO and _fino_al_precedente() is not None
    return bool(v) and ((ok_c and c_ok) or (ok_p and p_ok))


def sfida_s256(verifier):
    """code_challenge = BASE64URL(SHA256(code_verifier)) senza «=» (RFC 7636 §4.2)."""
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode()


# ── Sessione Matter e CSRF ───────────────────────────────────────────────────────────────

def _sessione():
    """(user_id, token di sessione) dalla SOLA intestazione Authorization: Bearer <sessione>.
    Un token mtc1_ non è una sessione."""
    from auth import _utente_da_token
    m = re.fullmatch(r"[Bb]earer[ \t]+(\S+)", (request.headers.get("Authorization") or "").strip())
    if not m or m.group(1).startswith(C.PREFISSO_TOKEN):
        return None, None
    uid = _utente_da_token(m.group(1))
    return (int(uid), m.group(1)) if uid else (None, None)


def _stesso_sito():
    """Come la #835: se il browser manda Origin, deve essere questo sito."""
    origine = request.headers.get("Origin")
    if not origine:
        return True
    try:
        return urlparse(origine).netloc == request.host
    except Exception:
        return False


def _csrf(rid_sha, uid, sessione):
    """Token CSRF legato a richiesta, account e sessione. Chiave derivata da ADMIN_SECRET con
    un'etichetta propria (come collegamento.ip_hmac). Senza ADMIN_SECRET: ChiaveMancante."""
    segreto = os.environ.get("ADMIN_SECRET") or ""
    if not segreto:
        raise C.ChiaveMancante()
    k = hmac.new(segreto.encode("utf-8"), b"matter-collegamento-csrf-v1", hashlib.sha256).digest()
    dati = "%s|%d|%s" % (rid_sha, int(uid), C.sha256_hex(sessione))
    return hmac.new(k, dati.encode("utf-8"), hashlib.sha256).hexdigest()


# ── Testo del consenso, versionato (D0-1, D0-2) ──────────────────────────────────────────
# La pagina mostra ESATTAMENTE questi testi (textContent, mai HTML). L'impronta è lo sha256
# della loro forma canonica: la conferma rimanda versione e impronta; se nel frattempo è
# cambiato qualcosa (versione, ambiti, elenco delle attività già collegate) → 409.
TESTI_CONSENSO = {"consenso-d0-v1": {
    "it": {
        "titolo": "Collegare Cifra al tuo account Matter?",
        "servizio": "Servizio", "attivita": "Attività", "conto": "Account Cifra",
        "referente": "referente", "account_matter": "Account Matter che autorizza",
        "account_matter_valore": "l'account con cui hai fatto l'accesso",
        "permessi_titolo": "Cosa potrà fare Cifra",
        "permessi": {"sicurezza:leggi": "leggere i profili di sicurezza calcolati da Matter",
                     "ricette:leggi": "leggere le tue ricette e i loro profili"},
        "conseguenze_titolo": "Cosa vuol dire",
        "conseguenze": ["Cifra legge finché non scolleghi.",
                        "Dentro Cifra, chi vede cosa lo decide Cifra.",
                        "Ogni accesso viene registrato e lo puoi vedere.",
                        "Scolleghi quando vuoi da Account → Collegamenti."],
        "avviso": ("In questa versione Matter non separa i dati per sede: tutte le attività collegate "
                   "a questo account Matter vedono le stesse ricette."),
        "gia_titolo": "Attività già collegate a questo account",
        "gia_nessuna": "Nessuna.",
        "domanda": "Confermi il collegamento?", "si": "Sì, collega", "no": "No",
    },
    "en": {
        "titolo": "Connect Cifra to your Matter account?",
        "servizio": "Service", "attivita": "Business", "conto": "Cifra account",
        "referente": "contact", "account_matter": "Matter account giving permission",
        "account_matter_valore": "the account you are signed in with",
        "permessi_titolo": "What Cifra will be able to do",
        "permessi": {"sicurezza:leggi": "read the safety profiles calculated by Matter",
                     "ricette:leggi": "read your recipes and their profiles"},
        "conseguenze_titolo": "What this means",
        "conseguenze": ["Cifra reads until you disconnect.",
                        "Inside Cifra, Cifra decides who sees what.",
                        "Every access is recorded and you can see it.",
                        "Disconnect whenever you want from Account → Connections."],
        "avviso": ("In this version Matter does not separate data by location: all the businesses "
                   "connected to this Matter account see the same recipes."),
        "gia_titolo": "Businesses already connected to this account",
        "gia_nessuna": "None.",
        "domanda": "Do you confirm the connection?", "si": "Yes, connect", "no": "No",
    },
    "es": {
        "titolo": "¿Conectar Cifra a tu cuenta de Matter?",
        "servizio": "Servicio", "attivita": "Negocio", "conto": "Cuenta de Cifra",
        "referente": "contacto", "account_matter": "Cuenta de Matter que autoriza",
        "account_matter_valore": "la cuenta con la que has iniciado sesión",
        "permessi_titolo": "Qué podrá hacer Cifra",
        "permessi": {"sicurezza:leggi": "leer los perfiles de seguridad calculados por Matter",
                     "ricette:leggi": "leer tus recetas y sus perfiles"},
        "conseguenze_titolo": "Qué significa",
        "conseguenze": ["Cifra lee hasta que desconectes.",
                        "Dentro de Cifra, quién ve qué lo decide Cifra.",
                        "Cada acceso queda registrado y puedes verlo.",
                        "Desconecta cuando quieras desde Cuenta → Conexiones."],
        "avviso": ("En esta versión Matter no separa los datos por local: todos los negocios "
                   "conectados a esta cuenta de Matter ven las mismas recetas."),
        "gia_titolo": "Negocios ya conectados a esta cuenta",
        "gia_nessuna": "Ninguno.",
        "domanda": "¿Confirmas la conexión?", "si": "Sí, conectar", "no": "No",
    },
}}


def testo_consenso(versione, lingua, richiesta, gia_collegate):
    """(testo da mostrare, impronta sha256). `richiesta`: dict con etichette e ambiti.
    `gia_collegate`: [(etichetta_attivita, etichetta_conto)] dei collegamenti attivi."""
    t = TESTI_CONSENSO[versione][lingua]
    conto = richiesta["etichetta_conto"]
    if richiesta.get("etichetta_referente"):
        conto = "%s (%s: %s)" % (conto, t["referente"], richiesta["etichetta_referente"])
    testo = {
        "titolo": t["titolo"],
        "righe": [[t["servizio"], NOME_SERVIZIO], [t["attivita"], richiesta["etichetta_attivita"]],
                  [t["conto"], conto], [t["account_matter"], t["account_matter_valore"]]],
        "permessi_titolo": t["permessi_titolo"],
        "permessi": [t["permessi"][a] for a in sorted(richiesta["ambiti"])],
        "conseguenze_titolo": t["conseguenze_titolo"],
        "conseguenze": list(t["conseguenze"]),
        "avviso": t["avviso"],
        "gia_titolo": t["gia_titolo"],
        "gia_collegate": ["%s — %s" % (a, c) for a, c in gia_collegate] or [t["gia_nessuna"]],
        "domanda": t["domanda"], "si": t["si"], "no": t["no"],
    }
    canonico = json.dumps([versione, lingua, richiesta["versione_ambiti"], testo],
                          ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return testo, C.sha256_hex(canonico)


# ── Aiutanti del database ────────────────────────────────────────────────────────────────
_COLONNE_RICHIESTA = ("cifra_conto_id, cifra_attivita_id, etichetta_attivita, etichetta_conto, "
                      "etichetta_referente, ambiti, versione_ambiti, scade_il, confermata_il, usata_il, "
                      "collegamento_id, sfida, now()")


def _leggi_richiesta(cur, rid_sha, blocca=False):
    cur.execute("SELECT %s FROM collegamento_richiesta WHERE id_sha256 = %%s%s"
                % (_COLONNE_RICHIESTA, " FOR UPDATE" if blocca else ""), (rid_sha,))
    r = cur.fetchone()
    if not r:
        return None
    chiavi = ("cifra_conto_id", "cifra_attivita_id", "etichetta_attivita", "etichetta_conto",
              "etichetta_referente", "ambiti", "versione_ambiti", "scade_il", "confermata_il",
              "usata_il", "collegamento_id", "sfida", "adesso")
    return dict(zip(chiavi, r))


def _gia_collegate(cur, uid):
    cur.execute("SELECT etichetta_attivita, etichetta_conto FROM collegamento "
                "WHERE user_id = %s AND stato = 'attivo' ORDER BY id", (int(uid),))
    return [tuple(r) for r in cur.fetchall()]


def revoca(cur, ids, revocato_da, motivo):
    """Revoca i collegamenti `ids` (già bloccati FOR UPDATE dal chiamante, in ordine di id) e,
    NELLA STESSA transazione, TUTTI i loro token non ancora revocati: la testa, quello in
    grazia e qualunque altro (addendum 6). Restituisce gli id passati da attivo a revocato."""
    elenco = sorted({int(i) for i in ids})
    if not elenco:
        return []
    cur.execute("UPDATE collegamento SET stato = 'revocato', revocato_il = now(), revocato_da = %s, "
                "motivo = %s WHERE id = ANY(%s) AND stato = 'attivo' RETURNING id",
                (revocato_da, motivo, elenco))
    revocati = sorted(r[0] for r in cur.fetchall())
    cur.execute("UPDATE collegamento_token SET revocato_il = now() "
                "WHERE collegamento_id = ANY(%s) AND revocato_il IS NULL", (elenco,))
    return revocati


class _Contesto:
    """Tempo, schema dell'endpoint e HMAC dell'IP per il registro di una richiesta."""

    def __init__(self):
        self.t0 = time.monotonic()
        self.endpoint = C._schema_endpoint()
        self.ip_h = C.ip_hmac()            # ChiaveMancante senza ADMIN_SECRET → 503

    def ms(self):
        return int((time.monotonic() - self.t0) * 1000)

    def registra(self, cur, categoria, meccanismo, codice, motivo, coll_id=None, imp=None):
        esito = "ok" if codice < 400 else ("errore" if codice >= 500 else "rifiutato")
        C.registra_accesso(cur, categoria, meccanismo, esito, codice=codice, motivo=motivo,
                           collegamento_id=coll_id, impronta_token=imp, endpoint=self.endpoint,
                           durata_ms=self.ms(), ip_h=self.ip_h)


def _servizio_giu(e):
    print("[collegamento M2] database non disponibile: %s" % type(e).__name__)
    return _errore("servizio_non_disponibile")


def _conta_401(cur, ip_h, collegamento_id=None):
    """Conta un rifiuto 401 con il limite applicato dall'UPSERT atomico di M1
    (C.conta_rifiuto_401, correzione del revisore 25/12 sera: prima il limite era 10**9).
    Per IP; per collegamento SOLO da _col_token quando il token è riconosciuto (revisore 25/12
    su #864): avvia e scambia non passano mai collegamento_id.
    Restituisce (ammesso, secondi_di_attesa). Rinnovo e revoca (_col_token): se non ammesso
    rispondono 429 troppi_rifiuti, non 401. Avvia e scambia rispondono comunque col loro 401: lì
    i rifiuti sono frenati dai limiti propri di avvio (IP, attività, globale), e il contatore
    dei 401 qui si limita a fermarsi a LIMITE_401_IP invece di crescere senza fine."""
    return C.conta_rifiuto_401(cur, ip_h, collegamento_id)


def _troppi_401(cur, ip_h):
    """Secondi di attesa se l'IP ha già LIMITE_401_IP rifiuti 401 nella finestra, altrimenti None.
    Solo un'ottimizzazione (evita la lettura del token): la garanzia è in _conta_401."""
    if C.conteggio(cur, "rif401:" + ip_h, C.FINESTRA_IP_SECONDI) < C.LIMITE_401_IP:
        return None
    cur.execute(C._SQL_ATTESA, {"f": C.FINESTRA_IP_SECONDI})
    return cur.fetchone()[0]


def _disponibile():
    from config import DATABASE_URL
    return bool(DATABASE_URL)


# ═══════════════════ da server a server: avvia e scambia ═══════════════════

@bp_collegamento.route("/v1/collegamento/avvia", methods=["POST"])
def avvia():
    """Cifra apre la richiesta: segreto client e sfida PKCE S256 nel corpo (§2.1 passo 1)."""
    d = _json()
    if d is None:
        return _errore("dati_non_validi")
    if not _disponibile():
        return _errore("servizio_non_disponibile")
    try:
        ctx = _Contesto()
    except C.ChiaveMancante:
        return _errore("servizio_non_disponibile")
    try:
        with _db.connessione() as conn:
            cur = conn.cursor()

            def rifiuta(codice, attesa=None):
                if _STATI[codice] == 401:
                    _conta_401(cur, ctx.ip_h)
                ctx.registra(cur, "non_autorizzato" if _STATI[codice] in (401, 429) else "rinnovo_revoca",
                             "nessuno", _STATI[codice], codice)
                conn.commit()
                return _errore(codice, d, attesa)

            ammesso, attesa = C.consuma_limite_avvio(cur, ctx.ip_h)
            if not ammesso:
                return rifiuta("troppe_richieste", attesa)
            if not segreto_client_ok(d.get("segreto_client")):
                return rifiuta("segreto_non_valido")
            campi = {
                "cifra_conto_id": d.get("cifra_conto_id"), "cifra_attivita_id": d.get("cifra_attivita_id"),
                "etichetta_attivita": _testo_pulito(d.get("etichetta_attivita"), 200),
                "etichetta_conto": _testo_pulito(d.get("etichetta_conto"), 200),
                "etichetta_referente": _testo_pulito(d.get("etichetta_referente"), 200, obbligatorio=False),
            }
            sfida, metodo = d.get("sfida"), d.get("metodo_sfida")
            if (not all(isinstance(campi[k], str) and _RE_ID_CIFRA.fullmatch(campi[k])
                        for k in ("cifra_conto_id", "cifra_attivita_id"))
                    or campi["etichetta_attivita"] is False or campi["etichetta_conto"] is False
                    or campi["etichetta_referente"] is False
                    or metodo != "S256" or not isinstance(sfida, str) or not _RE_SFIDA.fullmatch(sfida)):
                return rifiuta("dati_non_validi")
            ambiti = d.get("ambiti")
            if (not isinstance(ambiti, list) or not ambiti or len(ambiti) > 10
                    or not all(isinstance(a, str) for a in ambiti)):
                return rifiuta("dati_non_validi")
            if any(a in C.AMBITI_RISERVATI for a in ambiti):
                return rifiuta("ambito_non_concedibile")
            if any(a not in C.AMBITI[C.VERSIONE_AMBITI_CORRENTE] for a in ambiti):
                return rifiuta("ambito_sconosciuto")
            # limiti per attività e globale: solo ora, con Cifra autenticata e l'attività valida
            ammesso, attesa, livello = C.consuma_limite_avvio_attivita(
                cur, campi["cifra_conto_id"], campi["cifra_attivita_id"])
            if not ammesso:
                return rifiuta(_CODICE_LIVELLO[livello], attesa)
            rid = secrets.token_urlsafe(32)
            cur.execute(
                "INSERT INTO collegamento_richiesta (id_sha256, sfida, metodo_sfida, cifra_conto_id, "
                "cifra_attivita_id, etichetta_attivita, etichetta_conto, etichetta_referente, ambiti, "
                "versione_ambiti, scade_il) VALUES (%s, %s, 'S256', %s, %s, %s, %s, %s, %s, %s, "
                "now() + make_interval(mins => %s))",
                (C.sha256_hex(rid), sfida, campi["cifra_conto_id"], campi["cifra_attivita_id"],
                 campi["etichetta_attivita"], campi["etichetta_conto"], campi["etichetta_referente"],
                 sorted(set(ambiti)), C.VERSIONE_AMBITI_CORRENTE, DURATA_RICHIESTA_MINUTI))
            ctx.registra(cur, "rinnovo_revoca", "nessuno", 201, "avvio")
            conn.commit()
    except Exception as e:
        return _servizio_giu(e)
    # Riserva 1 del revisore su M2: l'id va nel FRAMMENTO (#), che il browser non manda mai al
    # server: non passa dai log dell'edge di Railway né da quelli di Matter. La pagina accetta
    # ancora ?richiesta= (e lo toglie dalla barra), ma Matter non lo propone più.
    return _ok({"richiesta_id": rid, "pagina": "/collega#richiesta=" + rid,
                "scade_tra_secondi": DURATA_RICHIESTA_MINUTI * 60}, 201)


@bp_collegamento.route("/v1/collegamento/scambia", methods=["POST"])
def scambia():
    """Richiesta confermata + code_verifier + segreto client → token, consegnato UNA volta (§2.1
    passo 7). Un verifier sbagliato brucia la richiesta."""
    d = _json()
    if d is None:
        return _errore("dati_non_validi")
    if not _disponibile():
        return _errore("servizio_non_disponibile")
    try:
        ctx = _Contesto()
    except C.ChiaveMancante:
        return _errore("servizio_non_disponibile")
    try:
        with _db.connessione() as conn:
            cur = conn.cursor()

            def rifiuta(codice, attesa=None, coll_id=None):
                stato = _STATI[codice]
                if stato == 401:
                    _conta_401(cur, ctx.ip_h)
                ctx.registra(cur, "non_autorizzato" if stato in (401, 429) else "rinnovo_revoca",
                             "nessuno", stato, codice, coll_id=coll_id)
                conn.commit()
                return _errore(codice, d, attesa)

            ammesso, attesa = C.consuma_limite_avvio(cur, ctx.ip_h)
            if not ammesso:
                return rifiuta("troppe_richieste", attesa)
            if not segreto_client_ok(d.get("segreto_client")):
                return rifiuta("segreto_non_valido")
            rid, verifier = d.get("richiesta_id"), d.get("code_verifier")
            if not (isinstance(rid, str) and _RE_RICHIESTA.fullmatch(rid)):
                return rifiuta("richiesta_non_valida")
            ric = _leggi_richiesta(cur, C.sha256_hex(rid), blocca=True)
            if ric:
                # limiti per attività (quella della richiesta) e globale, dopo il segreto client
                # e prima di guardare il verifier: un 429 non brucia la richiesta
                ammesso, attesa, livello = C.consuma_limite_avvio_attivita(
                    cur, ric["cifra_conto_id"], ric["cifra_attivita_id"])
                if not ammesso:
                    return rifiuta(_CODICE_LIVELLO[livello], attesa)
            if (not ric or ric["usata_il"] is not None or ric["confermata_il"] is None
                    or ric["scade_il"] <= ric["adesso"] or ric["collegamento_id"] is None):
                return rifiuta("richiesta_non_valida")
            buono = (isinstance(verifier, str) and _RE_VERIFIER.fullmatch(verifier) is not None
                     and hmac.compare_digest(sfida_s256(verifier), ric["sfida"]))
            cid = ric["collegamento_id"]
            cur.execute("UPDATE collegamento_richiesta SET usata_il = now() WHERE id_sha256 = %s",
                        (C.sha256_hex(rid),))
            if not buono:
                return rifiuta("verifica_non_valida", coll_id=cid)
            righe = C.blocca_collegamenti(cur, [cid])
            if not righe or righe[0][2] != "attivo":
                return rifiuta("richiesta_non_valida", coll_id=cid)
            cur.execute("SELECT attivo FROM utenti WHERE id = %s", (righe[0][1],))
            u = cur.fetchone()
            if not u or u[0] is not True:
                return rifiuta("account_non_attivo", coll_id=cid)
            token, tid = C.emetti_token(cur, cid)
            cur.execute("SELECT scade_il FROM collegamento_token WHERE id = %s", (tid,))
            scade = cur.fetchone()[0]
            cur.execute("SELECT ambiti, versione_ambiti FROM collegamento WHERE id = %s", (cid,))
            ambiti, versione = cur.fetchone()
            ctx.registra(cur, "rinnovo_revoca", "nessuno", 200, "scambio", coll_id=cid,
                         imp=C.impronta(token))
            conn.commit()
    except Exception as e:
        return _servizio_giu(e)
    return _ok({"token": token, "tipo": "Bearer", "collegamento_id": cid, "scade_il": scade.isoformat(),
                "ambiti": list(ambiti), "versione_ambiti": versione})


# ═══════════════════ col token: rinnova e revoca ═══════════════════

def _col_token(uso, azione):
    """Rinnovo (uso 'rinnovo') e revoca da Cifra (uso 'lettura': il token in grazia può
    revocare). Lucchetti nell'ordine di M1: collegamento FOR UPDATE, poi il token."""
    if not _disponibile():
        return _errore("servizio_non_disponibile")
    try:
        ctx = _Contesto()
    except C.ChiaveMancante:
        return _errore("servizio_non_disponibile")
    token = C._token_da_intestazione()
    imp = C.impronta(token) if token else None
    risultato = None
    try:
        with _db.connessione() as conn:
            cur = conn.cursor()

            def rifiuta(codice, categoria, coll_id=None, attesa=None):
                stato = _STATI[codice]
                if stato == 401:
                    # token riconosciuto (coll_id dato) → contatore del collegamento, non dell'IP
                    ammesso, att = _conta_401(cur, ctx.ip_h, coll_id)
                    if not ammesso:                     # oltre il limite: 429, il contatore non sale
                        codice, categoria, attesa = "troppi_rifiuti", "non_autorizzato", att
                        stato = _STATI[codice]
                ctx.registra(cur, categoria, "token" if token else "nessuno", stato, codice,
                             coll_id=coll_id, imp=imp)
                conn.commit()
                return _errore(codice, attesa=attesa)

            attesa = _troppi_401(cur, ctx.ip_h)
            if attesa:
                return rifiuta("troppi_rifiuti", "non_autorizzato", attesa=attesa)
            if not token:
                return rifiuta("autenticazione_richiesta", "non_autorizzato")
            riga = C.blocca_per_token(cur, C.sha256_hex(token))
            if not riga:
                return rifiuta("token_sconosciuto", "non_autorizzato")
            tid, cid, stato_c, revocato_il, sostituito_da, grazia, scade_il, adesso = riga
            esito = C.valuta_token(stato_c, revocato_il, sostituito_da, grazia, scade_il, adesso, uso=uso)
            if esito:
                return rifiuta(esito, "rinnovo_revoca", coll_id=cid)
            if azione == "revoca":
                revoca(cur, [cid], "cifra", "revoca_cifra")
                ctx.registra(cur, "rinnovo_revoca", "token", 204, "revoca_cifra", coll_id=cid, imp=imp)
                conn.commit()
                risultato = ("revoca", None)
            else:
                cur.execute("SELECT u.attivo FROM collegamento c LEFT JOIN utenti u ON u.id = c.user_id "
                            "WHERE c.id = %s", (cid,))
                u = cur.fetchone()
                if not u or u[0] is not True:
                    # revoca automatica: account disattivato, bloccato o cancellato (§2.7)
                    revoca(cur, [cid], "automatica", "account_non_attivo")
                    return rifiuta("account_non_attivo", "rinnovo_revoca", coll_id=cid)
                nuovo, nid = C.emetti_token(cur, cid, sostituisce=tid)
                cur.execute("SELECT scade_il FROM collegamento_token WHERE id = %s", (nid,))
                scade = cur.fetchone()[0]
                ctx.registra(cur, "rinnovo_revoca", "token", 200, "rinnovo", coll_id=cid,
                             imp=C.impronta(nuovo))
                conn.commit()
                risultato = ("rinnovo", {"token": nuovo, "tipo": "Bearer", "collegamento_id": cid,
                                         "scade_il": scade.isoformat()})
    except Exception as e:
        return _servizio_giu(e)
    if risultato[0] == "revoca":
        return _no_store(make_response("", 204))
    return _ok(risultato[1])


@bp_collegamento.route("/v1/collegamento/rinnova", methods=["POST"])
def rinnova():
    """Matrice a–f dell'addendum 1: valido → nuovo token (il vecchio in grazia 10 minuti);
    in grazia → 409 gia_rinnovato; sostituito, scaduto, revocato, collegamento revocato → 401."""
    return _col_token("rinnovo", "rinnovo")


@bp_collegamento.route("/v1/collegamento/revoca", methods=["POST"])
def revoca_da_cifra():
    """Revoca da Cifra col token (anche quello in grazia): collegamento e TUTTI i token, 204."""
    return _col_token("lettura", "revoca")


# ═══════════════════ con la sessione Matter: consenso ═══════════════════

def _pagina(nome):
    r = make_response(render_template(nome))
    r.headers["Cache-Control"] = "no-store"
    r.headers["Referrer-Policy"] = "no-referrer"
    r.headers["X-Frame-Options"] = "DENY"
    r.headers["Content-Security-Policy"] = "frame-ancestors 'none'"
    return r


@bp_collegamento.route("/collega", methods=["GET"])
def pagina_collega():
    """Pagina di consenso: guscio senza dati. Il testo arriva da /v1/collegamento/richiesta con la
    sessione; nessun dato dell'account o della richiesta nell'HTML."""
    return _pagina("collega.html")


@bp_collegamento.route("/account/collegamenti", methods=["GET"])
def pagina_collegamenti():
    return _pagina("account-collegamenti.html")


@bp_collegamento.route("/account/sicurezza", methods=["GET"])
def pagina_sicurezza():
    return _pagina("account-sicurezza.html")


def _richiesta_dal_corpo(d):
    rid = d.get("richiesta") if d else None
    return C.sha256_hex(rid) if isinstance(rid, str) and _RE_RICHIESTA.fullmatch(rid) else None


def _richiesta_aperta(ric):
    return (ric is not None and ric["usata_il"] is None and ric["confermata_il"] is None
            and ric["scade_il"] > ric["adesso"])


@bp_collegamento.route("/v1/collegamento/richiesta", methods=["POST"])
def dettagli_richiesta():
    """Il testo del consenso per la sessione in corso (§2.2): servizio, attività, account Cifra,
    permessi, conseguenze, avviso, attività già collegate; versione, impronta e token CSRF."""
    d = _json()
    uid, sessione = _sessione()
    if not uid:
        return _errore("autenticazione_richiesta", d)
    if not _stesso_sito():
        return _errore("origine_non_ammessa", d)
    rid_sha = _richiesta_dal_corpo(d)
    if not rid_sha:
        return _errore("richiesta_non_valida", d)
    if not _disponibile():
        return _errore("servizio_non_disponibile", d)
    lingua = _lingua(d)
    try:
        csrf = _csrf(rid_sha, uid, sessione)
        with _db.connessione() as conn:
            cur = conn.cursor()
            ric = _leggi_richiesta(cur, rid_sha)
            if not _richiesta_aperta(ric):
                return _errore("richiesta_non_valida", d)
            testo, imp = testo_consenso(VERSIONE_TESTO_CORRENTE, lingua, ric, _gia_collegate(cur, uid))
    except C.ChiaveMancante:
        return _errore("servizio_non_disponibile", d)
    except Exception as e:
        return _servizio_giu(e)
    return _ok({"testo": testo, "versione_testo": VERSIONE_TESTO_CORRENTE, "lingua": lingua,
                "impronta": imp, "csrf": csrf})


def _ritorno(rid):
    """Indirizzo di ritorno a Cifra, SOLO dalla configurazione (MATTER_CIFRA_URL_RITORNO, https):
    mai dalla richiesta. Porta il solo richiesta_id (§2.1 passo 6)."""
    base = (os.environ.get("MATTER_CIFRA_URL_RITORNO") or "").strip()
    p = urlparse(base)
    if p.scheme != "https" or not p.netloc or p.fragment:
        return None
    return base + ("&" if p.query else "?") + "richiesta=" + rid


@bp_collegamento.route("/v1/collegamento/conferma", methods=["POST"])
def conferma():
    """Il «sì» (§2.1 passo 5): sessione, stesso sito, JSON e CSRF. In UNA transazione: account
    bloccato contro la cancellazione, richiesta FOR UPDATE, versione e impronta del testo
    ricalcolate (diverse → 409), un consenso precedente per la stessa attività revocato,
    collegamento registrato con versione_ambiti, versione_testo, lingua e impronta (D0-1)."""
    import auth
    d = _json()
    uid, sessione = _sessione()
    if not uid:
        return _errore("autenticazione_richiesta", d)
    if not _stesso_sito() or not request.is_json:
        return _errore("origine_non_ammessa", d)
    rid_sha = _richiesta_dal_corpo(d)
    if not rid_sha:
        return _errore("richiesta_non_valida", d)
    if not _disponibile():
        return _errore("servizio_non_disponibile", d)
    try:
        ctx = _Contesto()
        atteso = _csrf(rid_sha, uid, sessione)
    except C.ChiaveMancante:
        return _errore("servizio_non_disponibile", d)
    if not hmac.compare_digest(str(request.headers.get("X-CSRF-Token") or "").encode(), atteso.encode()):
        return _errore("csrf_non_valido", d)
    lingua, versione, impronta = d.get("lingua"), d.get("versione_testo"), d.get("impronta")
    if lingua not in LINGUE or not isinstance(versione, str) or not isinstance(impronta, str):
        return _errore("dati_non_validi", d)
    try:
        import psycopg2
        with _db.connessione() as conn:
            cur = conn.cursor()
            if not auth.blocca_account(cur, uid):
                return _errore("autenticazione_richiesta", d)
            ric = _leggi_richiesta(cur, rid_sha, blocca=True)
            if not _richiesta_aperta(ric):
                return _errore("richiesta_non_valida", d)
            if versione != VERSIONE_TESTO_CORRENTE or ric["versione_ambiti"] != C.VERSIONE_AMBITI_CORRENTE:
                return _errore("consenso_cambiato", d)
            _testo, imp = testo_consenso(versione, lingua, ric, _gia_collegate(cur, uid))
            if not hmac.compare_digest(imp, impronta):
                return _errore("consenso_cambiato", d)
            # un secondo consenso per la stessa attività di Cifra revoca il primo (CA2, D0-8)
            cur.execute("SELECT id FROM collegamento WHERE cifra_conto_id = %s AND cifra_attivita_id = %s "
                        "AND stato = 'attivo'", (ric["cifra_conto_id"], ric["cifra_attivita_id"]))
            vecchi = [r[0] for r in cur.fetchall()]
            if vecchi:
                C.blocca_collegamenti(cur, vecchi)
                for v in revoca(cur, vecchi, "automatica", "nuovo_consenso"):
                    # revoca automatica (§2.10: categoria rinnovo_revoca), anche se era di un altro account
                    ctx.registra(cur, "rinnovo_revoca", "sessione", 200, "nuovo_consenso", coll_id=v)
            try:
                cur.execute("SAVEPOINT nuovo")
                cur.execute(
                    "INSERT INTO collegamento (user_id, cifra_conto_id, cifra_attivita_id, etichetta_attivita, "
                    "etichetta_conto, ambiti, versione_ambiti, versione_testo, lingua, impronta_testo) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
                    (uid, ric["cifra_conto_id"], ric["cifra_attivita_id"], ric["etichetta_attivita"],
                     ric["etichetta_conto"], list(ric["ambiti"]), ric["versione_ambiti"], versione,
                     lingua, imp))
            except psycopg2.errors.UniqueViolation:
                # un'altra conferma per la stessa attività è passata nel frattempo
                return _errore("consenso_cambiato", d)
            cid = cur.fetchone()[0]
            cur.execute("UPDATE collegamento_richiesta SET confermata_da = %s, confermata_il = now(), "
                        "collegamento_id = %s, versione_testo = %s, lingua = %s, impronta_testo = %s "
                        "WHERE id_sha256 = %s", (uid, cid, versione, lingua, imp, rid_sha))
            ctx.registra(cur, "azione_titolare", "sessione", 200, "consenso", coll_id=cid)
            conn.commit()
    except Exception as e:
        return _servizio_giu(e)
    return _ok({"ok": True, "ritorno": _ritorno(d["richiesta"])})


# ═══════════════════ con la sessione Matter: Collegamenti e Sicurezza ═══════════════════

# Riserva 3 del revisore su M2: quantità restituita SEMPRE limitata, qualunque sia la crescita
# del registro (che si pulisce a mano: `flask pulisci-registro-collegamento`, app.py).
MAX_COLLEGAMENTI_ELENCO = 50
MAX_ACCESSI_PER_COLLEGAMENTO = 20


@bp_collegamento.route("/v1/account/collegamenti", methods=["GET"])
def elenco_collegamenti():
    """I collegamenti dell'account della sessione (mai di altri), al massimo
    MAX_COLLEGAMENTI_ELENCO, ciascuno con le sue ultime MAX_ACCESSI_PER_COLLEGAMENTO righe del
    registro (le più recenti): data, categoria, endpoint, esito, codice. Niente impronte né IP.
    In più «avviso_reset»: la data del reset della password se l'avviso è ancora da vedere."""
    uid, _s = _sessione()
    if not uid:
        return _errore("autenticazione_richiesta")
    if not _disponibile():
        return _errore("servizio_non_disponibile")
    try:
        with _db.connessione() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT c.id, c.etichetta_attivita, c.etichetta_conto, c.ambiti, c.stato, c.creato_il, "
                "c.revocato_il, c.revocato_da, (SELECT max(t.ultimo_uso_il) FROM collegamento_token t "
                "WHERE t.collegamento_id = c.id) FROM collegamento c WHERE c.user_id = %s "
                "ORDER BY (c.stato = 'attivo') DESC, c.id DESC LIMIT %s", (uid, MAX_COLLEGAMENTI_ELENCO))
            righe = cur.fetchall()
            ids = [r[0] for r in righe]
            accessi = {}
            if ids:
                cur.execute(
                    "SELECT collegamento_id, ts, categoria, endpoint, esito, codice FROM ("
                    "SELECT a.*, row_number() OVER (PARTITION BY collegamento_id ORDER BY id DESC) AS n "
                    "FROM collegamento_accessi a WHERE collegamento_id = ANY(%s)) x WHERE n <= %s "
                    "ORDER BY collegamento_id, ts DESC, id DESC", (ids, MAX_ACCESSI_PER_COLLEGAMENTO))
                for cid, ts, cat, ep, esito, codice in cur.fetchall():
                    accessi.setdefault(cid, []).append({"ts": ts.isoformat(), "categoria": cat,
                                                        "endpoint": ep, "esito": esito, "codice": codice})
            cur.execute("SELECT creato_il FROM collegamento_avviso_reset WHERE user_id = %s", (uid,))
            avviso = cur.fetchone()
    except Exception as e:
        return _servizio_giu(e)

    def iso(t):
        return t.isoformat() if t else None
    return _ok({"collegamenti": [
        {"id": r[0], "attivita": r[1], "conto": r[2], "ambiti": list(r[3]), "stato": r[4],
         "creato_il": iso(r[5]), "revocato_il": iso(r[6]), "revocato_da": r[7], "ultimo_uso_il": iso(r[8]),
         "accessi": accessi.get(r[0], [])} for r in righe],
        "limiti": {"collegamenti": MAX_COLLEGAMENTI_ELENCO, "accessi_per_collegamento": MAX_ACCESSI_PER_COLLEGAMENTO},
        "avviso_reset": {"dal": iso(avviso[0])} if avviso else None})


def _azione_titolare(funzione):
    """Scollega e revoca totale: sessione, stesso sito, JSON. Revocare non chiede la password:
    è la direzione sicura (§2.7)."""
    d = _json()
    uid, _s = _sessione()
    if not uid:
        return _errore("autenticazione_richiesta", d)
    if not _stesso_sito() or d is None:
        return _errore("origine_non_ammessa", d)
    if not _disponibile():
        return _errore("servizio_non_disponibile", d)
    try:
        ctx = _Contesto()
    except C.ChiaveMancante:
        return _errore("servizio_non_disponibile", d)
    try:
        with _db.connessione() as conn:
            cur = conn.cursor()
            esito = funzione(cur, ctx, uid, d)
            conn.commit()
    except Exception as e:
        return _servizio_giu(e)
    return esito if not isinstance(esito, dict) else _ok(esito)


def _scollega(cur, ctx, uid, d):
    cid = d.get("collegamento_id")
    if not isinstance(cid, int) or isinstance(cid, bool) or not 0 < cid < 2 ** 31:
        return _errore("dati_non_validi", d)
    righe = C.blocca_collegamenti(cur, [cid])
    if not righe or righe[0][1] != uid:
        # di un altro account o inesistente: 404, mai 403 (§2.11); nel registro senza il suo id
        ctx.registra(cur, "non_autorizzato", "sessione", 404, "non_trovato")
        return _errore("non_trovato", d)
    revocati = revoca(cur, [cid], "titolare", "scollega")
    ctx.registra(cur, "azione_titolare", "sessione", 200, "scollega", coll_id=cid)
    return {"ok": True, "revocati": len(revocati)}


def _revoca_tutti(cur, ctx, uid, d):
    """D0-6: tutti i collegamenti e i token dell'account, in una transazione; lucchetti su tutti
    i collegamenti dell'account in ordine di id (addendum 6). Toglie anche l'avviso del reset."""
    righe = C.blocca_collegamenti_account(cur, uid)
    cur.execute("DELETE FROM collegamento_avviso_reset WHERE user_id = %s", (uid,))
    revocati = revoca(cur, [r[0] for r in righe], "titolare", "revoca_totale")
    for cid in revocati:
        ctx.registra(cur, "azione_titolare", "sessione", 200, "revoca_totale", coll_id=cid)
    if not revocati:
        ctx.registra(cur, "azione_titolare", "sessione", 200, "revoca_totale")
    return {"ok": True, "revocati": len(revocati)}


@bp_collegamento.route("/v1/account/collegamenti/scollega", methods=["POST"])
def scollega():
    return _azione_titolare(_scollega)


@bp_collegamento.route("/v1/account/collegamenti/revoca-tutti", methods=["POST"])
def revoca_tutti():
    return _azione_titolare(_revoca_tutti)


def _avviso_visto(cur, ctx, uid, d):
    cur.execute("DELETE FROM collegamento_avviso_reset WHERE user_id = %s", (uid,))
    return {"ok": True, "tolto": cur.rowcount == 1}


@bp_collegamento.route("/v1/account/avviso-reset/visto", methods=["POST"])
def avviso_reset_visto():
    """Riserva 2 su M2: il titolare ha aperto Account → Sicurezza dopo il reset (la pagina lo
    chiama al caricamento): l'avviso non si mostra più, su nessun dispositivo. Solo il proprio."""
    return _azione_titolare(_avviso_visto)
