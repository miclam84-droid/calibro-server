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
#  - lo schema (6 tabelle: la sesta, collegamento_avviso_reset, dalle riserve di M2) come migrazione idempotente, eseguita SOLO a mano col comando
#    `flask migra-collegamento` (app.py), come `flask init-db`. Il codice in esercizio non crea
#    tabelle: se mancano, il decoratore risponde 503 (fail-closed);
#  - il token «mtc1_» (256 bit), in database solo lo sha256;
#  - gli ambiti chiusi e versionati (AMBITI);
#  - il decoratore unico richiede_collegamento(ambito), applicato da M3 alle 6 rotte, col ponte
#    della via vecchia (ponte_cifra.py);
#  - il registro accessi (4 categorie) e i limiti in Postgres (UPSERT atomico, fail-closed,
#    FINESTRE FISSE: a cavallo di due finestre passa fino a 2× il limite, vedi «Limiti» sotto);
#  - l'ordine dei lucchetti per revoca, revoca totale e rinnovo (le rotte sono M2).
# Niente rotte di consenso, scambio, rinnovo o revoca: sono M2.
# A1 (vincolo d'identità del consenso, disegno + addendum approvati per il codice il 25/12):
# colonne d'identità e di accettazione nello schema (la migrazione non è mai stata eseguita: si
# cambia la definizione, nessuna ALTER), lucchetti L1/L2 per attività e account, account_ref
# HKDF con la chiave dedicata MATTER_CIFRA_REF_CHIAVE, sigillo del consenso, e nel decoratore
# 403 accettazione_mancante finché Cifra non ha accettato il collegamento.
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
LIMITE_401_IP = 30                     # rifiuti 401 ogni 15 minuti per IP (HMAC): SOLO token
                                       # assenti, malformati o sconosciuti (tentativi alla cieca)
# Rifiuti 401 di un token RICONOSCIUTO (lo sha256 esiste nel database, ma il token è scaduto,
# revocato, sostituito, o il collegamento è revocato o l'account non è attivo): si contano per
# COLLEGAMENTO, non per IP (revisore 25/12 su #864: tutte le attività Cifra arrivano dagli stessi
# IP dei server di Cifra, e un'attività col token scaduto non deve bloccare le altre).
# PROVVISORIO, SENZA FONTE: stesso ordine di grandezza del limite per IP, da misurare in esercizio.
LIMITE_401_COLLEGAMENTO = 30           # rifiuti 401 ogni 15 minuti per collegamento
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
# A1 punto D: un collegamento nasce «da accettare»; Cifra chiama /accetta entro questo tempo
# dalla nascita, poi non più (resta inutilizzabile e il prossimo scambio lo revoca).
# PROVVISORIO, SENZA FONTE.
DURATA_ACCETTAZIONE_ORE = 24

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
        -- A1 (vincolo d'identità, addendum C e D): che cosa ha visto Cifra, che consenso, chi ha
        -- preso il posto di chi, e se Cifra ha accettato il collegamento (NULL alla nascita)
        account_ref        TEXT NOT NULL CHECK (account_ref ~ '^r[0-9]+\\.[0-9a-f]{32}$'),
        etichetta_account  TEXT NOT NULL CHECK (char_length(etichetta_account) BETWEEN 1 AND 320),
        tipo_consenso      TEXT NOT NULL CHECK (tipo_consenso IN ('ordinario', 'sostituzione')),
        sostituisce_id     INTEGER REFERENCES collegamento(id) ON DELETE SET NULL,
        accettato_il       TIMESTAMPTZ,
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
        -- A1: tipo del consenso fissato a /avvia (mai cambiato da una rotta), esito della
        -- chiusura, HMAC dell'IP della conferma, sigillo del consenso (ricalcolato allo scambio)
        sostituisci_account BOOLEAN NOT NULL DEFAULT FALSE,
        esito               TEXT CHECK (esito IN ('scambiata', 'annullata', 'sostituita', 'verifica_fallita',
                                                  'account_diverso', 'revocata_dal_titolare',
                                                  'consenso_alterato')),
        ip_hmac_conferma    TEXT CHECK (ip_hmac_conferma ~ '^[0-9a-f]{64}$'),
        sigillo_consenso    TEXT CHECK (sigillo_consenso ~ '^[0-9a-f]{64}$'),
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
    # Riserva 2 del revisore su M2 (25/12): l'avviso dopo il reset della password sta anche sul
    # SERVER, così compare al prossimo accesso da qualunque dispositivo (prima solo localStorage
    # del browser del reset). Una riga per account con collegamenti attivi al momento del reset;
    # si toglie quando il titolare apre Account → Sicurezza o revoca tutto. Nessun dato oltre l'id.
    """CREATE TABLE IF NOT EXISTS collegamento_avviso_reset (
        user_id   INTEGER PRIMARY KEY,
        creato_il TIMESTAMPTZ NOT NULL DEFAULT now()
    )""",
)
TABELLE = ("collegamento", "collegamento_token", "collegamento_richiesta",
           "collegamento_accessi", "collegamento_limiti", "collegamento_avviso_reset")


def assicura_schema(cur):
    """Migrazione idempotente (CREATE ... IF NOT EXISTS) sul cursore del chiamante.
    NON committa. Chiamata SOLO dal comando `flask migra-collegamento` (app.py): mai all'avvio,
    mai al primo uso. lock_timeout 5 s: se una tabella è occupata si ferma senza cambiare niente."""
    cur.execute("SET LOCAL lock_timeout = '5s'")
    for istruzione in SCHEMA:
        cur.execute(istruzione)


