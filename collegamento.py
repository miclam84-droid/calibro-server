# ============================================================
# collegamento.py — D0 M1: autorizzazione Matter–Cifra per il titolare.
#
# Fonte: D0 v2 (§2.3–§2.11, §5, §10) approvata «per le PR» dal revisore il 25/12, e
# l'addendum D0-v2-ADDENDUM-SEI-CORREZIONI, punti assegnati a M1: 1 (schema della matrice di
# validità: colonne e indice della testa), 5 (IP solo da proxy attendibili), 6 (ordine dei
# lucchetti). I valori numerici (90 giorni, 10 minuti, 120/600/10/200, 30 ogni 15 minuti,
# 10/200/1000 ogni 15 minuti per avvia e scambia, 180 giorni) sono PROVVISORI, senza fonte, da
# misurare in esercizio (D0 v2 §7).
#
# Cosa c'è (solo M1):
#  - lo schema (5 tabelle) come migrazione idempotente, eseguita SOLO a mano col comando
#    `flask migra-collegamento` (app.py), come `flask init-db`. Il codice in esercizio non crea
#    tabelle: se mancano, il decoratore risponde 503 (fail-closed);
#  - il token «mtc1_» (256 bit), in database solo lo sha256;
#  - gli ambiti chiusi e versionati (AMBITI);
#  - il decoratore unico richiede_collegamento(ambito), NON ancora applicato alle rotte (M3);
#  - il registro accessi (4 categorie) e i limiti in Postgres (UPSERT atomico, fail-closed,
#    FINESTRE FISSE: a cavallo di due finestre passa fino a 2× il limite, vedi «Limiti» sotto);
#  - l'ordine dei lucchetti per revoca, revoca totale e rinnovo (le rotte sono M2).
# Niente rotte di consenso, scambio, rinnovo o revoca: sono M2.
# ============================================================
import functools
import hashlib
import hmac
import os
import re
import secrets
import time
import types

import db as _db

# ── Ambiti chiusi e versionati (D0 v2 §2.4) ─────────────────────────────────────────────
# Per ogni versione, ogni ambito fissa l'elenco degli endpoint Flask che apre. Un collegamento
# vale per la versione che il titolare ha confermato: se un ambito cambia significato nasce
# «ambiti-v2» e i collegamenti v1 non ottengono il nuovo significato (403 consenso_da_rinnovare)
# finché il titolare non riconferma. Niente approvazioni retroattive.
AMBITI = types.MappingProxyType({
    "ambiti-v1": types.MappingProxyType({
        "sicurezza:leggi": frozenset({
            "cifra.sicurezza_stateless",     # /v1/sicurezza
            "cifra.sicurezza_batch",         # /v1/sicurezza/batch
            "misc.cifra_ingrediente",        # /v1/cifra/ingrediente/<nodo_id>
        }),
        "ricette:leggi": frozenset({
            "cifra.ricette_per_cifra",       # /v1/cifra/ricette
            "cifra.ricetta_per_cifra",       # /v1/ricetta/<int:exp_id>
            "cifra.ricetta_sicurezza",       # /v1/ricetta/<int:exp_id>/sicurezza
        }),
    }),
})
VERSIONE_AMBITI_CORRENTE = "ambiti-v1"
# Riservati: non concedibili in D0 (nemmeno il CHECK del database li ammette).
AMBITI_RISERVATI = frozenset({"haccp:leggi", "prezzi:leggi"})
# Lista chiusa di tutti gli ambiti concedibili, in tutte le versioni (è la lista del CHECK).
AMBITI_CONCEDIBILI = frozenset(a for v in AMBITI.values() for a in v)

# ── Valori provvisori (D0 v2 §7) ─────────────────────────────────────────────────────────
DURATA_TOKEN_GIORNI = 90
GRAZIA_RINNOVO_MINUTI = 10
LIMITE_RICHIESTE_MINUTO = 120          # per collegamento; il batch conta 1
LIMITE_ARTICOLI_MINUTO = 600           # per collegamento; /v1/sicurezza 1, il batch N
LIMITE_BATCH_MINUTO = 10               # limite proprio del batch
MAX_ARTICOLI_BATCH = 200               # oltre: 400 prima di qualunque lavoro
LIMITE_401_IP = 30                     # rifiuti 401 ogni 15 minuti per IP (HMAC)
# Avvia e scambia (rotte in M2), tre livelli (revisore 25/12 su #857), ogni 15 minuti.
# PROVVISORI, SENZA FONTE: scelti solo per l'ordine di grandezza (attività < IP < globale),
# da misurare in esercizio. Un collegamento normale usa 2 chiamate (avvia + scambia).
LIMITE_AVVIO_ATTIVITA = 10             # per attività Cifra, SOLO dopo il segreto client
LIMITE_AVVIO_IP = 200                  # per IP (HMAC), prima di tutto: protezione generale, più
                                       # ampia (tutte le attività arrivano dai server di Cifra)
LIMITE_AVVIO_GLOBALE = 1000            # in tutto, freno di emergenza: alto, non il collo di
                                       # bottiglia ordinario
