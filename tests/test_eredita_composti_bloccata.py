"""Lotto 14 (verdetto del revisore 25/12): rotte di eredita' dei composti disattivate PRIMA della
bonifica 14a, e regole per il futuro come guardie (eredita_composti.py).

(a) le 11 rotte di eredita' (le 10 della proposta + /admin/eredita-composti-v2) rispondono 410
    con spiegazione e codice e non toccano il database (DB finto qui, Postgres usa e getta in (c));
(b) test statico: nel codice che scrive archi contiene_composto non puo' tornare un
    LIKE '%…%' … LIMIT 1 usato per scegliere il genitore;
(c) un nodo con composti_stato='non_disponibile' non riceve archi contiene_composto da nessun
    percorso rimasto attivo (elenco statico di tutti i percorsi + giro vero su Postgres usa e getta);
(d) l'helper eredita_composti() rifiuta sottostringhe, nomi ambigui e figli bloccati, e scrive
    data.origine = 'ereditato:<id>';
(e) correzione del revisore 26/12: SQL dinamico su edges, scrittori generici di archi (wrapper) e
    costanti 'contiene_composto' in liste chiuse; nessuno spegne il trigger. Il trigger stesso e i
    tipi/la lettura conservativa sono in tests/test_eredita_composti_difesa.py.
Postgres: initdb in una cartella temporanea, spento alla fine; nessun database del progetto.
Nessuna AI, nessuna rete."""
import ast
import glob
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import time

import flask
import pytest

RADICE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

import eredita_composti as ec  # noqa: E402

# Le 10 rotte della proposta del lotto 14 (approvate dal revisore) + la v2 trovata in piu'.
ROTTE_PROPOSTA = [
    "/admin/collega-varianti-genitore", "/admin/collega-composti-esteso",
    "/admin/aggiungi-formaggi-pesce", "/admin/aggiungi-verdure-erbe", "/admin/aggiungi-frutta-salumi",
    "/admin/aggiungi-legumi-dispensa", "/admin/aggiungi-pasticceria-bar",
    "/admin/aggiungi-tagli-carne", "/admin/aggiungi-varieta-pomodoro", "/admin/aggiungi-varieta-farina",
]
ROTTE_SPENTE = ROTTE_PROPOSTA + ["/admin/eredita-composti-v2"]


def _app_migrazioni():
    import routes.admin_migrazioni as mig
    app = flask.Flask(__name__)
    app.register_blueprint(mig.bp)
    return app


# ═══════════════════════════ (a) 410 senza toccare il database ═══════════════════════════

def test_elenco_rotte_spente_completo():
    assert sorted(ec.ROTTE_DISATTIVATE) == sorted(ROTTE_SPENTE)
    assert len(ROTTE_PROPOSTA) == 10


def test_rotte_spente_410_senza_database(monkeypatch):
    import psycopg2
    import routes.admin_migrazioni as mig
    chiamate = []

    def _vietato(*a, **k):
        chiamate.append(a)
        raise AssertionError("una rotta spenta ha aperto il database")

    monkeypatch.setattr(psycopg2, "connect", _vietato)
    monkeypatch.setattr(mig, "_get_conn", _vietato)
    c = _app_migrazioni().test_client()
    for rotta in ROTTE_SPENTE:
        for metodo in ("GET", "POST"):
            r = c.open(rotta + "?n=80&esegui=1", method=metodo, headers={"X-Admin-Secret": "qualsiasi"})
            if metodo == "POST":   # le rotte erano e restano solo GET: POST = 405, nessuna scrittura
                assert r.status_code == 405, (rotta, r.status_code)
                continue
            assert r.status_code == 410, (rotta, r.status_code)
            j = r.get_json()
            assert j["disattivato"] is True
            assert j["codice"] == ec.CODICE_ROTTA_DISATTIVATA
            assert j["strumento"] == rotta
            assert "sottostringa" in j["motivo"] and j["causa"]
            assert "aa25662" in j["codice_originale"]
    assert chiamate == []


def test_rotte_spente_corpo_di_una_sola_riga():
    """Il corpo di ogni rotta spenta e' docstring + return risposta_rotta_disattivata(<rotta>):
    nessun codice raggiungibile che legga o scriva."""
    albero, _ = _albero("routes/admin_migrazioni.py")
    trovate = {}
    for n in albero.body:
        if not isinstance(n, ast.FunctionDef):
            continue
        rotte = [d.args[0].value for d in n.decorator_list
                 if isinstance(d, ast.Call) and d.args and isinstance(d.args[0], ast.Constant)]
        for r in rotte:
            if r in ROTTE_SPENTE:
                corpo = n.body[1:] if ast.get_docstring(n) else n.body
                assert len(corpo) == 1 and isinstance(corpo[0], ast.Return), r
                chiamata = corpo[0].value
                assert isinstance(chiamata, ast.Call) and chiamata.func.id == "risposta_rotta_disattivata"
                assert chiamata.args[0].value == r
                trovate[r] = n.name
    assert sorted(trovate) == sorted(ROTTE_SPENTE)


def test_nessun_percorso_automatico_richiama_le_rotte():
    """Nessun cron, worker, workflow, pagina o script del repo richiama le rotte spente."""
    sospetti = []
    for f in _file_repo((".py", ".js", ".html", ".yml", ".yaml", ".toml", ".sh", ".json", ".md", "Procfile")):
        if f.endswith(("routes/admin_migrazioni.py", "eredita_composti.py",
                       "tests/test_eredita_composti_bloccata.py")):
            continue
        testo = open(f, encoding="utf-8", errors="ignore").read()
        for r in ROTTE_SPENTE:
            if r in testo:
                sospetti.append((os.path.relpath(f, RADICE), r))
    assert sospetti == []


# ═══════════════════ (b) niente genitore scelto con LIKE '%…%' … LIMIT 1 ═══════════════════

