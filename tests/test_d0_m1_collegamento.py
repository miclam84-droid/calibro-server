"""D0 M1 (25/12): tabelle, token mtc1_, ambiti versionati, decoratore unico, registro, limiti.

Fonte: D0 v2 §2.3–§2.11 e §5 (CA3, CA4, CA5, CA6, CA9, CA12, CA17 nella parte di M1), approvata
«per le PR» dal revisore il 25/12; addendum D0-v2-ADDENDUM-SEI-CORREZIONI, punti 1 (schema),
5 (IP da proxy attendibili) e 6 (ordine dei lucchetti).

Database: Postgres VERO, locale e usa-e-getta (fixture `pg` di test_cancella_account.py), con lo
schema creato dal comando vero `flask migra-collegamento`. Applicazione: quella VERA
(`from app import app`). In M1 il decoratore non è ancora sulle rotte (arriva in M3): qui lo si
mette, solo per il test, sulle 6 rotte vere del perimetro (stessa url_map, stessi endpoint,
stessi before_request), davanti a una vista finta che conta le chiamate. Nessuna chiave vera:
ADMIN_SECRET è un valore finto messo con monkeypatch.
"""
import datetime
import threading
import time

import pytest
from flask import g, jsonify

import collegamento as C
import config
import db as dbmod
from app import app as APP

from test_cancella_account import pg  # noqa: F401  (fixture)

PERIMETRO = {
    "cifra.sicurezza_stateless": ("post", "/v1/sicurezza", "sicurezza:leggi"),
    "cifra.sicurezza_batch": ("post", "/v1/sicurezza/batch", "sicurezza:leggi"),
    "misc.cifra_ingrediente": ("get", "/v1/cifra/ingrediente/ing-x", "sicurezza:leggi"),
    "cifra.ricette_per_cifra": ("get", "/v1/cifra/ricette", "ricette:leggi"),
    "cifra.ricetta_per_cifra": ("get", "/v1/ricetta/5", "ricette:leggi"),
    "cifra.ricetta_sicurezza": ("get", "/v1/ricetta/5/sicurezza", "ricette:leggi"),
}
IMPRONTA_TESTO = "a" * 64


# ═══════════════════ ambiente ═══════════════════

@pytest.fixture(scope="module")
def base(pg):
    """Un database nuovo, con utenti e lo schema del collegamento creato dal comando vero."""
    psycopg2 = pg["psycopg2"]
    pg["n"] += 1
    nome = "m1coll%d" % pg["n"]
    par = {k: pg[k] for k in ("host", "port", "user")}
    adm = psycopg2.connect(dbname="postgres", **par)
    adm.autocommit = True
    adm.cursor().execute("CREATE DATABASE %s" % nome)
    adm.close()

    def nuova():
        return psycopg2.connect(dbname=nome, **par)

    c = nuova()
    c.cursor().execute("CREATE TABLE utenti (id SERIAL PRIMARY KEY, email TEXT UNIQUE, "
                       "password_h TEXT, attivo BOOLEAN DEFAULT TRUE)")
    c.commit()
    c.close()
    return nuova


def _collega_db(monkeypatch, nuova):
    def chiudi(conn):
        try:
            conn.close()
        except Exception:
            pass
    monkeypatch.setattr(dbmod, "_get_conn", nuova)
    monkeypatch.setattr(dbmod, "_release_conn", chiudi)
    monkeypatch.setattr(config, "DATABASE_URL", "postgres://test-locale")


@pytest.fixture
def amb(base, monkeypatch):
    """Schema (dal comando), tabelle vuote, 3 utenti: 1 e 2 attivi, 3 disattivato."""
    _collega_db(monkeypatch, base)
    r = APP.test_cli_runner().invoke(args=["migra-collegamento"])
    assert r.exit_code == 0, r.output
    c = base()
    cur = c.cursor()
    cur.execute("TRUNCATE collegamento_accessi, collegamento_limiti, collegamento_token, "
                "collegamento_richiesta, collegamento, utenti RESTART IDENTITY CASCADE")
    cur.execute("INSERT INTO utenti (email, password_h, attivo) VALUES "
                "('uno@example.com', 'x', TRUE), ('due@example.com', 'x', TRUE), ('tre@example.com', 'x', FALSE)")
    c.commit()
    c.close()
    monkeypatch.setenv("ADMIN_SECRET", "segreto-finto-solo-test-m1")
    monkeypatch.setenv("IP_PROXY_FIDATI", "1")
    monkeypatch.delenv("IP_FONTE", raising=False)
    return base


def _sql(nuova, sql, par=()):
    c = nuova()
    cur = c.cursor()
    cur.execute(sql, par)
    righe = cur.fetchall() if cur.description else None
    c.commit()
    c.close()
    return righe


REF_FINTO = "r1." + "a" * 32


def _nuovo_collegamento(nuova, user_id=1, ambiti=("sicurezza:leggi", "ricette:leggi"),
                        versione="ambiti-v1", attivita="att-1", accettato=True):
    """Un collegamento attivo con un token di testa. Restituisce (id, token in chiaro).
    A1: con le colonne d'identità; `accettato` (default) = già accettato da Cifra, come dopo
    POST /v1/collegamento/accetta (altrimenti le 6 rotte rispondono 403)."""
    c = nuova()
    cur = c.cursor()
    cur.execute("INSERT INTO collegamento (user_id, cifra_conto_id, cifra_attivita_id, etichetta_attivita, "
                "etichetta_conto, ambiti, versione_ambiti, versione_testo, lingua, impronta_testo, "
                "account_ref, etichetta_account, tipo_consenso, accettato_il) "
                "VALUES (%s, 'conto-1', %s, 'Bar di prova', 'Conto di prova', %s, %s, 'testo-v1', 'it', %s, "
                "%s, 'un•••@example.com', 'ordinario', CASE WHEN %s THEN now() END) "
                "RETURNING id", (user_id, attivita, list(ambiti), versione, IMPRONTA_TESTO, REF_FINTO, accettato))
    cid = cur.fetchone()[0]
    token, _tid = C.emetti_token(cur, cid)
    c.commit()
    c.close()
    return cid, token


@pytest.fixture
def chiamate(monkeypatch):
    """Il decoratore sulle 6 rotte VERE del perimetro, davanti a una vista finta che conta."""
    conto = []

    def fai_vista(ep):
        def vista(**kw):
            conto.append(ep)
            return jsonify({"ok": True, "collegamento": g.collegamento["id"],
                            "user_id": g.collegamento["user_id"], "articoli": g.collegamento["articoli"]})
        return vista
    for ep, (_m, _p, ambito) in PERIMETRO.items():
        art = C.articoli_batch if ep == "cifra.sicurezza_batch" else None
        monkeypatch.setitem(APP.view_functions, ep, C.richiede_collegamento(ambito, articoli=art)(fai_vista(ep)))
    return conto


