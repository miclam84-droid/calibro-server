"""/lab/<ingrediente> nel browser vero a 400px (audit design 19/12, bloccante 1).

Prima: la card «… è protagonista» con un bersaglio lungo («PROPORZIONE (non misura
strumentale) — ml limone / vodka 45 / …», dato vero del Bloody Mary) non andava a capo
(.bers con white-space:nowrap, colonna di griglia senza minimo) e allargava la pagina
a ~640-670px su uno schermo da 400: scroll orizzontale.
Dopo: nessun elemento esce dai 400px e la pagina non scorre di lato.
Template VERO servito da Flask; le API sono finte (intercettate dal browser).
Senza Playwright o senza Chromium il test viene saltato (in CI non c'è)."""
import json
import threading

import flask
import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from js_funzioni import RADICE  # noqa: E402
from routes.lab_esperimento import bp_lab  # noqa: E402

UNITA_LUNGA = ("PROPORZIONE (non misura strumentale) — ml limone / vodka 45 / succo pomodoro 90 "
               "+ condimenti a gusto, in tumbler alto con ghiaccio")
FENOMENO = {"nome": "Diluizione", "causalita": {"acceleranti": [{"fattore": "ghiaccio piccolo"}]}}


def _protocollo(i, unita, valore):
    return {"id": "prot-%d" % i, "nome": "Pomodoro prova %d" % i, "ipotesi": "Voglio ottenere un sugo denso",
            "bersaglio": {"valore": valore, "unita": unita}, "fenomeni": [FENOMENO],
            "reagenti": [{"nome": "pomodoro", "quantita": 500, "unita": "g"},
                         {"nome": "sale", "quantita": 5, "unita": "g"}]}


PROT = [_protocollo(1, UNITA_LUNGA, "15"), _protocollo(2, "°C", "150-180"),
        _protocollo(3, "l'amido lega il sugo alla pasta", "mantecatura")]
API = {
    "/v1/ingrediente/pomodoro": {"nome": "pomodoro", "categoria": "ortaggio"},
    "/v1/ingrediente/pomodoro/protocolli": {"esperimenti": PROT, "n_esperimenti": 3},
}
for _p in PROT:
    API["/v1/protocollo/" + _p["id"]] = _p


@pytest.fixture(scope="module")
def server():
    from werkzeug.serving import make_server
    app = flask.Flask("lab_prova", root_path=RADICE, template_folder="templates", static_folder="static")
    app.register_blueprint(bp_lab)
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


def _apri(browser, server, larghezza):
    ctx = browser.new_context(viewport={"width": larghezza, "height": 900}, locale="it-IT")
    pg = ctx.new_page()
    pg.set_default_timeout(8000)

    def instrada(route):
        req = route.request
        url = req.url
        if req.method != "GET":
            return route.abort()
        if url.startswith(server + "/lab/") or url.startswith(server + "/static/"):
            return route.continue_()
        if url.startswith(server):
            chiave = url[len(server):].split("?")[0]
            corpo = API.get(chiave)
            if corpo is None:
                return route.fulfill(status=404, content_type="application/json", body="{}")
            return route.fulfill(status=200, content_type="application/json", body=json.dumps(corpo))
        return route.abort()   # niente rete esterna (font ecc.)

    pg.route("**/*", instrada)
    pg.goto(server + "/lab/pomodoro")
    pg.wait_for_selector("button.esp")
    return ctx, pg


def test_lab_a_400px_senza_scroll_orizzontale(browser, server):
    ctx, pg = _apri(browser, server, 400)
    try:
        larghezza = pg.evaluate("document.documentElement.scrollWidth")
        fuori = pg.evaluate("""Array.from(document.querySelectorAll('.esp, .esp *'))
            .filter(function(e){ return e.getBoundingClientRect().right > 400.5; })
            .map(function(e){ return e.className + ' ' + Math.round(e.getBoundingClientRect().right); })""")
        assert fuori == [], fuori
        assert larghezza <= 400, larghezza
        # il bersaglio lungo resta leggibile per intero (va a capo, non sparisce)
        assert "vodka 45" in pg.inner_text("button.esp[data-id='prot-1']")
    finally:
        ctx.close()


def test_lab_a_1280px_bersaglio_corto_resta_su_una_riga(browser, server):
    ctx, pg = _apri(browser, server, 1280)
    try:
        assert pg.evaluate("document.documentElement.scrollWidth") <= 1280
        alto = pg.evaluate("document.querySelector(\"button.esp[data-id='prot-2'] .bers .v\").getBoundingClientRect().height")
        assert alto < 30, alto     # «150-180°C» non va a capo
    finally:
        ctx.close()
