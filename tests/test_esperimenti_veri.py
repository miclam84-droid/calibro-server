"""Esperimenti («Provalo al banco», /esperimenti) — collaudo del 22-12.

Prima (master):
1. la card in Impara prometteva «78 fenomeni con un esperimento pratico»: i 78 erano i fenomeni
   «provabili», e nessuno di loro aveva un esperimento (i 148 con esperimento erano altri);
2. «L'ho provato» rispondeva «Salvato nel Quaderno ✓», ma scriveva solo in
   esperimenti_completati, che il Quaderno non legge: il Quaderno restava vuoto;
3. l'esperimento della crioscopia diceva che la base di gelato col sale congela prima: è il
   contrario. Il testo sta nei DATI (tabella esperimenti_pratici): non si tocca, si nasconde.
Dopo: un solo calcolo (/v1/esperimenti/elenco) per lista e conteggio; il salvataggio scrive in
quaderno_record (la tabella del Quaderno) con la stessa identità della pagina /quaderno;
la crioscopia è nascosta con un elenco esplicito (routes/esperimenti.ESPERIMENTI_NASCOSTI).

Due gruppi:
1. Postgres VERO locale e usa-e-getta (initdb in una cartella temporanea, spento alla fine;
   nessun database del progetto). Saltati solo se PostgreSQL non c'è.
   Comprende un giro nel browser vero (Playwright): /esperimenti → «L'ho provato» → /quaderno.
2. Pagine nel browser con API finte (Impara: numero della card; Esperimenti: «L'ho provato»
   solo se l'esperimento c'è). Saltati se Playwright/Chromium non ci sono.
Nessuna AI, nessuna rete esterna."""
import glob
import json
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time

import flask
import pytest

from js_funzioni import RADICE, leggi

DEV = "3f2b8c1e-9a4d-4e7b-8c2a-1d5e6f7a8b9c"
DEV_ALTRO = "11111111-1111-4111-8111-111111111111"
TESTO_CRIO = ("# Gelato più veloce col sale\n\nPrepara due ciotole di gelato identico a temperatura "
              "ambiente. In una aggiungi un cucchiaio di sale da cucina, mescola bene. Metti entrambe "
              "nel freezer. Quella salata si congela in 15-20 minuti, l'altra in 40.")

# nodi: (id, nome, tipo, provabile)
NODI = [
    ("fen-assemblaggio", "Assemblaggio", "Fenomeno", True),      # provabile, SENZA esperimento
    ("fen-osmosi", "Osmosi", "Fenomeno", False),                 # con esperimento
    ("tec-sbianchitura", "Sbianchitura", "Tecnica", False),      # con esperimento
    ("fen-crioscopia", "Abbassamento crioscopico", "Fenomeno", False),  # esperimento SBAGLIATO
    ("fen-vuoto", "Fenomeno col testo vuoto", "Fenomeno", True),  # riga con testo vuoto
    ("ing-sale", "sale", "Ingrediente", False),                  # non è una scheda scienza
]
ESPERIMENTI = [
    ("fen-osmosi", "cucina", "**Prova stasera:** sala una fetta di melanzana e pesa l'acqua dopo 20 minuti.", True),
    ("tec-sbianchitura", "cucina", "# Verde brillante\n1. Sbollenta 30 secondi\n2. Raffredda in acqua e ghiaccio", False),
    ("fen-crioscopia", "trasversale", TESTO_CRIO, False),
    ("fen-vuoto", "cucina", "   ", False),
    ("fen-orfano", "cucina", "Esperimento di un nodo che non c'è più.", False),
    ("ing-sale", "cucina", "Esperimento appeso a un ingrediente.", False),
]


# ═════════════════════════════ 1. Postgres vero, usa-e-getta ═════════════════════════════

def _bin_postgres():
    candidati = sorted(glob.glob("/usr/lib/postgresql/*/bin/initdb"))
    if candidati:
        return os.path.dirname(candidati[-1])
    initdb = shutil.which("initdb")
    return os.path.dirname(initdb) if initdb else None


