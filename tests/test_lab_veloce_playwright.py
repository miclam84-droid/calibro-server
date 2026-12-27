"""Lab veloce (25/12) nel browser vero, 412x915: stesso contenuto, meno chiamate.

Template VERO servito da Flask; API finte servite dallo stesso Flask (thread separati, ognuna
con un piccolo ritardo, come una rete vera).
Due server finti: "vecchio" (la risposta dei protocolli senza `dettagli`, quindi il Lab chiede
/v1/protocollo/<id> uno per uno come prima) e "nuovo" (con `dettagli`). La pagina disegnata,
lista e scheda di un esperimento, deve essere identica carattere per carattere; col server nuovo
nessuna chiamata a /v1/protocollo/<id> e le 5 chiamate iniziali partono insieme.
Senza Playwright o senza Chromium il test viene saltato."""
import json
import threading
import time

import flask
import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from js_funzioni import RADICE  # noqa: E402
from routes.lab_esperimento import bp_lab  # noqa: E402

RITARDO = 0.12


def _prot(i):
    fen = [{"nome": "Maillard", "causalita": {"acceleranti": [{"fattore": "calore"}]}, "slug": "fen-m"}] if i % 3 else \
          [{"nome": "Evaporazione", "causalita": None, "slug": None}]
    pomodoro = 500 if i % 2 else 50
    return {
        "id": "prot-%02d" % i, "nome": "Prova %02d" % i, "ipotesi": "Voglio ottenere un sugo %d" % i,
        "cosa_voglio_ottenere": "un sugo %d" % i, "disciplina": "cucina",
        "bersaglio": {"valore": str(80 + i), "unita": "°C"} if i % 4 else {},
        "fenomeni": fen, "variabile_critica": "temperatura" if i % 5 else "",
        "reagenti": [{"nome": "pomodoro", "quantita": pomodoro, "unita": "g"},
                     {"nome": "olio", "quantita": 100, "unita": "g"}],
    }


DETT = [_prot(i) for i in range(1, 33)]
SOMMARI = [{"id": d["id"], "nome": d["nome"], "ipotesi": d["ipotesi"], "bersaglio": d["bersaglio"],
            "fenomeni": [f["nome"] for f in d["fenomeni"]], "disciplina": "cucina"} for d in DETT]
BASE = {
    "/v1/foto-ingrediente-nuovo/pomodoro": {"url": None},
    "/v1/ingrediente/pomodoro": {"nome": "pomodoro", "categoria": "ortaggio",
                                 "varieta": [{"nome": "Piennolo", "caratteristica": "a grappolo"}]},
    "/v1/composti/pomodoro": {"composti": [{"nome": "beta ionone", "aroma": "violetta"}], "nota": "Fonte: prova"},
    "/v1/profilo-gusto/pomodoro": {"proprieta": {"acido": 6, "dolce": 4, "umami": 5},
                                   "proprieta_meta": {"acido": {"fonte": "USDA"}}},
    "/v1/abbina-esteso/pomodoro": {"verificati": [{"ingrediente": "basilico", "robustezza": "debole",
                                                   "perche": "condivide composti caratterizzanti \u2014 4 composti"}],
                                   "esplorativi": ["mozzarella"]},
    "/v1/misure-sensoriali/pomodoro": {"misure": {}},
    "/v1/scala-sensoriale": {"scale": {}},
}
for _d in DETT:
    BASE["/v1/protocollo/" + _d["id"]] = _d


LOG = []


@pytest.fixture(scope="module")
def server():
    from werkzeug.serving import make_server
    app = flask.Flask("lab_veloce", root_path=RADICE, template_folder="templates", static_folder="static")
    app.register_blueprint(bp_lab)

    @app.route("/v1/<path:resto>")
    def api_finta(resto):
        modo = flask.request.headers.get("X-Modo", "")
        chiave = "/v1/" + resto
        LOG.append((modo, time.time(), chiave))
        time.sleep(RITARDO)
        if chiave == "/v1/ingrediente/pomodoro/protocolli":
            corpo = {"esperimenti": SOMMARI, "n_esperimenti": len(SOMMARI)}
            if modo.startswith("nuovo") and flask.request.args.get("dettagli") == "1":
                corpo["dettagli"] = {d["id"]: d for d in DETT}
        else:
            corpo = BASE.get(chiave)
        if corpo is None:
            return flask.jsonify({}), 404
        return flask.jsonify(corpo)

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


def _apri(browser, server, modo):
    ctx = browser.new_context(viewport={"width": 412, "height": 915}, locale="it-IT",
                              extra_http_headers={"X-Modo": modo})
    pg = ctx.new_page()
    pg.set_default_timeout(10000)

    def instrada(route):
        if route.request.method != "GET" or not route.request.url.startswith(server):
            return route.abort()   # niente rete esterna (font ecc.), nessuna scrittura
        return route.continue_()

    pg.route("**/*", instrada)
    pg.goto(server + "/lab/pomodoro")
    pg.wait_for_selector("button.esp")
    pg.wait_for_selector("#abbinamenti-slot section")
    pg.wait_for_selector("#misura-slot h2")
    return ctx, pg, [(t, k) for m, t, k in LOG if m == modo]


def _contenuto(pg):
    lista = pg.inner_html("#vista-lista")
    pg.click("button.mostra-tutti >> nth=0")
    pg.click("button.esp[data-id='prot-01']")
    det = pg.inner_html("#vista-det")
    return lista, det


def test_contenuto_identico_e_niente_chiamate_per_protocollo(browser, server):
    ctx_v, pg_v, log_v = _apri(browser, server, "vecchio")
    ctx_n, pg_n, log_n = _apri(browser, server, "nuovo")
    try:
        lista_v, det_v = _contenuto(pg_v)
        lista_n, det_n = _contenuto(pg_n)
        assert lista_v == lista_n
        assert det_v == det_n
        assert "Prova 01" in det_n and "button" in lista_n
        assert len([k for _, k in log_v if k.startswith("/v1/protocollo/")]) == 32
        assert [k for _, k in log_n if k.startswith("/v1/protocollo/")] == []
        assert pg_n.evaluate("document.documentElement.scrollWidth") <= 412
    finally:
        ctx_v.close()
        ctx_n.close()


def test_le_cinque_chiamate_iniziali_partono_insieme(browser, server):
    ctx, pg, log = _apri(browser, server, "nuovo-2")
    try:
        iniziali = ["/v1/foto-ingrediente-nuovo/pomodoro", "/v1/ingrediente/pomodoro",
                    "/v1/composti/pomodoro", "/v1/profilo-gusto/pomodoro",
                    "/v1/ingrediente/pomodoro/protocolli"]
        t = {k: ts for ts, k in reversed(log) if k in iniziali}
        assert set(t) == set(iniziali)
        # in fila sarebbero ~4 x RITARDO tra la prima e l'ultima; insieme partono a pochi ms
        assert max(t.values()) - min(t.values()) < RITARDO * 1.5, t
    finally:
        ctx.close()