def _chiama(ep, token=None, headers=None, **kw):
    metodo, percorso, _a = PERIMETRO[ep]
    h = dict(headers or {})
    if token:
        h["Authorization"] = "Bearer " + token
    if metodo == "post" and "json" not in kw:
        kw["json"] = {}
    return getattr(APP.test_client(), metodo)(percorso, headers=h, **kw)


def _lontano_dal_bordo(finestra):
    """Le finestre dei limiti sono fisse (allineate all'orologio): si parte lontano dal bordo."""
    resto = finestra - (time.time() % finestra)
    if resto < 25:
        time.sleep(resto + 0.5)


def _accessi(nuova):
    return _sql(nuova, "SELECT categoria, collegamento_id, impronta, meccanismo, ambito, endpoint, risorsa_id, "
                       "esito, codice, motivo, durata_ms, ip_hmac FROM collegamento_accessi ORDER BY id")


# ═══════════════════ 1. migrazione: comando vero, idempotente, prova ═══════════════════

def test_migrazione_idempotente_e_prova_non_salva(base, monkeypatch):
    _collega_db(monkeypatch, base)
    _sql(base, "DROP TABLE IF EXISTS collegamento_accessi, collegamento_limiti, collegamento_token, "
               "collegamento_richiesta, collegamento CASCADE")
    r = APP.test_cli_runner().invoke(args=["migra-collegamento", "--prova"])
    assert r.exit_code == 0 and "PROVA" in r.output, r.output
    assert _sql(base, "SELECT to_regclass('collegamento')")[0][0] is None          # niente salvato
    for _ in range(2):                                                              # due volte: idempotente
        r = APP.test_cli_runner().invoke(args=["migra-collegamento"])
        assert r.exit_code == 0 and r.output.startswith("OK"), r.output
    presenti = {t for (t,) in _sql(base, "SELECT table_name FROM information_schema.tables "
                                         "WHERE table_schema='public'")}
    assert set(C.TABELLE) <= presenti
    indici = {n for (n,) in _sql(base, "SELECT indexname FROM pg_indexes WHERE schemaname='public'")}
    assert {"collegamento_attivita_attiva", "collegamento_token_testa"} <= indici
    # nessun vincolo verso utenti: la cancellazione dell'account non si blocca (entra in M2)
    assert _sql(base, "SELECT count(*) FROM pg_constraint WHERE contype='f' AND confrelid='utenti'::regclass")[0][0] == 0


def test_struttura_attesa_coincide_con_lo_schema(amb):
    """La descrizione STRUTTURA_ATTESA e lo SCHEMA creato dal comando vero dicono la stessa cosa."""
    c = amb(); cur = c.cursor()
    vera = C.leggi_struttura(cur)
    assert C.verifica_schema(cur) == []
    c.rollback(); c.close()
    attesa = {t: dict(v, colonne=tuple(v["colonne"])) for t, v in C.STRUTTURA_ATTESA.items()}
    assert vera == attesa


def test_ogni_indice_dello_schema_e_descritto_in_struttura_attesa():
    """Revisione della migrazione D0: ogni CREATE INDEX di SCHEMA (unico o no) ha la sua riga in
    STRUTTURA_ATTESA, nella tabella giusta, con le colonne nello stesso ordine; niente in più."""
    import re
    dallo_schema = {}
    for s in C.SCHEMA:
        m = re.match(r"\s*CREATE (UNIQUE )?INDEX IF NOT EXISTS (\w+)\s+ON (\w+)\s*(?:USING (\w+)\s*)?\(([^)]*)\)", s)
        if m:
            cols = tuple(x.strip() for x in m.group(5).split(","))
            dallo_schema[m.group(2)] = (bool(m.group(1)), m.group(3), cols, m.group(4) or "btree")
    descritti = {}
    for t, a in C.STRUTTURA_ATTESA.items():
        for nome, cols, _cond in a["unici_parziali"]:
            descritti[nome] = (True, t, cols, "btree")
        for nome, cols, metodo, _cond in a["indici"]:
            descritti[nome] = (False, t, cols, metodo)
    assert descritti == dallo_schema
    assert sum(1 for u, *_ in dallo_schema.values() if not u) == 3


