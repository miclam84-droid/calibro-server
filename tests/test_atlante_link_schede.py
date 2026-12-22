"""Atlante / Biodiversità (/atlante = /biodiversita) — collaudo del 22-12.

Prima (master):
1. 71 varietà del Mondo hanno un «/» nel nome («Mont d'Or / Vacherin du Haut-Doubs»):
   «Apri la scheda» → /ingrediente/<nome> → 404, perché la rotta <nome> non accetta il «/»
   (neanche codificato: %2F arriva al server come «/»);
2. «Apri la scheda» apriva il banco sensoriale del Lab anche per una razza animale (un maiale);
3. le etichette erano stampate come stanno nei dati: «dop» e «DOP», «pomodoro_varieta»…
Dopo: /ingrediente/<path:> e /lab/<path:> accettano il «/» e il Lab lavora con l'id del nodo
(mostrando il nome vero); l'Atlante linka per id i nomi con «/»; niente «Apri la scheda» per le
razze animali; etichette normalizzate SOLO in presentazione (i nomi non si traducono).
Grafo finto in memoria (nessun Postgres); la pagina nel browser vero con API finte."""
import json
import threading
from urllib.parse import quote, urlsplit

import flask
import pytest

import db
from js_funzioni import RADICE

SLASH_ID = "bio-mont-d-or"
SLASH_NOME = "Mont d'Or / Vacherin du Haut-Doubs"
NODI = [
    ("ing-pomodoro", "pomodoro"),
    (SLASH_ID, SLASH_NOME),
    ("bio-suino-nero-casertano", "Suino Nero Casertano"),
]


class _R:
    def __init__(self, righe):
        self.righe = righe

    def fetchall(self):
        return self.righe


class _GrafoFinto:
    def execute(self, sql, params=()):
        s = " ".join(sql.split())
        assert s.upper().startswith("SELECT"), "solo letture"
        if "'Ingrediente','Prodotto'" not in s or not params:
            return _R([])
        q = str(params[0]).lower()
        for nid, nome in NODI:
            if q in (nid.lower(), nome.lower()):
                return _R([(nid, nome, {})] if "id, name, data" in s else [(nid, nome)])
        return _R([])


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("ADMIN_SECRET", "chiave-di-prova")
    monkeypatch.setattr(db, "carica_grafo", lambda: _GrafoFinto())
    from app import app
    app.config["TESTING"] = True
    return app.test_client()


def _ing(html):
    i = html.index("var ING = ") + len("var ING = ")
    return json.loads(html[i:html.index(";", i)])


def test_lab_apre_un_nome_con_la_barra(client):
    r = client.get("/lab/" + quote(SLASH_NOME, safe=""))
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert _ing(html) == SLASH_ID                       # le API lavorano con l'id (niente «/»)
    assert "<title>Mont d&#39;Or / Vacherin du Haut-Doubs — Laboratorio" in html   # si vede il nome vero
    assert '"Mont d\'Or / Vacherin du Haut-Doubs"' in html or "Mont d\\u0027Or" in html


def test_vecchio_link_ingrediente_con_la_barra(client):
    r = client.get("/ingrediente/" + quote(SLASH_NOME, safe=""))
    assert r.status_code == 301
    dove = r.headers["Location"]
    assert dove.endswith("/lab/" + quote(SLASH_NOME, safe=""))
    r2 = client.get(urlsplit(dove).path)
    assert r2.status_code == 200 and _ing(r2.get_data(as_text=True)) == SLASH_ID


def test_nomi_normali_come_prima(client):
    r = client.get("/lab/pomodoro")
    assert r.status_code == 200 and _ing(r.get_data(as_text=True)) == "pomodoro"
    r = client.get("/ingrediente/pomodoro")
    assert r.status_code == 301 and r.headers["Location"].endswith("/lab/pomodoro")
    assert client.get("/lab/zzqqxx").status_code == 404
    assert client.get("/lab/zz%2Fqq").status_code == 404     # nome con «/» che non esiste: 404 vero


def test_lab_aperto_per_id_mostra_il_nome(client):
    html = client.get("/lab/" + SLASH_ID).get_data(as_text=True)
    assert _ing(html) == SLASH_ID
    assert "<title>Mont d&#39;Or / Vacherin du Haut-Doubs — Laboratorio" in html


# ───────────────────────────── la pagina nel browser vero ─────────────────────────────

sync_api = pytest.importorskip("playwright.sync_api")

