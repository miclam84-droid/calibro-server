"""Impara nel browser vero (Playwright): i «casi del giorno» e «Chiedi come si fa» portano la domanda
nel campo della chat e basta. Nessuna POST parte da sola, nessuna domanda gratuita consumata: si
invia solo premendo «Chiedi» (regola PR 3, revisore 13/12; collaudo 22/12 §1).

Le pagine sono i template VERI (/impara e /chiedi-nuovo) serviti da Flask; le API sono finte
(intercettate dal browser) e ogni richiesta non-GET viene registrata. Sul master di prima il link
era /chiedi-nuovo?q=… e la chat inviava la domanda da sola: il test fallisce.
Il test vale sia prima sia dopo la PR #821 (che cambia ?q=): Impara non usa più ?q=.
Senza Playwright o senza Chromium il test viene saltato."""
import json
import threading

import flask
import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from js_funzioni import RADICE  # noqa: E402
from routes.chat_nuovo import bp_chat_nuovo  # noqa: E402
from routes.pagina_impara import bp_pag_impara  # noqa: E402

CASO = "Il mio sour è piatto: cosa controllo prima, acidità o diluizione?"
ESPERIMENTO = {"nome": "Diluizione dello shake", "disciplina": "bar", "cosa_voglio_ottenere": "Misurare l'acqua"}


@pytest.fixture(scope="module")
def server():
    from werkzeug.serving import make_server
    app = flask.Flask("impara_chat_prova", root_path=RADICE, template_folder="templates", static_folder="static")
    app.register_blueprint(bp_pag_impara)
    app.register_blueprint(bp_chat_nuovo)
    srv = make_server("127.0.0.1", 0, app, threaded=True)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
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


def _pagina(browser, server):
    ctx = browser.new_context(locale="it-IT")
    pg = ctx.new_page()
    pg.set_default_timeout(5000)
    invii = []   # ogni richiesta non-GET (la domanda alla chat è una POST /chiedi)

    def instrada(route):
        req = route.request
        url = req.url
        if req.method != "GET":
            invii.append((req.method, url))
            return route.fulfill(status=200, content_type="application/json",
                                 body=json.dumps({"risposta": "finta"}))
        if (url.startswith(server + "/impara") or url.startswith(server + "/chiedi-nuovo")
                or url.startswith(server + "/static/")):
            return route.continue_()
        if "/v1/casi-del-giorno" in url:
            return route.fulfill(status=200, content_type="application/json", body=json.dumps(
                {"casi": [{"caso": CASO, "prompt": CASO, "disciplina": "bar"}]}))
        if "/v1/esperimento-del-giorno" in url:
            return route.fulfill(status=200, content_type="application/json", body=json.dumps(ESPERIMENTO))
        if "/v1/discipline" in url:
            return route.fulfill(status=200, content_type="application/json",
                                 body=json.dumps({"discipline": [{"id": "bar", "nome": "Bar", "n_lezioni": 1}]}))
        if url.startswith(server):
            return route.fulfill(status=200, content_type="application/json", body="{}")
        return route.abort()   # niente rete esterna (font ecc.)

    pg.route("**/*", instrada)
    pg.goto(server + "/impara?lang=it")
    return ctx, pg, invii


def test_caso_del_giorno_precompila_e_non_invia(browser, server):
    ctx, pg, invii = _pagina(browser, server)
    try:
        pg.wait_for_selector("a.caso")
        pg.click("a.caso")
        pg.wait_for_url("**/chiedi-nuovo**")
        pg.wait_for_selector("#domanda")
        pg.wait_for_timeout(1000)         # tempo per un eventuale invio automatico
        assert invii == [], f"invio automatico senza che l'utente prema Chiedi: {invii}"
        assert pg.input_value("#domanda") == CASO
        assert "q=" not in pg.url
    finally:
        ctx.close()


def test_chiedi_come_si_fa_precompila_tiene_lo_strumento_e_non_invia(browser, server):
    ctx, pg, invii = _pagina(browser, server)
    try:
        pg.wait_for_selector("a.exp-cta")
        pg.click("a.exp-cta")
        pg.wait_for_url("**/chiedi-nuovo**")
        pg.wait_for_selector("#domanda")
        pg.wait_for_timeout(1000)
        assert invii == [], f"invio automatico senza che l'utente prema Chiedi: {invii}"
        assert "Diluizione dello shake" in pg.input_value("#domanda")
        assert "q=" not in pg.url                           # la domanda non finisce nell'indirizzo
        assert pg.is_visible("#chat-strumento")             # il chip del calcolatore resta
        assert pg.get_attribute("#chat-strumento", "href") == "/banco/cocktail"
    finally:
        ctx.close()


def test_l_invio_parte_solo_premendo_chiedi(browser, server):
    ctx, pg, invii = _pagina(browser, server)
    try:
        pg.wait_for_selector("a.caso")
        pg.click("a.caso")
        pg.wait_for_url("**/chiedi-nuovo**")
        pg.wait_for_selector("#domanda")
        pg.wait_for_timeout(1000)
        assert invii == [], f"invio automatico senza che l'utente prema Chiedi: {invii}"
        assert pg.input_value("#domanda") == CASO
        pg.dispatch_event("#form", "submit")                # l'utente preme «Chiedi»
        pg.wait_for_timeout(500)
        assert any(m == "POST" and "/chiedi" in u for m, u in invii), invii
    finally:
        ctx.close()