ALTERAZIONI = {   # struttura già esistente ma diversa → il comando deve fermarsi
    "tipo": ("ALTER TABLE collegamento_limiti ALTER COLUMN conteggio TYPE bigint",
             "collegamento_limiti.conteggio: tipo bigint, atteso integer"),
    "colonna_mancante": ("ALTER TABLE collegamento DROP COLUMN motivo", "collegamento.motivo: colonna mancante"),
    "colonna_in_piu": ("ALTER TABLE collegamento_accessi ADD COLUMN email TEXT",
                       "collegamento_accessi.email: colonna in più"),
    "not_null": ("ALTER TABLE collegamento ALTER COLUMN user_id DROP NOT NULL",
                 "collegamento.user_id: NOT NULL False, atteso True"),
    "chiave_primaria": ("ALTER TABLE collegamento_limiti DROP CONSTRAINT collegamento_limiti_pkey",
                        "collegamento_limiti: vincolo chiave mancante"),
    "unique": ("ALTER TABLE collegamento_token DROP CONSTRAINT collegamento_token_token_sha256_key",
               "collegamento_token: vincolo chiave mancante"),
    "chiave_esterna": ("ALTER TABLE collegamento_token DROP CONSTRAINT collegamento_token_collegamento_id_fkey; "
                       "ALTER TABLE collegamento_token ADD FOREIGN KEY (collegamento_id) REFERENCES collegamento(id)",
                       "collegamento_token: vincolo chiave"),
    "indice_testa_non_parziale": ("DROP INDEX collegamento_token_testa; "
                                  "CREATE UNIQUE INDEX collegamento_token_testa ON collegamento_token (collegamento_id)",
                                  "collegamento_token: indice unico"),
    "check_tolto": ("ALTER TABLE collegamento DROP CONSTRAINT collegamento_lingua_check",
                    "collegamento: 15 vincoli CHECK, attesi 16"),
    # CHECK (revisione del COMANDO D0, 26/12): stesso NUMERO ma espressione o nome diversi
    "check_espressione_diversa": ("ALTER TABLE collegamento_limiti DROP CONSTRAINT collegamento_limiti_conteggio_check, "
                                  "ADD CONSTRAINT collegamento_limiti_conteggio_check CHECK (conteggio >= -1)",
                                  "collegamento_limiti: CHECK mancante o diverso ('collegamento_limiti_conteggio_check', "
                                  "'CHECK ((conteggio >= 0))')"),
    "check_nome_diverso": ("ALTER TABLE collegamento_token RENAME CONSTRAINT collegamento_token_check1 TO altro_nome",
                           "collegamento_token: CHECK non previsto ('altro_nome', "
                           "'CHECK (((sostituito_da IS NULL) = (grazia_fino_al IS NULL)))')"),
    "check_lunghezza_cambiata": ("ALTER TABLE collegamento DROP CONSTRAINT collegamento_etichetta_account_check, "
                                 "ADD CONSTRAINT collegamento_etichetta_account_check "
                                 "CHECK (char_length(etichetta_account) BETWEEN 1 AND 5000)",
                                 "collegamento: CHECK non previsto ('collegamento_etichetta_account_check'"),
    "check_not_valid": ("ALTER TABLE collegamento_limiti DROP CONSTRAINT collegamento_limiti_conteggio_check, "
                        "ADD CONSTRAINT collegamento_limiti_conteggio_check CHECK (conteggio >= 0) NOT VALID",
                        "collegamento_limiti: CHECK non previsto ('collegamento_limiti_conteggio_check', "
                        "'CHECK ((conteggio >= 0)) NOT VALID')"),
    # indici NON unici (revisione della migrazione D0, 25/12): presenza e definizione
    # mancante e NON ricreabile: il nome è occupato da un'altra relazione, CREATE INDEX IF NOT EXISTS
    # salta in silenzio (un indice solo cancellato invece il comando lo ricrea: test sotto)
    "indice_ordinario_mancante": ("DROP INDEX collegamento_utente; "
                                  "CREATE VIEW collegamento_utente AS SELECT id FROM collegamento",
                                  "collegamento: indice mancante o diverso ('collegamento_utente', ('user_id', 'id'), 'btree', '')"),
    "indice_ordinario_su_altra_tabella": ("DROP INDEX collegamento_accessi_ts; "
                                          "CREATE INDEX collegamento_accessi_ts ON collegamento_token (scade_il)",
                                          "collegamento_accessi: indice mancante o diverso ('collegamento_accessi_ts', ('ts',), 'btree', '')"),
    "indice_ordinario_colonne_diverse": ("DROP INDEX collegamento_accessi_coll; CREATE INDEX collegamento_accessi_coll "
                                         "ON collegamento_accessi (ts, collegamento_id)",
                                         "collegamento_accessi: indice non previsto ('collegamento_accessi_coll', ('ts', 'collegamento_id')"),
    "indice_ordinario_metodo_diverso": ("DROP INDEX collegamento_accessi_ts; CREATE INDEX collegamento_accessi_ts "
                                        "ON collegamento_accessi USING hash (ts)",
                                        "collegamento_accessi: indice non previsto ('collegamento_accessi_ts', ('ts',), 'hash', '')"),
    "indice_ordinario_parziale": ("DROP INDEX collegamento_utente; CREATE INDEX collegamento_utente "
                                  "ON collegamento (user_id, id) WHERE stato = 'attivo'",
                                  "collegamento: indice non previsto ('collegamento_utente', ('user_id', 'id'), 'btree', \"stato='attivo'\")"),
    "indice_ordinario_in_piu": ("CREATE INDEX collegamento_token_scade ON collegamento_token (scade_il)",
                                "collegamento_token: indice non previsto ('collegamento_token_scade', ('scade_il',), 'btree', '')"),
}


def test_check_stesso_numero_ma_espressione_o_nome_diversi_e_differenza(base, monkeypatch):
    """Revisione del COMANDO D0 (26/12): con lo stesso NUMERO di CHECK, un'espressione diversa o un
    nome diverso sono differenze (prima, con la sola conta, sarebbero passati)."""
    _collega_db(monkeypatch, base)
    tutte = ("DROP TABLE IF EXISTS collegamento_accessi, collegamento_limiti, collegamento_token, "
             "collegamento_richiesta, collegamento CASCADE")
    try:
        for sql in (ALTERAZIONI["check_espressione_diversa"][0], ALTERAZIONI["check_nome_diverso"][0]):
            _sql(base, tutte)
            assert APP.test_cli_runner().invoke(args=["migra-collegamento"]).exit_code == 0
            _sql(base, sql)
            c = base(); cur = c.cursor()
            vera = C.leggi_struttura(cur)
            diff = C.verifica_schema(cur)
            c.rollback(); c.close()
            assert all(len(vera[t]["check"]) == len(a["check"]) for t, a in C.STRUTTURA_ATTESA.items())
            assert len(diff) == 2 and not any("vincoli CHECK, attesi" in d for d in diff), diff
            assert "CHECK mancante o diverso" in diff[0] and "CHECK non previsto" in diff[1], diff
    finally:
        _sql(base, tutte)


def test_check_descritti_coincidono_con_le_definizioni_del_catalogo(amb):
    """Ogni CHECK di STRUTTURA_ATTESA ha nome e definizione esattamente come nel catalogo
    (pg_get_constraintdef, spazi ridotti): 49 in tutto, niente in più, niente in meno."""
    c = amb(); cur = c.cursor()
    cur.execute(C._SQL_CHECK, (list(C.TABELLE),))
    dal_catalogo = {(t, n, C._definizione_check(d)) for t, n, d in cur.fetchall()}
    c.rollback(); c.close()
    descritti = {(t, n, d) for t, a in C.STRUTTURA_ATTESA.items() for n, d in a["check"]}
    assert dal_catalogo == descritti and len(descritti) == 49


@pytest.mark.parametrize("caso", sorted(ALTERAZIONI))
def test_migrazione_si_ferma_se_la_struttura_esistente_e_diversa(base, monkeypatch, caso):
    """CREATE TABLE IF NOT EXISTS salterebbe la tabella sbagliata: il comando confronta la
    struttura vera, annulla tutto, esce con codice 1 e dice cosa non torna (anche con --prova)."""
    _collega_db(monkeypatch, base)
    tutte = ("DROP TABLE IF EXISTS collegamento_accessi, collegamento_limiti, collegamento_token, "
             "collegamento_richiesta, collegamento CASCADE")
    try:
        _sql(base, tutte)
        assert APP.test_cli_runner().invoke(args=["migra-collegamento"]).exit_code == 0
        sql, atteso = ALTERAZIONI[caso]
        _sql(base, sql)
        _sql(base, "DROP TABLE collegamento_richiesta")                # mancante: andrebbe ricreata
        for argomenti in (["migra-collegamento", "--prova"], ["migra-collegamento"]):
            r = APP.test_cli_runner().invoke(args=argomenti)
            testo = r.output                                             # click ≥ 8.2: stdout + stderr
            assert r.exit_code == 1, (caso, testo)
            assert "ERRORE" in testo and "struttura diversa" in testo and atteso in testo, testo
            assert not r.output.startswith("OK")
        # annullato tutto: la tabella mancante NON è stata creata
        assert _sql(base, "SELECT to_regclass('collegamento_richiesta')")[0][0] is None
    finally:
        _sql(base, tutte)                                                # le fixture successive ripartono pulite


