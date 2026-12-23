"""Analizza e Componi nel browser vero (collaudo 22/12, A-1 A-4 A-5 C-3 C-4 C-5).

Analizza:
  - col limite al minuto (429) la pagina dice «Troppe richieste in poco tempo. Aspetta un minuto
    e riprova.», non «servizio non disponibile»;
  - i pulsanti «Analizza» e «Salva» si leggono anche col tema serale (contrasto ≥ 4,5:1);
  - l'analisi salvata si rilegge nel Quaderno (dettaglio con il testo) e si riapre in Analizza
    (/analizza?ric=…) senza chiamare l'AI.
Componi:
  - il pulsante verso la chat NON invia la domanda: la scrive nel campo, con le quantità;
  - dopo il salvataggio non si vede il codice interno «qr-…»;
  - «Porta nel Menu» aggiunge la ricetta salvata alla carta in /menu-nuovo.

Pagine vere servite da Flask; tutte le API sono finte (intercettate dal browser).
Senza Playwright o senza Chromium il test viene saltato (in CI non c'è)."""
import json
import re
import threading

import flask
import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from js_funzioni import RADICE  # noqa: E402
from routes.analizza import bp_analizza  # noqa: E402
from routes.pagina_quaderno import bp_pag_quaderno  # noqa: E402
from routes.componi_nuovo import bp_componi_nuovo  # noqa: E402
from routes.menu_nuovo import bp_menu_nuovo  # noqa: E402
from routes.chat_nuovo import bp_chat_nuovo  # noqa: E402

MSG_429 = "Troppe richieste in poco tempo. Aspetta un minuto e riprova."
PAGINE = ("/analizza", "/quaderno", "/componi-nuovo", "/menu-nuovo", "/chiedi-nuovo")
PROFILO = {"trovato": True, "proprieta": {"dolce": 3, "salato": 1, "acido": 5, "amaro": 1, "umami": 6, "grasso": 1},
           "proprieta_meta": {}}


@pytest.fixture(scope="module")
def server():
    from werkzeug.serving import make_server
    app = flask.Flask("analizza_componi_prova", root_path=RADICE, template_folder="templates", static_folder="static")
    for bp in (bp_analizza, bp_pag_quaderno, bp_componi_nuovo, bp_menu_nuovo, bp_chat_nuovo):
        app.register_blueprint(bp)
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


def _contesto(browser, server, risposta_chiedi=(200, {"risposta": "Cosa succede: osmosi.\n\nDove migliorare: meno aceto."}),
              init_script=None):
    """Pagine vere; API finte. Il Quaderno finto tiene in memoria i record salvati."""
    ctx = browser.new_context(locale="it-IT")
    if init_script:
        ctx.add_init_script(init_script)
    pg = ctx.new_page()
    pg.set_default_timeout(6000)
    st = {"chiedi": [], "salvati": {}, "seq": 0}

    def instrada(route):
        req = route.request
        url = req.url
        percorso = url[len(server):] if url.startswith(server) else ""
        if req.method == "GET" and (percorso.startswith("/static/") or percorso.split("?")[0].startswith(PAGINE)):
            return route.continue_()
        if re.match(r"^/chiedi(/stream)?(\?|$)", percorso) and req.method == "POST":
            st["chiedi"].append({"url": url, "body": req.post_data})
            code, corpo = risposta_chiedi
            return route.fulfill(status=code, content_type="application/json", body=json.dumps(corpo))
        if percorso.startswith("/v1/quaderno2/salva"):
            st["seq"] += 1
            rid = "qr-%024d" % st["seq"]
            rec = json.loads(req.post_data or "{}")
            rec.update({"id": rid, "creato_at": "2026-12-22T20:00:00", "modificato_at": "2026-12-22T20:00:00"})
            st["salvati"][rid] = rec
            return route.fulfill(status=200, content_type="application/json", body=json.dumps({"ok": True, "id": rid}))
        if percorso.startswith("/v1/quaderno2/lista"):
            righe = [{k: r.get(k) for k in ("id", "porta", "funzione", "tipo", "titolo", "creato_at", "modificato_at")}
                     for r in st["salvati"].values()]
            return route.fulfill(status=200, content_type="application/json", body=json.dumps({"n": len(righe), "record": righe}))
        m = re.match(r"^/v1/quaderno2/([^/?]+)", percorso)
        if m:
            rec = st["salvati"].get(m.group(1))
            if not rec:
                return route.fulfill(status=404, content_type="application/json", body=json.dumps({"trovato": False}))
            return route.fulfill(status=200, content_type="application/json", body=json.dumps({"trovato": True, "record": rec}))
        if percorso.startswith("/v1/profilo-gusto/"):
            nome = percorso.split("/v1/profilo-gusto/")[1].split("?")[0]
            corpo = dict(PROFILO, nome=sync_api_unquote(nome))
            return route.fulfill(status=200, content_type="application/json", body=json.dumps(corpo))
        if url.startswith(server):
            return route.fulfill(status=200, content_type="application/json", body="{}")
        return route.abort()   # niente rete esterna (font ecc.)

    pg.route("**/*", instrada)
    return ctx, pg, st