def _file_repo(estensioni=(".py",)):
    out = []
    for radice, cartelle, files in os.walk(RADICE):
        cartelle[:] = [c for c in cartelle if c not in (".git", "node_modules", "__pycache__", ".venv")]
        for f in files:
            if f.endswith(estensioni) or f in estensioni:
                out.append(os.path.join(radice, f))
    return out


def _codice_app():
    """File Python dell'app (radice + routes/), test esclusi."""
    return sorted(glob.glob(os.path.join(RADICE, "*.py")) + glob.glob(os.path.join(RADICE, "routes", "*.py")))


def _albero(rel_o_path):
    p = rel_o_path if os.path.isabs(rel_o_path) else os.path.join(RADICE, rel_o_path)
    src = open(p, encoding="utf-8").read()
    return ast.parse(src), src


def _testo_sql(nodo):
    if isinstance(nodo, ast.Constant) and isinstance(nodo.value, str):
        return nodo.value
    if isinstance(nodo, ast.JoinedStr):
        return "".join(v.value for v in nodo.values if isinstance(v, ast.Constant))
    return None


def _inizia_con_percento(nodo, in_somma=False):
    """Il parametro del LIKE comincia con '%' (f"%{x}%", "%" + x + "%", '%x%'): sottostringa."""
    if isinstance(nodo, ast.JoinedStr):
        v = nodo.values[0] if nodo.values else None
        return isinstance(v, ast.Constant) and str(v.value).startswith("%")
    if isinstance(nodo, ast.BinOp):
        return _inizia_con_percento(nodo.left, True)
    if isinstance(nodo, ast.Constant) and isinstance(nodo.value, str):
        return nodo.value.startswith("%") and (in_somma or len(nodo.value) > 1)
    return False


def _sql_delle_execute(fn):
    for c in ast.walk(fn):
        if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute) and c.func.attr == "execute" and c.args:
            sql = _testo_sql(c.args[0])
            if sql:
                yield c, sql


def _scrive_composti(fn, src):
    """La funzione inserisce archi contiene_composto: INSERT INTO edges con la relazione scritta,
    oppure con la relazione come parametro in una funzione che nomina contiene_composto."""
    nomina = "contiene_composto" in (ast.get_source_segment(src, fn) or "")
    for _, sql in _sql_delle_execute(fn):
        if re.search(r"INSERT\s+INTO\s+edges", sql, re.I):
            if "contiene_composto" in sql:
                return True
            if nomina and not re.search(r"'[a-z_]{3,}'", sql):   # relazione non scritta nel testo
                return True
    return False


_LIKE_LETTERALE = re.compile(r"LIKE\s+'%{1,2}[^']+'", re.I)   # LIKE '%%manzo%%' (sottostringa)
_LIKE_PARAM = re.compile(r"LIKE\s+%s", re.I)
_LIMIT_1 = re.compile(r"LIMIT\s+1\b", re.I)


def scelte_per_sottostringa(src):
    """[(funzione, riga)] delle execute() con LIKE '%…%' … LIMIT 1 dentro funzioni che scrivono archi
    contiene_composto (e nelle funzioni dello stesso file che queste chiamano)."""
    albero = ast.parse(src)
    funzioni = {n.name: n for n in ast.walk(albero) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}

    da_guardare = {nome for nome, f in funzioni.items() if _scrive_composti(f, src)}
    for nome in list(da_guardare):
        for c in ast.walk(funzioni[nome]):
            if isinstance(c, ast.Call) and isinstance(c.func, ast.Name) and c.func.id in funzioni:
                da_guardare.add(c.func.id)
    trovate = []
    for nome in sorted(da_guardare):
        for c in ast.walk(funzioni[nome]):
            if not (isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute) and c.func.attr == "execute"
                    and c.args):
                continue
            sql = _testo_sql(c.args[0])
            if not sql or not _LIMIT_1.search(sql):
                continue
            if _LIKE_LETTERALE.search(sql):
                trovate.append((nome, c.lineno))
            elif _LIKE_PARAM.search(sql) and len(c.args) > 1:
                parametri = c.args[1].elts if isinstance(c.args[1], (ast.Tuple, ast.List)) else [c.args[1]]
                if any(_inizia_con_percento(p) for p in parametri):
                    trovate.append((nome, c.lineno))
    return trovate


_VECCHIO_CODICE = '''
def vecchia(cur):
    cur.execute("""SELECT id FROM nodes WHERE id LIKE 'ahn_%%' AND LOWER(name) LIKE %s LIMIT 1""", (f"%{gen}%",))
    cur.execute("INSERT INTO edges (from_id,to_id,relation,data) VALUES (%s,%s,'contiene_composto',%s)", (a,b,c))

def vecchia2(cur):
    cur.execute("""SELECT id FROM nodes WHERE LOWER(name) LIKE '%%manzo%%'
                   ORDER BY 1 DESC LIMIT 1""")
    cur.execute("INSERT INTO edges (from_id,to_id,relation,data) VALUES (%s,%s,'contiene_composto',%s)", (a,b,c))

def vecchia3(cur):
    rm = _madre(cur, "mela")
    cur.execute("INSERT INTO edges (from_id,to_id,relation,data) VALUES (%s,%s,'contiene_composto',%s)", (a,b,c))

def _madre(cur, m):
    cur.execute("SELECT n.id FROM nodes n WHERE LOWER(n.name) LIKE %s ORDER BY 2 DESC LIMIT 1", ("%" + m + "%",))

def lecita(cur):
    cur.execute("SELECT id FROM nodes WHERE type='Composto' AND lower(name) LIKE %s LIMIT 1", (primo + "%",))
    cur.execute("SELECT id FROM nodes WHERE id LIKE 'ahn_%%' LIMIT 1")
    cur.execute("INSERT INTO edges (from_id,to_id,relation,data) VALUES (%s,%s,'contiene_composto',%s)", (a,b,c))
'''


def test_il_controllo_riconosce_il_vecchio_schema():
    trovate = {f for f, _ in scelte_per_sottostringa(_VECCHIO_CODICE)}
    assert trovate == {"vecchia", "vecchia2", "_madre"}   # 'lecita' (prefisso, id LIKE 'ahn_%') no