def test_indice_ordinario_cancellato_viene_ricreato_e_verificato(base, monkeypatch):
    """Un indice ordinario solo cancellato: verifica_schema lo segnala; il comando lo ricrea
    (CREATE INDEX IF NOT EXISTS) con la definizione attesa e la verifica torna pulita."""
    _collega_db(monkeypatch, base)
    tutte = ("DROP TABLE IF EXISTS collegamento_accessi, collegamento_limiti, collegamento_token, "
             "collegamento_richiesta, collegamento CASCADE")
    try:
        _sql(base, tutte)
        assert APP.test_cli_runner().invoke(args=["migra-collegamento"]).exit_code == 0
        _sql(base, "DROP INDEX collegamento_utente; DROP INDEX collegamento_accessi_coll; DROP INDEX collegamento_accessi_ts")
        c = base(); cur = c.cursor()
        diff = C.verifica_schema(cur)
        c.rollback(); c.close()
        assert sorted(d.split(" ")[0] + d.split("(")[1].split(",")[0] for d in diff) == [
            "collegamento:'collegamento_utente'", "collegamento_accessi:'collegamento_accessi_coll'",
            "collegamento_accessi:'collegamento_accessi_ts'"], diff
        r = APP.test_cli_runner().invoke(args=["migra-collegamento"])
        assert r.exit_code == 0 and r.output.startswith("OK"), r.output
        c = base(); cur = c.cursor()
        assert C.verifica_schema(cur) == []
        c.rollback(); c.close()
    finally:
        _sql(base, tutte)


def test_lo_schema_non_si_crea_da_solo_in_esercizio():
    """Il DDL parte solo dal comando: né all'avvio né al primo uso del decoratore."""
    fonte = open(C.__file__, encoding="utf-8").read()
    assert fonte.count("assicura_schema(") == 1                       # solo la definizione
    app_src = open(config.HERE / "app.py", encoding="utf-8").read()
    assert app_src.count("assicura_schema(") == 1                     # solo nel comando migra-collegamento


# ═══════════════════ 2. vincoli dello schema (CA5, CA9, addendum 1) ═══════════════════

def _errore_sql(nuova, sql, par=()):
    c = nuova()
    try:
        c.cursor().execute(sql, par)
        c.commit()
        return None
    except Exception as e:
        c.rollback()
        return type(e).__name__
    finally:
        c.close()


_INS = ("INSERT INTO collegamento (user_id, cifra_conto_id, cifra_attivita_id, etichetta_attivita, etichetta_conto, "
        "ambiti, versione_ambiti, versione_testo, lingua, impronta_testo, account_ref, etichetta_account, "
        "tipo_consenso) VALUES (1, 'c', %s, 'a', 'b', %s, 'ambiti-v1', 'v1', 'it', %s, 'r1." + "a" * 32 + "', "
        "'un•••@example.com', 'ordinario')")


def test_check_ambiti_lista_chiusa_e_riservati(amb):
    assert _errore_sql(amb, _INS, ("x1", ["sicurezza:leggi"], IMPRONTA_TESTO)) is None
    for ambiti in (["haccp:leggi"], ["prezzi:leggi"], ["sicurezza:scrivi"], [], ["ricette:leggi", "tutto"]):
        assert _errore_sql(amb, _INS, ("x2", ambiti, IMPRONTA_TESTO)) == "CheckViolation", ambiti
    assert _errore_sql(amb, _INS, ("x3", ["sicurezza:leggi"], "non-esadecimale")) == "CheckViolation"


def test_una_sola_attivita_attiva_per_conto(amb):
    assert _errore_sql(amb, _INS, ("stessa", ["sicurezza:leggi"], IMPRONTA_TESTO)) is None
    assert _errore_sql(amb, _INS, ("stessa", ["sicurezza:leggi"], IMPRONTA_TESTO)) == "UniqueViolation"
    _sql(amb, "UPDATE collegamento SET stato='revocato', revocato_il=now() WHERE cifra_attivita_id='stessa'")
    assert _errore_sql(amb, _INS, ("stessa", ["sicurezza:leggi"], IMPRONTA_TESTO)) is None


def test_token_in_chiaro_rifiutato_e_sha_unico(amb):
    cid, token = _nuovo_collegamento(amb)
    ins = "INSERT INTO collegamento_token (collegamento_id, token_sha256, scade_il) VALUES (%s, %s, now() + interval '1 day')"
    assert _errore_sql(amb, ins, (cid, token)) == "CheckViolation"                    # il chiaro non entra
    righe = _sql(amb, "SELECT token_sha256 FROM collegamento_token")
    assert righe == [(C.sha256_hex(token),)]
    _sql(amb, "UPDATE collegamento_token SET revocato_il = now()")                   # non più testa
    assert _errore_sql(amb, ins, (cid, C.sha256_hex(token))) == "UniqueViolation"     # sha unico


def test_una_sola_testa_e_sostituzione_in_una_transazione(amb):
    cid, _t = _nuovo_collegamento(amb)
    # seconda testa: impossibile anche scrivendo a mano
    c = amb(); cur = c.cursor()
    with pytest.raises(Exception) as e:
        C.emetti_token(cur, cid)
    assert type(e.value).__name__ == "UniqueViolation"
    c.rollback(); c.close()
    # sostituzione: il vecchio va in grazia, il nuovo è l'unica testa
    vecchio = _sql(amb, "SELECT id FROM collegamento_token")[0][0]
    c = amb(); cur = c.cursor()
    _nuovo, nuovo_id = C.emetti_token(cur, cid, sostituisce=vecchio)
    c.commit(); c.close()
    righe = _sql(amb, "SELECT id, sostituito_da, grazia_fino_al > now(), grazia_fino_al <= now() + interval '10 minutes' "
                      "FROM collegamento_token ORDER BY id")
    assert righe == [(vecchio, nuovo_id, True, True), (nuovo_id, None, None, None)]
    # un token già sostituito non si sostituisce di nuovo (catena divergente)
    c = amb(); cur = c.cursor()
    with pytest.raises(ValueError):
        C.emetti_token(cur, cid, sostituisce=vecchio)
    c.rollback(); c.close()
    assert _errore_sql(amb, "UPDATE collegamento_token SET grazia_fino_al = NULL WHERE id = %s", (vecchio,)) == "CheckViolation"


def test_registro_rifiuta_testo_libero(amb):
    ins = ("INSERT INTO collegamento_accessi (categoria, meccanismo, esito, endpoint, motivo, risorsa_id) "
           "VALUES (%s, 'token', 'ok', %s, %s, %s)")
    assert _errore_sql(amb, ins, ("servizio_cifra", "/v1/ricetta/<int:exp_id>", "token_scaduto", "5")) is None
    for par in (("altro", "/v1/x", None, None),                          # categoria fuori dalle 4
                ("servizio_cifra", "/v1/x?token=1", None, None),          # query string
                ("servizio_cifra", "/v1/x", "scrive a@b.it", None),       # testo libero / email
                ("servizio_cifra", "/v1/x", None, "a@b.it")):
        assert _errore_sql(amb, ins, par) == "CheckViolation", par