# ── Verifica della struttura effettiva (revisore 25/12 sera) ─────────────────────────────
# CREATE TABLE IF NOT EXISTS non corregge una tabella che esiste già con una struttura diversa:
# la salterebbe in silenzio. Il comando `flask migra-collegamento` quindi, DOPO assicura_schema,
# legge dal catalogo la struttura vera delle 6 tabelle e la confronta con questa; a ogni
# differenza annulla tutto e si ferma con un messaggio (non corregge nulla da sé).
# Si confrontano: colonne (nome, tipo esatto, NOT NULL), chiavi primarie, UNIQUE, chiavi esterne
# (colonne, tabella di arrivo, ON DELETE, DEFERRABLE), indici unici parziali (colonne e
# condizione), indici NON unici (revisione della migrazione D0, 25/12: nome, tabella, colonne in
# ordine, metodo di accesso, eventuale WHERE; anche quelli in più, non previsti) e i CHECK.
# CHECK (revisione del COMANDO D0, 26/12: il solo NUMERO non bastava, una tabella con lo stesso
# numero di CHECK ma espressioni diverse sarebbe passata): per ogni tabella l'insieme esatto delle
# coppie (nome del vincolo, definizione) — la definizione è pg_get_constraintdef(oid) con gli spazi
# ridotti a uno solo (_definizione_check). Testo verificato IDENTICO su Postgres 16.15 e 18.7 (la
# versione della produzione) con questo stesso SCHEMA; un CHECK in più, in meno, con un'altra
# espressione, con un altro nome o NOT VALID è una differenza. Si segnala anche il numero.
# Il test test_struttura_attesa_coincide_con_lo_schema garantisce che questa descrizione e
# SCHEMA dicano la stessa cosa.
_I, _T, _TS, _TA = "integer", "text", "timestamp with time zone", "text[]"
_CHECK_COLLEGAMENTO = frozenset({
    ('collegamento_account_ref_check',
     "CHECK ((account_ref ~ '^r[0-9]+\\.[0-9a-f]{32}$'::text))"),
    ('collegamento_ambiti_check',
     "CHECK (((cardinality(ambiti) >= 1) AND (ambiti <@ ARRAY['ricette:leggi'::text, 'sicurezza:leggi'::text])))"),
    ('collegamento_check',
     "CHECK (((stato = 'revocato'::text) = (revocato_il IS NOT NULL)))"),
    ('collegamento_cifra_attivita_id_check',
     'CHECK (((char_length(cifra_attivita_id) >= 1) AND (char_length(cifra_attivita_id) <= 100)))'),
    ('collegamento_cifra_conto_id_check',
     'CHECK (((char_length(cifra_conto_id) >= 1) AND (char_length(cifra_conto_id) <= 100)))'),
    ('collegamento_etichetta_account_check',
     'CHECK (((char_length(etichetta_account) >= 1) AND (char_length(etichetta_account) <= 320)))'),
    ('collegamento_etichetta_attivita_check',
     'CHECK (((char_length(etichetta_attivita) >= 1) AND (char_length(etichetta_attivita) <= 200)))'),
    ('collegamento_etichetta_conto_check',
     'CHECK (((char_length(etichetta_conto) >= 1) AND (char_length(etichetta_conto) <= 200)))'),
    ('collegamento_impronta_testo_check',
     "CHECK ((impronta_testo ~ '^[0-9a-f]{64}$'::text))"),
    ('collegamento_lingua_check',
     "CHECK ((lingua = ANY (ARRAY['it'::text, 'en'::text, 'es'::text])))"),
    ('collegamento_motivo_check',
     "CHECK ((motivo ~ '^[a-z_]{1,40}$'::text))"),
    ('collegamento_revocato_da_check',
     "CHECK ((revocato_da = ANY (ARRAY['titolare'::text, 'cifra'::text, 'automatica'::text, 'admin'::text])))"),
    ('collegamento_stato_check',
     "CHECK ((stato = ANY (ARRAY['attivo'::text, 'revocato'::text])))"),
    ('collegamento_tipo_consenso_check',
     "CHECK ((tipo_consenso = ANY (ARRAY['ordinario'::text, 'sostituzione'::text])))"),
    ('collegamento_versione_ambiti_check',
     "CHECK ((versione_ambiti ~ '^ambiti-v[0-9]+$'::text))"),
    ('collegamento_versione_testo_check',
     'CHECK (((char_length(versione_testo) >= 1) AND (char_length(versione_testo) <= 40)))'),
})
_CHECK_COLLEGAMENTO_TOKEN = frozenset({
    ('collegamento_token_check',
     'CHECK ((scade_il > emesso_il))'),
    ('collegamento_token_check1',
     'CHECK (((sostituito_da IS NULL) = (grazia_fino_al IS NULL)))'),
    ('collegamento_token_token_sha256_check',
     "CHECK ((token_sha256 ~ '^[0-9a-f]{64}$'::text))"),
})
_CHECK_COLLEGAMENTO_RICHIESTA = frozenset({
    ('collegamento_richiesta_ambiti_check',
     "CHECK (((cardinality(ambiti) >= 1) AND (ambiti <@ ARRAY['ricette:leggi'::text, 'sicurezza:leggi'::text])))"),
    ('collegamento_richiesta_check',
     'CHECK ((scade_il > creata_il))'),
    ('collegamento_richiesta_cifra_attivita_id_check',
     'CHECK (((char_length(cifra_attivita_id) >= 1) AND (char_length(cifra_attivita_id) <= 100)))'),
    ('collegamento_richiesta_cifra_conto_id_check',
     'CHECK (((char_length(cifra_conto_id) >= 1) AND (char_length(cifra_conto_id) <= 100)))'),
    ('collegamento_richiesta_esito_check',
     "CHECK ((esito = ANY (ARRAY['scambiata'::text, 'annullata'::text, 'sostituita'::text, 'verifica_fallita'::text, 'account_diverso'::text, 'revocata_dal_titolare'::text, 'consenso_alterato'::text])))"),
    ('collegamento_richiesta_etichetta_attivita_check',
     'CHECK (((char_length(etichetta_attivita) >= 1) AND (char_length(etichetta_attivita) <= 200)))'),
    ('collegamento_richiesta_etichetta_conto_check',
     'CHECK (((char_length(etichetta_conto) >= 1) AND (char_length(etichetta_conto) <= 200)))'),
    ('collegamento_richiesta_etichetta_referente_check',
     'CHECK ((char_length(etichetta_referente) <= 200))'),
    ('collegamento_richiesta_id_sha256_check',
     "CHECK ((id_sha256 ~ '^[0-9a-f]{64}$'::text))"),
    ('collegamento_richiesta_impronta_testo_check',
     "CHECK ((impronta_testo ~ '^[0-9a-f]{64}$'::text))"),
    ('collegamento_richiesta_ip_hmac_conferma_check',
     "CHECK ((ip_hmac_conferma ~ '^[0-9a-f]{64}$'::text))"),
    ('collegamento_richiesta_lingua_check',
     "CHECK ((lingua = ANY (ARRAY['it'::text, 'en'::text, 'es'::text])))"),
    ('collegamento_richiesta_metodo_sfida_check',
     "CHECK ((metodo_sfida = 'S256'::text))"),
    ('collegamento_richiesta_sfida_check',
     "CHECK ((sfida ~ '^[A-Za-z0-9_-]{43}$'::text))"),
    ('collegamento_richiesta_sigillo_consenso_check',
     "CHECK ((sigillo_consenso ~ '^[0-9a-f]{64}$'::text))"),
    ('collegamento_richiesta_versione_ambiti_check',
     "CHECK ((versione_ambiti ~ '^ambiti-v[0-9]+$'::text))"),
    ('collegamento_richiesta_versione_testo_check',
     'CHECK (((char_length(versione_testo) >= 1) AND (char_length(versione_testo) <= 40)))'),
})
_CHECK_COLLEGAMENTO_ACCESSI = frozenset({
    ('collegamento_accessi_ambito_check',
     "CHECK ((ambito ~ '^[a-z]{1,20}:[a-z]{1,20}$'::text))"),
    ('collegamento_accessi_categoria_check',
     "CHECK ((categoria = ANY (ARRAY['servizio_cifra'::text, 'azione_titolare'::text, 'rinnovo_revoca'::text, 'non_autorizzato'::text])))"),
    ('collegamento_accessi_codice_check',
     'CHECK (((codice >= 100) AND (codice <= 599)))'),
    ('collegamento_accessi_durata_ms_check',
     'CHECK ((durata_ms >= 0))'),
    ('collegamento_accessi_endpoint_check',
     "CHECK ((endpoint ~ '^/[A-Za-z0-9_/<>:.-]{0,199}$'::text))"),
    ('collegamento_accessi_esito_check',
     "CHECK ((esito = ANY (ARRAY['ok'::text, 'rifiutato'::text, 'errore'::text])))"),
    ('collegamento_accessi_impronta_check',
     "CHECK ((impronta ~ '^[0-9a-f]{12}$'::text))"),
    ('collegamento_accessi_ip_hmac_check',
     "CHECK ((ip_hmac ~ '^[0-9a-f]{64}$'::text))"),
    ('collegamento_accessi_meccanismo_check',
     "CHECK ((meccanismo = ANY (ARRAY['token'::text, 'sessione'::text, 'ponte'::text, 'nessuno'::text])))"),
    ('collegamento_accessi_motivo_check',
     "CHECK ((motivo ~ '^[a-z_]{1,40}$'::text))"),
    ('collegamento_accessi_risorsa_id_check',
     "CHECK ((risorsa_id ~ '^[A-Za-z0-9_.:-]{1,100}$'::text))"),
})
_CHECK_COLLEGAMENTO_LIMITI = frozenset({
    ('collegamento_limiti_chiave_check',
     "CHECK ((chiave ~ '^[a-z0-9]{1,12}:[a-z0-9:]{1,80}$'::text))"),
    ('collegamento_limiti_conteggio_check',
     'CHECK ((conteggio >= 0))'),
})
STRUTTURA_ATTESA = {
    "collegamento": {
        "colonne": (("id", _I, True), ("user_id", _I, True), ("cifra_conto_id", _T, True),
                    ("cifra_attivita_id", _T, True), ("etichetta_attivita", _T, True),
                    ("etichetta_conto", _T, True), ("ambiti", _TA, True), ("versione_ambiti", _T, True),
                    ("versione_testo", _T, True), ("lingua", _T, True), ("impronta_testo", _T, True),
                    ("stato", _T, True), ("creato_il", _TS, True), ("revocato_il", _TS, False),
                    ("revocato_da", _T, False), ("motivo", _T, False),
                    ("account_ref", _T, True), ("etichetta_account", _T, True), ("tipo_consenso", _T, True),
                    ("sostituisce_id", _I, False), ("accettato_il", _TS, False)),
        "chiavi": {("p", ("id",)),
                   ("f", ("sostituisce_id",), "collegamento", ("id",), "n", False, False)},
        "unici_parziali": {("collegamento_attivita_attiva", ("cifra_conto_id", "cifra_attivita_id"),
                            "stato='attivo'")},
        "indici": {("collegamento_utente", ("user_id", "id"), "btree", "")},
        "check": _CHECK_COLLEGAMENTO,
    },
    "collegamento_token": {
        "colonne": (("id", _I, True), ("collegamento_id", _I, True), ("token_sha256", _T, True),
                    ("emesso_il", _TS, True), ("scade_il", _TS, True), ("revocato_il", _TS, False),
                    ("sostituito_da", _I, False), ("grazia_fino_al", _TS, False),
                    ("ultimo_uso_il", _TS, False)),
        "chiavi": {("p", ("id",)), ("u", ("token_sha256",)),
                   ("f", ("collegamento_id",), "collegamento", ("id",), "c", False, False),
                   ("f", ("sostituito_da",), "collegamento_token", ("id",), "a", True, True)},
        "unici_parziali": {("collegamento_token_testa", ("collegamento_id",),
                            "revocato_ilisnullandsostituito_daisnull")},
        "indici": set(),
        "check": _CHECK_COLLEGAMENTO_TOKEN,
    },
    "collegamento_richiesta": {
        "colonne": (("id_sha256", _T, True), ("sfida", _T, True), ("metodo_sfida", _T, True),
                    ("cifra_conto_id", _T, True), ("cifra_attivita_id", _T, True),
                    ("etichetta_attivita", _T, True), ("etichetta_conto", _T, True),
                    ("etichetta_referente", _T, False), ("ambiti", _TA, True),
                    ("versione_ambiti", _T, True), ("versione_testo", _T, False), ("lingua", _T, False),
                    ("impronta_testo", _T, False), ("creata_il", _TS, True), ("scade_il", _TS, True),
                    ("confermata_da", _I, False), ("confermata_il", _TS, False),
                    ("usata_il", _TS, False), ("collegamento_id", _I, False),
                    ("sostituisci_account", "boolean", True), ("esito", _T, False),
                    ("ip_hmac_conferma", _T, False), ("sigillo_consenso", _T, False)),
        "chiavi": {("p", ("id_sha256",)),
                   ("f", ("collegamento_id",), "collegamento", ("id",), "n", False, False)},
        "unici_parziali": set(),
        "indici": set(),
        "check": _CHECK_COLLEGAMENTO_RICHIESTA,
    },
    "collegamento_accessi": {
        "colonne": (("id", "bigint", True), ("ts", _TS, True), ("categoria", _T, True),
                    ("collegamento_id", _I, False), ("impronta", _T, False), ("meccanismo", _T, True),
                    ("ambito", _T, False), ("endpoint", _T, False), ("risorsa_id", _T, False),
                    ("esito", _T, True), ("codice", _I, False), ("motivo", _T, False),
                    ("durata_ms", _I, False), ("ip_hmac", _T, False)),
        "chiavi": {("p", ("id",)),
                   ("f", ("collegamento_id",), "collegamento", ("id",), "n", False, False)},
        "unici_parziali": set(),
        "indici": {("collegamento_accessi_coll", ("collegamento_id", "ts"), "btree", ""),
                   ("collegamento_accessi_ts", ("ts",), "btree", "")},
        "check": _CHECK_COLLEGAMENTO_ACCESSI,
    },
    "collegamento_limiti": {
        "colonne": (("chiave", _T, True), ("finestra", _TS, True), ("conteggio", _I, True)),
        "chiavi": {("p", ("chiave", "finestra"))},
        "unici_parziali": set(),
        "indici": set(),
        "check": _CHECK_COLLEGAMENTO_LIMITI,
    },
    "collegamento_avviso_reset": {
        "colonne": (("user_id", _I, True), ("creato_il", _TS, True)),
        "chiavi": {("p", ("user_id",))},
        "unici_parziali": set(),
        "indici": set(),
        "check": frozenset(),
    },
}

