"""PR #847, correzioni del revisore (26/12) — Postgres usa e getta, driver vero (psycopg2):
(1) tipi simmetrici in eredita_composti(): genitore Ingrediente/Prodotto anche se passato per id,
    figlio solo Ingrediente;
(2) composti_bloccati(): data letto come dict o come testo JSON; valore malformato o errore di
    lettura -> bloccato (nessuna scrittura); provato con il cursore psycopg2 e con db._PgCompat;
(3) trigger nel DATABASE (eredita_composti.MIGRAZIONE_DIFESA): anche un INSERT/UPDATE/COPY SQL
    diretto di un arco contiene_composto da/verso un nodo 'non_disponibile' viene rifiutato;
    e, a guardia del codice spenta, e' il database a fermare la scrittura.
Nessun database del progetto, nessuna rete, nessuna AI."""
import io
import json

import psycopg2
import psycopg2.errors
import pytest

import config
import db as dbmod
import eredita_composti as ec
from test_eredita_composti_bloccata import (  # noqa: F401  (pg e db sono fixture)
    BLOCCATI, ND, _DbCompat, _app_percorsi, _composti_di, _impronta, db, pg)


def _nodo(cur, nid, tipo, data, nome=None):
    """data: oggetto Python (diventa JSON) oppure ('sql', '<letterale jsonb>')."""
    if isinstance(data, tuple):
        cur.execute(f"INSERT INTO nodes (id,type,name,data) VALUES (%s,%s,%s,{data[1]})", (nid, tipo, nome or nid))
    else:
        cur.execute("INSERT INTO nodes (id,type,name,data) VALUES (%s,%s,%s,%s)",
                    (nid, tipo, nome or nid, None if data is None else json.dumps(data)))


def _arco(cur, a, b, rel="contiene_composto"):
    cur.execute("INSERT INTO edges (from_id,to_id,relation,data) VALUES (%s,%s,%s,'{}')", (a, b, rel))


# ═══════════════════════════════ (1) tipi simmetrici ═══════════════════════════════

def test_genitore_per_id_deve_essere_ingrediente_o_prodotto(db):
    cur = db.cursor()
    # un Fenomeno e un Composto CON archi contiene_composto: per id prima passavano
    _nodo(cur, "fen-prova", "Fenomeno", {}, "latte fenomeno")
    _nodo(cur, "prod-usda-latte", "Prodotto", {}, "latte usda")
    for c in ("c-limonene", "c-diacetile"):
        _arco(cur, "fen-prova", c)
        _arco(cur, "prod-usda-latte", c)
    _arco(cur, "c-linalolo", "c-acetico")
    db.commit()
    prima = _impronta(db)
    for gid in ("fen-prova", "c-linalolo", "tr-latte"):
        with pytest.raises(ec.EreditaRifiutata) as e:
            ec.eredita_composti(cur, "ing-sale-doppio-a", genitore_id=gid, esegui=True)
        assert e.value.codice == "GENITORE_TIPO_NON_AMMESSO", gid
    with pytest.raises(ec.EreditaRifiutata) as e:   # per nome il Fenomeno non si trova nemmeno
        ec.eredita_composti(cur, "ing-sale-doppio-a", genitore_nome="latte fenomeno")
    assert e.value.codice == "GENITORE_NON_TROVATO"
    db.rollback()
    assert _impronta(db) == prima
    ok = ec.eredita_composti(cur, "ing-sale-doppio-a", genitore_id="prod-usda-latte")   # Prodotto: ammesso
    assert ok["archi_da_copiare"] == 2 and ok["archi_scritti"] == 0
    db.rollback()


def test_figlio_solo_ingrediente(db):
    cur = db.cursor()
    _nodo(cur, "prod-impasto-frigo", "Prodotto", {}, "Impasto in frigo")
    db.commit()
    prima = _impronta(db)
    for fid in ("prod-impasto-frigo", "c-acetico", "tr-latte"):
        with pytest.raises(ec.EreditaRifiutata) as e:
            ec.eredita_composti(cur, fid, genitore_id="ahn_milk", esegui=True)
        assert e.value.codice == "FIGLIO_TIPO_NON_AMMESSO", fid
    db.rollback()
    assert _impronta(db) == prima
    assert ec.TIPI_FIGLIO == ("Ingrediente",) and ec.TIPI_GENITORE == ("Ingrediente", "Prodotto")


# ═══════════════════════ (2) lettura conservativa di composti_stato ═══════════════════════

