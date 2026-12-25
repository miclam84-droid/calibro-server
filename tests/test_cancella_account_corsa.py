"""Corsa tra una scrittura e la cancellazione dell'account (revisore 19/12 sera, questione 2).

Il problema: una richiesta valida il token, poi scrive in un'altra transazione. Se nel
frattempo la cancellazione dell'account ha fatto commit, la riga scritta resta nel database
con l'id di un account che non c'è più (non leggibile da nessuno, ma non cancellata).

Il rimedio (auth.blocca_account, chiamata come PRIMA istruzione della transazione di ogni
scrittura legata a un account): SELECT 1 FROM utenti WHERE id = … AND attivo FOR KEY SHARE.
La cancellazione prende la stessa riga FOR UPDATE, quindi:
  - cancellazione già fatta (o in corso) → la scrittura aspetta, non trova la riga, non scrive;
  - scrittura arrivata prima → la cancellazione aspetta il commit e cancella anche quella riga.

Postgres VERO locale e usa-e-getta (fixture `pg` di test_cancella_account.py), connessioni
separate per ogni richiesta, thread veri per le prove concorrenti.
"""
import threading

import flask
import pytest

import ai
import auth
import db
import oss
import routes.auth_routes as ar
import routes.chat as chat
import routes.cifra as cifra
import routes.conversazioni as conversazioni
import routes.listino as listino
import routes.menu_builder as menu_builder
import routes.misc as misc
import routes.misura_sensoriale as misura_sensoriale
import routes.quaderno_unico as quaderno_unico
import routes.registra_verifica as registra_verifica
import routes.stato as stato

from test_cancella_account import pg, PW  # noqa: F401  (pg è una fixture)

TOK_A = "tokA_" + "a" * 38
TOK_B = "tokB_" + "b" * 38
DEV = "33333333-3333-4333-8333-333333333333"

# Solo le tabelle "dell'account" (le altre le crea il codice delle rotte al primo uso,
# con il suo schema vero). menu con proprietario come dopo G1.
SCHEMA = {
    "utenti": "id SERIAL PRIMARY KEY, ts TIMESTAMPTZ DEFAULT NOW(), email TEXT UNIQUE, password_h TEXT, "
              "piano TEXT DEFAULT 'free', attivo BOOLEAN DEFAULT TRUE, profilo_sensoriale JSONB",
    "sessioni": "token TEXT PRIMARY KEY, user_id INTEGER REFERENCES utenti(id), ts TIMESTAMPTZ DEFAULT NOW(), "
                "scade TIMESTAMPTZ DEFAULT NOW() + INTERVAL '30 days'",
    "menu": "id TEXT PRIMARY KEY, titolo TEXT, locale TEXT, lingua TEXT DEFAULT 'it', voci JSONB DEFAULT '[]', "
            "note TEXT, creato_il TIMESTAMP DEFAULT NOW(), aggiornato_il TIMESTAMP DEFAULT NOW(), "
            "tipo_menu TEXT, filosofia TEXT, tema_grafico TEXT, proprietario TEXT",
    "log_domande": "id SERIAL PRIMARY KEY, ts TIMESTAMPTZ DEFAULT NOW(), tipo TEXT, domanda TEXT, "
                   "fenomeni_trovati TEXT, esito TEXT, modello TEXT, feedback INTEGER, feedback_nota TEXT, user_id TEXT",
    "esperimenti": "id SERIAL PRIMARY KEY, ts TIMESTAMPTZ DEFAULT NOW(), nome TEXT, disciplina TEXT, note TEXT, "
                   "ph REAL, brix REAL, abv REAL, ey_perc REAL, tds_perc REAL, temperatura REAL, idratazione REAL, "
                   "ingredienti JSONB, fenomeni JSONB, costo_mercato_eur REAL, area_mercato TEXT, user_id TEXT",
}