_SQL_NS = "(SELECT oid FROM pg_namespace WHERE nspname = current_schema())"
_SQL_COLONNE = (
    "SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull "
    "FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid "
    "WHERE c.relnamespace = " + _SQL_NS + " AND c.relkind = 'r' AND c.relname = ANY(%s) "
    "AND a.attnum > 0 AND NOT a.attisdropped ORDER BY c.relname, a.attnum")
_SQL_CHIAVI = (
    "SELECT c.relname, k.contype, "
    "ARRAY(SELECT a.attname FROM unnest(k.conkey) WITH ORDINALITY u(n, i) JOIN pg_attribute a "
    "      ON a.attrelid = k.conrelid AND a.attnum = u.n ORDER BY u.i), "
    "f.relname, "
    "ARRAY(SELECT a.attname FROM unnest(k.confkey) WITH ORDINALITY u(n, i) JOIN pg_attribute a "
    "      ON a.attrelid = k.confrelid AND a.attnum = u.n ORDER BY u.i), "
    "k.confdeltype, k.condeferrable, k.condeferred "
    "FROM pg_constraint k JOIN pg_class c ON c.oid = k.conrelid LEFT JOIN pg_class f ON f.oid = k.confrelid "
    "WHERE k.contype IN ('p', 'u', 'f') AND c.relnamespace = " + _SQL_NS + " AND c.relname = ANY(%s)")