def test_nessun_genitore_scelto_per_sottostringa_nel_codice():
    colpevoli = []
    for f in _codice_app():
        src = open(f, encoding="utf-8").read()
        if "contiene_composto" not in src:
            continue
        colpevoli += [(os.path.relpath(f, RADICE), fn, riga) for fn, riga in scelte_per_sottostringa(src)]
    assert colpevoli == []


def test_helper_non_usa_like_ne_limit():
    src = open(os.path.join(RADICE, "eredita_composti.py"), encoding="utf-8").read()
    sql = " ".join(_testo_sql(c.args[0]) or "" for c in ast.walk(ast.parse(src))
                   if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute) and c.func.attr == "execute")
    assert "LIKE" not in sql.upper() and not _LIMIT_1.search(sql)


def test_nessuna_rotta_usa_ancora_l_helper():
    """eredita_composti() resta spento finche' il revisore non approva un uso."""
    usi = []
    for f in _codice_app():
        if f.endswith("eredita_composti.py"):
            continue
        albero, _ = _albero(f)
        for n in ast.walk(albero):
            if isinstance(n, ast.ImportFrom) and n.module == "eredita_composti":
                if any(a.name in ("eredita_composti", "*") for a in n.names):
                    usi.append(os.path.relpath(f, RADICE))
            if isinstance(n, ast.Attribute) and n.attr == "eredita_composti":
                usi.append(os.path.relpath(f, RADICE))
    assert usi == []


# ═══════════ (c) nessun percorso attivo da' composti a un nodo 'non_disponibile' ═══════════

# Percorsi che spostano archi di QUALSIASI relazione da un nodo all'altro (fusioni) e che non
# toccano mai ingredienti: lista chiusa, con il motivo.
_FUSIONI_FUORI_AMBITO = {
    ("routes/admin_migrazioni.py", "admin_consolida_doppioni"):
        "coppie fisse fen-/err-/tec- (nessun ingrediente); non caricata in produzione",
}
_SPOSTA_ARCHI = re.compile(r"UPDATE\s+edges\s+SET\s+(from_id|to_id)\s*=|SELECT\s+%s\s*,\s*to_id\s*,\s*relation"
                           r"|SELECT\s+from_id\s*,\s*%s\s*,\s*relation|SELECT\s+to_id\s*,\s*relation\s*,\s*data\s+FROM\s+edges",
                           re.I)


def _percorsi_che_scrivono_composti():
    out = []
    for f in _codice_app():
        albero, src = _albero(f)
        for n in ast.walk(albero):
            if not isinstance(n, ast.FunctionDef):
                continue
            s = ast.get_source_segment(src, n) or ""
            scrive = _scrive_composti(n, src)
            sposta = _SPOSTA_ARCHI.search(s)
            if scrive or sposta:
                out.append((os.path.relpath(f, RADICE), n.name, s))
    return out


def test_ogni_percorso_che_scrive_composti_e_spento_o_controllato():
    """Elenco completo dei punti del codice che possono dare archi contiene_composto a un nodo:
    ognuno e' spento (410), oppure controlla composti_bloccati(), oppure e' l'helper (che rifiuta
    i figli bloccati), oppure e' nella lista chiusa sopra. Un percorso nuovo fa fallire il test."""
    scoperti, visti = [], set()
    for rel, nome, s in _percorsi_che_scrivono_composti():
        visti.add((rel, nome))
        spento = "return risposta_rotta_disattivata(" in s
        controllato = "composti_bloccati(" in s
        helper = rel == "eredita_composti.py"
        if not (spento or controllato or helper or (rel, nome) in _FUSIONI_FUORI_AMBITO):
            scoperti.append((rel, nome))
    assert scoperti == []
    # i percorsi attivi noti ci sono tutti (se uno sparisce o cambia nome, il test va riletto)
    for atteso in [("routes/importa_composti.py", "importa_composti"), ("aggiungi_ingrediente.py", "aggiungi_al_grafo"),
                   ("app.py", "import_pubchem"), ("routes/admin_dedup.py", "dedup_nodi"),
                   ("routes/admin.py", "admin_unisci_duplicati"), ("routes/admin.py", "admin_unisci_doppioni_ai")]:
        assert atteso in visti, atteso


# ── Postgres usa e getta ──

def _bin_postgres():
    if os.environ.get("MATTER_TEST_PG_BIN"):   # altra versione (es. 18.7 estratto a parte): cartella bin
        return os.environ["MATTER_TEST_PG_BIN"]
    candidati = sorted(glob.glob("/usr/lib/postgresql/*/bin/initdb"))
    if candidati:
        return os.path.dirname(candidati[-1])
    initdb = shutil.which("initdb")
    return os.path.dirname(initdb) if initdb else None


COMPOSTI = {"c-limonene": "limonene", "c-linalolo": "linalool", "c-diacetile": "diacetyl",
            "c-acetico": "acetic acid"}