FINESTRA_IP_SECONDI = 900
CONSERVAZIONE_REGISTRO_GIORNI = 180    # da confermare

PREFISSO_TOKEN = "mtc1_"
_RE_TOKEN = re.compile(r"mtc1_[A-Za-z0-9_-]{43}")
_RE_BEARER = re.compile(r"[Bb][Ee][Aa][Rr][Ee][Rr][ \t]+(\S+)")
CATEGORIE = ("servizio_cifra", "azione_titolare", "rinnovo_revoca", "non_autorizzato")

# ── Schema (D0 v2 §2.3, §2.10; addendum punto 1) ─────────────────────────────────────────
# Nessuna chiave esterna verso utenti(id): cancellazione_account.py annulla tutto se trova un
# vincolo verso utenti che non gestisce. Da M2 le tabelle sono nel registro della cancellazione
# (cancellazione_account.TABELLE_COLLEGAMENTO), con le rotte che scrivono i collegamenti.
_LISTA_AMBITI_SQL = "ARRAY[%s]::text[]" % ", ".join("'%s'" % a for a in sorted(AMBITI_CONCEDIBILI))
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS collegamento (
        id                 SERIAL PRIMARY KEY,
        user_id            INTEGER NOT NULL,
        cifra_conto_id     TEXT NOT NULL CHECK (char_length(cifra_conto_id) BETWEEN 1 AND 100),
        cifra_attivita_id  TEXT NOT NULL CHECK (char_length(cifra_attivita_id) BETWEEN 1 AND 100),
        etichetta_attivita TEXT NOT NULL CHECK (char_length(etichetta_attivita) BETWEEN 1 AND 200),
        etichetta_conto    TEXT NOT NULL CHECK (char_length(etichetta_conto) BETWEEN 1 AND 200),
        ambiti             TEXT[] NOT NULL
                           CHECK (cardinality(ambiti) >= 1 AND ambiti <@ %(ambiti)s),
        versione_ambiti    TEXT NOT NULL CHECK (versione_ambiti ~ '^ambiti-v[0-9]+$'),
        versione_testo     TEXT NOT NULL CHECK (char_length(versione_testo) BETWEEN 1 AND 40),
        lingua             TEXT NOT NULL CHECK (lingua IN ('it', 'en', 'es')),
        impronta_testo     TEXT NOT NULL CHECK (impronta_testo ~ '^[0-9a-f]{64}$'),
        stato              TEXT NOT NULL DEFAULT 'attivo' CHECK (stato IN ('attivo', 'revocato')),
        creato_il          TIMESTAMPTZ NOT NULL DEFAULT now(),
        revocato_il        TIMESTAMPTZ,
        revocato_da        TEXT CHECK (revocato_da IN ('titolare', 'cifra', 'automatica', 'admin')),
        motivo             TEXT CHECK (motivo ~ '^[a-z_]{1,40}$'),
        CHECK ((stato = 'revocato') = (revocato_il IS NOT NULL))
    )""" % {"ambiti": _LISTA_AMBITI_SQL},
    # una sola attività attiva per (conto, attività) di Cifra
    """CREATE UNIQUE INDEX IF NOT EXISTS collegamento_attivita_attiva
        ON collegamento (cifra_conto_id, cifra_attivita_id) WHERE stato = 'attivo'""",
    "CREATE INDEX IF NOT EXISTS collegamento_utente ON collegamento (user_id, id)",
    """CREATE TABLE IF NOT EXISTS collegamento_token (
        id              SERIAL PRIMARY KEY,
        collegamento_id INTEGER NOT NULL REFERENCES collegamento(id) ON DELETE CASCADE,
        token_sha256    TEXT NOT NULL UNIQUE CHECK (token_sha256 ~ '^[0-9a-f]{64}$'),
        emesso_il       TIMESTAMPTZ NOT NULL DEFAULT now(),
        scade_il        TIMESTAMPTZ NOT NULL,
        revocato_il     TIMESTAMPTZ,
        sostituito_da   INTEGER REFERENCES collegamento_token(id) DEFERRABLE INITIALLY DEFERRED,
        grazia_fino_al  TIMESTAMPTZ,
        ultimo_uso_il   TIMESTAMPTZ,
        CHECK (scade_il > emesso_il),
        CHECK ((sostituito_da IS NULL) = (grazia_fino_al IS NULL))
    )""",
    # D0-3 / addendum 1: un solo token «di testa» per collegamento, anche con un errore nel codice
    """CREATE UNIQUE INDEX IF NOT EXISTS collegamento_token_testa
        ON collegamento_token (collegamento_id) WHERE revocato_il IS NULL AND sostituito_da IS NULL""",
    """CREATE TABLE IF NOT EXISTS collegamento_richiesta (
        id_sha256           TEXT PRIMARY KEY CHECK (id_sha256 ~ '^[0-9a-f]{64}$'),
        sfida               TEXT NOT NULL CHECK (sfida ~ '^[A-Za-z0-9_-]{43}$'),
        metodo_sfida        TEXT NOT NULL DEFAULT 'S256' CHECK (metodo_sfida = 'S256'),
        cifra_conto_id      TEXT NOT NULL CHECK (char_length(cifra_conto_id) BETWEEN 1 AND 100),
        cifra_attivita_id   TEXT NOT NULL CHECK (char_length(cifra_attivita_id) BETWEEN 1 AND 100),
        etichetta_attivita  TEXT NOT NULL CHECK (char_length(etichetta_attivita) BETWEEN 1 AND 200),
        etichetta_conto     TEXT NOT NULL CHECK (char_length(etichetta_conto) BETWEEN 1 AND 200),
        etichetta_referente TEXT CHECK (char_length(etichetta_referente) <= 200),
        ambiti              TEXT[] NOT NULL
                            CHECK (cardinality(ambiti) >= 1 AND ambiti <@ %(ambiti)s),
        versione_ambiti     TEXT NOT NULL CHECK (versione_ambiti ~ '^ambiti-v[0-9]+$'),
        versione_testo      TEXT CHECK (char_length(versione_testo) BETWEEN 1 AND 40),
        lingua              TEXT CHECK (lingua IN ('it', 'en', 'es')),
        impronta_testo      TEXT CHECK (impronta_testo ~ '^[0-9a-f]{64}$'),
        creata_il           TIMESTAMPTZ NOT NULL DEFAULT now(),
        scade_il            TIMESTAMPTZ NOT NULL,
        confermata_da       INTEGER,
        confermata_il       TIMESTAMPTZ,
        usata_il            TIMESTAMPTZ,
        collegamento_id     INTEGER REFERENCES collegamento(id) ON DELETE SET NULL,
        CHECK (scade_il > creata_il)
    )""" % {"ambiti": _LISTA_AMBITI_SQL},
    """CREATE TABLE IF NOT EXISTS collegamento_accessi (
        id              BIGSERIAL PRIMARY KEY,
        ts              TIMESTAMPTZ NOT NULL DEFAULT now(),
        categoria       TEXT NOT NULL CHECK (categoria IN
                        ('servizio_cifra', 'azione_titolare', 'rinnovo_revoca', 'non_autorizzato')),
        collegamento_id INTEGER REFERENCES collegamento(id) ON DELETE SET NULL,
        impronta        TEXT CHECK (impronta ~ '^[0-9a-f]{12}$'),
        meccanismo      TEXT NOT NULL CHECK (meccanismo IN ('token', 'sessione', 'ponte', 'nessuno')),
        ambito          TEXT CHECK (ambito ~ '^[a-z]{1,20}:[a-z]{1,20}$'),
        endpoint        TEXT CHECK (endpoint ~ '^/[A-Za-z0-9_/<>:.-]{0,199}$'),
        risorsa_id      TEXT CHECK (risorsa_id ~ '^[A-Za-z0-9_.:-]{1,100}$'),
        esito           TEXT NOT NULL CHECK (esito IN ('ok', 'rifiutato', 'errore')),
        codice          INTEGER CHECK (codice BETWEEN 100 AND 599),
        motivo          TEXT CHECK (motivo ~ '^[a-z_]{1,40}$'),
        durata_ms       INTEGER CHECK (durata_ms >= 0),
        ip_hmac         TEXT CHECK (ip_hmac ~ '^[0-9a-f]{64}$')
    )""",
    "CREATE INDEX IF NOT EXISTS collegamento_accessi_coll ON collegamento_accessi (collegamento_id, ts)",
    "CREATE INDEX IF NOT EXISTS collegamento_accessi_ts ON collegamento_accessi (ts)",
    """CREATE TABLE IF NOT EXISTS collegamento_limiti (
        chiave    TEXT NOT NULL CHECK (chiave ~ '^[a-z0-9]{1,12}:[a-z0-9:]{1,80}$'),
        finestra  TIMESTAMPTZ NOT NULL,
        conteggio INTEGER NOT NULL CHECK (conteggio >= 0),
        PRIMARY KEY (chiave, finestra)
    )""",
)
TABELLE = ("collegamento", "collegamento_token", "collegamento_richiesta",
           "collegamento_accessi", "collegamento_limiti")


def assicura_schema(cur):
    """Migrazione idempotente (CREATE ... IF NOT EXISTS) sul cursore del chiamante.
    NON committa. Chiamata SOLO dal comando `flask migra-collegamento` (app.py): mai all'avvio,
    mai al primo uso. lock_timeout 5 s: se una tabella è occupata si ferma senza cambiare niente."""
    cur.execute("SET LOCAL lock_timeout = '5s'")
    for istruzione in SCHEMA:
        cur.execute(istruzione)


# ── Token (D0 v2 §2.5) ───────────────────────────────────────────────────────────────────

def sha256_hex(testo):
    return hashlib.sha256(testo.encode("utf-8")).hexdigest()


def genera_token():
    """(token in chiaro, sha256). 32 byte da CSPRNG = 256 bit; il chiaro non va mai salvato."""
    token = PREFISSO_TOKEN + secrets.token_urlsafe(32)
    return token, sha256_hex(token)


def impronta(token_o_sha):
    """12 cifre esadecimali per i log: inizio dello sha256 (mai il token)."""
    s = token_o_sha if re.fullmatch(r"[0-9a-f]{64}", token_o_sha or "") else sha256_hex(token_o_sha or "")
    return s[:12]


def emetti_token(cur, collegamento_id, sostituisce=None):
    """Inserisce il nuovo token di testa e restituisce (chiaro, id): il chiaro si consegna UNA volta.
    Scadenza e grazia dal database (now()). Non committa e non prende lucchetti: il chiamante
    (scambio e rinnovo, M2) li ha già presi nell'ordine di ORDINE_LUCCHETTI.
    `sostituisce`: id del token di testa che diventa «in grazia». L'id nuovo si prende prima dalla
    sequenza, così il vecchio smette di essere testa PRIMA che nasca il nuovo (l'indice
    collegamento_token_testa non vede mai due teste; la chiave esterna è controllata al commit)."""
    cid = int(collegamento_id)
    token, h = genera_token()
    cur.execute("SELECT nextval(pg_get_serial_sequence('collegamento_token', 'id'))")
    nuovo_id = cur.fetchone()[0]
    if sostituisce is not None:
        cur.execute("UPDATE collegamento_token SET sostituito_da = %s, "
                    "grazia_fino_al = now() + make_interval(mins => %s) WHERE id = %s "
                    "AND collegamento_id = %s AND revocato_il IS NULL AND sostituito_da IS NULL",
                    (nuovo_id, GRAZIA_RINNOVO_MINUTI, int(sostituisce), cid))
        if cur.rowcount != 1:
            raise ValueError("il token da sostituire non è la testa di questo collegamento")
    cur.execute("INSERT INTO collegamento_token (id, collegamento_id, token_sha256, scade_il) "
                "VALUES (%s, %s, %s, now() + make_interval(days => %s))",
                (nuovo_id, cid, h, DURATA_TOKEN_GIORNI))
    return token, nuovo_id


# ── Matrice di validità (addendum punto 1; la rotta di rinnovo è M2) ─────────────────────

def valuta_token(stato_collegamento, revocato_il, sostituito_da, grazia_fino_al, scade_il,
                 adesso, uso="lettura"):
    """None se il token vale per `uso` ('lettura' o 'rinnovo'), altrimenti il codice del rifiuto.
    `adesso` è now() del DATABASE. Vale la prima riga che corrisponde (addendum 1, a–f):
      a. collegamento revocato                    → collegamento_revocato
      b. token revocato                           → token_revocato
      c. sostituito, grazia finita                → token_sostituito
      d. in grazia: legge, ma non rinnova         → gia_rinnovato (solo per 'rinnovo')
      e. scaduto (scade_il <= now(), compreso)    → token_scaduto
      f. valido."""
    if stato_collegamento != "attivo":
        return "collegamento_revocato"
    if revocato_il is not None:
        return "token_revocato"
    if sostituito_da is not None:
        if grazia_fino_al is None or grazia_fino_al <= adesso:
            return "token_sostituito"
        if uso == "rinnovo":
            return "gia_rinnovato"
    if scade_il <= adesso:
        return "token_scaduto"
    return None


# ── Ordine dei lucchetti (addendum punto 6; transazioni e test di concorrenza in M2) ─────
# Revoca, revoca totale e rinnovo prendono PER PRIMO il lucchetto sulla riga collegamento
# (FOR UPDATE), più collegamenti sempre in ordine di id crescente; solo dopo le righe di
# collegamento_token. Stesso ordine per tutti: niente stallo, le operazioni si serializzano.
# La lettura col token (decoratore) non prende mai il lucchetto su collegamento.
ORDINE_LUCCHETTI = ("collegamento FOR UPDATE, per id crescente", "collegamento_token FOR UPDATE")


def blocca_collegamenti(cur, ids):
    """Blocca i collegamenti indicati, in ordine di id. Restituisce [(id, user_id, stato)]."""
    elenco = sorted({int(i) for i in ids})
    if not elenco:
        return []
    cur.execute("SELECT id, user_id, stato FROM collegamento WHERE id = ANY(%s) ORDER BY id FOR UPDATE",
                (elenco,))
    return [tuple(r) for r in cur.fetchall()]


def blocca_collegamenti_account(cur, user_id):
    """Revoca totale: tutti i collegamenti dell'account, in ordine di id."""
    cur.execute("SELECT id, user_id, stato FROM collegamento WHERE user_id = %s ORDER BY id FOR UPDATE",
                (int(user_id),))
    return [tuple(r) for r in cur.fetchall()]