@pytest.fixture(scope="module")
def pg():
    psycopg2 = pytest.importorskip("psycopg2")
    bindir = _bin_postgres()
    if not bindir:
        pytest.skip("PostgreSQL non installato su questa macchina")
    prefisso = []
    cartella = tempfile.mkdtemp(prefix="pg-esperimenti-")
    if os.geteuid() == 0:   # initdb non parte da root: si usa l'utente di sistema postgres
        if not shutil.which("runuser"):
            pytest.skip("root senza runuser")
        prefisso = ["runuser", "-u", "postgres", "--"]
        shutil.chown(cartella, "postgres")
        os.chmod(cartella, 0o700)
    dati = os.path.join(cartella, "dati")
    s = socket.socket(); s.bind(("127.0.0.1", 0)); porta = s.getsockname()[1]; s.close()
    subprocess.run(prefisso + [f"{bindir}/initdb", "-D", dati, "-U", "postgres", "-A", "trust"],
                   check=True, capture_output=True)
    subprocess.run(prefisso + [f"{bindir}/pg_ctl", "-D", dati, "-w", "-l", os.path.join(cartella, "log"),
                               "-o", f"-p {porta} -k {cartella} -c listen_addresses=127.0.0.1 -c fsync=off",
                               "start"], check=True, capture_output=True)
    try:
        base = {"host": "127.0.0.1", "port": porta, "user": "postgres", "dbname": "postgres"}
        for _ in range(50):
            try:
                psycopg2.connect(**base).close()
                break
            except Exception:
                time.sleep(0.1)
        conn = psycopg2.connect(**base)
        cur = conn.cursor()
        cur.execute("""CREATE TABLE nodes (id TEXT PRIMARY KEY, type TEXT, name TEXT,
                       domain TEXT, data JSONB)""")
        for nid, nome, tipo, provabile in NODI:
            cur.execute("INSERT INTO nodes (id, type, name, domain, data) VALUES (%s,%s,%s,%s,%s)",
                        (nid, tipo, nome, "cucina", json.dumps({"provabile": provabile})))
        # stessa tabella di admin_migrazioni (esperimenti_pratici)
        cur.execute("""CREATE TABLE esperimenti_pratici (
            id SERIAL PRIMARY KEY, fenomeno_id TEXT UNIQUE, disciplina TEXT,
            testo TEXT NOT NULL, quantitativo BOOLEAN DEFAULT FALSE, creato_il TIMESTAMP DEFAULT NOW())""")
        for fid, disc, testo, quant in ESPERIMENTI:
            cur.execute("INSERT INTO esperimenti_pratici (fenomeno_id, disciplina, testo, quantitativo) "
                        "VALUES (%s,%s,%s,%s)", (fid, disc, testo, quant))
        conn.commit(); conn.close()
        yield base
    finally:
        subprocess.run(prefisso + [f"{bindir}/pg_ctl", "-D", dati, "-m", "immediate", "stop"],
                       capture_output=True)
        shutil.rmtree(cartella, ignore_errors=True)


@pytest.fixture
def app_pg(pg, monkeypatch):
    """App Flask con le rotte VERE (esperimenti + Quaderno) sul Postgres usa-e-getta."""
    import psycopg2
    import routes.esperimenti as esp
    import routes.quaderno_unico as qu
    from routes.pagina_quaderno import bp_pag_quaderno

    def _apri():
        return psycopg2.connect(**pg)

    def _chiudi(c):
        try:
            c.rollback()
        except Exception:
            pass
        c.close()
    monkeypatch.setattr(esp, "DATABASE_URL", "postgres://test-locale")
    monkeypatch.setattr(esp, "_get_conn", _apri)
    monkeypatch.setattr(esp, "_release_conn", _chiudi)
    monkeypatch.setattr(qu, "_get_conn", _apri)
    monkeypatch.setattr(qu, "_release_conn", _chiudi)
    # ogni test parte da un Quaderno vuoto
    c = _apri(); cur = c.cursor()
    cur.execute("DROP TABLE IF EXISTS quaderno_record"); cur.execute("DROP TABLE IF EXISTS esperimenti_completati")
    c.commit(); c.close()

    app = flask.Flask("esperimenti_prova", root_path=RADICE, template_folder="templates", static_folder="static")
    app.register_blueprint(esp.bp_exp)
    app.register_blueprint(qu.bp_quaderno2)
    app.register_blueprint(bp_pag_quaderno)

    @app.route("/esperimenti")
    def _pagina():   # il template VERO di routes/pwa.esperimenti_page
        return flask.render_template("esperimenti.html")
    return app