ND = {"composti_stato": ec.STATO_NON_DISPONIBILE, "nota": "lotto 14a (prova)"}
# (id, nome, tipo, data, composti)
NODI = [
    ("ahn_apple", "mela", "Ingrediente", {}, ["c-limonene", "c-linalolo", "c-acetico"]),
    ("ahn_cottage_cheese", "fiocchi di latte", "Ingrediente", {}, list(COMPOSTI)),
    ("ahn_milk", "latte", "Ingrediente", {}, ["c-diacetile", "c-linalolo"]),
    ("ahn_cocoa", "cacao", "Ingrediente", {}, ["c-linalolo", "c-diacetile"]),
    ("ing-burro-di-cacao", "burro di cacao", "Ingrediente", {}, ["c-linalolo", "c-diacetile", "c-limonene"]),
    ("ing-aceto-di-lampone", "aceto di lampone", "Ingrediente", {}, ["c-limonene", "c-linalolo", "c-acetico"]),
    ("ahn_eggplant", "eggplant", "Ingrediente", {}, ["c-limonene"]),
    ("ing-sale-doppio-a", "sale doppio", "Ingrediente", {}, []),
    ("ing-sale-doppio-b", "sale doppio", "Ingrediente", {}, []),
    # nodi svuotati dalla bonifica (stato non_disponibile, nessun composto)
    ("ing-melanzana-violetta-di-firenze", "Melanzana violetta di Firenze", "Ingrediente", ND, []),
    ("ing-latte-intero-fresco", "latte intero", "Ingrediente", ND, []),
    ("ing-aceto-di-jerez", "Aceto di Jerez", "Ingrediente", dict(ND, caratteristica="aceto di sherry"), []),
    ("ing-burro-chiarificato", "burro chiarificato", "Ingrediente", ND, []),
    ("ai_burro_chiarificato", "burro chiarificato (ai)", "Ingrediente", ND, []),
    # doppioni che una fusione sposterebbe sui nodi svuotati
    ("ai_latte_intero", "latte intero", "Ingrediente", {}, ["c-diacetile", "c-limonene"]),
    ("ai_aceto_di_jerez", "aceto di jerez", "Ingrediente", {}, ["c-acetico"]),
    ("tr-latte", "tradizione latte", "Tradizione", {}, []),
    ("tr-latte2", "tradizione latte 2", "Tradizione", {}, []),
    ("tr-latte3", "tradizione latte 3", "Tradizione", {}, []),
]
BLOCCATI = [n[0] for n in NODI if n[3].get("composti_stato") == ec.STATO_NON_DISPONIBILE]


@pytest.fixture(scope="module")
def pg():
    psycopg2 = pytest.importorskip("psycopg2")
    bindir = _bin_postgres()
    if not bindir:
        pytest.skip("PostgreSQL non installato su questa macchina")
    prefisso = []
    cartella = tempfile.mkdtemp(prefix="pg-eredita-")
    if os.geteuid() == 0:   # initdb non parte da root: si usa l'utente di sistema postgres
        if not shutil.which("runuser"):
            pytest.skip("root senza runuser")
        prefisso = ["runuser", "-u", "postgres", "--"]
        shutil.chown(cartella, "postgres")
        os.chmod(cartella, 0o700)
    if os.environ.get("MATTER_TEST_PG_LIB"):   # librerie del Postgres estratto a parte
        prefisso += ["env", "LD_LIBRARY_PATH=" + os.environ["MATTER_TEST_PG_LIB"]]
    dati = os.path.join(cartella, "dati")
    s = socket.socket(); s.bind(("127.0.0.1", 0)); porta = s.getsockname()[1]; s.close()
    # UTF8 come la produzione (PASSO 0): la funzione SQL del trigger usa letterali E'\uXXXX'
    subprocess.run(prefisso + [f"{bindir}/initdb", "-D", dati, "-U", "postgres", "-A", "trust",
                               "-E", "UTF8", "--locale=C.UTF-8"],
                   check=True, capture_output=True)
    subprocess.run(prefisso + [f"{bindir}/pg_ctl", "-D", dati, "-w", "-l", os.path.join(cartella, "log"),
                               "-o", f"-p {porta} -k {cartella} -c listen_addresses=127.0.0.1 -c fsync=off",
                               "start"], check=True, capture_output=True)
    try:
        dsn = f"host=127.0.0.1 port={porta} user=postgres dbname=postgres"
        for _ in range(50):
            try:
                psycopg2.connect(dsn).close()
                break
            except Exception:
                time.sleep(0.1)
        yield dsn
    finally:
        subprocess.run(prefisso + [f"{bindir}/pg_ctl", "-D", dati, "-m", "immediate", "stop"],
                       capture_output=True)
        shutil.rmtree(cartella, ignore_errors=True)


@pytest.fixture
def db(pg):
    """Schema vero (grafo/schema.sql) ricreato da zero per ogni test, con i nodi di prova."""
    import psycopg2
    conn = psycopg2.connect(pg)
    cur = conn.cursor()
    cur.execute("DROP TABLE IF EXISTS edges; DROP TABLE IF EXISTS nodes;")
    cur.execute(open(os.path.join(RADICE, "grafo", "schema.sql"), encoding="utf-8").read())
    for cid, nome in COMPOSTI.items():
        cur.execute("INSERT INTO nodes (id,type,name,data) VALUES (%s,'Composto',%s,'{}')", (cid, nome))
    for nid, nome, tipo, data, comp in NODI:
        cur.execute("INSERT INTO nodes (id,type,name,data) VALUES (%s,%s,%s,%s)", (nid, tipo, nome, json.dumps(data)))
        for c in comp:
            cur.execute("INSERT INTO edges (from_id,to_id,relation,data) VALUES (%s,%s,'contiene_composto',%s)",
                        (nid, c, json.dumps({"fonte": "prova"})))
    for t in ("tr-latte", "tr-latte2", "tr-latte3"):   # il nodo svuotato ha piu' archi: un'unione lo terrebbe
        cur.execute("INSERT INTO edges (from_id,to_id,relation,data) VALUES ('ing-latte-intero-fresco',%s,'tradizione','{}')", (t,))
    conn.commit()
    yield conn
    conn.close()


def _impronta(conn):
    cur = conn.cursor()
    cur.execute("SELECT md5(string_agg(id||'|'||type||'|'||name||'|'||coalesce(data::text,''), ',' ORDER BY id)) FROM nodes")
    a = cur.fetchone()[0]
    cur.execute("SELECT md5(string_agg(from_id||'|'||to_id||'|'||relation||'|'||coalesce(data::text,''), ',' "
                "ORDER BY from_id, to_id, relation)) FROM edges")
    return a, cur.fetchone()[0]


def _composti_di(conn, nid):
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM edges WHERE from_id=%s AND relation='contiene_composto'", (nid,))
    return cur.fetchone()[0]


class _DbCompat:
    """Come db._PgCompatPool: execute() con segnaposto '?' che ritorna il cursore."""

    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, params=()):
        cur = self.conn.cursor()
        cur.execute(sql.replace("?", "%s"), params)
        return cur