# CHECK: nome e definizione (revisione del COMANDO D0, 26/12)
_SQL_CHECK = (
    "SELECT c.relname, k.conname, pg_get_constraintdef(k.oid) "
    "FROM pg_constraint k JOIN pg_class c ON c.oid = k.conrelid "
    "WHERE k.contype = 'c' AND c.relnamespace = " + _SQL_NS + " AND c.relname = ANY(%s)")
_SQL_UNICI_PARZIALI = (
    "SELECT c.relname, i.relname, "
    "ARRAY(SELECT a.attname FROM unnest(x.indkey::int2[]) WITH ORDINALITY u(n, o) JOIN pg_attribute a "
    "      ON a.attrelid = x.indrelid AND a.attnum = u.n ORDER BY u.o), "
    "pg_get_expr(x.indpred, x.indrelid) "
    "FROM pg_index x JOIN pg_class i ON i.oid = x.indexrelid JOIN pg_class c ON c.oid = x.indrelid "
    "WHERE x.indisunique AND NOT EXISTS (SELECT 1 FROM pg_constraint k WHERE k.conindid = x.indexrelid) "
    "AND c.relnamespace = " + _SQL_NS + " AND c.relname = ANY(%s)")
# Indici NON unici (revisione della migrazione D0): tutte le colonne di indkey in ordine (anche
# le INCLUDE), per nome da pg_attribute come negli altri controlli; solo per una colonna-
# espressione (attnum 0) il testo di pg_get_indexdef(indice, k, true). Metodo di accesso da
# pg_am; condizione nella stessa forma di _condizione().
_SQL_INDICI = (
    "SELECT c.relname, i.relname, "
    "ARRAY(SELECT coalesce(a.attname::text, pg_get_indexdef(x.indexrelid, u.o::int, true)) "
    "      FROM unnest(x.indkey::int2[]) WITH ORDINALITY u(n, o) LEFT JOIN pg_attribute a "
    "      ON a.attrelid = x.indrelid AND a.attnum = u.n AND u.n > 0 ORDER BY u.o), "
    "am.amname, pg_get_expr(x.indpred, x.indrelid) "
    "FROM pg_index x JOIN pg_class i ON i.oid = x.indexrelid JOIN pg_class c ON c.oid = x.indrelid "
    "JOIN pg_am am ON am.oid = i.relam "
    "WHERE NOT x.indisunique AND c.relnamespace = " + _SQL_NS + " AND c.relname = ANY(%s)")


def _condizione(testo):
    """Condizione di un indice parziale senza spazi, parentesi e «::text» (forma stabile)."""
    return re.sub(r"[\s()]|::text", "", (testo or "").lower())


def _definizione_check(testo):
    """Definizione di un CHECK (pg_get_constraintdef) con ogni sequenza di spazi ridotta a uno."""
    return re.sub(r"\s+", " ", testo or "").strip()


def leggi_struttura(cur):
    """Struttura vera delle 6 tabelle, letta dal catalogo, nella forma di STRUTTURA_ATTESA."""
    tab = list(TABELLE)
    vera = {}
    cur.execute(_SQL_COLONNE, (tab,))
    for t, col, tipo, nn in cur.fetchall():
        vera.setdefault(t, {"colonne": [], "chiavi": set(), "unici_parziali": set(), "indici": set(), "check": set()})
        vera[t]["colonne"].append((col, tipo, bool(nn)))
    cur.execute(_SQL_CHIAVI, (tab,))
    for t, tipo, cols, arrivo, cols_arrivo, del_tipo, differibile, differito in cur.fetchall():
        if t not in vera:
            continue
        if tipo == "f":
            vera[t]["chiavi"].add(("f", tuple(cols), arrivo, tuple(cols_arrivo), del_tipo,
                                   bool(differibile), bool(differito)))
        else:
            vera[t]["chiavi"].add((tipo, tuple(cols)))
    cur.execute(_SQL_CHECK, (tab,))
    for t, nome, definizione in cur.fetchall():
        if t in vera:
            vera[t]["check"].add((nome, _definizione_check(definizione)))
    cur.execute(_SQL_UNICI_PARZIALI, (tab,))
    for t, nome, cols, cond in cur.fetchall():
        if t in vera:
            vera[t]["unici_parziali"].add((nome, tuple(cols), _condizione(cond)))
    cur.execute(_SQL_INDICI, (tab,))
    for t, nome, cols, metodo, cond in cur.fetchall():
        if t in vera:
            vera[t]["indici"].add((nome, tuple(cols), metodo, _condizione(cond)))
    for t in vera:
        vera[t]["colonne"] = tuple(vera[t]["colonne"])
    return vera


def verifica_schema(cur):
    """Elenco delle differenze tra la struttura vera e STRUTTURA_ATTESA ([] = tutto conforme)."""
    vera = leggi_struttura(cur)
    diff = []
    for t, attesa in STRUTTURA_ATTESA.items():
        if t not in vera:
            diff.append("%s: tabella mancante" % t)
            continue
        v = vera[t]
        col_v = {c: (tipo, nn) for c, tipo, nn in v["colonne"]}
        col_a = {c: (tipo, nn) for c, tipo, nn in attesa["colonne"]}
        for c in col_a:
            if c not in col_v:
                diff.append("%s.%s: colonna mancante" % (t, c))
            elif col_v[c][0] != col_a[c][0]:
                diff.append("%s.%s: tipo %s, atteso %s" % (t, c, col_v[c][0], col_a[c][0]))
            elif col_v[c][1] != col_a[c][1]:
                diff.append("%s.%s: NOT NULL %s, atteso %s" % (t, c, col_v[c][1], col_a[c][1]))
        for c in col_v:
            if c not in col_a:
                diff.append("%s.%s: colonna in più, non prevista" % (t, c))
        for k in sorted(attesa["chiavi"] - v["chiavi"], key=repr):
            diff.append("%s: vincolo chiave mancante o diverso %s" % (t, k))
        for k in sorted(v["chiavi"] - attesa["chiavi"], key=repr):
            diff.append("%s: vincolo chiave non previsto %s" % (t, k))
        for k in sorted(attesa["unici_parziali"] - v["unici_parziali"], key=repr):
            diff.append("%s: indice unico mancante o diverso %s" % (t, k))
        for k in sorted(v["unici_parziali"] - attesa["unici_parziali"], key=repr):
            diff.append("%s: indice unico non previsto %s" % (t, k))
        for k in sorted(attesa["indici"] - v["indici"], key=repr):
            diff.append("%s: indice mancante o diverso %s" % (t, k))
        for k in sorted(v["indici"] - attesa["indici"], key=repr):
            diff.append("%s: indice non previsto %s" % (t, k))
        if len(v["check"]) != len(attesa["check"]):
            diff.append("%s: %d vincoli CHECK, attesi %d" % (t, len(v["check"]), len(attesa["check"])))
        for k in sorted(attesa["check"] - v["check"]):
            diff.append("%s: CHECK mancante o diverso %s" % (t, k))
        for k in sorted(v["check"] - attesa["check"]):
            diff.append("%s: CHECK non previsto %s" % (t, k))
    return diff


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