def blocca_per_token(cur, token_sha):
    """Rinnovo e revoca da Cifra: prima il collegamento del token, poi il token (riletto dopo il
    lucchetto). None se il token non esiste. Restituisce la riga del token e lo stato del
    collegamento, con now() del database."""
    cur.execute("SELECT collegamento_id FROM collegamento_token WHERE token_sha256 = %s", (token_sha,))
    r = cur.fetchone()
    if not r:
        return None
    if not blocca_collegamenti(cur, [r[0]]):
        return None
    cur.execute("SELECT t.id, t.collegamento_id, c.stato, t.revocato_il, t.sostituito_da, "
                "t.grazia_fino_al, t.scade_il, now() FROM collegamento_token t "
                "JOIN collegamento c ON c.id = t.collegamento_id "
                "WHERE t.token_sha256 = %s FOR UPDATE OF t", (token_sha,))
    return cur.fetchone()


# ── IP solo da proxy attendibili (addendum punto 5) ──────────────────────────────────────

class ChiaveMancante(RuntimeError):
    """ADMIN_SECRET non configurata: niente HMAC dell'IP, quindi niente limiti → 503."""


def ip_hmac():
    """HMAC-SHA256 dell'IP del client. L'IP viene SOLO da utils.ip_client() (X-Real-IP dell'edge,
    oppure X-Forwarded-For contando da destra di IP_PROXY_FIDATI passaggi; con 0 la connessione):
    mai X-Forwarded-For grezzo, mai il primo elemento a sinistra. IPv6 per rete /64.
    Chiave derivata da ADMIN_SECRET con un'etichetta propria (come admin_auth.chiave_tentativi)."""
    import utils
    segreto = os.environ.get("ADMIN_SECRET") or ""
    if not segreto:
        raise ChiaveMancante()
    k = hmac.new(segreto.encode("utf-8"), b"matter-collegamento-ip-v1", hashlib.sha256).digest()
    return hmac.new(k, str(utils._chiave_ip(utils.ip_client())).encode("utf-8"), hashlib.sha256).hexdigest()


