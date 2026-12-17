"""/impara nel browser vero (Playwright), rilievi del revisore 17/12.
Una semplice visita, e anche l'apertura del quiz di una lezione non in cache, NON fanno POST
(il POST chiama l'AI): compare «Genera il quiz» con una riga che dice che usa l'AI, e il POST
parte solo al clic. Se il POST risponde 429 si legge il messaggio del server.
La pagina è il template VERO servito da Flask; le API sono finte (intercettate dal browser).
Senza Playwright o senza Chromium il test viene saltato (in CI non c'è)."""
import json
import threading

import flask
import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from js_funzioni import RADICE  # noqa: E402
from routes.pagina_impara import bp_pag_impara  # noqa: E402

MSG = "Troppe generazioni in poco tempo. Attendi un minuto."
QUIZ = {"quiz": {"domanda": "Quanto sale?", "opzioni": ["2%", "5%"], "corretta": 0, "spiegazione": "2 g"}}


@pytest.fixture(scope="module")
def server():
    from werkzeug.serving import make_server
    app = flask.Flask("impara_prova", root_path=RADICE, template_folder="templates", static_folder="static")
    app.register_blueprint(bp_pag_impara)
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


def _pagina(browser, server, risposta_post):
    ctx = browser.new_context(locale="it-IT")
    pg = ctx.new_page()
    pg.set_default_timeout(5000)
    quiz = []

    def instrada(route):
        req = route.request
        url = req.url
        if url.startswith(server + "/impara") or url.startswith(server + "/static/"):
            return route.continue_()
        if "/quiz/" in url:
            quiz.append(req.method)
            if req.method == "POST":
                st, corpo = risposta_post
                return route.fulfill(status=st, content_type="application/json", body=json.dumps(corpo))
            return route.fulfill(status=200, content_type="application/json",
                                 body=json.dumps({"quiz": None, "pronto": False, "generabile": True}))
        if "/v1/discipline" in url:
            return route.fulfill(status=200, content_type="application/json",
                                 body=json.dumps({"discipline": [{"id": "cucina", "nome": "Cucina", "n_lezioni": 1}]}))
        if "/lezione/" in url:
            return route.fulfill(status=200, content_type="application/json", body=json.dumps(
                {"fenomeno": {"id": "fen-x", "nome": "Osmosi", "scheda": "Testo."}, "step": 0, "totale_passi": 1}))
        if url.startswith(server):
            return route.fulfill(status=200, content_type="application/json", body="{}")
        return route.abort()   # niente rete esterna (font ecc.)

    pg.route("**/*", instrada)
    pg.goto(server + "/impara?lang=it")
    pg.wait_for_selector(".disc")
    return ctx, pg, quiz


def test_visita_e_apertura_quiz_senza_post(browser, server):
    ctx, pg, quiz = _pagina(browser, server, (200, QUIZ))
    try:
        assert quiz == []                       # la sola visita non tocca /quiz
        pg.click(".disc")
        pg.click("#btn-quiz")                   # «Mettiti alla prova»: solo lettura della cache
        pg.wait_for_selector("#btn-quiz-genera")
        pg.wait_for_timeout(300)
        assert quiz == ["GET"]                  # nessun POST automatico
        testo = pg.inner_text("#quiz-wrap")
        assert "Genera il quiz" in testo
        assert "AI" in pg.inner_text("#quiz-nota-ai")
        pg.click("#btn-quiz-genera")            # solo il clic esplicito fa POST
        pg.wait_for_selector(".quiz-opt, #quiz-wrap :text('Quanto sale?')")
        assert quiz == ["GET", "POST"]
    finally:
        ctx.close()


def test_post_429_mostra_il_messaggio_del_server(browser, server):
    ctx, pg, quiz = _pagina(browser, server, (429, {"errore": "rate_limit", "messaggio": MSG}))
    try:
        pg.click(".disc")
        pg.click("#btn-quiz")
        pg.click("#btn-quiz-genera")
        pg.wait_for_function("document.getElementById('quiz-wrap').innerText.indexOf(%s) >= 0" % json.dumps(MSG),
                             timeout=5000)
        assert quiz == ["GET", "POST"]
    finally:
        ctx.close()