# (id, data come letterale SQL jsonb, bloccato atteso)
CASI_JSONB = [
    ("n-nd", "'{\"composti_stato\": \"non_disponibile\"}'", True),
    ("n-nd-spazi", "'{\"composti_stato\": \"  Non_Disponibile \"}'", True),
    ("n-verificato", "'{\"composti_stato\": \"verificato\"}'", False),
    ("n-vuoto", "'{}'", False),
    ("n-stato-null", "'{\"composti_stato\": null}'", False),
    ("n-json-null", "'null'", False),
    ("n-sql-null", "NULL", False),
    ("n-doppia-codifica", "to_jsonb('{\"composti_stato\": \"non_disponibile\"}'::text)", True),
    ("n-doppia-ok", "to_jsonb('{\"x\": 1}'::text)", False),
    ("n-lista", "'[1, 2]'", True),
    ("n-numero", "'7'", True),
    ("n-testo-non-json", "'\"non e json\"'", True),
    ("n-stato-lista", "'{\"composti_stato\": [\"non_disponibile\"]}'", True),
    ("n-stato-numero", "'{\"composti_stato\": 1}'", True),
]


def _semina_casi(db):
    cur = db.cursor()
    for nid, letterale, _ in CASI_JSONB:
        _nodo(cur, nid, "Ingrediente", ("sql", letterale))
    db.commit()


def test_composti_bloccati_cursore_psycopg2_e_pgcompat(db):
    _semina_casi(db)
    cur = db.cursor()
    compat = dbmod._PgCompat(db)   # l'oggetto vero di db.py: segnaposto '?', riga dict
    ec.assicura_difesa(cur)   # per confrontare Python e la funzione SQL del trigger, caso per caso
    for nid, letterale, atteso in CASI_JSONB:
        assert ec.composti_bloccati(cur, nid) is atteso, (nid, letterale)
        assert ec.composti_bloccati(compat, nid, "?") is atteso, (nid, letterale)
        cur.execute(f"SELECT {ec.FUNZIONE_DATO}(data, true) FROM nodes WHERE id=%s", (nid,))
        assert cur.fetchone()[0] is atteso, ("SQL", nid, letterale)
    db.rollback()
    assert ec.composti_bloccati(cur, "nodo-che-non-esiste") is False
    assert ec.composti_bloccati(compat, "nodo-che-non-esiste", "?") is False


def test_composti_bloccati_colonna_testo_malformata(pg):
    """Colonna data TEXT (come in sqlite o in un DB vecchio): il testo arriva come str dal driver."""
    conn = psycopg2.connect(pg)
    cur = conn.cursor()
    cur.execute("DROP SCHEMA IF EXISTS testo CASCADE; CREATE SCHEMA testo; SET search_path = testo")
    cur.execute("CREATE TABLE nodes (id TEXT PRIMARY KEY, data TEXT)")
    casi = [("t-nd", '{"composti_stato":"non_disponibile"}', True), ("t-ok", '{"composti_stato":"x"}', False),
            ("t-rotto", '{"composti_stato": "non_disp', True), ("t-vuoto", "", True), ("t-spazi", "   ", True),
            ("t-null", None, False), ("t-json-null", "null", False), ("t-lista", "[]", True),
            ("t-doppio", json.dumps(json.dumps({"composti_stato": "non_disponibile"})), True)]
    for nid, d, _ in casi:
        cur.execute("INSERT INTO nodes VALUES (%s,%s)", (nid, d))
    for nid, d, atteso in casi:
        assert ec.composti_bloccati(cur, nid) is atteso, (nid, d)
    conn.rollback()
    conn.close()


def test_errore_di_lettura_vuol_dire_bloccato(pg):
    conn = psycopg2.connect(pg)
    cur = conn.cursor()
    cur.execute("DROP SCHEMA IF EXISTS vuoto CASCADE; CREATE SCHEMA vuoto; SET search_path = vuoto")
    assert ec.composti_bloccati(cur, "ahn_milk") is True          # tabella nodes assente: errore -> bloccato
    assert ec.composti_bloccati(cur, "ahn_milk") is True          # transazione ormai abortita: idem
    conn.rollback()
    conn.close()

    class _Strano:
        def execute(self, *a):
            return None

        def fetchone(self):
            return 12345   # riga di forma inattesa
    assert ec.composti_bloccati(_Strano(), "x") is True


def test_dato_bloccante_valori_python():
    assert ec.dato_bloccante({"composti_stato": "non_disponibile"}) is True
    assert ec.dato_bloccante(b'{"composti_stato":"non_disponibile"}') is True
    assert ec.dato_bloccante(memoryview(b'{"composti_stato":"ok"}')) is False
    assert ec.dato_bloccante(b"\xff\xfe") is True
    # str = contenuto di una stringa jsonb: due livelli si leggono, il terzo resta testo -> illeggibile
    assert ec.dato_bloccante(json.dumps(json.dumps({"composti_stato": "x"}))) is False
    assert ec.dato_bloccante(json.dumps(json.dumps(json.dumps({})))) is True
    assert ec.dato_bloccante(json.dumps(json.dumps(json.dumps({}))), rigoroso=False) is False
    assert ec.dato_bloccante(None) is False and ec.dato_bloccante({}) is False