# ── Limiti in Postgres (D0 v2 §2.9): UPSERT atomico, fail-closed ─────────────────────────
# LIMITE NOTO DELLE FINESTRE FISSE (revisore 25/12: accettabili come soluzione iniziale, purché
# documentato). Ogni contatore vale per una finestra allineata all'orologio del database
# (floor(epoch / finestra) * finestra): il contatore si azzera di colpo all'inizio della finestra
# successiva. Chi consuma tutto il limite negli ultimi istanti di una finestra e di nuovo tutto
# nei primi istanti della successiva fa passare fino a 2× il limite in un intervallo lungo poco
# più di zero secondi a cavallo del confine (es. 120 + 120 richieste in pochi secondi per il
# limite di 120 al minuto; 10 + 10 per un limite di 10 ogni 15 minuti). I valori dei limiti
# vanno quindi letti come «al massimo 2× in un intervallo qualunque lungo una finestra».
# In futuro si preferisce una finestra mobile (es. media pesata di finestra corrente e
# precedente) o un token bucket, che non hanno questo salto; NON cambiato qui: questo commento
# non modifica il comportamento.

_SQL_CONSUMA = """
    INSERT INTO collegamento_limiti AS l (chiave, finestra, conteggio)
    VALUES (%(k)s, to_timestamp(floor(extract(epoch FROM now()) / %(f)s) * %(f)s), %(c)s)
    ON CONFLICT (chiave, finestra) DO UPDATE SET conteggio = l.conteggio + EXCLUDED.conteggio
        WHERE l.conteggio + EXCLUDED.conteggio <= %(lim)s
    RETURNING l.conteggio"""