def _db(pg):
    psycopg2 = pg["psycopg2"]
    pg["n"] += 1
    nome = f"corsa{pg['n']}"
    base = {k: pg[k] for k in ("host", "port", "user")}
    adm = psycopg2.connect(dbname="postgres", **base)
    adm.autocommit = True
    adm.cursor().execute(f"CREATE DATABASE {nome}")
    adm.close()

    def nuova():
        return psycopg2.connect(dbname=nome, **base)

    c = nuova()
    cur = c.cursor()
    for t, col in SCHEMA.items():
        cur.execute(f"CREATE TABLE {t} ({col})")
    cur.execute("INSERT INTO utenti (email, password_h) VALUES ('a@example.com', %s), ('b@example.com', %s)",
                (auth._hash_pw(PW), auth._hash_pw("altra-password")))
    cur.execute("INSERT INTO sessioni (token, user_id) VALUES (%s, 1), (%s, 2)", (TOK_A, TOK_B))
    c.commit()
    c.close()
    return nuova


def _collega(monkeypatch, nuova, convalida=None):
    """Ogni richiesta prende una connessione NUOVA (come dal pool) e la chiude alla fine.
    `convalida`: sostituisce la verifica del token nelle rotte che scrivono (None = vera)."""
    def chiudi(c):
        try:
            c.close()
        except Exception:
            pass
    for mod in (db, auth, ar, stato, quaderno_unico, registra_verifica, conversazioni, cifra,
                oss, ai, misc, chat):
        if hasattr(mod, "_get_conn"):
            monkeypatch.setattr(mod, "_get_conn", nuova)
        if hasattr(mod, "_release_conn"):
            monkeypatch.setattr(mod, "_release_conn", chiudi)
        if hasattr(mod, "DATABASE_URL"):
            monkeypatch.setattr(mod, "DATABASE_URL", "postgres://test-locale")
    monkeypatch.setattr(oss, "_TABLE_PRONTA", False)
    if convalida:
        for mod in (stato, cifra, conversazioni, chat):
            monkeypatch.setattr(mod, "_utente_da_token", convalida)
    app = flask.Flask(__name__)
    for bp in (ar.bp, stato.bp, quaderno_unico.bp_quaderno2, listino.bp_listino,
               misura_sensoriale.bp_misura, registra_verifica.bp_verifica, conversazioni.bp_conv,
               cifra.bp, menu_builder.bp_menu):
        app.register_blueprint(bp)
    return app


def _convalida_di_prima(tok):
    """Il risultato che la verifica del token ha dato PRIMA della cancellazione."""
    return {TOK_A: 1, TOK_B: 2}.get(tok)


def _cancella_a(app):
    return app.test_client().delete("/v1/auth/cancella-account", json={"password": PW},
                                    headers={"Authorization": "Bearer " + TOK_A})


def _righe_di(nuova, uid):
    """{tabella.colonna: n} delle righe che si riferiscono all'utente `uid` in QUALSIASI tabella:
    chiave_tipo='user' e chiave=id, user_id=id, proprietario='u:id', email dell'utente."""
    email = {1: "a@example.com", 2: "b@example.com"}[uid]
    c = nuova()
    cur = c.cursor()
    cur.execute("SELECT table_name, array_agg(column_name::text) FROM information_schema.columns "
                "WHERE table_schema = 'public' GROUP BY table_name")
    trovate = {}
    for tabella, colonne in cur.fetchall():
        if tabella in ("utenti", "sessioni"):
            continue                    # l'account stesso: B esiste, A è cancellato (test a parte)
        controlli = []
        if "chiave_tipo" in colonne and "chiave" in colonne:
            controlli.append(("chiave", "chiave_tipo = 'user' AND chiave = %s", str(uid)))
        if "user_id" in colonne:
            controlli.append(("user_id", "user_id::text = %s", str(uid)))
        if "proprietario" in colonne:
            controlli.append(("proprietario", "proprietario = %s", f"u:{uid}"))
        if "email" in colonne and tabella != "utenti":
            controlli.append(("email", "lower(email) = %s", email))
        for nome, cond, val in controlli:
            cur.execute(f'SELECT count(*) FROM "{tabella}" WHERE {cond}', (val,))
            n = cur.fetchone()[0]
            if n:
                trovate[f"{tabella}.{nome}"] = n
    c.close()
    return trovate