def test_percorso_vero_salta_un_nodo_con_data_illeggibile(db):
    from aggiungi_ingrediente import aggiungi_al_grafo
    cur = db.cursor()
    _nodo(cur, "ai_strutto", "Ingrediente", ("sql", "'[\"rotto\"]'"), "strutto")
    db.commit()
    res = aggiungi_al_grafo(_DbCompat(db), "strutto", ["linalool"])
    db.commit()
    assert res["composti_aggiunti"] == 0 and res.get("bloccato")
    assert _composti_di(db, "ai_strutto") == 0


# ═════════════════════════════ (3) trigger nel database ═════════════════════════════

@pytest.fixture
def difesa(db):
    cur = db.cursor()
    ec.assicura_difesa(cur)
    db.commit()
    return db


def _rifiutato(conn, sql, params=()):
    cur = conn.cursor()
    with pytest.raises(psycopg2.errors.CheckViolation) as e:
        cur.execute(sql, params)
    conn.rollback()
    return str(e.value)


def test_migrazione_idempotente_e_verificata(difesa):
    cur = difesa.cursor()
    assert ec.verifica_difesa(cur) == []
    ec.assicura_difesa(cur)   # seconda volta: nessun errore, stesso risultato
    ec.assicura_difesa(cur)
    difesa.commit()
    assert ec.verifica_difesa(cur) == []
    cur.execute("SELECT COUNT(*) FROM pg_trigger WHERE tgname=%s", (ec.TRIGGER,))
    assert cur.fetchone()[0] == 1
    assert ec.archi_gia_in_conflitto(cur) == 0
    cur.execute("ALTER TABLE edges DISABLE TRIGGER " + ec.TRIGGER)
    assert ec.verifica_difesa(cur) == [f"trigger {ec.TRIGGER} non attivo (tgenabled='D')"]
    difesa.rollback()


def test_insert_sql_diretto_rifiutato(difesa):
    prima = _impronta(difesa)
    for nid in BLOCCATI:
        msg = _rifiutato(difesa, "INSERT INTO edges (from_id,to_id,relation,data) "
                                 "VALUES (%s,'c-limonene','contiene_composto','{}')", (nid,))
        assert nid in msg and "non_disponibile" in msg
    # ON CONFLICT DO NOTHING, INSERT ... SELECT in blocco, UPDATE che sposta, arco al contrario
    _rifiutato(difesa, "INSERT INTO edges VALUES ('ing-latte-intero-fresco','c-limonene','contiene_composto','{}') "
                       "ON CONFLICT DO NOTHING")
    _rifiutato(difesa, "INSERT INTO edges (from_id,to_id,relation,data) SELECT 'ing-latte-intero-fresco', to_id, "
                       "relation, data FROM edges WHERE from_id='ahn_milk' AND relation='contiene_composto'")
    _rifiutato(difesa, "UPDATE edges SET from_id='ing-burro-chiarificato' WHERE from_id='ahn_cocoa' "
                       "AND relation='contiene_composto'")
    _rifiutato(difesa, "UPDATE edges SET relation='contiene_composto' WHERE from_id='ing-latte-intero-fresco'")
    _rifiutato(difesa, "INSERT INTO edges VALUES ('c-limonene','ing-aceto-di-jerez','contiene_composto','{}')")
    cur = difesa.cursor()
    with pytest.raises(psycopg2.errors.CheckViolation):
        cur.copy_expert("COPY edges (from_id,to_id,relation,data) FROM STDIN",
                        io.StringIO("ahn_milk\tc-acetico\tcontiene_composto\t{}\n"
                                    "ing-latte-intero-fresco\tc-acetico\tcontiene_composto\t{}\n"))
    difesa.rollback()
    assert _impronta(difesa) == prima