def _app_percorsi(pg, monkeypatch):
    """App con le rotte VERE che possono scrivere composti, sul Postgres usa e getta."""
    import psycopg2
    import routes.admin as adm
    import routes.admin_dedup as dd
    import routes.admin_migrazioni as mig
    import routes.importa_composti as ic
    monkeypatch.setenv("DATABASE_URL", pg)
    for mod in (adm, dd, ic, mig):
        monkeypatch.setattr(mod, "_admin_ok", lambda req: True, raising=False)
    apri = lambda: psycopg2.connect(pg)  # noqa: E731
    for mod in (dd, ic, mig):
        monkeypatch.setattr(mod, "_get_conn", apri, raising=False)
        monkeypatch.setattr(mod, "_release_conn", lambda c: c.close(), raising=False)
    app = flask.Flask(__name__)
    for bp in (mig.bp, adm.bp, dd.bp_dedup, ic.bp_importa_composti):
        app.register_blueprint(bp)
    return app


def test_rotte_spente_non_scrivono_su_postgres(db, pg, monkeypatch):
    c = _app_percorsi(pg, monkeypatch).test_client()
    prima = _impronta(db)
    for rotta in ROTTE_SPENTE:
        assert c.get(rotta + "?n=400&esegui=1").status_code == 410
        assert c.post(rotta + "?n=400&esegui=1").status_code == 405
    assert _impronta(db) == prima
    for nid in BLOCCATI:
        assert _composti_di(db, nid) == 0


def test_nodo_non_disponibile_non_riceve_composti_da_nessun_percorso(db, pg, monkeypatch, tmp_path):
    import routes.admin_dedup as dd
    import routes.importa_composti as ic
    from aggiungi_ingrediente import aggiungi_al_grafo

    # import del dataset: un ingrediente che cade su un nodo svuotato (per slug e per id forzato)
    # e uno normale, per vedere che il percorso e' vivo
    dataset = {"ingredienti": [
        {"ingrediente": "Latte intero fresco", "composti": [{"composto": "diacetyl", "fonte": "prova"}]},
        {"ingrediente": "melanzana violetta", "composti": [{"composto": "limonene", "fonte": "prova"}]},
        {"ingrediente": "latte", "composti": [{"composto": "acetic acid", "fonte": "prova"}]},
    ]}
    p = tmp_path / "composti.json"
    p.write_text(json.dumps(dataset), encoding="utf-8")
    monkeypatch.setattr(ic, "_PATH", str(p))
    monkeypatch.setattr(ic, "_FORZA_NODO", {"melanzana violetta": "ing-melanzana-violetta-di-firenze"})
    # fusione da allowlist che assorbirebbe un nodo con composti dentro un nodo svuotato
    monkeypatch.setattr(dd, "MERGE_ALLOWLIST", [{"canonico": "ing-melanzana-violetta-di-firenze",
                                                  "assorbiti": ["ahn_eggplant"], "perche": "prova"}])
    c = _app_percorsi(pg, monkeypatch).test_client()

    r = c.get("/admin/importa-composti?esegui=1")
    assert r.status_code == 200, r.get_data(as_text=True)
    saltati = {x["nodo"] for x in r.get_json()["saltati_non_disponibili"]}
    assert saltati == {"ing-latte-intero-fresco", "ing-melanzana-violetta-di-firenze"}
    assert _composti_di(db, "ahn_milk") == 3            # il nodo normale e' stato arricchito
    r = c.get("/admin/dedup-nodi?esegui=1")
    assert r.status_code == 200, r.get_data(as_text=True)
    assert _composti_di(db, "ahn_eggplant") == 1        # fusione rinviata: il doppione resta com'era
    # "latte intero" e "aceto di jerez" hanno un doppione: unione saltata per tutti e due i gruppi
    assert c.get("/admin/unisci-duplicati?n=80").get_json()["saltati_non_disponibili"] == 2
    assert c.get("/admin/unisci-doppioni-ai").status_code == 200
    for rotta in ROTTE_SPENTE:
        assert c.get(rotta + "?n=400&esegui=1").status_code == 410
    res = aggiungi_al_grafo(_DbCompat(db), "burro chiarificato", ["linalool", "diacetyl"])
    db.commit()
    assert res["composti_aggiunti"] == 0 and res.get("bloccato")
    with pytest.raises(ec.EreditaRifiutata) as e:
        ec.eredita_composti(db.cursor(), "ing-latte-intero-fresco", genitore_id="ahn_milk", esegui=True)
    assert e.value.codice == "FIGLIO_BLOCCATO"
    db.rollback()

    cur = db.cursor()
    for nid in BLOCCATI:
        assert _composti_di(db, nid) == 0, nid
        cur.execute("SELECT data->>'composti_stato' FROM nodes WHERE id=%s", (nid,))
        assert cur.fetchone() == (ec.STATO_NON_DISPONIBILE,), nid   # il nodo c'e' ancora, con lo stato
    for doppione in ("ai_latte_intero", "ai_aceto_di_jerez"):      # le unioni non li hanno toccati
        assert _composti_di(db, doppione) > 0


def test_le_unioni_restano_vive_sui_nodi_normali(db, pg, monkeypatch):
    c = _app_percorsi(pg, monkeypatch).test_client()
    j = c.get("/admin/unisci-duplicati?n=80").get_json()
    assert j["nomi_uniti"] == 1   # 'sale doppio' (nessuno dei due e' bloccato)


# ══════════════════════════════ (d) l'helper per il futuro ══════════════════════════════