_SQL_ATTESA = "SELECT GREATEST(1, CEIL(%(f)s - mod(extract(epoch FROM now())::numeric, %(f)s)))::int"


def consuma(cur, chiave, costo, limite, finestra_s):
    """Consuma `costo` unità dal contatore (chiave, finestra corrente). Un'unica istruzione:
    la riga è bloccata da ON CONFLICT, quindi richieste simultanee non superano il limite
    DENTRO la finestra; a cavallo di due finestre fisse possono passarne fino a 2× (sopra).
    Restituisce (ammesso, secondi_di_attesa). Se non ammesso il contatore non cambia.
    Eccezioni del database: salgono al chiamante (che risponde 503)."""
    costo, limite, f = int(costo), int(limite), int(finestra_s)
    if costo > limite:
        ammesso = False
    else:
        cur.execute(_SQL_CONSUMA, {"k": chiave, "f": f, "c": costo, "lim": limite})
        ammesso = cur.fetchone() is not None
    if ammesso:
        return True, None
    cur.execute(_SQL_ATTESA, {"f": f})
    return False, cur.fetchone()[0]


def conteggio(cur, chiave, finestra_s):
    """Valore del contatore nella finestra corrente (0 se non c'è)."""
    f = int(finestra_s)
    cur.execute("SELECT conteggio FROM collegamento_limiti WHERE chiave = %s AND "
                "finestra = to_timestamp(floor(extract(epoch FROM now()) / %s) * %s)", (chiave, f, f))
    r = cur.fetchone()
    return r[0] if r else 0


def pulisci_limiti(cur):
    cur.execute("DELETE FROM collegamento_limiti WHERE finestra < now() - INTERVAL '1 hour'")


def consuma_limite_avvio(cur, ip_h):
    """Avvia e scambia, livello IP (HMAC): LIMITE_AVVIO_IP ogni 15 minuti. Si consuma PRIMA del
    segreto client: conta anche le richieste non autenticate (protezione generale)."""
    return consuma(cur, "avvio:" + ip_h, 1, LIMITE_AVVIO_IP, FINESTRA_IP_SECONDI)


