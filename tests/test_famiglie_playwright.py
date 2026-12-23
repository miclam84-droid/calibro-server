# -*- coding: utf-8 -*-
"""/famiglie e la scheda /lab/<x> nel browser vero a 412×915 (PR famiglie-cucina, 22-12).

- /famiglie: elenco categorie e ingredienti di una categoria, nomi lunghi veri del seed
  («Mantequilla de l'Alt Urgell y la Cerdanya / …»): nessuno scroll orizzontale;
  ogni ingrediente apre /lab/<nome>; inglese e spagnolo cambiano i nomi.
- /lab/whisky: la riga sotto il nome dice «Bevande alcoliche», non «alcoholic beverage».
Template VERI serviti da Flask; le API sono finte (intercettate dal browser).
Senza Playwright o senza Chromium il test viene saltato."""
import json
import threading

import flask
import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from js_funzioni import RADICE  # noqa: E402
from routes import pagina_famiglia as pf  # noqa: E402
from routes.lab_esperimento import bp_lab  # noqa: E402

L, H = 412, 915
LUNGO = "Mantequilla de l'Alt Urgell y la Cerdanya / Mantega de l'Alt Urgell i la Cerdanya"
NODI = [
    ("pomodoro", {"categoria": "ortaggio", "nome_i18n": {"en": "tomato", "es": "tomate"}}),
    ("zucchina", {"categoria": "ortaggio"}),
    ("whisky", {"categoria": "alcoholic beverage"}),
    ("Caffè Bolivia", {"categoria": "cereali"}),
    (LUNGO, {"categoria": "burro"}),
    ("Pecora Villnösser Brillenschaf", {"categoria": "razza ovina"}),
    ("bell_pepper", {"categoria": "vegetable", "solo_motore": True}),
    ("spike", {"categoria": "plant"}),
]
LAB_API = {
    "/v1/ingrediente/whisky": {"nome": "whisky", "categoria": "alcoholic beverage",
                               "categoria_cucina": {"slug": "bevande_alcoliche", "it": "Bevande alcoliche",
                                                    "en": "Alcoholic drinks", "es": "Bebidas alcohólicas"}},
    "/v1/ingrediente/whisky/protocolli": {"esperimenti": [], "n_esperimenti": 0},
}


@pytest.fixture(scope="module")
def server():
    from werkzeug.serving import make_server
    vero = pf._leggi_nodi_ingrediente
    pf._leggi_nodi_ingrediente = lambda: NODI
    app = flask.Flask("famiglie_pw", root_path=RADICE, template_folder="templates", static_folder="static")
    app.register_blueprint(pf.bp_famiglia)
    app.register_blueprint(bp_lab)
    srv = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield "http://127.0.0.1:%d" % srv.server_port
    srv.shutdown()
    pf._leggi_nodi_ingrediente = vero


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:  # Chromium non installato
            pytest.skip("Chromium non disponibile: %s" % e)
        yield b
        b.close()


def _pagina(browser, server, lingua="it"):
    ctx = browser.new_context(viewport={"width": L, "height": H}, locale="it-IT")
    if lingua != "it":
        ctx.add_init_script("try{localStorage.setItem('matter_lang','%s')}catch(e){}" % lingua)
    pg = ctx.new_page()
    pg.set_default_timeout(8000)

    def instrada(route):
        url = route.request.url
        if not url.startswith(server):
            return route.abort()          # niente rete esterna (font ecc.)
        chiave = url[len(server):].split("?")[0]
        if chiave in LAB_API:
            return route.fulfill(status=200, content_type="application/json", body=json.dumps(LAB_API[chiave]))
        if chiave.startswith("/v1/") and not chiave.startswith("/v1/famigli"):
            return route.fulfill(status=404, content_type="application/json", body="{}")
        return route.continue_()

    pg.route("**/*", instrada)
    return ctx, pg


def _nessuno_scroll(pg):
    assert pg.evaluate("document.documentElement.scrollWidth") <= L
    fuori = pg.evaluate("""Array.from(document.querySelectorAll('body *'))
        .filter(function(e){ var r=e.getBoundingClientRect(); return r.width>0 && r.right > %s.5; })
        .map(function(e){ return e.tagName + '.' + e.className + ' ' + Math.round(e.getBoundingClientRect().right); })""" % L)
    assert fuori == [], fuori


def test_categorie_a_412_senza_scroll_e_conteggi(browser, server):
    ctx, pg = _pagina(browser, server)
    try:
        pg.goto(server + "/famiglie")
        pg.wait_for_selector("a.porta")
        _nessuno_scroll(pg)
        testo = pg.inner_text("#o-categorie")
        assert "Ortaggi" in testo and "Bevande alcoliche" in testo
        assert "alcoholic" not in testo.lower() and "cereali" not in testo.lower()
        nomi = pg.eval_on_selector_all("a.porta .porta-nome", "els => els.map(e => e.textContent)")
        assert nomi[-1] == "Altro"
        numeri = pg.eval_on_selector_all("a.porta .porta-num", "els => els.map(e => +e.textContent)")
        assert sum(numeri) == 7                           # bell_pepper (solo_motore) fuori
    finally:
        ctx.close()


def test_ingredienti_di_una_categoria_aprono_la_scheda(browser, server):
    ctx, pg = _pagina(browser, server)
    try:
        pg.goto(server + "/famiglie")
        pg.wait_for_selector("a.porta")
        pg.click("a.porta[data-slug='grassi_oli']")
        pg.wait_for_selector("#o-ingredienti a")
        _nessuno_scroll(pg)
        assert pg.inner_text("#cat-titolo") == "Grassi e oli"
        href = pg.get_attribute("#o-ingredienti a", "href")
        assert href.startswith("/lab/") and "Mantequilla" in href
        assert "?c=grassi_oli" in pg.url
        pg.click("#indietro")
        pg.wait_for_selector("#vista-categorie:not([hidden])")
    finally:
        ctx.close()


def test_link_diretto_e_spagnolo(browser, server):
    ctx, pg = _pagina(browser, server, "es")
    try:
        pg.goto(server + "/famiglie?c=ortaggi")
        pg.wait_for_selector("#o-ingredienti a")
        assert pg.inner_text("#cat-titolo") == "Hortalizas"
        assert "tomate" in pg.inner_text("#o-ingredienti").lower()
        assert pg.get_attribute("#o-ingredienti a", "href") == "/lab/pomodoro"
        _nessuno_scroll(pg)
    finally:
        ctx.close()


def test_scheda_mostra_la_categoria_pulita(browser, server):
    ctx, pg = _pagina(browser, server)
    try:
        pg.goto(server + "/lab/whisky")
        pg.wait_for_selector(".lab-cat")
        assert pg.inner_text(".lab-cat") == "Laboratorio · Bevande alcoliche"   # con la #830: parola in testa + categoria pulita
        assert "alcoholic" not in pg.inner_text("body").lower()
        _nessuno_scroll(pg)
    finally:
        ctx.close()