def test_helper_rifiuta_le_sottostringhe(db):
    cur = db.cursor()
    prima = _impronta(db)
    for nome in ("burro", "mela", "fiocchi", "aceto", "%burro%", "burro%", "cacao%"):
        with pytest.raises(ec.EreditaRifiutata) as e:
            ec.eredita_composti(cur, "ing-melanzana-violetta-di-firenze" if nome == "mela" else "ing-sale-doppio-a",
                                genitore_nome=nome, esegui=True)
        if nome == "mela":
            assert e.value.codice == "FIGLIO_BLOCCATO"
        elif "%" in nome:
            assert e.value.codice == "NOME_NON_ESATTO"
        else:
            # 'burro' e' dentro 'burro di cacao', 'fiocchi' dentro 'fiocchi di latte', 'aceto' dentro
            # 'aceto di lampone': nessun nodo si chiama esattamente cosi' -> rifiutato
            assert e.value.codice in ("GENITORE_NON_TROVATO",), (nome, e.value.codice)
    with pytest.raises(ec.EreditaRifiutata) as e:
        ec.eredita_composti(cur, "ing-sale-doppio-a", genitore_id="ahn_app", esegui=True)   # id parziale
    assert e.value.codice == "GENITORE_NON_TROVATO"
    with pytest.raises(ec.EreditaRifiutata) as e:
        ec.eredita_composti(cur, "ing-sale-doppio-a", genitore_nome="latte intero", esegui=True)  # 2 nodi
    assert e.value.codice == "GENITORE_AMBIGUO"
    with pytest.raises(ec.EreditaRifiutata) as e:
        ec.eredita_composti(cur, "ing-sale-doppio-a", genitore_id="ahn_milk", genitore_nome="latte")
    assert e.value.codice == "PARAMETRI"
    db.rollback()
    assert _impronta(db) == prima


def test_helper_nome_esatto_o_id_scrive_l_origine(db):
    cur = db.cursor()
    prova = ec.eredita_composti(cur, "ing-sale-doppio-a", genitore_nome="  Latte ")   # dry-run
    assert prova["genitore"] == "ahn_milk" and prova["archi_da_copiare"] == 2 and prova["archi_scritti"] == 0
    assert _composti_di(db, "ing-sale-doppio-a") == 0
    fatto = ec.eredita_composti(cur, "ing-sale-doppio-a", genitore_id="ahn_cocoa", esegui=True)
    assert fatto["archi_scritti"] == 2 and fatto["origine"] == "ereditato:ahn_cocoa"
    cur.execute("SELECT data FROM edges WHERE from_id='ing-sale-doppio-a' AND relation='contiene_composto'")
    dati = [r[0] for r in cur.fetchall()]
    assert len(dati) == 2 and all(d["origine"] == "ereditato:ahn_cocoa" and d["fonte"] == "prova" for d in dati)
    # da una copia non si eredita: si risale al genitore originale
    with pytest.raises(ec.EreditaRifiutata) as e:
        ec.eredita_composti(cur, "ing-sale-doppio-b", genitore_id="ing-sale-doppio-a", esegui=True)
    assert e.value.codice == "GENITORE_EREDITATO"
    db.rollback()


def test_composti_bloccati_legge_lo_stato():
    class _Cur:
        def __init__(self, riga):
            self.riga = riga

        def execute(self, sql, params):
            assert "LIKE" not in sql.upper()

        def fetchone(self):
            return self.riga
    assert ec.composti_bloccati(_Cur(({"composti_stato": "non_disponibile"},)), "x") is True
    assert ec.composti_bloccati(_Cur(('{"composti_stato": "non_disponibile"}',)), "x") is True
    assert ec.composti_bloccati(_Cur(({"composti_stato": "verificato"},)), "x") is False
    assert ec.composti_bloccati(_Cur(None), "x") is False


# ══════════ (e) correzione 3 del revisore (26/12): SQL dinamico, wrapper, trigger ══════════
# Il test statico NON e' una prova di completezza: la difesa vera e' il trigger nel database
# (tests/test_eredita_composti_difesa.py). Qui si chiude cio' che si puo' vedere dal codice:
# ogni SQL dinamico su edges, ogni scrittore "generico" di archi (relazione come parametro o
# copiata da edges) e ogni uso della parola contiene_composto fuori dal testo SQL sono in una
# lista chiusa e motivata: uno nuovo fa fallire il test e va riletto.

def _codice_esteso():
    """App (radice + routes/) piu' gli script del repo fuori dai test (.github/, docs/)."""
    extra = [f for f in _file_repo((".py",)) if os.sep + "tests" + os.sep not in f]
    return sorted(set(_codice_app()) | set(extra))


def _testo_dinamico(nodo):
    """Parti letterali di un SQL costruito: f-string, concatenazione, .format(), '%' . None = opaco."""
    if isinstance(nodo, ast.Constant) and isinstance(nodo.value, str):
        return nodo.value
    if isinstance(nodo, ast.JoinedStr):
        return "".join(v.value if isinstance(v, ast.Constant) else " ? " for v in nodo.values)
    if isinstance(nodo, ast.BinOp):
        a, b = _testo_dinamico(nodo.left), _testo_dinamico(nodo.right)
        return None if a is None and b is None else (a or " ? ") + (b or " ? ")
    if isinstance(nodo, ast.Call) and isinstance(nodo.func, ast.Attribute) and nodo.func.attr == "format":
        return _testo_dinamico(nodo.func.value)
    return None


_METODI_SQL = ("execute", "executemany", "execute_values", "execute_batch", "copy_expert", "copy_from", "mogrify")
_SCRIVE_EDGES = re.compile(r"(INSERT\s+INTO|UPDATE|COPY|DELETE\s+FROM)\s+(\w+\.)?\"?edges\b", re.I)


def _chiamate_sql(fn):
    for c in ast.walk(fn):
        if isinstance(c, ast.Call) and c.args:
            nome = c.func.attr if isinstance(c.func, ast.Attribute) else getattr(c.func, "id", "")
            if nome in _METODI_SQL:
                # execute_values(cur, sql, ...) ha l'SQL come secondo argomento
                arg = c.args[1] if nome in ("execute_values", "execute_batch") and len(c.args) > 1 else c.args[0]
                yield nome, arg, c.lineno


SQL_DINAMICO_RIVISTO = {
    ("migrate_postgres.py", "main"): "esegue file SQL (schema e seed, fra cui seed-ahn-connessioni.sql con "
                                     "contiene_composto): mai contro la produzione; coperto SOLO dal trigger",
    ("routes/admin.py", "admin_diag_costi"): "dizionario di SELECT COUNT(*) di sola lettura",
    ("routes/admin.py", "admin_onesta_dati"): "UPDATE edges ... WHERE relation='abbinamento_tradizionale' "
                                              "(condizione W_TRAD fissa): solo il campo data, mai contiene_composto",
}