CHIAVE_AVVIO_GLOBALE = "avvglob:tutti"


def chiave_avvio_attivita(cifra_conto_id, cifra_attivita_id):
    """Chiave del contatore per (conto, attività) di Cifra. Gli id hanno caratteri che il CHECK
    di collegamento_limiti non ammette: si usa lo sha256 (con un'etichetta propria)."""
    testo = "matter-avvio-attivita-v1\x00%s\x00%s" % (cifra_conto_id, cifra_attivita_id)
    return "avvatt:" + sha256_hex(testo)


def consuma_limite_avvio_attivita(cur, cifra_conto_id, cifra_attivita_id):
    """Avvia e scambia, livelli per attività e globale, da chiamare SOLO dopo che il segreto
    client ha autenticato Cifra: l'attività è quella che Cifra dichiara (avvia) o quella della
    richiesta (scambia); Matter non può verificarla da sé, si fida del client autenticato.
    Prima l'attività, poi il globale, tutti o nessuno (SAVEPOINT): un'attività oltre il suo
    limite non consuma il globale, quindi non toglie posto alle altre.
    Restituisce (ammesso, secondi_di_attesa, livello) con livello None, 'attivita' o 'globale'."""
    cur.execute("SAVEPOINT limiti_avvio")
    for livello, chiave, limite in (
            ("attivita", chiave_avvio_attivita(cifra_conto_id, cifra_attivita_id), LIMITE_AVVIO_ATTIVITA),
            ("globale", CHIAVE_AVVIO_GLOBALE, LIMITE_AVVIO_GLOBALE)):
        ok, attesa = consuma(cur, chiave, 1, limite, FINESTRA_IP_SECONDI)
        if not ok:
            cur.execute("ROLLBACK TO SAVEPOINT limiti_avvio")
            return False, attesa, livello
    cur.execute("RELEASE SAVEPOINT limiti_avvio")
    return True, None, None


# ── Registro accessi (D0 v2 §2.10) ───────────────────────────────────────────────────────
# MAI email, token, corpi, query string o valori delle intestazioni: solo codici fissi,
# lo schema dell'endpoint (es. /v1/ricetta/<int:exp_id>), l'id della risorsa e l'HMAC dell'IP.
# I CHECK della tabella rifiutano '@', '?' e qualunque testo libero.

