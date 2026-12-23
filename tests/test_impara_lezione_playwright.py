"""/impara nel browser vero (Playwright), telefono 412x915 (collaudo 22/12, sezione Impara).

Prima: la lezione si apriva ~1.700 px sotto (sopra restavano «Oggi al banco» e le 4 card) e
«Successiva»/«Precedente» riportavano in cima alla pagina; il chip di dominio stampava i valori
interni («MATTER», «CROSS»); dove il quiz non c'era, «Mettiti alla prova» portava a un
«non pronto» con un pulsante che chiama l'AI.
Dopo: la lezione si apre in vista sotto la barra in alto, la navigazione porta all'inizio della
lezione nuova, il chip è leggibile o non c'è, e senza quiz pronto compare «Quiz in preparazione»
senza pulsanti (nessuna richiesta POST). Template VERO servito da Flask, API finte nel browser.
Senza Playwright o senza Chromium il test viene saltato."""
import json
import threading

import flask
import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from js_funzioni import RADICE  # noqa: E402
from routes.pagina_impara import bp_pag_impara  # noqa: E402

SCHEDA = "\n\n".join(["Paragrafo lungo della lezione, con il perché dietro il gesto al banco."] * 30)
LEZIONI = [  # (id, nome, dominio, quiz pronto?)
    ("fen-fermentazione", "Fermentazione", "trasversale", True),
    ("fen-maglia-glutinica", "Sviluppo maglia glutinica", "matter", False),
    ("fen-viscosita", "Viscosità / Reologia", "cross", False),
    ("fen-lievito-madre", "Il lievito madre", "panificazione", False),
]
QUIZ = {"quiz": {"domanda": "Quanto sale?", "opzioni": ["2%", "5%"], "corretta": 0, "spiegazione": "2 g"}}
ESP = {"nome": "Curd di Limone", "disciplina": "pasticceria", "cosa_voglio_ottenere": "Preparare il curd",
       "il_punto": {"bersaglio": {"valore": "82°C", "unita": "addensa"}}}
CASI = {"casi": [{"caso": "Ganache separata", "prompt": "x", "disciplina": "pasticceria"},
                 {"caso": "Sour troppo aspro", "prompt": "y", "disciplina": "bar"},
                 {"caso": "Espresso amaro", "prompt": "z", "disciplina": "caffetteria"}]}


@pytest.fixture(scope="module")
def server():
    from werkzeug.serving import make_server
    app = flask.Flask("impara_lezione_prova", root_path=RADICE, template_folder="templates", static_folder="static")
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


def _lezione(step):
    fid, nome, dom, _ = LEZIONI[step]
    return {"step": step, "totale_passi": len(LEZIONI), "ha_precedente": step > 0,
            "ha_successivo": step < len(LEZIONI) - 1,
            "fenomeno": {"id": fid, "nome": nome, "dominio": dom, "scheda": SCHEDA, "gancio": "Perché?"},
            "scava": {"connessioni": []}}


@pytest.fixture()
def pagina(browser, server):
    ctx = browser.new_context(viewport={"width": 412, "height": 915}, locale="it-IT")
    pg = ctx.new_page()
    pg.set_default_timeout(5000)
    richieste = []

    def instrada(route):
        req = route.request
        url = req.url
        if url.startswith(server + "/impara") or url.startswith(server + "/static/"):
            return route.continue_()
        if "/quiz/" in url:
            richieste.append((req.method, url.split("/quiz/")[1]))
            fid = url.split("/quiz/")[1].split("?")[0]
            pronto = any(x[0] == fid and x[3] for x in LEZIONI)
            corpo = QUIZ if pronto else {"quiz": None, "pronto": False, "generabile": True}
            return route.fulfill(status=200, content_type="application/json", body=json.dumps(corpo))
        if "/v1/discipline" in url:
            return route.fulfill(status=200, content_type="application/json", body=json.dumps(
                {"discipline": [{"id": "panificazione", "nome": "Panificazione", "n_lezioni": len(LEZIONI)}]}))
        if "/v1/esperimento-del-giorno" in url:
            return route.fulfill(status=200, content_type="application/json", body=json.dumps(ESP))
        if "/v1/casi-del-giorno" in url:
            return route.fulfill(status=200, content_type="application/json", body=json.dumps(CASI))
        if "/lezione/" in url:
            step = int(url.split("?")[0].rstrip("/").split("/")[-1])
            return route.fulfill(status=200, content_type="application/json", body=json.dumps(_lezione(step)))
        if url.startswith(server):
            return route.fulfill(status=200, content_type="application/json", body="{}")
        return route.abort()   # niente rete esterna (font ecc.)

    pg.route("**/*", instrada)
    pg.goto(server + "/impara?lang=it")
    pg.wait_for_selector("#disc-grid .disc")
    pg.wait_for_selector("#casi-slot .caso")   # «Oggi al banco» caricato: la pagina è lunga come in produzione
    yield pg, richieste
    ctx.close()