# ── le scritture legate a un account (una per percorso) ─────────────────────────────────

def _post(app, url, corpo, tok, bearer=False):
    h = {"Authorization": "Bearer " + tok} if bearer else {"X-Token": tok}
    return app.test_client().post(url, json=corpo, headers=h)


def _segna_studiato(app, tok, uid):
    with app.test_request_context("/nodo", headers={"X-Token": tok}):
        stato.segna_studiato("maillard")


def _si_dati_banco(app, tok, uid):
    """Il «sì» che sposta sull'account misure del banco e stato dei fenomeni scritti da anonimo
    (PR misure-consenso: al login non si sposta più niente da solo). Il token si verifica con
    lo stesso risultato di PRIMA della cancellazione, anche dove la rotta lo legge da auth."""
    dev = "4444444%d-4444-4444-8444-444444444444" % uid
    c = db._get_conn()
    cur = c.cursor()
    stato._init_tabella(cur)
    stato._init_banco(cur)
    cur.execute("INSERT INTO stato_fenomeni (chiave_tipo, chiave, fenomeno) VALUES ('device', %s, %s) "
                "ON CONFLICT DO NOTHING", (dev, f"fen-{uid}"))
    cur.execute("INSERT INTO misure_banco (chiave_tipo, chiave, fenomeno, valore) VALUES ('device', %s, 'ph', 3.2)",
                (dev,))
    c.commit()
    c.close()
    originale = auth._utente_da_token
    auth._utente_da_token = _convalida_di_prima
    try:
        h = {"X-Token": tok, "X-Device-Id": dev}
        cl = app.test_client()
        d = cl.get("/v1/quaderno2/dispositivo", headers=h).get_json()
        cl.post("/v1/quaderno2/dispositivo/sposta", headers=h, json={"ids": d["ids"] + d["ids_banco"]})
    finally:
        auth._utente_da_token = originale


def _gate_trial(app, tok):
    # dopo #804 il gate calcola l'impronta dell'IP dalla richiesta (utils.ip_client): serve un contesto
    with app.test_request_context("/chiedi", environ_base={"REMOTE_ADDR": "10.9.9.9"}):
        return chat._gate_trial_chat(tok, None, "10.9.9.9")


SCRITTURE = {
    "stato_fenomeni /v1/misura": lambda app, tok, uid: _post(
        app, "/v1/misura", {"fenomeno": "maillard", "valore": 140}, tok),
    "stato_fenomeni segna_studiato": _segna_studiato,
    "stato_fenomeni + misure_banco: sì dal dispositivo": _si_dati_banco,
    "misure_banco /v1/banco/salva": lambda app, tok, uid: _post(
        app, "/v1/banco/salva", {"fenomeno": "ph", "valore": 3.2}, tok),
    "quaderno_record /v1/quaderno2/salva": lambda app, tok, uid: _post(
        app, "/v1/quaderno2/salva", {"funzione": "f", "tipo": "t", "titolo": "SEGRETO",
                                     "stato_input": {"x": 1}, "stato_output": {"y": 2}}, tok),
    "quaderno_record /v1/listino": lambda app, tok, uid: _post(
        app, "/v1/listino", {"ingrediente": "farina", "prezzo_kg": 1.2}, tok),
    "quaderno_record /v1/misura-sensoriale": lambda app, tok, uid: _post(
        app, "/v1/misura-sensoriale", {"ingrediente": "limone", "asse": "acido", "valore": 8}, tok),
    "verifiche_proprieta /v1/registra-verifica": lambda app, tok, uid: _post(
        app, "/v1/registra-verifica", {"nodo_id": "n1", "asse": "acido", "stato": "verificato",
                                       "valore": 3}, tok),
    "conversazioni /v1/conversazioni/salva": lambda app, tok, uid: _post(
        app, "/v1/conversazioni/salva", {"domanda": "SEGRETO?", "risposta": "sì"}, tok),
    "esperimenti /v1/quaderno": lambda app, tok, uid: _post(
        app, "/v1/quaderno", {"nome": "SEGRETO"}, tok, bearer=True),
    "menu /v1/menu/crea": lambda app, tok, uid: _post(
        app, "/v1/menu/crea", {"titolo": "Carta SEGRETA", "voci": []}, tok),
    "app_logs oss.log_write": lambda app, tok, uid: oss.log_write(
        "ERROR", "/x", uid, "errore", None, 1),
    "funnel_eventi oss.funnel_write": lambda app, tok, uid: oss.funnel_write(
        "paid", user_id=uid, email={1: "a@example.com", 2: "b@example.com"}[uid]),
    "funnel_eventi ai.log_funnel": lambda app, tok, uid: ai.log_funnel(
        "checkout", user_id=uid, email={1: "a@example.com", 2: "b@example.com"}[uid], meta={"x": 1}),
    "log_domande supporto": lambda app, tok, uid: misc._salva_richiesta_supporto("aiuto SEGRETO", uid),
    "trial_chat chat._gate_trial_chat": lambda app, tok, uid: _gate_trial(app, tok),
}