def sync_api_unquote(s):
    from urllib.parse import unquote
    return unquote(s)


def _rgb(css):
    n = [float(x) for x in re.findall(r"[\d.]+", css)[:3]]
    return n


def _lum(rgb):
    def c(v):
        v = v / 255.0
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (c(x) for x in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrasto(a, b):
    la, lb = sorted((_lum(_rgb(a)), _lum(_rgb(b))), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _compila_analizza(pg):
    pg.fill("#an-nome", "Cipolle all'agrodolce")
    pg.fill("#an-ingr", "cipolla rossa, zucchero, aceto")
    pg.fill("#an-pass", "bollo acqua, zucchero e aceto, cipolle, coperchio")


# ── ANALIZZA ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("corpo", [
    {"errore": "Troppe richieste. Aspetta un minuto e riprova."},                       # limite per rete
    {"errore": "rate_limit", "messaggio": "Troppe domande in poco tempo. Attendi un minuto."},  # limite AI
])
def test_analizza_429_messaggio_giusto(browser, server, corpo):
    ctx, pg, st = _contesto(browser, server, risposta_chiedi=(429, corpo))
    try:
        pg.goto(server + "/analizza")
        _compila_analizza(pg)
        pg.click("#an-go")
        pg.wait_for_function("document.getElementById('an-msg').textContent.length > 0")
        assert pg.text_content("#an-msg").strip() == MSG_429
        assert "non è disponibile" not in pg.inner_text("main")
        assert len(st["chiedi"]) == 1
    finally:
        ctx.close()


@pytest.mark.parametrize("tema", ["dark", "light"])
def test_analizza_contrasto_pulsanti(browser, server, tema):
    ctx, pg, st = _contesto(browser, server)
    try:
        pg.goto(server + "/analizza")
        _compila_analizza(pg)
        pg.click("#an-go")
        pg.wait_for_selector("#an-salva")
        pg.evaluate("t => document.documentElement.setAttribute('data-theme', t)", tema)
        for sel in ("#an-go", "#an-salva"):
            fg, bg = pg.evaluate("s => { var c = getComputedStyle(document.querySelector(s));"
                                 " return [c.color, c.backgroundColor]; }", sel)
            k = contrasto(fg, bg)
            assert k >= 4.5, "%s col tema %s: contrasto %.2f:1 (%s su %s)" % (sel, tema, k, fg, bg)
    finally:
        ctx.close()