def sql_dinamico_su_edges(src):
    """Funzioni con SQL non letterale che scrive su edges, o SQL opaco (variabile, COPY) in una
    funzione che nomina edges."""
    trovati = set()
    for fn in ast.walk(ast.parse(src)):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        seg = ast.get_source_segment(src, fn) or ""
        for nome, arg, _ in _chiamate_sql(fn):
            if isinstance(arg, ast.Constant):
                continue
            if isinstance(arg, ast.JoinedStr) and all(isinstance(v, ast.Constant) for v in arg.values):
                continue
            testo = _testo_dinamico(arg)
            opaco = testo is None or nome in ("copy_expert", "copy_from")
            if (opaco and re.search(r"\bedges\b", seg)) or (testo and _SCRIVE_EDGES.search(testo)):
                trovati.add(fn.name)
    return trovati


_CODICE_DINAMICO = '''
def concatena(cur, rel):
    cur.execute("INSERT INTO edges (from_id,to_id,relation,data) VALUES (%s,%s,'" + rel + "','{}')", (a, b))

def fstring(cur, tab):
    cur.execute(f"UPDATE {tab} SET from_id=%s", (x,)); cur.execute(f"UPDATE edges SET from_id={x}")

def opaco(cur, sql):
    cur.execute(sql)   # tocca edges altrove
    return "edges"

def in_blocco(cur, righe):
    execute_values(cur, "INSERT INTO edges (from_id,to_id,relation,data) VALUES %s".format(), righe)

def copia(cur, f):
    cur.copy_expert("COPY " + "edges FROM STDIN", f)

def innocua(cur, n):
    cur.execute("SELECT * FROM nodes WHERE id=" + n); cur.execute(f"SELECT 1 FROM edges LIMIT {n}")
'''


def test_il_controllo_vede_sql_dinamico_e_wrapper():
    assert sql_dinamico_su_edges(_CODICE_DINAMICO) == {"concatena", "fstring", "opaco", "in_blocco", "copia"}
    gen = scrittori_generici(_CODICE_WRAPPER)
    assert gen == {"scrivi_arco": {"relazione"}, "copia_archi": set(), "senza_colonne": set()}
    assert chiamate_con_contiene_composto(_CODICE_WRAPPER, {"scrivi_arco"}) == [("usa_male", 12), ("usa_male", 13)]


def test_sql_dinamico_su_edges_solo_dove_rivisto():
    trovati = set()
    for f in _codice_esteso():
        rel = os.path.relpath(f, RADICE)
        trovati |= {(rel, n) for n in sql_dinamico_su_edges(_albero(f)[1])}
    assert trovati == set(SQL_DINAMICO_RIVISTO), sorted(trovati ^ set(SQL_DINAMICO_RIVISTO))


def scrittori_generici(src):
    """{funzione: parametri usati come relazione} per gli INSERT INTO edges la cui relazione non
    e' scritta nel testo (parametro %s/?) o e' copiata da edges (SELECT ... relation ...)."""
    out = {}
    for fn in ast.walk(ast.parse(src)):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        parametri = {a.arg for a in fn.args.args + fn.args.kwonlyargs}
        for _, arg, _ in _chiamate_sql(fn):
            testo = _testo_dinamico(arg) or ""
            if not re.search(r"INSERT\s+INTO\s+(\w+\.)?\"?edges\b", testo, re.I):
                continue
            m = re.search(r"INSERT\s+INTO\s+(?:\w+\.)?\"?edges\"?\s*\(([^)]*)\)\s*(VALUES\s*\(([^)]*)\)|SELECT\s+(.*?)\s+FROM)",
                          testo, re.I | re.S)
            if not m:   # forma non leggibile (senza elenco colonne, ...): generico per prudenza
                out.setdefault(fn.name, set())
                continue
            colonne = [c.strip() for c in m.group(1).split(",")]
            valori = [v.strip() for v in (m.group(3) or m.group(4) or "").split(",")]
            if "relation" not in colonne or len(valori) != len(colonne):
                continue
            v = valori[colonne.index("relation")]
            if re.fullmatch(r"'[a-z_]+'", v):
                continue   # relazione scritta nel testo: la vede gia' _scrive_composti
            # quale parametro della funzione finisce nella relazione (wrapper)?
            usati = set()
            for c in ast.walk(fn):
                if isinstance(c, ast.Call) and c.args and c.args[0] is arg and len(c.args) > 1 \
                        and isinstance(c.args[1], (ast.Tuple, ast.List)):
                    el = c.args[1].elts
                    idx = [i for i, x in enumerate(valori) if x in ("%s", "?")]
                    pos = idx.index(colonne.index("relation")) if colonne.index("relation") in idx else None
                    if pos is not None and pos < len(el) and isinstance(el[pos], ast.Name) \
                            and el[pos].id in parametri:
                        usati.add(el[pos].id)
            out.setdefault(fn.name, set()).update(usati)
    return out


def _scrittori_generici():
    out = {}
    for f in _codice_esteso():
        rel = os.path.relpath(f, RADICE)
        out.update({(rel, n): p for n, p in scrittori_generici(_albero(f)[1]).items()})
    return out


def chiamate_con_contiene_composto(src, wrapper):
    """[(funzione chiamante, riga)] delle chiamate a un wrapper con la stringa 'contiene_composto'
    fra gli argomenti (in posizione o per nome)."""
    out = []
    for fn in ast.walk(ast.parse(src)):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Module)):
            continue
        for c in ast.walk(fn):
            if isinstance(c, ast.Call):
                nome = c.func.attr if isinstance(c.func, ast.Attribute) else getattr(c.func, "id", "")
                if nome in wrapper and any(isinstance(a, ast.Constant) and a.value == "contiene_composto"
                                           for a in list(c.args) + [k.value for k in c.keywords]):
                    out.append((getattr(fn, "name", "<modulo>"), c.lineno))
    return sorted(set(o for o in out if o[0] != "<modulo>"))