def _h(dev=DEV):
    return {"X-Device-Id": dev, "Accept": "application/json"}


def test_conteggio_e_lista_dallo_stesso_calcolo(app_pg):
    c = app_pg.test_client()
    d = c.get("/v1/esperimenti/elenco").get_json()
    slug = [e["slug"] for e in d["esperimenti"]]
    assert d["totale"] == len(d["esperimenti"]) == 2
    assert slug == ["fen-osmosi", "tec-sbianchitura"]          # per nome
    # niente provabili senza esperimento, testi vuoti, nodi mancanti o non-schede, crioscopia
    for fuori in ("fen-assemblaggio", "fen-vuoto", "fen-orfano", "ing-sale", "fen-crioscopia"):
        assert fuori not in slug
    # ogni voce contata si apre DAVVERO con un esperimento
    for s in slug:
        e = c.get("/v1/esperimento/" + s).get_json()
        assert e["esperimento"] and e["esperimento"].strip(), s


def test_crioscopia_nascosta_ovunque(app_pg):
    import routes.esperimenti as esp
    assert "fen-crioscopia" in esp.ESPERIMENTI_NASCOSTI
    c = app_pg.test_client()
    r = c.get("/v1/esperimento/fen-crioscopia")
    assert r.status_code == 200
    d = r.get_json()
    assert d["esperimento"] is None and d.get("in_revisione") is True
    assert "congela in 15-20" not in r.get_data(as_text=True)
    r = c.post("/v1/esperimento/completa", headers=_h(), json={"fenomeno_id": "fen-crioscopia"})
    assert r.status_code == 404


def test_l_ho_provato_compare_nel_quaderno(app_pg):
    c = app_pg.test_client()
    assert c.get("/v1/quaderno2/lista", headers=_h()).get_json()["n"] == 0
    r = c.post("/v1/esperimento/completa", headers=_h(),
               json={"fenomeno_id": "fen-osmosi", "esito": "riuscito", "nota": "8 g di acqua in 20 minuti"})
    assert r.status_code == 200, r.get_data(as_text=True)
    rid = r.get_json()["id"]
    lista = c.get("/v1/quaderno2/lista", headers=_h()).get_json()
    assert lista["n"] == 1
    voce = lista["record"][0]
    assert voce["id"] == rid and voce["funzione"] == "esperimento" and voce["porta"] == "impara"
    assert voce["titolo"] == "Esperimento · Osmosi"
    rec = c.get("/v1/quaderno2/" + rid, headers=_h()).get_json()["record"]
    assert "Esito: riuscito" in rec["stato_output"]["testo"]
    assert "sala una fetta di melanzana" in rec["stato_output"]["testo"]
    assert "**" not in rec["stato_output"]["testo"]             # testo puro nel Quaderno
    assert rec["note_lab"] == "8 g di acqua in 20 minuti"
    assert rec["stato_input"]["fenomeno_id"] == "fen-osmosi"
    assert "ingrediente" not in rec["stato_input"] and "nome" not in rec["stato_input"]   # niente link al Lab
    # resta anche nello storico della pagina (e nel contesto della chat)
    miei = c.get("/v1/esperimento/miei", headers=_h()).get_json()["esperimenti"]
    assert [m["fenomeno_id"] for m in miei] == ["fen-osmosi"]
    # un altro dispositivo non lo vede
    assert c.get("/v1/quaderno2/lista", headers=_h(DEV_ALTRO)).get_json()["n"] == 0