@pytest.mark.parametrize("nome", list(SCRITTURE))
def test_pg_scrittura_validata_prima_e_arrivata_dopo_il_commit_non_lascia_righe(pg, monkeypatch, nome):
    """Il token di A è stato verificato PRIMA della cancellazione; la scrittura arriva DOPO
    il commit della cancellazione → nessuna riga riferita ad A in nessuna tabella.
    Controllo di non regressione: la stessa scrittura per B (account vivo) scrive."""
    nuova = _db(pg)
    app = _collega(monkeypatch, nuova, convalida=_convalida_di_prima)
    scrivi = SCRITTURE[nome]
    scrivi(app, TOK_B, 2)                       # crea le tabelle (schema vero) e una riga di B
    prima_b = _righe_di(nuova, 2)
    assert prima_b, "la scrittura di B doveva lasciare una riga"
    assert _cancella_a(app).status_code == 200
    assert _righe_di(nuova, 1) == {}
    scrivi(app, TOK_A, 1)                       # la richiesta di A, validata prima, arriva ora
    assert _righe_di(nuova, 1) == {}, "scrittura tardiva rimasta per l'account cancellato"
    scrivi(app, TOK_B, 2)                       # B continua a scrivere come prima
    dopo_b = _righe_di(nuova, 2)
    assert sum(dopo_b.values()) >= sum(prima_b.values()), (prima_b, dopo_b)


# ── prove concorrenti vere (due connessioni, due thread) sul Quaderno ───────────────────

def _quaderno_di(nuova, uid):
    c = nuova()
    cur = c.cursor()
    cur.execute("SELECT count(*) FROM quaderno_record WHERE chiave_tipo = 'user' AND chiave = %s", (str(uid),))
    n = cur.fetchone()[0]
    c.close()
    return n


def _scrivi_quaderno(app, esito, tok=TOK_A):
    esito["r"] = app.test_client().post(
        "/v1/quaderno2/salva", headers={"X-Token": tok},
        json={"funzione": "f", "tipo": "t", "titolo": "SEGRETO-A", "stato_input": {}, "stato_output": {}})


def _prepara_quaderno(app, nuova):
    _scrivi_quaderno(app, {}, TOK_B)            # crea quaderno_record con lo schema vero
    assert _quaderno_di(nuova, 2) == 1


def test_pg_corsa_token_valido_poi_cancellazione_poi_scrittura(pg, monkeypatch):
    """Verifica del token VERA (sessione nel database), poi la richiesta si ferma prima di
    aprire la transazione; intanto la cancellazione fa commit; poi la richiesta scrive."""
    nuova = _db(pg)
    app = _collega(monkeypatch, nuova)              # nessuna convalida finta
    _prepara_quaderno(app, nuova)
    validato, riparti = threading.Event(), threading.Event()
    originale = quaderno_unico._conn

    def conn_dopo_pausa():
        validato.set()                               # il token è già stato verificato qui
        assert riparti.wait(10)
        return originale()

    monkeypatch.setattr(quaderno_unico, "_conn", conn_dopo_pausa)
    esito = {}
    t = threading.Thread(target=_scrivi_quaderno, args=(app, esito))
    t.start()
    assert validato.wait(10)
    assert _cancella_a(app).status_code == 200      # commit della cancellazione
    riparti.set()
    t.join(10)
    assert not t.is_alive()
    assert esito["r"].status_code == 401, esito["r"].get_json()
    assert _quaderno_di(nuova, 1) == 0
    assert _righe_di(nuova, 1) == {}