_CODICE_WRAPPER = '''
def scrivi_arco(cur, a, b, relazione):
    cur.execute("INSERT INTO edges (from_id,to_id,relation,data) VALUES (%s,%s,%s,'{}')", (a, b, relazione))

def copia_archi(cur, a, b):
    cur.execute("INSERT INTO edges (from_id,to_id,relation,data) SELECT %s, to_id, relation, data FROM edges WHERE from_id=%s", (a, b))

def senza_colonne(cur, a):
    cur.execute("INSERT INTO public.edges VALUES (%s,%s,%s,%s)", a)

def usa_male(cur):
    scrivi_arco(cur, "ing-x", "c-y", "contiene_composto")
    scrivi_arco(cur, "ing-x", "c-y", relazione="contiene_composto")
    scrivi_arco(cur, "ing-x", "c-y", "tradizione")
'''


SCRITTORI_GENERICI_RIVISTI = {
    ("routes/admin.py", "admin_principi_cardine"): "governato_da (lista fissa)",
    ("routes/admin.py", "admin_tabella_temperature"): "spiega/abilita (lista fissa)",
    ("routes/admin_dedup.py", "dedup_nodi"): "copia archi di ogni relazione: controlla composti_bloccati",
    ("routes/admin_migrazioni.py", "admin_crea_errori_nuovi"): "fallisce_come",
    ("routes/admin_migrazioni.py", "admin_errori_completa"): "fallisce_come",
    ("routes/admin_migrazioni.py", "admin_tecniche_completa"): "realizzato_da",
    ("routes/admin_migrazioni.py", "admin_genera_errori_ai"): "fallisce_come",
    ("routes/admin_migrazioni.py", "admin_tecniche_completa2"): "realizzato_da",
    ("routes/admin_migrazioni.py", "admin_collega_fenomeni_ricette"): "si_manifesta_in",
    ("routes/admin_migrazioni.py", "admin_crea_strumenti"): "abilita/misurato_con (strumenti)",
    ("routes/admin_migrazioni.py", "admin_consolida_doppioni"): "coppie fisse fen-/err-/tec- (lista _FUSIONI_FUORI_AMBITO)",
    ("routes/admin_migrazioni.py", "admin_estrai_attrezzature"): "misurato_con",
    ("routes/admin_migrazioni.py", "admin_genera_storia"): "ha_prodotto",
    ("routes/admin_migrazioni.py", "admin_aggiungi_umami"): "si_manifesta_in",
    ("routes/admin_migrazioni.py", "admin_genera_tecniche"): "realizzato_da",
    ("routes/admin_migrazioni.py", "admin_correggi_principi_primari"): "governato_da",
}


def test_scrittori_generici_di_archi_rivisti_e_nessun_wrapper_riceve_contiene_composto():
    generici = _scrittori_generici()
    assert set(generici) == set(SCRITTORI_GENERICI_RIVISTI), sorted(set(generici) ^ set(SCRITTORI_GENERICI_RIVISTI))
    for (rel, nome) in generici:
        _, src = _albero(rel)
        seg = next(ast.get_source_segment(src, n) for n in ast.walk(ast.parse(src))
                   if isinstance(n, ast.FunctionDef) and n.name == nome)
        if "composti_bloccati(" not in seg:   # non controllato: allora non deve nominare contiene_composto
            assert "contiene_composto" not in seg, (rel, nome)
    # wrapper: funzioni con la relazione come PARAMETRO. Nessuna chiamata nel repo passa loro
    # la stringa 'contiene_composto' (in posizione o per nome).
    wrapper = {nome for (_, nome), par in generici.items() if par}
    chiamate = []
    for f in _codice_esteso():
        chiamate += [(os.path.relpath(f, RADICE),) + x for x in chiamate_con_contiene_composto(_albero(f)[1], wrapper)]
    assert chiamate == []


# 'contiene_composto' come costante Python (fuori dal testo SQL): solo letture, elenco chiuso.
COSTANTI_RIVISTE = {
    ("routes/admin.py", "a.get('contiene_composto', 0) nel punteggio knowledge_density (lettura)"),
    ("routes/admin.py", "chiave di _ARCO_CONFIDENZA (lettura)"),
    # #786 (28/12): DB segnaposto dell'impronta del collaudo esteso; riconosce la query dei blocchi di chat.py
    # dal testo SQL e restituisce righe finte. Nessuna scrittura, nessun accesso al database vero (lettura).
    ("collaudo_esteso.py", "testo SQL riconosciuto dal DB segnaposto _DbImpronta (lettura, nessun DB vero)"),
}


def test_contiene_composto_come_costante_solo_in_letture_note():
    trovate = []
    for f in _codice_app():
        if f.endswith("eredita_composti.py"):
            continue
        for n in ast.walk(_albero(f)[0]):
            if isinstance(n, ast.Constant) and n.value == "contiene_composto":
                trovate.append(os.path.relpath(f, RADICE))
    assert sorted(trovate) == sorted(r for r, _ in COSTANTI_RIVISTE)


def test_nessuno_spegne_o_toglie_il_trigger():
    """Il trigger si toglie solo con `flask migra-difesa-composti --annulla` (eredita_composti.py)."""
    vietato = re.compile(r"DISABLE\s+TRIGGER|session_replication_role|DROP\s+TRIGGER|DROP\s+FUNCTION\s+"
                         r"(IF\s+EXISTS\s+)?matter_", re.I)
    colpevoli = []
    for f in _file_repo((".py", ".sql", ".sh", ".yml", ".yaml", ".toml", "Procfile", ".js")):
        if os.sep + "tests" + os.sep in f or f.endswith("eredita_composti.py"):
            continue
        if vietato.search(open(f, encoding="utf-8", errors="ignore").read()):
            colpevoli.append(os.path.relpath(f, RADICE))
    assert colpevoli == []