# ── A1: serializzazione per attività e per account (addendum A) ─────────────────────────
# Ordine globale, sempre crescente (nessuna operazione lo prende al contrario):
#   L1 attività (advisory) → L2 account (advisory) → L3 utenti FOR KEY SHARE (auth.blocca_account)
#   → L4 collegamento_richiesta FOR UPDATE → L5 collegamento FOR UPDATE (per id) → L6 token.
# Chi prende cosa: /avvia L1→L4; /conferma e /annulla L1→L2→L3→L4; /scambia L1→L2→L3→L4→L5→L6;
# /accetta, Scollega, revoca da Cifra, rinnovo L5→L6; revoca totale L2→L3→L4→L5→L6.
# La cancellazione dell'account resta utenti FOR UPDATE → collegamenti → richieste (non prende
# lucchetti advisory, quindi non aspetta niente che chi tiene L1/L2 senza L3 possa tenere).
# Forma a DUE int4 di pg_advisory_xact_lock: per la documentazione di PostgreSQL non si
# sovrappone alla forma a un bigint, l'unica già usata (quaderno_unico.py). Una collisione di k
# costa un'attesa, non uno stallo: nessuna transazione prende due L1.
CLASSE_ATTIVITA = 31001
CLASSE_ACCOUNT = 31002
ORDINE_LUCCHETTI_A1 = ("L1 attività", "L2 account", "L3 utenti FOR KEY SHARE", "L4 richiesta FOR UPDATE",
                       "L5 collegamento FOR UPDATE per id", "L6 token")


def chiave_attivita(cifra_conto_id, cifra_attivita_id):
    """k di L1: i primi 4 byte (int4 con segno) di SHA-256(utf8("cifra" 0x1F conto 0x1F attivita)).
    0x1F non è ammesso negli id (regex di M2): la codifica non è ambigua."""
    testo = "cifra\x1f%s\x1f%s" % (cifra_conto_id, cifra_attivita_id)
    return int.from_bytes(hashlib.sha256(testo.encode("utf-8")).digest()[:4], "big", signed=True)


def blocca_attivita(cur, cifra_conto_id, cifra_attivita_id):
    """L1, fino alla fine della transazione."""
    cur.execute("SELECT pg_advisory_xact_lock(%s, %s)",
                (CLASSE_ATTIVITA, chiave_attivita(cifra_conto_id, cifra_attivita_id)))


def blocca_account_l2(cur, user_id):
    """L2, fino alla fine della transazione (non tocca la riga utenti: piano e profilo liberi)."""
    cur.execute("SELECT pg_advisory_xact_lock(%s, %s)", (CLASSE_ACCOUNT, int(user_id)))


# ── A1: identità restituita a Cifra e sigillo del consenso (addendum B e C) ─────────────
# Chiave DEDICATA MATTER_CIFRA_REF_CHIAVE (32 byte casuali in base64url, solo variabile
# d'ambiente), separata da ADMIN_SECRET. Mancante, illeggibile o sotto i 32 byte: le rotte che ne
# hanno bisogno rispondono 503 e non nasce niente (fail-closed). HKDF-SHA256 (RFC 5869) con salt
# e info espliciti: info diverse → chiavi indipendenti. È una chiave di pseudonimo, stabile: si
# ruota solo se trapela, passando a v2 (nuova info, prefisso "r2."), mai una tabella vecchio↔nuovo.
VARIABILE_CHIAVE_REF = "MATTER_CIFRA_REF_CHIAVE"
HKDF_SALT = b"matter-d0-collegamento"
HKDF_INFO_REF = b"cifra|account-ref|v1"
HKDF_INFO_SIGILLO = b"cifra|sigillo-consenso|v1"
VERSIONE_REF = "r1."
_RE_REF = re.compile(r"r[0-9]+\.[0-9a-f]{32}")
_RE_B64URL = re.compile(r"[A-Za-z0-9_-]+={0,2}")


class ChiaveRefMancante(RuntimeError):
    """MATTER_CIFRA_REF_CHIAVE assente, illeggibile o più corta di 32 byte → 503."""


def hkdf_sha256(ikm, salt, info, lunghezza=32):
    """HKDF-SHA256 (RFC 5869 §2.2–2.3): estrazione con salt, espansione con info."""
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    okm, t, i = b"", b"", 1
    while len(okm) < lunghezza:
        t = hmac.new(prk, t + info + bytes([i]), hashlib.sha256).digest()
        okm += t
        i += 1
    return okm[:lunghezza]


def _chiave_ref_grezza():
    import base64
    grezzo = (os.environ.get(VARIABILE_CHIAVE_REF) or "").strip()
    if not grezzo or not _RE_B64URL.fullmatch(grezzo):
        raise ChiaveRefMancante()
    try:
        ikm = base64.urlsafe_b64decode(grezzo + "=" * (-len(grezzo.rstrip("=")) % 4))
    except Exception:
        raise ChiaveRefMancante()
    if len(ikm) < 32:
        raise ChiaveRefMancante()
    return ikm


def chiavi_identita():
    """(K_ref, K_sigillo), 32 byte ciascuna. ChiaveRefMancante se la chiave non è utilizzabile."""
    ikm = _chiave_ref_grezza()
    return (hkdf_sha256(ikm, HKDF_SALT, HKDF_INFO_REF), hkdf_sha256(ikm, HKDF_SALT, HKDF_INFO_SIGILLO))


def account_ref(user_id, k_ref=None):
    """"r1." + 32 cifre esadecimali minuscole: i primi 16 byte di HMAC-SHA256(K_ref,
    utf8("v1|cifra|" + user_id in decimale, senza zeri iniziali)). Stabile, opaco, solo per Cifra."""
    k = k_ref if k_ref is not None else chiavi_identita()[0]
    dati = ("v1|cifra|%d" % int(user_id)).encode("utf-8")
    return VERSIONE_REF + hmac.new(k, dati, hashlib.sha256).digest()[:16].hex()


def etichetta_account(email):
    """Etichetta riconoscibile, NON autentica niente: email in NFC minuscola, le prime 2 lettere
    della parte locale (1 se è lunga al massimo 2), «•••@», dominio. Generata da Matter, mai
    scelta dall'utente."""
    import unicodedata
    e = unicodedata.normalize("NFC", (email or "").strip()).lower()
    locale, chiocciola, dominio = e.rpartition("@")
    if not chiocciola or not locale or not dominio:
        return "•••"
    inizio = locale[:1] if len(locale) <= 2 else locale[:2]
    return (inizio + "•••@" + dominio)[:320]