def test_pg_corsa_scrittura_in_corso_la_cancellazione_aspetta_e_la_cancella(pg, monkeypatch):
    """La scrittura ha già aperto la sua transazione (e preso il lucchetto dell'account)
    quando parte la cancellazione: la cancellazione aspetta il commit della scrittura, poi
    cancella anche la riga appena scritta."""
    nuova = _db(pg)
    app = _collega(monkeypatch, nuova)
    _prepara_quaderno(app, nuova)
    in_transazione, riparti = threading.Event(), threading.Event()
    originale = quaderno_unico._init

    def init_dopo_pausa(cur):
        in_transazione.set()                         # transazione della scrittura aperta
        assert riparti.wait(10)
        return originale(cur)

    monkeypatch.setattr(quaderno_unico, "_init", init_dopo_pausa)
    esito_w, esito_c = {}, {}
    w = threading.Thread(target=_scrivi_quaderno, args=(app, esito_w))
    w.start()
    assert in_transazione.wait(10)
    c = threading.Thread(target=lambda: esito_c.update(r=_cancella_a(app)))
    c.start()
    c.join(1.5)
    assert c.is_alive(), "la cancellazione doveva aspettare la scrittura in corso"
    riparti.set()
    w.join(10)
    c.join(10)
    assert not w.is_alive() and not c.is_alive()
    assert esito_w["r"].status_code == 200, esito_w["r"].get_json()
    assert esito_c["r"].status_code == 200, esito_c["r"].get_json()
    assert _quaderno_di(nuova, 1) == 0, "la riga scritta durante la cancellazione è rimasta"
    assert _righe_di(nuova, 1) == {}
    assert _quaderno_di(nuova, 2) == 1               # B intatto


def test_pg_corsa_cancellazione_in_corso_la_scrittura_aspetta_e_non_scrive(pg, monkeypatch):
    """La cancellazione ha preso la riga di A e non ha ancora fatto commit; arriva una
    scrittura con il token di A (la verifica VERA passa: la cancellazione non è ancora
    visibile). La scrittura aspetta; dopo il commit non scrive nulla."""
    from cancellazione_account import cancella_dati_account
    nuova = _db(pg)
    app = _collega(monkeypatch, nuova)
    _prepara_quaderno(app, nuova)
    canc = nuova()
    cancella_dati_account(canc.cursor(), 1)          # transazione aperta, lucchetto su utenti(1)
    esito = {}
    t = threading.Thread(target=_scrivi_quaderno, args=(app, esito))
    t.start()
    t.join(1.5)
    assert t.is_alive(), "la scrittura doveva aspettare la cancellazione in corso"
    canc.commit()
    canc.close()
    t.join(10)
    assert not t.is_alive()
    assert esito["r"].status_code == 401, esito["r"].get_json()
    assert _quaderno_di(nuova, 1) == 0
    assert _righe_di(nuova, 1) == {}


def test_blocca_account_id_non_numerico_falso_senza_query():
    class Cur:
        def execute(self, *a):
            raise AssertionError("nessuna query per un id non numerico")
    assert auth.blocca_account(Cur(), "a@example.com") is False
    assert auth.blocca_account(Cur(), None) is False
    assert auth.id_per_registro(Cur(), None) is None


# ── verifica finale 19/12: il lucchetto dura fino al commit anche con una connessione del pool
#    rimasta in autocommit (chi accende autocommit su una connessione del pool non lo rispegne:
#    GET /v1/composti/<ingrediente> nel ramo d'errore, routes/api.py). In autocommit il
#    SELECT … FOR KEY SHARE vale una sola istruzione: la scrittura arriverebbe senza lucchetto,
#    e anche la cancellazione perderebbe il suo FOR UPDATE e la sua transazione unica.