def test_niente_salvataggio_senza_esperimento(app_pg):
    c = app_pg.test_client()
    for fid in ("fen-assemblaggio", "fen-vuoto", "fen-inesistente"):
        r = c.post("/v1/esperimento/completa", headers=_h(), json={"fenomeno_id": fid, "esito": "x"})
        assert r.status_code == 404, fid
    assert c.get("/v1/quaderno2/lista", headers=_h()).get_json()["n"] == 0
    assert c.get("/v1/esperimento/miei", headers=_h()).get_json()["esperimenti"] == []


def test_identita_non_uuid_rifiutata_senza_scrivere(app_pg):
    c = app_pg.test_client()
    r = c.post("/v1/esperimento/completa", headers={"X-Device-Id": "dev-corto"},
               json={"fenomeno_id": "fen-osmosi"})
    assert r.status_code == 400
    assert c.get("/v1/esperimento/miei", headers={"X-Device-Id": "dev-corto"}).get_json()["esperimenti"] == []


# ─────────────── giro completo nel browser vero, sul Postgres usa-e-getta ───────────────

sync_api = None
try:
    import playwright.sync_api as sync_api   # noqa: E402
except Exception:   # pragma: no cover
    sync_api = None


@pytest.fixture(scope="module")
def browser():
    if sync_api is None:
        pytest.skip("Playwright non installato")
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:  # Chromium non installato
            pytest.skip("Chromium non disponibile: %s" % e)
        yield b
        b.close()


def _servi(app):
    from werkzeug.serving import make_server
    srv = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, "http://127.0.0.1:%d" % srv.server_port


def _solo_locale(server):
    def instrada(route):
        if route.request.url.startswith(server):
            return route.continue_()
        return route.abort()   # niente rete esterna (font ecc.)
    return instrada


def test_browser_l_ho_provato_poi_quaderno(app_pg, browser):
    srv, server = _servi(app_pg)
    ctx = browser.new_context(locale="it-IT")
    try:
        pg = ctx.new_page()
        pg.set_default_timeout(8000)
        pg.route("**/*", _solo_locale(server))
        pg.add_init_script("try{localStorage.setItem('matter_device_id','%s')}catch(e){}" % DEV)
        pg.goto(server + "/esperimenti?lang=it")
        pg.wait_for_function("document.getElementById('n-esp').textContent.indexOf('2 fenomeni') === 0")
        assert pg.eval_on_selector_all("#provabili option", "o => o.map(x => x.value)") == ["Osmosi", "Sbianchitura"]
        pg.fill("#sel", "Osmosi")
        pg.dispatch_event("#sel", "change")
        pg.wait_for_selector("#prova:not([hidden])")
        pg.fill("#esito", "riuscito")
        pg.click("#fatto")
        pg.wait_for_selector("#hint a[href='/quaderno']")
        assert "Salvato nel Quaderno" in pg.inner_text("#hint")
        pg.click("#hint a[href='/quaderno']")
        pg.wait_for_selector(".qd-item")
        testo = pg.inner_text("#lista")
        assert "Esperimento · Osmosi" in testo and "esperimento al banco" in testo.lower()
        pg.click(".qd-item")
        pg.wait_for_selector("a[href='/esperimenti?f=fen-osmosi']")
        assert "Esito: riuscito" in pg.inner_text("#dettaglio")
    finally:
        ctx.close()
        srv.shutdown()


# ═════════════════════════════ 2. Pagine con API finte ═════════════════════════════

ELENCO = {"esperimenti": [{"slug": "fen-a", "nome": "Alfa", "disciplina": "cucina"},
                          {"slug": "fen-b", "nome": "Beta", "disciplina": "bar"},
                          {"slug": "fen-c", "nome": "Gamma", "disciplina": "bar"}], "totale": 3}