def test_trigger_stato_scritto_male_e_data_illeggibile(difesa):
    cur = difesa.cursor()
    _nodo(cur, "ing-spazi", "Ingrediente", {"composti_stato": " NON_disponibile "})
    _nodo(cur, "ing-lista", "Ingrediente", ("sql", "'[1]'"))
    _nodo(cur, "ing-doppio", "Ingrediente", ("sql", "to_jsonb('{\"composti_stato\":\"non_disponibile\"}'::text)"))
    _nodo(cur, "ing-stato-num", "Ingrediente", {"composti_stato": 3})
    _nodo(cur, "c-strano", "Composto", ("sql", "'[\"dato strano\"]'"))
    difesa.commit()
    for nid in ("ing-spazi", "ing-lista", "ing-doppio", "ing-stato-num"):
        _rifiutato(difesa, "INSERT INTO edges VALUES (%s,'c-limonene','contiene_composto','{}')", (nid,))
    # sul Composto di arrivo un data strano NON blocca (vale solo lo stato esplicito)
    _arco(cur, "ahn_milk", "c-strano")
    difesa.rollback()


def test_trigger_lascia_passare_il_resto(difesa):
    cur = difesa.cursor()
    _arco(cur, "ahn_milk", "c-acetico")                               # nodo normale
    _arco(cur, "ing-latte-intero-fresco", "ahn_milk", "tradizione")   # altra relazione su nodo bloccato
    cur.execute("UPDATE edges SET data='{\"x\":1}' WHERE from_id='ahn_apple'")
    cur.execute("DELETE FROM edges WHERE from_id='ing-latte-intero-fresco'")   # la bonifica puo' cancellare
    difesa.commit()
    assert _composti_di(difesa, "ahn_milk") == 3


def test_senza_guardia_nel_codice_ferma_il_database(difesa, pg, monkeypatch, tmp_path):
    """Guardia Python spenta di proposito: l'import vero prova a scrivere sul nodo svuotato e il
    database lo rifiuta; l'import annulla tutto, nessun composto arriva."""
    import routes.importa_composti as ic
    monkeypatch.setattr(ic, "composti_bloccati", lambda *a, **k: False)
    p = tmp_path / "composti.json"
    p.write_text(json.dumps({"ingredienti": [
        {"ingrediente": "latte", "composti": [{"composto": "acetic acid", "fonte": "prova"}]},
        {"ingrediente": "Latte intero fresco", "composti": [{"composto": "diacetyl", "fonte": "prova"}]}]}),
        encoding="utf-8")
    monkeypatch.setattr(ic, "_PATH", str(p))
    viste = []
    monkeypatch.setattr(ic, "_testo_errore", lambda e: viste.append(e) or "errore")
    prima = _impronta(difesa)
    r = _app_percorsi(pg, monkeypatch).test_client().get("/admin/importa-composti?esegui=1")
    assert r.status_code == 500
    assert len(viste) == 1 and isinstance(viste[0], psycopg2.errors.CheckViolation)   # e' il trigger
    assert "ing-latte-intero-fresco" in str(viste[0])
    assert _impronta(difesa) == prima
    assert _composti_di(difesa, "ing-latte-intero-fresco") == 0


def test_annulla_toglie_la_difesa(difesa):
    cur = difesa.cursor()
    ec.annulla_difesa(cur)
    assert f"trigger {ec.TRIGGER} assente su edges" in ec.verifica_difesa(cur)
    _arco(cur, "ing-latte-intero-fresco", "c-acetico")   # senza trigger passa: era lui a fermarlo
    difesa.rollback()
    assert ec.verifica_difesa(difesa.cursor()) == []


def test_comando_flask_prova_e_vero(db, pg, monkeypatch):
    from app import app as APP
    monkeypatch.setattr(dbmod, "_get_conn", lambda: psycopg2.connect(pg))
    monkeypatch.setattr(dbmod, "_release_conn", lambda c: c.close())
    monkeypatch.setattr(config, "DATABASE_URL", "postgres://test-locale")
    cur = db.cursor()
    r = APP.test_cli_runner().invoke(args=["migra-difesa-composti", "--prova"])
    assert r.exit_code == 0 and r.output.startswith("PROVA: annullato"), r.output
    assert ec.md5_migrazione() in r.output
    assert f"trigger {ec.TRIGGER} assente su edges" in ec.verifica_difesa(cur)
    db.rollback()
    r = APP.test_cli_runner().invoke(args=["migra-difesa-composti"])
    assert r.exit_code == 0 and r.output.startswith("OK: trigger"), r.output
    assert "nodi bloccati: 0" in r.output
    assert ec.verifica_difesa(cur) == []
    db.rollback()
    r = APP.test_cli_runner().invoke(args=["migra-difesa-composti"])   # idempotente
    assert r.exit_code == 0, r.output
    r = APP.test_cli_runner().invoke(args=["migra-difesa-composti", "--annulla"])
    assert r.exit_code == 0 and "tolti" in r.output
    assert f"trigger {ec.TRIGGER} assente su edges" in ec.verifica_difesa(cur)
    db.rollback()