# ═══════════════════ 3. token e matrice di validità ═══════════════════

def test_token_256_bit_formato_e_impronta():
    visti = set()
    for _ in range(200):
        t, h = C.genera_token()
        assert C._RE_TOKEN.fullmatch(t) and len(t) == 5 + 43
        assert h == C.sha256_hex(t) and len(h) == 64
        assert C.impronta(t) == h[:12] == C.impronta(h)
        visti.add(t)
    assert len(visti) == 200


def test_matrice_righe_a_f_con_ora_del_database(amb):
    adesso = _sql(amb, "SELECT now()")[0][0]
    dopo, prima = adesso + datetime.timedelta(minutes=5), adesso - datetime.timedelta(minutes=5)
    lontano = adesso + datetime.timedelta(days=30)
    casi = [  # (stato, revocato_il, sostituito_da, grazia, scade_il) -> (lettura, rinnovo)
        (("revocato", None, None, None, lontano), ("collegamento_revocato",) * 2),          # a
        (("attivo", prima, None, None, lontano), ("token_revocato",) * 2),                  # b
        (("attivo", None, 9, prima, lontano), ("token_sostituito",) * 2),                   # c
        (("attivo", None, 9, adesso, lontano), ("token_sostituito",) * 2),                  # c, estremo
        (("attivo", None, 9, dopo, lontano), (None, "gia_rinnovato")),                      # d
        (("attivo", None, None, None, prima), ("token_scaduto",) * 2),                      # e
        (("attivo", None, None, None, adesso), ("token_scaduto",) * 2),                     # e: scade_il = now()
        (("attivo", None, None, None, lontano), (None, None)),                              # f
    ]
    for args, (lettura, rinnovo) in casi:
        assert C.valuta_token(*args, adesso) == lettura, args
        assert C.valuta_token(*args, adesso, uso="rinnovo") == rinnovo, args


# ═══════════════════ 4. decoratore sulle rotte vere ═══════════════════

def test_decoratore_rifiuta_ambiti_sconosciuti_o_riservati_all_import():
    for a in ("haccp:leggi", "prezzi:leggi", "sicurezza:scrivi", "", "tutto"):
        with pytest.raises(ValueError):
            C.richiede_collegamento(a)


def test_token_valido_passa_sulle_6_rotte(amb, chiamate):
    cid, token = _nuovo_collegamento(amb)
    for ep in PERIMETRO:
        r = _chiama(ep, token)
        assert r.status_code == 200, (ep, r.get_json())
        assert r.get_json()["collegamento"] == cid and r.get_json()["user_id"] == 1
    assert chiamate == list(PERIMETRO)
    assert _sql(amb, "SELECT ultimo_uso_il IS NOT NULL FROM collegamento_token") == [(True,)]


def test_senza_token_o_token_fuori_intestazione_401_e_rotta_mai_eseguita(amb, chiamate):
    _cid, token = _nuovo_collegamento(amb)
    c = APP.test_client()
    # D0 M3: il token nell'INDIRIZZO non arriva più al decoratore: il filtro WSGI risponde 400
    # prima di Flask e revoca il collegamento (provato in test_d0_m3_filtro_credenziali.py). Qui
    # restano i casi in cui il token sta altrove che nell'intestazione Bearer.
    risposte = [
        c.get("/v1/cifra/ricette"),
        c.post("/v1/sicurezza", json={"token": token}),                             # nel corpo: mai letto
        c.get("/v1/cifra/ricette", headers={"Authorization": token}),               # senza «Bearer»
        c.get("/v1/cifra/ricette", headers={"Authorization": "Basic " + token}),
        c.get("/v1/cifra/ricette", headers={"X-Matter-Token": token}),
        c.get("/v1/cifra/ricette", headers={"Authorization": "Bearer " + token + "x"}),
        c.get("/v1/cifra/ricette", headers={"Cookie": "matter_token=" + token}),
    ]
    for r in risposte:
        assert r.status_code == 401 and r.get_json()["codice"] == "autenticazione_richiesta"
        assert r.headers["Cache-Control"] == "no-store"
        assert token not in r.get_data(as_text=True)
    assert chiamate == []
    assert _sql(amb, "SELECT DISTINCT categoria, meccanismo, codice FROM collegamento_accessi") == \
        [("non_autorizzato", "nessuno", 401)]


def test_bearer_senza_distinzione_di_maiuscole(amb, chiamate):
    _cid, token = _nuovo_collegamento(amb)
    for schema in ("bearer ", "BEARER ", "Bearer\t"):
        r = APP.test_client().get("/v1/cifra/ricette", headers={"Authorization": schema + token})
        assert r.status_code == 200, schema


def test_token_sconosciuto_scaduto_revocato_sostituito_401(amb, chiamate):
    cid, token = _nuovo_collegamento(amb)
    altro, _h = C.genera_token()
    assert _chiama("cifra.ricette_per_cifra", altro).get_json()["codice"] == "token_sconosciuto"
    # scaduto (CA4)
    _sql(amb, "UPDATE collegamento_token SET emesso_il = now() - interval '91 days', scade_il = now() - interval '1 second'")
    assert _chiama("cifra.ricette_per_cifra", token).get_json()["codice"] == "token_scaduto"
    _sql(amb, "UPDATE collegamento_token SET emesso_il = now(), scade_il = now() + interval '90 days'")
    assert _chiama("cifra.ricette_per_cifra", token).status_code == 200
    # sostituito: in grazia legge, dopo la grazia no
    vecchio = _sql(amb, "SELECT id FROM collegamento_token")[0][0]
    c = amb(); nuovo, _id = C.emetti_token(c.cursor(), cid, sostituisce=vecchio); c.commit(); c.close()
    assert _chiama("cifra.ricette_per_cifra", token).status_code == 200                 # grazia
    assert _chiama("cifra.ricette_per_cifra", nuovo).status_code == 200
    _sql(amb, "UPDATE collegamento_token SET grazia_fino_al = now() - interval '1 second' WHERE id = %s", (vecchio,))
    assert _chiama("cifra.ricette_per_cifra", token).get_json()["codice"] == "token_sostituito"
    # revocato
    _sql(amb, "UPDATE collegamento_token SET revocato_il = now() WHERE revocato_il IS NULL")
    assert _chiama("cifra.ricette_per_cifra", nuovo).get_json()["codice"] == "token_revocato"
    assert chiamate == ["cifra.ricette_per_cifra"] * 3


def test_nessuna_cache_modifica_diretta_in_database_vale_subito(amb, chiamate):
    """CA3: ogni richiesta legge il database; una modifica a mano ha effetto alla successiva."""
    _cid, token = _nuovo_collegamento(amb)
    assert _chiama("cifra.ricette_per_cifra", token).status_code == 200
    _sql(amb, "UPDATE collegamento SET stato='revocato', revocato_il=now(), revocato_da='admin'")
    r = _chiama("cifra.ricette_per_cifra", token)
    assert r.status_code == 401 and r.get_json()["codice"] == "collegamento_revocato"