REGIONI = {"regioni": [{"regione": "Campania", "varieta": 3, "dop": 1, "igp": 1, "presidi": 1, "esempi": []}]}
CAMPANIA = {"varieta": [
    {"id": "bio-suino-nero-casertano", "nome": "Suino Nero Casertano", "territorio": "Caserta",
     "tutela": "presidio", "categoria": "razza suina"},
    {"id": "bio-fagiolo-x", "nome": "Fagiolo di Prova", "territorio": "", "tutela": "dop", "categoria": "legume"},
    {"id": "bio-pomodoro-y", "nome": "pomodoro di Prova", "territorio": "", "tutela": "igp",
     "categoria": "pomodoro_varieta"},
]}
AREE = {"aree": [{"area": "Europa (non Italia)", "varieta": 2, "paesi": 1, "presidi": 0, "esempi": []}]}
EUROPA = {"varieta": [
    {"id": SLASH_ID, "nome": SLASH_NOME, "paese": "Francia", "territorio": "", "tutela": "DOP", "categoria": "formaggio"},
    {"id": "bio-swiss-black-bee", "nome": "Swiss Black Bee", "paese": "Svizzera", "territorio": "",
     "tutela": "", "categoria": "miele (ape)"},
]}


@pytest.fixture(scope="module")
def server():
    from werkzeug.serving import make_server
    app = flask.Flask("atlante_prova", root_path=RADICE, template_folder="templates", static_folder="static")

    @app.route("/atlante")
    def _pagina():   # il template VERO di routes/pwa.biodiversita
        return flask.render_template("biodiversita-nuovo.html")
    srv = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield "http://127.0.0.1:%d" % srv.server_port
    srv.shutdown()


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:  # Chromium non installato
            pytest.skip("Chromium non disponibile: %s" % e)
        yield b
        b.close()


def _pagina(browser, server, livello):
    ctx = browser.new_context(locale="it-IT")
    pg = ctx.new_page()
    pg.set_default_timeout(5000)
    risposte = {"/v1/biodiversita/regioni": REGIONI, "/v1/biodiversita/regione/Campania": CAMPANIA,
                "/v1/biodiversita/aree": AREE, "/v1/biodiversita/area/Europa%20(non%20Italia)": EUROPA}

    def instrada(route):
        url = route.request.url
        if url.startswith(server + "/atlante") or url.startswith(server + "/static/"):
            return route.continue_()
        for k, v in risposte.items():
            if url.split("?")[0].endswith(k):
                return route.fulfill(status=200, content_type="application/json", body=json.dumps(v))
        if url.startswith(server):
            return route.fulfill(status=200, content_type="application/json", body="{}")
        return route.abort()
    pg.route("**/*", instrada)
    pg.add_init_script("try{localStorage.setItem('matter_bio_livello','%s')}catch(e){}" % livello)
    pg.goto(server + "/atlante?lang=it")
    pg.wait_for_selector(".reg-head")
    pg.click(".reg-head")
    pg.wait_for_selector(".var-chip")
    return ctx, pg


def _apri(pg, nome):
    pg.click(".var-chip:text-is(%s)" % json.dumps(nome))
    return pg.locator(".var-det").last


def test_razza_animale_senza_apri_la_scheda(browser, server):
    ctx, pg = _pagina(browser, server, "italia")
    try:
        det = _apri(pg, "Suino Nero Casertano")
        assert det.locator("a").count() == 0
        assert "Razza animale" in det.inner_text()
        assert "Presidio Slow Food" in det.inner_text()
    finally:
        ctx.close()


def test_etichette_normalizzate_e_link_per_nome(browser, server):
    ctx, pg = _pagina(browser, server, "italia")
    try:
        det = _apri(pg, "Fagiolo di Prova")
        assert det.locator(".vm").inner_text() == "DOP · Legume"
        assert det.locator("a").get_attribute("href") == "/lab/Fagiolo%20di%20Prova"
        det = _apri(pg, "Pomodoro di Prova")          # il nome resta quello (solo l'iniziale maiuscola)
        assert det.locator(".vm").inner_text() == "IGP · Pomodoro"
        assert "/ingrediente/" not in pg.content()
    finally:
        ctx.close()


def test_mondo_nome_con_barra_linka_per_id(browser, server):
    ctx, pg = _pagina(browser, server, "mondo")
    try:
        det = _apri(pg, SLASH_NOME)
        assert det.locator("a").get_attribute("href") == "/lab/" + SLASH_ID
        assert det.locator(".vm").inner_text() == "Francia · Formaggio"
        det = _apri(pg, "Swiss Black Bee")            # un'ape: razza animale, nome non tradotto
        assert det.locator("a").count() == 0
    finally:
        ctx.close()