def test_impara_non_scrive_piu_un_numero_a_mano():
    t = leggi("templates/impara.html")
    assert "78 fenomeni" not in t
    assert "/v1/esperimenti/elenco" in t


def test_esperimenti_legge_solo_l_elenco_vero():
    t = leggi("templates/esperimenti.html")
    assert "/v1/esperimenti/elenco" in t
    assert "/v1/schede-scienza" not in t      # prima: tutti i 355, coi «provabili» in cima


@pytest.fixture(scope="module")
def server_finto():
    from routes.pagina_impara import bp_pag_impara
    app = flask.Flask("esperimenti_finto", root_path=RADICE, template_folder="templates", static_folder="static")
    app.register_blueprint(bp_pag_impara)

    @app.route("/esperimenti")
    def _pagina():
        return flask.render_template("esperimenti.html")
    srv, server = _servi(app)
    yield server
    srv.shutdown()


def _api_finte(server, post):
    def instrada(route):
        req = route.request
        url = req.url
        if url.startswith(server + "/impara") or url.startswith(server + "/esperimenti") \
                or url.startswith(server + "/static/"):
            return route.continue_()
        if "/v1/esperimenti/elenco" in url:
            return route.fulfill(status=200, content_type="application/json", body=json.dumps(ELENCO))
        if "/v1/esperimento/completa" in url:
            post.append(json.loads(req.post_data or "{}"))
            return route.fulfill(status=200, content_type="application/json",
                                 body=json.dumps({"ok": True, "id": "qr-1"}))
        if "/v1/esperimento/miei" in url:
            return route.fulfill(status=200, content_type="application/json", body='{"esperimenti":[]}')
        if "/v1/esperimento/fen-a" in url:
            return route.fulfill(status=200, content_type="application/json",
                                 body=json.dumps({"esperimento": None, "nota": "nessun esperimento"}))
        if "/v1/esperimento/fen-b" in url:
            return route.fulfill(status=200, content_type="application/json",
                                 body=json.dumps({"esperimento": "Prova qualcosa.", "disciplina": "bar"}))
        if url.startswith(server):
            return route.fulfill(status=200, content_type="application/json", body="{}")
        return route.abort()
    return instrada


def test_card_impara_mostra_il_numero_dell_elenco(browser, server_finto):
    ctx = browser.new_context(locale="it-IT")
    try:
        pg = ctx.new_page()
        pg.set_default_timeout(5000)
        pg.route("**/*", _api_finte(server_finto, []))
        pg.goto(server_finto + "/impara?lang=it")
        pg.wait_for_function("document.getElementById('n-esperimenti').textContent.length > 0")
        assert pg.inner_text("#n-esperimenti").strip() == "3 fenomeni con un esperimento pratico."
    finally:
        ctx.close()


def test_l_ho_provato_solo_se_l_esperimento_c_e(browser, server_finto):
    post = []
    ctx = browser.new_context(locale="it-IT")
    try:
        pg = ctx.new_page()
        pg.set_default_timeout(5000)
        pg.route("**/*", _api_finte(server_finto, post))
        pg.goto(server_finto + "/esperimenti?lang=it")
        pg.wait_for_function("document.getElementById('n-esp').textContent.indexOf('3 fenomeni') === 0")
        assert pg.is_hidden("#prova")
        pg.fill("#sel", "Alfa"); pg.dispatch_event("#sel", "change")     # elenco sporco: nessun testo
        pg.wait_for_selector("#exp .empty")
        assert pg.is_hidden("#prova")                                     # niente «L'ho provato»
        pg.fill("#sel", "Beta"); pg.dispatch_event("#sel", "change")
        pg.wait_for_selector("#prova:not([hidden])")
        pg.click("#fatto")
        pg.wait_for_selector("#hint a[href='/quaderno']")
        assert post == [{"fenomeno_id": "fen-b", "esito": "", "nota": ""}]
    finally:
        ctx.close()