def test_account_disattivato_401(amb, chiamate):
    _cid, token = _nuovo_collegamento(amb, user_id=3)
    assert _chiama("cifra.ricette_per_cifra", token).get_json()["codice"] == "account_non_attivo"
    _cid, token2 = _nuovo_collegamento(amb, user_id=99, attivita="att-2")              # account cancellato
    assert _chiama("cifra.ricette_per_cifra", token2).get_json()["codice"] == "account_non_attivo"
    assert chiamate == []


def test_fuori_ambito_403(amb, chiamate):
    """CA5/CA11: con il solo ricette:leggi le rotte di sicurezza danno 403 (e viceversa)."""
    _c1, solo_ricette = _nuovo_collegamento(amb, ambiti=("ricette:leggi",))
    _c2, solo_sicurezza = _nuovo_collegamento(amb, ambiti=("sicurezza:leggi",), attivita="att-2")
    for ep, (_m, _p, ambito) in PERIMETRO.items():
        tok_giusto, tok_sbagliato = (solo_sicurezza, solo_ricette) if ambito == "sicurezza:leggi" \
            else (solo_ricette, solo_sicurezza)
        r = _chiama(ep, tok_sbagliato)
        assert r.status_code == 403 and r.get_json()["codice"] == "fuori_ambito", ep
        assert _chiama(ep, tok_giusto).status_code == 200, ep


def test_versione_ambiti_niente_approvazioni_retroattive(amb, chiamate, monkeypatch):
    """CA17: un endpoint aggiunto in «ambiti-v2» dà 403 consenso_da_rinnovare a un collegamento v1."""
    v1 = C.AMBITI["ambiti-v1"]
    v2 = {"sicurezza:leggi": v1["sicurezza:leggi"] - {"misc.cifra_ingrediente"},
          "ricette:leggi": v1["ricette:leggi"]}
    v1_ridotta = dict(v1, **{"sicurezza:leggi": v2["sicurezza:leggi"]})
    # «v1» come era (senza ingrediente), «v2» lo aggiunge: il collegamento v1 non lo ottiene
    monkeypatch.setattr(C, "AMBITI", {"ambiti-v1": v1_ridotta, "ambiti-v2": dict(v1)})
    monkeypatch.setattr(C, "VERSIONE_AMBITI_CORRENTE", "ambiti-v2")
    _c1, tok_v1 = _nuovo_collegamento(amb)
    _c2, tok_v2 = _nuovo_collegamento(amb, versione="ambiti-v2", attivita="att-2")
    r = _chiama("misc.cifra_ingrediente", tok_v1)
    assert r.status_code == 403 and r.get_json()["codice"] == "consenso_da_rinnovare"
    assert _chiama("cifra.sicurezza_stateless", tok_v1).status_code == 200
    assert _chiama("misc.cifra_ingrediente", tok_v2).status_code == 200
    _c3, tok_v9 = _nuovo_collegamento(amb, versione="ambiti-v9", attivita="att-3")      # versione ignota
    assert _chiama("cifra.sicurezza_stateless", tok_v9).get_json()["codice"] == "consenso_da_rinnovare"


# ═══════════════════ 5. limiti (CA12) ═══════════════════

def test_429_sulle_richieste_con_retry_after_e_nessun_lavoro(amb, chiamate):
    _cid, token = _nuovo_collegamento(amb)
    _lontano_dal_bordo(60)
    for i in range(C.LIMITE_RICHIESTE_MINUTO):
        assert _chiama("cifra.sicurezza_stateless", token).status_code == 200, i
    r = _chiama("cifra.sicurezza_stateless", token)
    assert r.status_code == 429 and r.get_json()["codice"] == "troppe_richieste"
    assert 1 <= int(r.headers["Retry-After"]) <= 60
    assert len(chiamate) == C.LIMITE_RICHIESTE_MINUTO                                   # il 121° non lavora
    # un altro collegamento ha il suo contatore
    _c2, altro = _nuovo_collegamento(amb, attivita="att-2")
    assert _chiama("cifra.sicurezza_stateless", altro).status_code == 200


def test_429_sugli_articoli_quattro_batch_da_200(amb, chiamate):
    _cid, token = _nuovo_collegamento(amb)
    _lontano_dal_bordo(60)
    corpo = {"articoli": [{"nome": "art%d" % i} for i in range(200)]}
    for i in range(3):
        r = _chiama("cifra.sicurezza_batch", token, json=corpo)
        assert r.status_code == 200 and r.get_json()["articoli"] == 200, i
    r = _chiama("cifra.sicurezza_batch", token, json=corpo)
    assert r.status_code == 429 and "Retry-After" in r.headers
    assert len(chiamate) == 3
    # il rifiuto non ha consumato niente: il contatore articoli resta a 600, le richieste a 3
    righe = dict(_sql(amb, "SELECT chiave, conteggio FROM collegamento_limiti WHERE chiave LIKE 'coll:%%'"))
    assert righe == {"coll:1:richieste": 3, "coll:1:articoli": 600, "coll:1:batch": 3}
    # e un /v1/sicurezza singolo (1 articolo) ora è fuori credito
    assert _chiama("cifra.sicurezza_stateless", token).status_code == 429


def test_400_oltre_200_articoli_prima_di_ogni_lavoro(amb, chiamate):
    _cid, token = _nuovo_collegamento(amb)
    for chiave in ("articoli", "nomi"):
        corpo = {chiave: ["x"] * (C.MAX_ARTICOLI_BATCH + 1)}
        r = _chiama("cifra.sicurezza_batch", token, json=corpo)
        assert r.status_code == 400 and r.get_json()["codice"] == "troppi_articoli"
    assert chiamate == []
    assert _sql(amb, "SELECT count(*) FROM collegamento_limiti")[0][0] == 0           # nessun credito consumato
    assert _chiama("cifra.sicurezza_batch", token, json={"nomi": ["x"] * 200}).status_code == 200


@pytest.mark.parametrize("valore", [0, -3, "5", "molti", 2.5, True, None, [1]])
def test_peso_batch_non_valido_400_prima_di_ogni_lavoro(amb, monkeypatch, valore):
    """Il peso del batch deve essere un int ≥ 1: zero, negativi, testo, decimali, bool → 400
    articoli_non_validi, rotta mai eseguita, nessun credito consumato, nessun 401 contato."""
    _cid, token = _nuovo_collegamento(amb)
    eseguite = []
    monkeypatch.setitem(APP.view_functions, "cifra.sicurezza_batch", C.richiede_collegamento(
        "sicurezza:leggi", articoli=lambda req: valore)(lambda **kw: eseguite.append(1) or "x"))
    r = _chiama("cifra.sicurezza_batch", token, json={"nomi": ["x"]})
    assert r.status_code == 400 and r.get_json()["codice"] == "articoli_non_validi", r.get_json()
    assert r.get_json()["errore"] == "Numero di articoli non valido."
    assert eseguite == []
    assert _sql(amb, "SELECT count(*) FROM collegamento_limiti")[0][0] == 0
    assert _sql(amb, "SELECT categoria, esito, codice, motivo FROM collegamento_accessi") == [
        ("servizio_cifra", "rifiutato", 400, "articoli_non_validi")]