def test_analizza_salvata_si_rilegge_e_si_riapre(browser, server):
    ctx, pg, st = _contesto(browser, server)
    try:
        pg.goto(server + "/analizza")
        _compila_analizza(pg)
        pg.click("#an-go")
        pg.click("#an-salva")
        pg.wait_for_function("document.getElementById('an-salva-msg').textContent.indexOf('Salvata') >= 0")
        assert len(st["salvati"]) == 1
        rid = list(st["salvati"])[0]

        # Quaderno: il dettaglio mostra preparazione, passaggi e analisi, e il pulsante per riaprirla
        pg.goto(server + "/quaderno")
        pg.click(".qd-item[data-id='%s']" % rid)
        pg.wait_for_selector("#qd-analisi")
        det = pg.text_content("#dettaglio")
        assert "Dove migliorare: meno aceto." in det and "Cipolle all'agrodolce" in det
        assert "bollo acqua" in det
        assert "si riapre nella funzione" not in det        # non più la frase senza contenuto
        href = pg.get_attribute("#qd-riapri-analizza", "href")
        assert href == "/analizza?ric=" + rid

        # Riapertura: modulo ricompilato, testo salvato, nessuna nuova chiamata AI, nessun doppione
        n_chiedi = len(st["chiedi"])
        pg.click("#qd-riapri-analizza")
        pg.wait_for_selector("#an-salvata")
        assert pg.input_value("#an-nome") == "Cipolle all'agrodolce"
        assert pg.input_value("#an-pass").startswith("bollo acqua")
        assert "Dove migliorare: meno aceto." in pg.text_content("#an-out")
        assert pg.query_selector("#an-salva") is None
        assert len(st["chiedi"]) == n_chiedi
    finally:
        ctx.close()


# ── COMPONI ───────────────────────────────────────────────────────────────────

SEME_COMPONI = ("try{ if(location.pathname.indexOf('/componi-nuovo')===0 && !sessionStorage.getItem('seminato')){"
                " sessionStorage.setItem('seminato','1');"
                " sessionStorage.setItem('matter:corridoio', JSON.stringify({ingrediente:'pomodoro', preparazione:["
                "{nome:'pomodoro', quantita:400, trovato:true}, {nome:'basilico', quantita:null, trovato:true}]})); } }catch(e){}")


def test_componi_verso_la_chat_non_invia_e_porta_le_quantita(browser, server):
    ctx, pg, st = _contesto(browser, server, init_script=SEME_COMPONI)
    try:
        pg.goto(server + "/componi-nuovo")
        pg.wait_for_selector("#chat-handoff:not([hidden])")
        pg.wait_for_function("document.querySelectorAll('#lista .comp').length === 2")
        assert "?q=" not in (pg.get_attribute("#chat-handoff-link", "href") or "")
        pg.fill("#salva-nota", "provato al banco")
        pg.click("#chat-handoff-link")
        pg.wait_for_url(re.compile(r".*/chiedi-nuovo$"))
        pg.wait_for_selector("#domanda")
        pg.wait_for_timeout(900)
        assert st["chiedi"] == [], "la domanda è partita senza clic su «Chiedi»"
        domanda = pg.input_value("#domanda")
        assert "pomodoro 400 g/ml" in domanda and "basilico" in domanda
        assert "provato al banco" in domanda
    finally:
        ctx.close()


def test_componi_salva_senza_codice_e_porta_nel_menu(browser, server):
    ctx, pg, st = _contesto(browser, server, init_script=SEME_COMPONI)
    try:
        pg.goto(server + "/componi-nuovo")
        pg.wait_for_function("document.querySelectorAll('#lista .comp').length === 2")
        pg.wait_for_selector("#azioni:not([hidden])")
        pg.fill("#salva-titolo", "Sugo crudo di prova")
        pg.click("#btn-salva")
        pg.wait_for_selector("#salva-esito.esito-ok")
        esito = pg.text_content("#salva-esito")
        assert "Sugo crudo di prova" in esito
        assert "qr-" not in esito, "il codice interno del record è visibile: %r" % esito
        rid = list(st["salvati"])[0]
        assert pg.get_attribute("#porta-menu", "href") == "/menu-nuovo?ric=" + rid

        pg.click("#porta-menu")
        pg.wait_for_function("document.querySelectorAll('#voci li').length === 1")
        assert "Sugo crudo di prova" in pg.text_content("#voci")
        assert "ric=" not in pg.url                         # una volta sola: ricarica = niente doppione
    finally:
        ctx.close()
