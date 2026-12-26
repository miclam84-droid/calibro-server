"""Home /nuovo: ingressi a Planner, Famiglie e Atlante della biodiversità (giro in produzione del 23/12).

Prima (master fd58beb): /planner-nuovo, /famiglie e /atlante non avevano nessun link dalla home
(né da /, /menu-nuovo, /impara, /help, /quaderno): un utente nuovo non li trovava, il giro li ha
aperti scrivendo l'indirizzo. Le etichette n_planner/d_planner e n_atlante/d_atlante esistevano nel
dizionario della home, ma nessun link le usava.
Dopo: Famiglie e Atlante come schede nella porta «Ingrediente» (i due modi di sfogliare gli
ingredienti), Planner in una porta nuova «Progetta» insieme al Menu, con lo stesso stile delle schede
(.c4) e i testi in italiano, inglese e spagnolo.
Parte statica (sempre) + browser vero a 412×915 (Playwright, saltata senza Chromium)."""
import re
import threading

import flask
import pytest

from js_funzioni import RADICE

INGRESSI = [("/planner-nuovo", "n_planner", "d_planner"),
            ("/famiglie", "n_famiglie", "d_famiglie"),
            ("/atlante", "n_atlante", "d_atlante")]

TESTI = {   # (nome, descrizione) attesi nella scheda, per lingua
    "it": {"/planner-nuovo": ("Planner", "calendarizza i menu per giorno"),
           "/famiglie": ("Famiglie", "gli ingredienti per categoria"),
           "/atlante": ("Atlante biodiversità", "la biodiversità, territorio per territorio")},
    "en": {"/planner-nuovo": ("Planner", "schedule menus day by day"),
           "/famiglie": ("Families", "ingredients by category"),
           "/atlante": ("Biodiversity atlas", "biodiversity, region by region")},
    "es": {"/planner-nuovo": ("Planner", "planifica los menús por día"),
           "/famiglie": ("Familias", "los ingredientes por categoría"),
           "/atlante": ("Atlas de biodiversidad", "la biodiversidad, territorio por territorio")},
}


def _app():
    from routes.home_nuova import bp_home_nuova
    from routes.pagina_famiglia import bp_famiglia
    from routes.planner_nuovo import bp_planner_nuovo
    from routes.pwa import bp as bp_pwa
    app = flask.Flask("home_ingressi", root_path=RADICE, template_folder="templates", static_folder="static")
    for bp in (bp_home_nuova, bp_famiglia, bp_planner_nuovo, bp_pwa):
        app.register_blueprint(bp)
    return app


def _home():
    return _app().test_client().get("/nuovo").get_data(as_text=True)


@pytest.mark.parametrize("href,n,d", INGRESSI)
def test_scheda_nella_home(href, n, d):
    html = _home()
    assert re.search(r'<a class="c4" href="%s"><span class="c4-n" data-i18n="%s">[^<]+</span>'
                     r'<span class="c4-d" data-i18n="%s">' % (re.escape(href), n, d), html), href


def test_etichette_nelle_tre_lingue():
    html = _home()
    for k in ("n_planner", "d_planner", "n_famiglie", "d_famiglie", "n_atlante", "d_atlante", "grp_progetta"):
        riga = re.search(r"^\s*%s:\s*\{(.*)\},?\s*$" % k, html, re.M)
        assert riga, k
        for lingua in ("it:", "en:", "es:"):
            assert lingua in riga.group(1), (k, lingua)


def test_famiglie_e_atlante_nella_porta_ingrediente_planner_in_progetta():
    html = _home()
    ingr = html[html.index('aria-labelledby="p-ingr-h"'):]
    ingr = ingr[:ingr.index("</section>")]
    assert 'href="/famiglie"' in ingr and 'href="/atlante"' in ingr
    prog = html[html.index('aria-labelledby="p-progetta-h"'):]
    prog = prog[:prog.index("</section>")]
    assert 'href="/planner-nuovo"' in prog and 'href="/menu-nuovo"' in prog
    assert html.count('href="/menu-nuovo"') == 1           # il Menu sale, non si duplica


def test_le_pagine_esistono_nell_app_vera():
    from app import app
    regole = {r.rule for r in app.url_map.iter_rules()}
    for href, _, _ in INGRESSI:
        assert href in regole, href


# ── nel browser vero (Playwright, telefono 412×915) ─────────────────────────────

@pytest.fixture(scope="module")
def server():
    from werkzeug.serving import make_server
    srv = make_server("127.0.0.1", 0, _app(), threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield "http://127.0.0.1:%d" % srv.server_port
    srv.shutdown()


@pytest.fixture(scope="module")
def browser():
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:  # Chromium non installato
            pytest.skip("Chromium non disponibile: %s" % e)
        yield b
        b.close()


def _pagina(browser, server, lang):
    ctx = browser.new_context(viewport={"width": 412, "height": 915}, device_scale_factor=2,
                              is_mobile=True, has_touch=True, locale="it-IT")
    pg = ctx.new_page()
    pg.set_default_timeout(8000)
    errori = []
    pg.on("pageerror", lambda e: errori.append(str(e)))
    # solo il server di prova: niente rete esterna, niente API (la home non serve dati per le schede)
    pg.route("**/*", lambda r: r.continue_() if r.request.url.startswith(server) and "/v1/" not in r.request.url
             else r.abort())
    pg.add_init_script("localStorage.setItem('matter_lang', '%s');" % lang)
    pg.goto(server + "/nuovo")
    return ctx, pg, errori


@pytest.mark.parametrize("lang", ["it", "en", "es"])
def test_browser_schede_visibili_e_tradotte(browser, server, lang):
    ctx, pg, errori = _pagina(browser, server, lang)
    for href, (nome, desc) in TESTI[lang].items():
        a = pg.locator('a.c4[href="%s"]' % href)
        assert a.count() == 1, href
        a.scroll_into_view_if_needed()
        assert a.is_visible(), href
        assert a.locator(".c4-n").inner_text().strip() == nome, (lang, href)
        assert a.locator(".c4-d").inner_text().strip() == desc, (lang, href)
        box = a.bounding_box()
        assert box["width"] >= 150 and box["height"] >= 44, (href, box)      # bersaglio da dito
    # le intestazioni delle tre porte restano visibili senza scorrere (vincolo fase 1)
    pg.evaluate("window.scrollTo(0,0)")
    for h in ("#p-calc-h", "#p-chiedi-h", "#p-ingr-h"):
        assert pg.locator(h).bounding_box()["y"] < 915, h
    assert pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    assert errori == [], errori
    if lang == "it":
        pg.locator('a.c4[href="/famiglie"]').scroll_into_view_if_needed()
        pg.screenshot(path="/tmp/home-ingressi-412-ingrediente.png")
        pg.locator('a.c4[href="/planner-nuovo"]').scroll_into_view_if_needed()
        pg.screenshot(path="/tmp/home-ingressi-412-progetta.png")
    ctx.close()


@pytest.mark.parametrize("href", ["/planner-nuovo", "/famiglie", "/atlante"])
def test_browser_il_tocco_apre_la_pagina(browser, server, href):
    ctx, pg, errori = _pagina(browser, server, "it")
    a = pg.locator('a.c4[href="%s"]' % href)
    a.scroll_into_view_if_needed()
    with pg.expect_navigation():
        a.tap()
    assert pg.url == server + href
    ctx.close()