def _posizione(pg):
    return pg.evaluate("""() => { var c = document.querySelector('.lez-card'), t = document.querySelector('.topbar');
        return {card: c.getBoundingClientRect().top, barra: t.getBoundingClientRect().height,
                prog: document.getElementById('lez-prog').innerText,
                nome: document.querySelector('.lez-nome').innerText}; }""")


def _in_vista(pos):
    # la card della lezione sta subito sotto la barra in alto, non sotto la piega (915 px)
    return pos["barra"] <= pos["card"] <= pos["barra"] + 120


def _cambia(pg, bottone):
    vecchio = pg.inner_text(".lez-nome")
    pg.evaluate("window.scrollBy(0, 1500)")    # l'utente ha letto fino in fondo
    pg.click(bottone)
    pg.wait_for_function("(v) => { var n = document.querySelector('.lez-nome'); return n && n.innerText !== v; }",
                         arg=vecchio)
    pg.wait_for_timeout(150)


def test_lezione_si_apre_in_vista(pagina):
    pg, _ = pagina
    pg.click("#disc-grid .disc")
    pg.wait_for_selector(".lez-card")
    pg.wait_for_timeout(150)
    pos = _posizione(pg)
    assert _in_vista(pos), pos
    assert pos["prog"] == "Lezione 1 di 4"


def test_successiva_e_precedente_portano_all_inizio_della_lezione(pagina):
    pg, _ = pagina
    pg.click("#disc-grid .disc")
    pg.wait_for_selector("#btn-succ")
    _cambia(pg, "#btn-succ")
    pos = _posizione(pg)
    assert pos["prog"] == "Lezione 2 di 4" and _in_vista(pos), pos
    _cambia(pg, "#btn-succ")
    _cambia(pg, "#btn-prec")
    pos = _posizione(pg)
    assert pos["prog"] == "Lezione 2 di 4" and _in_vista(pos), pos


def test_tutte_le_discipline_riporta_alla_griglia(pagina):
    pg, _ = pagina
    pg.click("#disc-grid .disc")
    pg.wait_for_selector(".lez-card")
    pg.click("#lez-back")
    top = pg.evaluate("document.getElementById('vista-discipline').getBoundingClientRect().top")
    barra = pg.evaluate("document.querySelector('.topbar').getBoundingClientRect().height")
    # la griglia è in vista (in pagina corta il browser non può scorrere oltre il fondo)
    assert barra <= top <= 915 - 150, top


def test_niente_etichette_interne(pagina):
    pg, _ = pagina
    pg.click("#disc-grid .disc")
    chip = []
    for i in range(len(LEZIONI)):
        pg.wait_for_selector(".lez-card")
        el = pg.query_selector(".lez-dominio")
        chip.append(el.inner_text().strip() if el else None)
        if i < len(LEZIONI) - 1:
            _cambia(pg, "#btn-succ")
    # trasversale -> «Trasversale», matter -> nessuna etichetta, cross -> «Trasversale»
    assert chip == ["TRASVERSALE", None, "TRASVERSALE", "PANIFICAZIONE"], chip
    testo = pg.inner_text("body").lower()
    for interno in ("cross", "tecnologie"):   # «matter» compare legittimamente nel marchio
        assert interno not in testo


def test_senza_quiz_niente_pulsante_e_nessun_post(pagina):
    pg, richieste = pagina
    pg.click("#disc-grid .disc")
    pg.wait_for_selector(".lez-card")
    pg.wait_for_selector("#btn-quiz:visible")          # lezione 1: quiz pronto -> pulsante
    pg.click("#btn-quiz")
    pg.wait_for_selector(".quiz-opt")
    _cambia(pg, "#btn-succ")                             # lezione 2: quiz assente
    pg.wait_for_selector("#quiz-prep")
    assert "Quiz in preparazione" in pg.inner_text("#quiz-wrap")
    assert not pg.is_visible("#btn-quiz")
    assert pg.query_selector("#btn-quiz-genera") is None
    assert "AI" not in pg.inner_text("#quiz-wrap")
    assert all(m == "GET" for m, _ in richieste), richieste


def test_etichetta_dei_casi_non_sembra_un_campo_vuoto(pagina):
    pg, _ = pagina
    stile = pg.evaluate("""() => { var s = getComputedStyle(document.querySelector('.caso .disc'));
        return [s.borderTopWidth, s.boxShadow, s.paddingTop]; }""")
    assert stile == ["0px", "none", "0px"], stile