def forma_canonica_sigillo(ric):
    """JSON con chiavi ordinate dei campi che il consenso fissa (addendum B)."""
    import json
    return json.dumps({
        "id_sha256": ric["id_sha256"], "confermata_da": int(ric["confermata_da"]),
        "sostituisci_account": bool(ric["sostituisci_account"]),
        "cifra_conto_id": ric["cifra_conto_id"], "cifra_attivita_id": ric["cifra_attivita_id"],
        "ambiti": sorted(ric["ambiti"]), "versione_ambiti": ric["versione_ambiti"],
        "versione_testo": ric["versione_testo"], "lingua": ric["lingua"],
        "impronta_testo": ric["impronta_testo"],
    }, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sigillo_consenso(ric, k_sigillo=None):
    """HMAC-SHA256(K_sigillo, forma canonica), 64 cifre esadecimali. Scritto alla conferma,
    ricalcolato allo scambio: se il tipo o un altro campo cambia dopo il consenso, anche
    direttamente nel database, non coincide più."""
    k = k_sigillo if k_sigillo is not None else chiavi_identita()[1]
    return hmac.new(k, forma_canonica_sigillo(ric).encode("utf-8"), hashlib.sha256).hexdigest()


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


def chiave_401_collegamento(collegamento_id):
    """Contatore dei 401 di un collegamento. Sta sotto «coll:<id>:», così la cancellazione
    dell'account (cancellazione_account.py, «coll:%d:%%») lo toglie con gli altri contatori."""
    return "coll:%d:rif401" % int(collegamento_id)


def conta_rifiuto_401(cur, ip_h, collegamento_id=None):
    """Ammette un rifiuto 401 e lo conta, in UN'UNICA istruzione atomica: il limite lo applica
    l'UPSERT di consuma() (revisore 25/12 sera: prima il limite era 10**9 e la garanzia stava solo
    nel controllo preventivo, superabile da richieste simultanee che leggono entrambe 29).
    Quale contatore (revisore 25/12 su #864):
      - collegamento_id None (token assente, malformato o sconosciuto: tentativo alla cieca)
        → per IP (HMAC), LIMITE_401_IP;
      - collegamento_id dato (token riconosciuto: il suo sha256 esiste nel database, ma il token
        è scaduto, revocato, sostituito, o il collegamento è revocato o l'account non è attivo)
        → per collegamento, LIMITE_401_COLLEGAMENTO. Il contatore per IP NON cambia.
    Restituisce (ammesso, secondi_di_attesa): se NON ammesso il contatore non cambia e il
    chiamante risponde 429 troppi_rifiuti, non 401. Così nella finestra i 401 sono al massimo
    il limite del loro contatore anche sotto concorrenza."""
    if collegamento_id is None:
        chiave, limite = "rif401:" + ip_h, LIMITE_401_IP
    else:
        chiave, limite = chiave_401_collegamento(collegamento_id), LIMITE_401_COLLEGAMENTO
    cur.execute("SAVEPOINT conta401")
    ammesso, attesa = consuma(cur, chiave, 1, limite, FINESTRA_IP_SECONDI)
    cur.execute("RELEASE SAVEPOINT conta401")
    return ammesso, attesa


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


_SQL_VECCHIE = "FROM collegamento_accessi WHERE ts < now() - make_interval(days => %s)"


def pulisci_registro(cur, prova=False):
    """Conservazione (provvisoria): righe più vecchie di CONSERVAZIONE_REGISTRO_GIORNI.
    Eseguita SOLO a mano col comando `flask pulisci-registro-collegamento` (app.py), mai
    pianificata in automatico. Restituisce il numero di righe (da cancellare, con `prova`)."""
    if prova:
        cur.execute("SELECT count(*) " + _SQL_VECCHIE, (CONSERVAZIONE_REGISTRO_GIORNI,))
        return cur.fetchone()[0]
    cur.execute("DELETE " + _SQL_VECCHIE, (CONSERVAZIONE_REGISTRO_GIORNI,))
    return cur.rowcount


# ── Avviso dopo il reset della password (riserva 2 del revisore su M2) ───────────────────

def segna_avviso_reset(cur, email):
    """Dentro la transazione del reset: se l'account ha collegamenti attivi, una riga in
    collegamento_avviso_reset (o la data rinnovata). SAVEPOINT: se le tabelle del collegamento
    non ci sono (migrazione non eseguita) il reset va avanti uguale. Restituisce True se segnato."""
    cur.execute("SAVEPOINT avviso_reset")
    try:
        cur.execute(
            "INSERT INTO collegamento_avviso_reset (user_id) SELECT u.id FROM utenti u "
            "WHERE lower(u.email) = lower(%s) AND EXISTS (SELECT 1 FROM collegamento c "
            "WHERE c.user_id = u.id AND c.stato = 'attivo') "
            "ON CONFLICT (user_id) DO UPDATE SET creato_il = now()", (email,))
        segnato = cur.rowcount == 1
        cur.execute("RELEASE SAVEPOINT avviso_reset")
        return segnato
    except Exception as e:
        cur.execute("ROLLBACK TO SAVEPOINT avviso_reset")
        print("[collegamento] avviso reset non segnato: %s" % type(e).__name__)
        return False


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
    "troppi_articoli": 400, "articoli_non_validi": 400, "troppe_richieste": 429,
    "troppi_rifiuti": 429, "servizio_non_disponibile": 503,
    # D0 M3, ponte (motivi nel registro; verso Cifra escono come autenticazione_richiesta, il
    # codice del contratto v0 per «credenziale assente o non valida», tabella D-N1):
    "ponte_chiuso": 401, "ponte_account_collegato": 401,
    # A1 punto D: collegamento non ancora accettato da Cifra (le 6 rotte e il rinnovo)
    "accettazione_mancante": 403,
}
_CODICE_PUBBLICO = {"ponte_chiuso": "autenticazione_richiesta",
                    "ponte_account_collegato": "autenticazione_richiesta"}