def test_get_conn_restituisce_connessione_senza_autocommit():
    class Conn:
        autocommit = True

    class Pool:
        def getconn(self):
            return conn

    conn = Conn()
    orig = db._get_pool
    db._get_pool = lambda: Pool()
    try:
        assert db._get_conn() is conn
    finally:
        db._get_pool = orig
    assert conn.autocommit is False


def test_pg_lucchetto_tenuto_anche_se_la_connessione_del_pool_era_in_autocommit(pg, monkeypatch):
    from psycopg2 import pool as pgpool, errors as pgerr
    psycopg2 = pg["psycopg2"]
    nuova = _db(pg)
    c0 = nuova()
    dsn = c0.dsn
    c0.close()
    p = pgpool.ThreadedConnectionPool(2, 10, dsn)
    monkeypatch.setattr(db, "_pg_pool", p)
    try:
        c1 = db._get_conn()
        c1.autocommit = True                     # come /v1/composti nel ramo d'errore
        db._release_conn(c1)
        c2 = db._get_conn()
        assert c2 is c1                          # il pool restituisce proprio quella connessione
        cur = c2.cursor()
        assert auth.blocca_account(cur, 1) is True
        altra = psycopg2.connect(dsn)
        try:
            with pytest.raises(pgerr.LockNotAvailable):
                altra.cursor().execute("SELECT 1 FROM utenti WHERE id = 1 FOR UPDATE NOWAIT")
        finally:
            altra.rollback()
            altra.close()
        c2.rollback()
        db._release_conn(c2)
    finally:
        p.closeall()


# ── verifica finale 19/12: scritture legate all'account che NON passavano dal lucchetto.
#    sso_tokens (POST /v1/token/generate) e reset_token (POST /v1/auth/reset-richiesta)
#    leggevano la riga utenti SENZA lucchetto e poi scrivevano l'email: se la cancellazione
#    era in corso (lucchetto preso, commit non ancora fatto), la lettura passava, la riga con
#    l'email veniva scritta DOPO la pulizia della cancellazione e restava.

def _cancellazione_in_corso_poi(nuova, scrittura):
    """Apre la cancellazione di A senza commit, lancia `scrittura` in un thread e controlla che
    ASPETTI; poi fa commit e restituisce l'esito della scrittura."""
    from cancellazione_account import cancella_dati_account
    canc = nuova()
    cancella_dati_account(canc.cursor(), 1)          # transazione aperta, lucchetto su utenti(1)
    esito = {}
    t = threading.Thread(target=lambda: esito.update(r=scrittura()))
    t.start()
    t.join(1.5)
    aspettava = t.is_alive()
    canc.commit()
    canc.close()
    t.join(10)
    assert not t.is_alive()
    return aspettava, esito["r"]


def test_pg_sso_token_con_cancellazione_in_corso_aspetta_e_non_scrive_l_email(pg, monkeypatch):
    nuova = _db(pg)
    app = _collega(monkeypatch, nuova)
    r_b = app.test_client().post("/v1/token/generate", json={"ricetta_id": 1},
                                 headers={"Authorization": "Bearer " + TOK_B})
    assert r_b.status_code == 200, r_b.get_json()         # B (account vivo) funziona come prima
    aspettava, r = _cancellazione_in_corso_poi(nuova, lambda: app.test_client().post(
        "/v1/token/generate", json={"ricetta_id": 1}, headers={"Authorization": "Bearer " + TOK_A}))
    assert aspettava, "la scrittura doveva aspettare la cancellazione in corso"
    assert r.status_code == 409, r.get_json()
    assert _righe_di(nuova, 1) == {}