def test_peso_batch_testo_in_inglese_e_peso_valido_passa(amb, monkeypatch):
    _cid, token = _nuovo_collegamento(amb)
    for valore, atteso in ((0, 400), (1, 200), (C.MAX_ARTICOLI_BATCH, 200)):
        monkeypatch.setitem(APP.view_functions, "cifra.sicurezza_batch", C.richiede_collegamento(
            "sicurezza:leggi", articoli=lambda req, v=valore: v)(lambda **kw: "x"))
        r = _chiama("cifra.sicurezza_batch", token, json={}, headers={"Accept-Language": "en"})
        assert r.status_code == atteso, (valore, r.get_data())
    monkeypatch.setitem(APP.view_functions, "cifra.sicurezza_batch", C.richiede_collegamento(
        "sicurezza:leggi", articoli=lambda req: -1)(lambda **kw: "x"))
    r = _chiama("cifra.sicurezza_batch", token, json={}, headers={"Accept-Language": "en"})
    assert r.get_json()["errore"] == "Invalid number of items."


def test_limite_proprio_del_batch(amb, chiamate):
    _cid, token = _nuovo_collegamento(amb)
    _lontano_dal_bordo(60)
    for i in range(C.LIMITE_BATCH_MINUTO):
        assert _chiama("cifra.sicurezza_batch", token, json={"nomi": ["x"]}).status_code == 200, i
    assert _chiama("cifra.sicurezza_batch", token, json={"nomi": ["x"]}).status_code == 429
    assert _chiama("cifra.sicurezza_stateless", token).status_code == 200              # il singolo no


def test_consumo_atomico_con_thread_veri(amb):
    """UPSERT atomico: 20 thread simultanei, limite 7 → esattamente 7 ammessi."""
    barriera = threading.Barrier(20)
    esiti = []

    def lavora():
        c = amb()
        cur = c.cursor()
        barriera.wait()
        ok, _att = C.consuma(cur, "coll:77:richieste", 1, 7, 60)
        c.commit()
        c.close()
        esiti.append(ok)
    _lontano_dal_bordo(60)
    th = [threading.Thread(target=lavora) for _ in range(20)]
    [t.start() for t in th]
    [t.join() for t in th]
    assert esiti.count(True) == 7
    assert _sql(amb, "SELECT conteggio FROM collegamento_limiti WHERE chiave='coll:77:richieste'") == [(7,)]


def test_database_giu_503_fail_closed(amb, chiamate, monkeypatch):
    _cid, token = _nuovo_collegamento(amb)

    def giu():
        raise RuntimeError("Pool non disponibile")
    monkeypatch.setattr(dbmod, "_get_conn", giu)
    r = _chiama("cifra.sicurezza_stateless", token)
    assert r.status_code == 503 and r.get_json()["codice"] == "servizio_non_disponibile"
    assert chiamate == []


def test_tabelle_mancanti_503(amb, chiamate):
    """Il codice in esercizio non crea le tabelle: se mancano (migrazione non eseguita), 503."""
    token, _h = C.genera_token()
    _sql(amb, "DROP TABLE collegamento_accessi, collegamento_limiti, collegamento_token, "
              "collegamento_richiesta, collegamento CASCADE")
    assert _chiama("cifra.sicurezza_stateless", token).status_code == 503
    assert _sql(amb, "SELECT to_regclass('collegamento'), to_regclass('collegamento_limiti')") == [(None, None)]
    assert chiamate == []


def test_senza_admin_secret_503(amb, chiamate, monkeypatch):
    _cid, token = _nuovo_collegamento(amb)
    monkeypatch.delenv("ADMIN_SECRET")
    assert _chiama("cifra.sicurezza_stateless", token).status_code == 503
    monkeypatch.setattr(config, "DATABASE_URL", "")
    monkeypatch.setenv("ADMIN_SECRET", "x")
    assert _chiama("cifra.sicurezza_stateless", token).status_code == 503
    assert chiamate == []


# ═══════════════════ 6. IP solo da proxy attendibili (addendum 5) ═══════════════════

def _martella_401(n, headers_per_i):
    codici = []
    for i in range(n):
        r = APP.test_client().get("/v1/cifra/ricette", headers=headers_per_i(i))
        codici.append(r.status_code)
    return codici


def test_x_forwarded_for_falsi_a_sinistra_stesso_contatore(amb, chiamate):
    """Stesso IP dell'edge (ultimo elemento), elementi falsi e diversi a sinistra: un solo contatore."""
    _lontano_dal_bordo(C.FINESTRA_IP_SECONDI)
    codici = _martella_401(C.LIMITE_401_IP + 1, lambda i: {"X-Forwarded-For": "10.9.%d.%d, 203.0.113.7" % (i, i)})
    assert codici[:C.LIMITE_401_IP] == [401] * C.LIMITE_401_IP and codici[-1] == 429
    r = APP.test_client().get("/v1/cifra/ricette", headers={"X-Forwarded-For": "1.1.1.1, 203.0.113.7"})
    assert r.get_json()["codice"] == "troppi_rifiuti" and int(r.headers["Retry-After"]) >= 1
    # anche con un token VALIDO: il blocco viene prima del token
    _cid, token = _nuovo_collegamento(amb)
    r = APP.test_client().get("/v1/cifra/ricette", headers={"X-Forwarded-For": "8.8.8.8, 203.0.113.7",
                                                            "Authorization": "Bearer " + token})
    assert r.status_code == 429 and chiamate == []
    assert _sql(amb, "SELECT count(DISTINCT chiave) FROM collegamento_limiti WHERE chiave LIKE 'rif401:%%'") == [(1,)]
    # un altro IP dell'edge ha il suo contatore
    assert APP.test_client().get("/v1/cifra/ricette", headers={"X-Forwarded-For": "203.0.113.8"}).status_code == 401


def test_x_real_ip_dell_edge_prevale_sugli_x_forwarded_for_falsi(amb, chiamate):
    _lontano_dal_bordo(C.FINESTRA_IP_SECONDI)
    codici = _martella_401(C.LIMITE_401_IP + 1, lambda i: {"X-Real-IP": "203.0.113.9",
                                                          "X-Forwarded-For": "10.0.0.%d" % i})
    assert codici[-1] == 429 and codici.count(401) == C.LIMITE_401_IP