# Testi propri di un codice (prevalgono su quelli per stato HTTP).
_TESTI_CODICE = {
    "articoli_non_validi": {"it": "Numero di articoli non valido.",
                            "en": "Invalid number of items.",
                            "es": "Número de artículos no válido."},
    "accettazione_mancante": {"it": "Non valutabile: il collegamento non è ancora stato accettato in Cifra.",
                              "en": "Not assessable: the connection has not been accepted in Cifra yet.",
                              "es": "No evaluable: la conexión aún no ha sido aceptada en Cifra."},
}
# Q1 del revisore (D0 v2 §4, §6): senza collegamento valido né ponte Cifra mostra
# «Non valutabile: collega Matter», NON «Matter non raggiungibile». Per questo ogni 401 e 403 del
# decoratore porta «azione»: "collega_matter" e «valutabile»: false; 5xx e timeout restano
# «non raggiungibile» (contratto v0, tabella degli errori).
_TESTI = {
    "it": {401: "Non valutabile: collega Matter.",
           403: "Non valutabile: collega Matter (serve un nuovo consenso del titolare).",
           400: "Troppi articoli in una sola richiesta (massimo %d)." % MAX_ARTICOLI_BATCH,
           429: "Troppe richieste in poco tempo. Riprova più tardi.",
           503: "Servizio momentaneamente non disponibile. Riprova tra poco."},
    "en": {401: "Not assessable: connect Matter.",
           403: "Not assessable: connect Matter (the owner must consent again).",
           400: "Too many items in one request (maximum %d)." % MAX_ARTICOLI_BATCH,
           429: "Too many requests. Try again later.",
           503: "Service temporarily unavailable. Try again shortly."},
    "es": {401: "No evaluable: conecta Matter.",
           403: "No evaluable: conecta Matter (el titular debe consentir de nuevo).",
           400: "Demasiados artículos en una sola petición (máximo %d)." % MAX_ARTICOLI_BATCH,
           429: "Demasiadas peticiones. Inténtalo más tarde.",
           503: "Servicio no disponible por el momento. Inténtalo en breve."},
}
AZIONE_COLLEGA = "collega_matter"


def _rifiuto(codice, attesa=None):
    from flask import jsonify, request
    from cifra_utils import CONTRATTO_VERSIONE
    lingua = (request.headers.get("Accept-Language") or "")[:2].lower()
    stato = _STATO[codice]
    if codice in _TESTI_CODICE:
        testo = _TESTI_CODICE[codice].get(lingua, _TESTI_CODICE[codice]["it"])
    else:
        testo = _TESTI.get(lingua, _TESTI["it"])[stato]
    corpo = {"errore": testo, "codice": _CODICE_PUBBLICO.get(codice, codice), "rif": None,
             "contratto": CONTRATTO_VERSIONE}
    if stato in (401, 403):
        corpo.update(azione=AZIONE_COLLEGA, valutabile=False)
    r = jsonify(corpo)
    r.status_code = stato
    r.headers["Cache-Control"] = "no-store"
    r.headers["X-Matter-Contratto"] = CONTRATTO_VERSIONE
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
    "t.scade_il, now(), c.user_id, c.ambiti, c.versione_ambiti, u.attivo, c.accettato_il "
    "FROM collegamento_token t JOIN collegamento c ON c.id = t.collegamento_id "
    "LEFT JOIN utenti u ON u.id = c.user_id WHERE t.token_sha256 = %s")


def richiede_collegamento(ambito, articoli=None):
    """Decoratore UNICO per il perimetro Cifra, applicato da M3 alle 6 rotte di AMBITI.
    `ambito` deve essere concedibile nella versione corrente (altrimenti errore all'import).
    `articoli`: funzione(request) → numero di articoli; se c'è, la rotta è un batch (limite
    proprio, oltre MAX_ARTICOLI_BATCH 400, peso N sugli articoli). Deve dare un int ≥ 1: zero,
    negativi, testo, decimali o bool = 400 articoli_non_validi, prima di ogni lavoro.
    Ordine: limite dei rifiuti per IP → token dall'intestazione → database (nessuna cache) →
    matrice di validità → account attivo → collegamento accettato (A1, altrimenti 403
    accettazione_mancante) → ambito e versione → peso → limiti → registro → rotta.
    Ogni rifiuto avviene PRIMA della rotta. Database giù o ADMIN_SECRET assente: 503.

    PONTE (D0 M3, D0 v2 §3): senza token mtc1_, la chiave di servizio nell'intestazione vale
    SOLO mentre ponte_cifra.aperto(). Per «ricette:leggi» serve anche X-User-Email, tra le email
    di MATTER_CIFRA_EMAIL_CONSENTITE (#850), di un account attivo SENZA collegamenti attivi (per un
    account già collegato la via vecchia è chiusa subito). Peso del batch e 400 oltre 200
    articoli anche sul ponte; i limiti al minuto per collegamento no (il ponte non ha un
    collegamento). Ogni chiamata ponte ha la sua riga nel registro (meccanismo «ponte») e le
    intestazioni Deprecation e Sunset. La rotta riceve in g.collegamento id None e meccanismo «ponte».

    REVOCA CONCORRENTE (revisore 25/12 sera), comportamento voluto e documentato: il decoratore
    verifica il token e fa COMMIT (registro e ultimo uso) PRIMA di eseguire la rotta, e non tiene
    lucchetti mentre la rotta lavora. Quindi:
      - una revoca (o scadenza, o sostituzione) vale per OGNI richiesta che arriva al decoratore
        dopo il commit della revoca: risposta 401, rotta mai eseguita;
      - una richiesta GIÀ autorizzata, la cui rotta è in corso quando la revoca viene scritta,
        NON viene interrotta: termina e consegna la sua risposta (al massimo la durata di una
        lettura). La revoca non aspetta quella richiesta (nessun lucchetto in comune).
    Non si promette che la revoca interrompa le letture già in corso."""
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


def _con_intestazioni_ponte(risposta):
    import ponte_cifra
    for k, v in ponte_cifra.intestazioni().items():
        risposta.headers[k] = v
    return risposta


def _esegui(vista, ambito, articoli, args, kwargs):
    from flask import g, make_response
    t0 = time.monotonic()
    token = _token_da_intestazione()
    ponte = False
    if token is None:
        # via vecchia: la chiave di servizio, confrontata a tempo costante (cifra_utils), anche
        # prima di sapere se c'è il database. Un valore che comincia con mtc1_ non è mai la chiave.
        import cifra_utils
        cred = cifra_utils.bearer_da_richiesta()
        ponte = bool(cred) and not cred.startswith(PREFISSO_TOKEN) and cifra_utils.chiave_servizio_ok(cred)
    esito = _autorizza(ambito, articoli, token, ponte, t0)
    if not isinstance(esito, dict):
        return _con_intestazioni_ponte(esito) if ponte else esito
    g.collegamento = types.MappingProxyType(esito["contesto"])
    codice_finale = 500
    try:
        risposta = make_response(vista(*args, **kwargs))
        codice_finale = risposta.status_code
        return _con_intestazioni_ponte(risposta) if ponte else risposta
    finally:
        _chiudi_riga(esito["id_riga"], codice_finale, int((time.monotonic() - t0) * 1000))