def test_pg_reset_password_con_cancellazione_in_corso_aspetta_e_non_scrive_l_email(pg, monkeypatch):
    nuova = _db(pg)
    app = _collega(monkeypatch, nuova)
    monkeypatch.setenv("MATTER_BASE_URL", "https://esempio.test")
    inviate = []
    monkeypatch.setattr(ar, "_invia_email_resend_esito",
                        lambda **k: inviate.append(k["to"]) or {"esito": "inviata"})
    r_b = app.test_client().post("/v1/auth/reset-richiesta", json={"email": "b@example.com"})
    assert r_b.status_code == 200 and inviate == ["b@example.com"]     # B come prima
    aspettava, r = _cancellazione_in_corso_poi(nuova, lambda: app.test_client().post(
        "/v1/auth/reset-richiesta", json={"email": "a@example.com"}))
    assert aspettava, "la richiesta di reset doveva aspettare la cancellazione in corso"
    assert r.status_code == 200                           # risposta sempre uguale (non rivela nulla)
    assert inviate == ["b@example.com"]                   # nessun link all'account cancellato
    assert _righe_di(nuova, 1) == {}


# ── verifica finale 19/12: se la scrittura fallisce DOPO aver preso il lucchetto, la
#    transazione va chiusa. Altrimenti la connessione resta aperta col lucchetto e la
#    cancellazione di quell'account aspetta per sempre (nessun statement_timeout).
#    ai.log_funnel è raggiungibile senza login (POST /v1/funnel/track, user_id dal corpo).

def _riga_libera(nuova, uid):
    from psycopg2 import errors as pgerr
    c = nuova()
    try:
        c.cursor().execute("SELECT 1 FROM utenti WHERE id = %s FOR UPDATE NOWAIT", (uid,))
        return True
    except pgerr.LockNotAvailable:
        return False
    finally:
        c.rollback()
        c.close()


def _come_il_pool(monkeypatch, mod, nuova):
    """Come il pool vero, tiene un riferimento a ogni connessione data (pool._used): una
    connessione mai restituita NON viene chiusa dal garbage collector."""
    tenute = []

    def prendi():
        c = nuova()
        tenute.append(c)
        return c
    monkeypatch.setattr(mod, "_get_conn", prendi)
    return tenute


def test_pg_log_funnel_che_fallisce_dopo_il_lucchetto_lo_rilascia(pg, monkeypatch):
    nuova = _db(pg)
    _collega(monkeypatch, nuova)
    tenute = _come_il_pool(monkeypatch, ai, nuova)
    # email non testo: errore lato Python dopo il lucchetto, la transazione resta aperta
    assert ai.log_funnel("signup", user_id=1, email=123) is None
    libera = _riga_libera(nuova, 1)
    for c in tenute:
        c.close()
    assert libera, "lucchetto rimasto preso: la cancellazione di A resterebbe ferma"


def test_pg_quaderno_cifra_che_fallisce_dopo_il_lucchetto_lo_rilascia(pg, monkeypatch):
    nuova = _db(pg)
    app = _collega(monkeypatch, nuova)
    tenute = _come_il_pool(monkeypatch, cifra, nuova)
    # errore lato client (psycopg2 non sa adattare un dizionario): la transazione resta APERTA
    # col lucchetto. (Un errore lato server invece chiude da solo la transazione e i lucchetti.)
    r = _post(app, "/v1/quaderno", {"nome": "x", "ph": {"a": 1}}, TOK_A, bearer=True)
    assert r.status_code == 500, r.get_json()
    libera = _riga_libera(nuova, 1)
    for c in tenute:
        c.close()
    assert libera, "lucchetto rimasto preso: la cancellazione di A resterebbe ferma"


def test_pg_sso_token_che_fallisce_dopo_il_lucchetto_lo_rilascia(pg, monkeypatch):
    nuova = _db(pg)
    app = _collega(monkeypatch, nuova)
    tenute = _come_il_pool(monkeypatch, cifra, nuova)
    r = app.test_client().post("/v1/token/generate", json={"ricetta_id": {"a": 1}},
                               headers={"Authorization": "Bearer " + TOK_A})
    assert r.status_code == 500
    libera = _riga_libera(nuova, 1)
    for c in tenute:
        c.close()
    assert libera, "lucchetto rimasto preso: la cancellazione di A resterebbe ferma"