def test_con_zero_proxy_conta_solo_la_connessione(amb, chiamate, monkeypatch):
    monkeypatch.setenv("IP_PROXY_FIDATI", "0")
    _lontano_dal_bordo(C.FINESTRA_IP_SECONDI)
    codici = _martella_401(C.LIMITE_401_IP + 1, lambda i: {"X-Real-IP": "198.51.100.%d" % i,
                                                          "X-Forwarded-For": "192.0.2.%d" % i})
    assert codici[-1] == 429 and codici.count(401) == C.LIMITE_401_IP


def test_limite_avvio_per_ip(amb):
    c = amb(); cur = c.cursor()
    _lontano_dal_bordo(C.FINESTRA_IP_SECONDI)
    esiti = [C.consuma_limite_avvio(cur, "f" * 64)[0] for _ in range(C.LIMITE_AVVIO_IP + 1)]
    c.commit(); c.close()
    assert esiti == [True] * C.LIMITE_AVVIO_IP + [False]


# ═══════════════════ 7. registro (CA6) ═══════════════════

def test_registro_una_riga_per_richiesta_senza_dati_personali(amb, chiamate, monkeypatch):
    _lontano_dal_bordo(60)
    cid, token = _nuovo_collegamento(amb, ambiti=("ricette:leggi",))
    altro, _h = C.genera_token()
    q = "?email=uno@example.com&rif=" + C.impronta(token)   # D0 M3: un token nell'indirizzo → 400 del filtro
    c = APP.test_client()
    h = {"Authorization": "Bearer " + token, "X-User-Email": "uno@example.com"}
    risposte = [
        c.get("/v1/ricetta/5" + q, headers=h),                                         # ok
        c.get("/v1/ricetta/5/sicurezza", headers=h),                                   # ok
        c.post("/v1/sicurezza" + q, headers=h, json={"email": "uno@example.com"}),     # 403 fuori ambito
        c.get("/v1/cifra/ricette" + q, headers={"Authorization": "Bearer " + altro}),  # 401 sconosciuto
        c.get("/v1/cifra/ricette" + q),                                                # 401 senza token
    ]
    assert [r.status_code for r in risposte] == [200, 200, 403, 401, 401]
    righe = _accessi(amb)
    assert len(righe) == len(risposte)
    sintesi = [(r[0], r[1], r[3], r[7], r[8], r[9]) for r in righe]
    assert sintesi == [
        ("servizio_cifra", cid, "token", "ok", 200, None),
        ("servizio_cifra", cid, "token", "ok", 200, None),
        ("non_autorizzato", cid, "token", "rifiutato", 403, "fuori_ambito"),
        ("non_autorizzato", None, "token", "rifiutato", 401, "token_sconosciuto"),
        ("non_autorizzato", None, "nessuno", "rifiutato", 401, "autenticazione_richiesta"),
    ]
    assert righe[0][5] == "/v1/ricetta/<int:exp_id>" and righe[0][6] == "5"           # schema, non l'indirizzo
    assert righe[0][2] == C.impronta(token) and righe[3][2] == C.impronta(altro)
    assert all(r[11] and len(r[11]) == 64 for r in righe)                              # solo HMAC dell'IP
    assert all(r[10] is not None and r[10] >= 0 for r in righe)
    testo = repr(righe)
    for vietato in ("@", "?", "mtc1_", token, C.sha256_hex(token), "uno@example.com", "127.0.0.1", "email"):
        assert vietato not in testo, vietato


def test_registro_codice_finale_della_rotta(amb, monkeypatch):
    """Una rotta autorizzata che risponde 404 (risorsa di un altro account) o scoppia: codice ed esito veri."""
    _cid, token = _nuovo_collegamento(amb)

    def vista_404(**kw):
        return jsonify({"errore": "non trovata"}), 404

    def vista_rotta(**kw):
        raise RuntimeError("guasto simulato")
    monkeypatch.setitem(APP.view_functions, "cifra.ricetta_per_cifra",
                        C.richiede_collegamento("ricette:leggi")(vista_404))
    monkeypatch.setitem(APP.view_functions, "cifra.ricetta_sicurezza",
                        C.richiede_collegamento("ricette:leggi")(vista_rotta))
    assert _chiama("cifra.ricetta_per_cifra", token).status_code == 404
    assert _chiama("cifra.ricetta_sicurezza", token).status_code == 500
    assert [(r[7], r[8]) for r in _accessi(amb)] == [("rifiutato", 404), ("errore", 500)]


def test_registro_conservazione_e_categorie(amb):
    c = amb(); cur = c.cursor()
    for cat in C.CATEGORIE:
        C.registra_accesso(cur, cat, "sessione", "ok", codice=204)
    with pytest.raises(ValueError):
        C.registra_accesso(cur, "altro", "sessione", "ok")
    cur.execute("UPDATE collegamento_accessi SET ts = now() - interval '181 days' WHERE categoria = 'azione_titolare'")
    C.pulisci_registro(cur)
    c.commit(); c.close()
    assert sorted(r[0] for r in _accessi(amb)) == sorted(set(C.CATEGORIE) - {"azione_titolare"})


# ═══════════════════ 8. ordine dei lucchetti (addendum 6) ═══════════════════

def test_lucchetti_in_ordine_di_id_si_serializzano_senza_stallo(amb):
    c1, _t1 = _nuovo_collegamento(amb)
    c2, t2 = _nuovo_collegamento(amb, attivita="att-2")
    a = amb(); ca = a.cursor()
    assert [r[0] for r in C.blocca_collegamenti(ca, [c2, c1])] == [c1, c2]            # in ordine di id
    b = amb(); cb = b.cursor()
    cb.execute("SET lock_timeout = '300ms'")
    with pytest.raises(Exception) as e:                                                 # la revoca aspetta
        C.blocca_per_token(cb, C.sha256_hex(t2))
    assert type(e.value).__name__ == "LockNotAvailable"
    b.rollback()
    a.commit(); a.close()
    riga = C.blocca_per_token(cb, C.sha256_hex(t2))                                    # libero: passa
    assert riga[1] == c2 and riga[2] == "attivo"
    b.rollback(); b.close()
    # ordini opposti in parallelo, ripetuti: nessuno stallo
    errori = []

    def lavora(ids):
        for _ in range(15):
            c = amb()
            try:
                cur = c.cursor()
                C.blocca_collegamenti(cur, ids)
                time.sleep(0.002)
                c.commit()
            except Exception as ex:
                errori.append(type(ex).__name__)
            finally:
                c.close()
    th = [threading.Thread(target=lavora, args=(o,)) for o in ([c1, c2], [c2, c1], [c2, c1], [c1, c2])]
    [t.start() for t in th]
    [t.join() for t in th]
    assert errori == []
    a = amb(); ca = a.cursor()
    assert [r[0] for r in C.blocca_collegamenti_account(ca, 1)] == [c1, c2]
    a.rollback(); a.close()