def _autorizza(ambito, articoli, token, ponte, t0):
    """La risposta di rifiuto, oppure {"contesto": …, "id_riga": …} se la richiesta passa."""
    from flask import request
    from config import DATABASE_URL
    endpoint, risorsa = _schema_endpoint(), _risorsa_id()
    if not DATABASE_URL:
        return _rifiuto("servizio_non_disponibile")
    try:
        ip_h = ip_hmac()
    except ChiaveMancante:
        print("[collegamento] ADMIN_SECRET assente: rifiuto 503")
        return _rifiuto("servizio_non_disponibile")
    imp = impronta(token) if token else None
    meccanismo = "token" if token else ("ponte" if ponte else "nessuno")

    def ms():
        return int((time.monotonic() - t0) * 1000)

    try:
        with _db.connessione() as conn:
            cur = conn.cursor()

            def rifiuta(codice, categoria="non_autorizzato", coll_id=None, attesa=None, conta_401=True):
                stato = _STATO[codice]
                if stato == 401 and conta_401:
                    # la GARANZIA del limite: l'UPSERT atomico. Oltre il limite → 429, non 401.
                    # coll_id c'è solo se il token è riconosciuto: allora conta il collegamento,
                    # non l'IP (token sconosciuto o assente: coll_id None → per IP).
                    ammesso, att = conta_rifiuto_401(cur, ip_h, coll_id)
                    if not ammesso:
                        codice, attesa, categoria = "troppi_rifiuti", att, "non_autorizzato"
                        stato = _STATO[codice]
                registra_accesso(cur, categoria, meccanismo, "rifiutato",
                                 codice=stato, motivo=codice, collegamento_id=coll_id,
                                 impronta_token=imp, ambito=ambito, endpoint=endpoint,
                                 risorsa_id=risorsa, durata_ms=ms(), ip_h=ip_h)
                conn.commit()
                return _rifiuto(codice, attesa)

            def peso():
                """Numero di articoli (1 se non è un batch) o il codice del rifiuto."""
                if articoli is None:
                    return 1
                n = articoli(request)
                # solo interi veri ≥ 1: niente costo nullo o negativo, niente testo, decimali o bool
                if type(n) is not int or n < 1:
                    return "articoli_non_validi"
                if n > MAX_ARTICOLI_BATCH:
                    return "troppi_articoli"
                return n

            # 1) troppi 401 da questo IP: 429 prima di guardare il token. SOLO un'ottimizzazione
            #    (evita la lettura del token): sotto concorrenza più richieste possono leggere 29;
            #    il limite lo garantisce conta_rifiuto_401() dentro rifiuta().
            if conteggio(cur, "rif401:" + ip_h, FINESTRA_IP_SECONDI) >= LIMITE_401_IP:
                cur.execute(_SQL_ATTESA, {"f": FINESTRA_IP_SECONDI})
                return rifiuta("troppi_rifiuti", attesa=cur.fetchone()[0], conta_401=False)
            if ponte:
                return _autorizza_ponte(cur, conn, ambito, rifiuta, peso, imp, endpoint, risorsa, ip_h)
            # 2) token solo dall'intestazione
            if not token:
                return rifiuta("autenticazione_richiesta")
            # 3) database, ogni volta: nessuna cache della validità
            cur.execute(_SQL_TOKEN, (sha256_hex(token),))
            riga = cur.fetchone()
            if not riga:
                return rifiuta("token_sconosciuto")
            (tok_id, coll_id, stato_c, revocato_il, sostituito_da, grazia, scade_il, adesso,
             user_id, ambiti_c, versione_c, attivo, accettato_il) = riga
            # 4) matrice di validità, uso «lettura» (il token in grazia legge)
            esito = valuta_token(stato_c, revocato_il, sostituito_da, grazia, scade_il, adesso)
            if esito:
                return rifiuta(esito, coll_id=coll_id)
            if attivo is not True:
                return rifiuta("account_non_attivo", coll_id=coll_id)
            # 4b) A1 punto D: finché Cifra non ha accettato il collegamento (POST /accetta) il
            #     token non apre niente. 403, non 401: non conta nei limiti dei rifiuti.
            if accettato_il is None:
                return rifiuta("accettazione_mancante", coll_id=coll_id)
            # 5) ambito e versione consentita dal collegamento
            if ambito not in (ambiti_c or []):
                return rifiuta("fuori_ambito", coll_id=coll_id)
            tabella = AMBITI.get(versione_c)
            if tabella is None or request.endpoint not in tabella.get(ambito, frozenset()):
                return rifiuta("consenso_da_rinnovare", coll_id=coll_id)
            # 6) peso, prima di qualunque lavoro
            n = peso()
            if isinstance(n, str):
                return rifiuta(n, categoria="servizio_cifra", coll_id=coll_id)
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
    return {"id_riga": id_riga, "contesto": {
        "id": coll_id, "user_id": user_id, "ambito": ambito, "versione_ambiti": versione_c,
        "token_id": tok_id, "impronta": imp, "articoli": n, "meccanismo": "token"}}


def _autorizza_ponte(cur, conn, ambito, rifiuta_base, peso, imp, endpoint, risorsa, ip_h):
    """Via vecchia (chiave di servizio già verificata) durante il ponte. Rifiuto o contesto.
    I suoi 401 NON contano nel limite dei rifiuti per IP (LIMITE_401_IP): quel limite frena chi
    indovina token, e qui il chiamante ha già dimostrato la chiave. Contarli farebbe arrivare
    al 429 l'unico IP dei server di Cifra, bloccando anche le chiamate col token."""
    from flask import request
    import cifra_utils
    import ponte_cifra

    def rifiuta(codice, **kw):
        return rifiuta_base(codice, conta_401=False, **kw)
    if not ponte_cifra.aperto():
        return rifiuta("ponte_chiuso")                       # data passata o variabile assente
    user_id = None
    if ambito == "ricette:leggi":
        email = (request.headers.get("X-User-Email") or "").strip().lower()
        if not email:
            return rifiuta("autenticazione_richiesta")
        if email not in cifra_utils._email_cifra_consentite():
            # #850: fuori elenco 403 «collegamento_non_autorizzato» (forma del contratto v0), PRIMA
            # di guardare gli utenti; nel registro solo il motivo, mai l'email.
            registra_accesso(cur, "non_autorizzato", "ponte", "rifiutato", codice=403,
                             motivo="email_non_consentita", ambito=ambito, endpoint=endpoint,
                             risorsa_id=risorsa, ip_h=ip_h)
            conn.commit()
            # risposta della #850 invariata (Cifra la mostra già come «collega Matter», Q1)
            r = cifra_utils._rifiuto_collegamento_non_autorizzato(email)
            r.headers["Cache-Control"] = "no-store"
            return r
        cur.execute("SELECT id FROM utenti WHERE lower(email) = %s AND attivo = TRUE", (email,))
        u = cur.fetchone()
        if not u:
            return rifiuta("autenticazione_richiesta")
        user_id = int(u[0])
        cur.execute("SELECT 1 FROM collegamento WHERE user_id = %s AND stato = 'attivo' LIMIT 1", (user_id,))
        if cur.fetchone():
            return rifiuta("ponte_account_collegato")         # già collegato: via vecchia chiusa subito
    n = peso()
    if isinstance(n, str):
        return rifiuta(n, categoria="servizio_cifra")
    id_riga = registra_accesso(cur, "servizio_cifra", "ponte", "ok", ambito=ambito, endpoint=endpoint,
                               risorsa_id=risorsa, ip_h=ip_h)
    conn.commit()
    return {"id_riga": id_riga, "contesto": {
        "id": None, "user_id": user_id, "ambito": ambito, "versione_ambiti": None,
        "token_id": None, "impronta": None, "articoli": n, "meccanismo": "ponte"}}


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