_SQL_REGISTRO = (
    "INSERT INTO collegamento_accessi (categoria, collegamento_id, impronta, meccanismo, ambito, "
    "endpoint, risorsa_id, esito, codice, motivo, durata_ms, ip_hmac) "
    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id")


def registra_accesso(cur, categoria, meccanismo, esito, codice=None, motivo=None,
                     collegamento_id=None, impronta_token=None, ambito=None, endpoint=None,
                     risorsa_id=None, durata_ms=None, ip_h=None):
    """Una riga nel registro, sul cursore del chiamante (non committa). Restituisce l'id."""
    if categoria not in CATEGORIE:
        raise ValueError("categoria non ammessa")
    cur.execute(_SQL_REGISTRO, (categoria, collegamento_id, impronta_token, meccanismo, ambito,
                                endpoint, risorsa_id, esito, codice, motivo, durata_ms, ip_h))
    return cur.fetchone()[0]


def pulisci_registro(cur):
    """Conservazione (provvisoria): righe più vecchie di CONSERVAZIONE_REGISTRO_GIORNI."""
    cur.execute("DELETE FROM collegamento_accessi WHERE ts < now() - make_interval(days => %s)",
                (CONSERVAZIONE_REGISTRO_GIORNI,))


def _schema_endpoint():
    from flask import request
    regola = getattr(request, "url_rule", None)
    testo = getattr(regola, "rule", None) or ""
    return testo if re.fullmatch(r"/[A-Za-z0-9_/<>:.-]{0,199}", testo) else None


def _risorsa_id():
    from flask import request
    for v in (request.view_args or {}).values():
        s = str(v)
        return s if re.fullmatch(r"[A-Za-z0-9_.:-]{1,100}", s) else None
    return None


# ── Risposte di rifiuto ──────────────────────────────────────────────────────────────────
_STATO = {
    "autenticazione_richiesta": 401, "token_sconosciuto": 401, "token_scaduto": 401,
    "token_revocato": 401, "token_sostituito": 401, "collegamento_revocato": 401,
    "account_non_attivo": 401, "fuori_ambito": 403, "consenso_da_rinnovare": 403,
    "troppi_articoli": 400, "troppe_richieste": 429, "troppi_rifiuti": 429,
    "servizio_non_disponibile": 503,
}
_TESTI = {
    "it": {401: "Collegamento a Matter non valido: ricollega Matter.",
           403: "Il collegamento non autorizza questa lettura: serve un nuovo consenso del titolare.",
           400: "Troppi articoli in una sola richiesta (massimo %d)." % MAX_ARTICOLI_BATCH,
           429: "Troppe richieste in poco tempo. Riprova più tardi.",
           503: "Servizio momentaneamente non disponibile. Riprova tra poco."},
    "en": {401: "Invalid Matter connection: reconnect Matter.",
           403: "The connection does not allow this read: the owner must consent again.",
           400: "Too many items in one request (maximum %d)." % MAX_ARTICOLI_BATCH,
           429: "Too many requests. Try again later.",
           503: "Service temporarily unavailable. Try again shortly."},
    "es": {401: "Conexión con Matter no válida: vuelve a conectar Matter.",
           403: "La conexión no permite esta lectura: el titular debe consentir de nuevo.",
           400: "Demasiados artículos en una sola petición (máximo %d)." % MAX_ARTICOLI_BATCH,
           429: "Demasiadas peticiones. Inténtalo más tarde.",
           503: "Servicio no disponible por el momento. Inténtalo en breve."},
}


def _rifiuto(codice, attesa=None):
    from flask import jsonify, request
    lingua = (request.headers.get("Accept-Language") or "")[:2].lower()
    stato = _STATO[codice]
    r = jsonify({"errore": _TESTI.get(lingua, _TESTI["it"])[stato], "codice": codice})
    r.status_code = stato
    r.headers["Cache-Control"] = "no-store"
    if attesa:
        r.headers["Retry-After"] = str(int(attesa))
    elif stato == 503:
        r.headers["Retry-After"] = "30"
    return r


def articoli_batch(req):
    """Peso di /v1/sicurezza/batch, calcolato PRIMA del lavoro, con la stessa regola della rotta:
    'articoli' se c'è, altrimenti 'nomi'. Corpo non valido: 1 (la rotta risponderà 400)."""
    corpo = req.get_json(silent=True)
    if not isinstance(corpo, dict):
        return 1
    elenco = corpo.get("articoli") or corpo.get("nomi") or []
    return max(1, len(elenco)) if isinstance(elenco, list) else 1


def _token_da_intestazione():
    """Il token SOLO da «Authorization: Bearer mtc1_…». Mai da indirizzo, corpo o cookie."""
    from flask import request
    m = _RE_BEARER.fullmatch((request.headers.get("Authorization") or "").strip())
    if not m or not _RE_TOKEN.fullmatch(m.group(1)):
        return None
    return m.group(1)


# ── Il decoratore unico (D0 v2 §2.11) ────────────────────────────────────────────────────
# Marca riconosciuta dalla guardia permanente tests/test_perimetro_cifra_autorizzato.py.
MARCA = object()

_SQL_TOKEN = (
    "SELECT t.id, t.collegamento_id, c.stato, t.revocato_il, t.sostituito_da, t.grazia_fino_al, "
    "t.scade_il, now(), c.user_id, c.ambiti, c.versione_ambiti, u.attivo "
    "FROM collegamento_token t JOIN collegamento c ON c.id = t.collegamento_id "
    "LEFT JOIN utenti u ON u.id = c.user_id WHERE t.token_sha256 = %s")


def richiede_collegamento(ambito, articoli=None):
    """Decoratore UNICO per il perimetro Cifra. NON ancora applicato alle rotte (M3).
    `ambito` deve essere concedibile nella versione corrente (altrimenti errore all'import).
    `articoli`: funzione(request) → numero di articoli; se c'è, la rotta è un batch (limite
    proprio, oltre MAX_ARTICOLI_BATCH 400, peso N sugli articoli).
    Ordine: limite dei rifiuti per IP → token dall'intestazione → database (nessuna cache) →
    matrice di validità → account attivo → ambito e versione → peso → limiti → registro → rotta.
    Ogni rifiuto avviene PRIMA della rotta. Database giù o ADMIN_SECRET assente: 503."""
    if ambito in AMBITI_RISERVATI:
        raise ValueError("ambito riservato, non concedibile in D0: %s" % ambito)
    if ambito not in AMBITI[VERSIONE_AMBITI_CORRENTE]:
        raise ValueError("ambito sconosciuto: %s" % ambito)

    def decora(vista):
        @functools.wraps(vista)
        def avvolta(*args, **kwargs):
            return _esegui(vista, ambito, articoli, args, kwargs)
        avvolta._richiede_collegamento = (MARCA, ambito)
        return avvolta
    return decora


def _esegui(vista, ambito, articoli, args, kwargs):
    from flask import g, make_response, request
    from config import DATABASE_URL
    t0 = time.monotonic()
    endpoint, risorsa = _schema_endpoint(), _risorsa_id()
    if not DATABASE_URL:
        return _rifiuto("servizio_non_disponibile")
    try:
        ip_h = ip_hmac()
    except ChiaveMancante:
        print("[collegamento] ADMIN_SECRET assente: rifiuto 503")
        return _rifiuto("servizio_non_disponibile")
    token = _token_da_intestazione()
    imp = impronta(token) if token else None

    def ms():
        return int((time.monotonic() - t0) * 1000)

    try:
        with _db.connessione() as conn:
            cur = conn.cursor()

            def rifiuta(codice, categoria="non_autorizzato", coll_id=None, attesa=None, conta_401=True):
                stato = _STATO[codice]
                if stato == 401 and conta_401:
                    cur.execute("SAVEPOINT conta401")
                    consuma(cur, "rif401:" + ip_h, 1, 10 ** 9, FINESTRA_IP_SECONDI)
                    cur.execute("RELEASE SAVEPOINT conta401")
                registra_accesso(cur, categoria, "token" if token else "nessuno", "rifiutato",
                                 codice=stato, motivo=codice, collegamento_id=coll_id,
                                 impronta_token=imp, ambito=ambito, endpoint=endpoint,
                                 risorsa_id=risorsa, durata_ms=ms(), ip_h=ip_h)
                conn.commit()
                return _rifiuto(codice, attesa)

            # 1) troppi 401 da questo IP: 429 prima di guardare il token
            if conteggio(cur, "rif401:" + ip_h, FINESTRA_IP_SECONDI) >= LIMITE_401_IP:
                cur.execute(_SQL_ATTESA, {"f": FINESTRA_IP_SECONDI})
                return rifiuta("troppi_rifiuti", attesa=cur.fetchone()[0], conta_401=False)
            # 2) token solo dall'intestazione
            if not token:
                return rifiuta("autenticazione_richiesta")
            # 3) database, ogni volta: nessuna cache della validità
            cur.execute(_SQL_TOKEN, (sha256_hex(token),))
            riga = cur.fetchone()
            if not riga:
                return rifiuta("token_sconosciuto")
            (tok_id, coll_id, stato_c, revocato_il, sostituito_da, grazia, scade_il, adesso,
             user_id, ambiti_c, versione_c, attivo) = riga
            # 4) matrice di validità, uso «lettura» (il token in grazia legge)
            esito = valuta_token(stato_c, revocato_il, sostituito_da, grazia, scade_il, adesso)
            if esito:
                return rifiuta(esito, coll_id=coll_id)
            if attivo is not True:
                return rifiuta("account_non_attivo", coll_id=coll_id)
            # 5) ambito e versione consentita dal collegamento
            if ambito not in (ambiti_c or []):
                return rifiuta("fuori_ambito", coll_id=coll_id)
            tabella = AMBITI.get(versione_c)
            if tabella is None or request.endpoint not in tabella.get(ambito, frozenset()):
                return rifiuta("consenso_da_rinnovare", coll_id=coll_id)
            # 6) peso, prima di qualunque lavoro
            n = 1
            if articoli is not None:
                n = int(articoli(request))
                if n > MAX_ARTICOLI_BATCH:
                    return rifiuta("troppi_articoli", categoria="servizio_cifra", coll_id=coll_id)
            # 7) limiti: tutti o nessuno (SAVEPOINT), contatori per collegamento
            cur.execute("SAVEPOINT limiti")
            base = "coll:%d:" % coll_id
            controlli = [(base + "richieste", 1, LIMITE_RICHIESTE_MINUTO),
                         (base + "articoli", n, LIMITE_ARTICOLI_MINUTO)]
            if articoli is not None:
                controlli.append((base + "batch", 1, LIMITE_BATCH_MINUTO))
            for chiave, costo, limite in controlli:
                ok, attesa = consuma(cur, chiave, costo, limite, 60)
                if not ok:
                    cur.execute("ROLLBACK TO SAVEPOINT limiti")
                    return rifiuta("troppe_richieste", coll_id=coll_id, attesa=attesa)
            cur.execute("RELEASE SAVEPOINT limiti")
            # 8) registro (prima della rotta: senza riga, niente dati) e ultimo uso
            id_riga = registra_accesso(cur, "servizio_cifra", "token", "ok", collegamento_id=coll_id,
                                       impronta_token=imp, ambito=ambito, endpoint=endpoint,
                                       risorsa_id=risorsa, ip_h=ip_h)
            cur.execute("UPDATE collegamento_token SET ultimo_uso_il = now() WHERE id = %s", (tok_id,))
            conn.commit()
    except Exception as e:
        print("[collegamento] database non disponibile: %s" % type(e).__name__)
        return _rifiuto("servizio_non_disponibile")

    g.collegamento = types.MappingProxyType({
        "id": coll_id, "user_id": user_id, "ambito": ambito, "versione_ambiti": versione_c,
        "token_id": tok_id, "impronta": imp, "articoli": n})
    codice_finale = 500
    try:
        risposta = make_response(vista(*args, **kwargs))
        codice_finale = risposta.status_code
        return risposta
    finally:
        _chiudi_riga(id_riga, codice_finale, ms())


def _chiudi_riga(id_riga, codice, durata):
    """Codice HTTP finale e durata sulla riga del registro. Se fallisce, la riga resta con
    esito «ok» e codice vuoto (la lettura era già autorizzata e registrata)."""
    esito = "ok" if codice < 400 else ("errore" if codice >= 500 else "rifiutato")
    try:
        with _db.connessione() as conn:
            cur = conn.cursor()
            cur.execute("UPDATE collegamento_accessi SET codice = %s, esito = %s, durata_ms = %s "
                        "WHERE id = %s", (int(codice), esito, int(durata), id_riga))
            conn.commit()
    except Exception as e:
        print("[collegamento] chiusura riga del registro non riuscita: %s" % type(e).__name__)
