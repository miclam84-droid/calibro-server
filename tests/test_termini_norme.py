"""Decisioni del titolare del 28/12 (9 e 10).

(9) Termini di servizio: niente prezzo del piano Pro finché non è attivabile. Nessun prezzo nuovo:
    il testo dice che il piano Pro e il suo prezzo saranno comunicati prima dell'attivazione
    (coerente con «Matter Pro: in arrivo» della PR #870). I Termini esistono solo in italiano:
    /termini?lang=en e ?lang=es servono lo stesso testo, e anche lì il prezzo non deve esserci.
(10) La pagina pubblica /norme (HACCP) si apre dalla home, riga «Altri strumenti», con l'etichetta
    nella lingua dell'app e il parametro ?lang= giusto; il link è un bersaglio di tocco >= 44 px.

Parte statica (rotte Flask vere, sempre) + parte nel browser vero (Playwright 412x915, saltata
senza Chromium)."""
import re
import threading

import flask
import pytest

from js_funzioni import RADICE, leggi

LINGUE = ("it", "en", "es")
ETICHETTE = {"it": "Norme HACCP", "en": "Food safety rules", "es": "Normativa APPCC"}
RE_PREZZO = re.compile(r"19\s*[,.]\s*99|€\s*\d|\d\s*€|/\s*mese")


def _app():
    from routes.legal import bp
    from routes.home_nuova import bp_home_nuova
    from routes.norme import bp_norme
    app = flask.Flask("termini_norme_prova", root_path=RADICE, static_folder="static",
                      template_folder="templates")
    app.register_blueprint(bp)
    app.register_blueprint(bp_home_nuova)
    app.register_blueprint(bp_norme)
    return app


@pytest.fixture(scope="module")
def client():
    return _app().test_client()


# ── (9) Termini senza prezzo ───────────────────────────────────────────────────

@pytest.mark.parametrize("lang", LINGUE)
def test_termini_senza_prezzo_del_piano_pro(client, lang):
    r = client.get("/termini" + ("" if lang == "it" else "?lang=" + lang))
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert not RE_PREZZO.search(html), RE_PREZZO.search(html).group(0)
    # nessuna promessa su un abbonamento che non si può attivare
    assert "rinnovabile mensilmente" not in html and "cancellabile in qualsiasi momento" not in html


@pytest.mark.parametrize("lang", LINGUE)
def test_termini_dicono_che_il_pro_arriva_e_il_prezzo_sara_comunicato(client, lang):
    html = client.get("/termini?lang=" + lang).get_data(as_text=True)
    assert "Il piano Pro è in arrivo e al momento non è attivabile." in html
    assert "Il suo prezzo, i contenuti e le condizioni dell'abbonamento saranno comunicati prima " \
           "dell'attivazione." in html


def test_nessun_prezzo_nel_sorgente_dei_testi_legali():
    assert not re.search(r"19\s*[,.]\s*99", leggi("routes/legal.py"))


# ── (10) link a /norme dalla home ──────────────────────────────────────────────

def _nav_altri_strumenti(html):
    m = re.search(r'<nav class="h3p-sec"[^>]*>(.*?)</nav>', html, re.S)
    assert m, "riga «Altri strumenti» non trovata"
    return m.group(1)


def test_home_altri_strumenti_porta_alle_norme(client):
    r = client.get("/nuovo")
    assert r.status_code == 200
    nav = _nav_altri_strumenti(r.get_data(as_text=True))
    assert '<a href="/norme" id="h-norme" data-i18n="n_norme">Norme HACCP</a>' in nav


def test_etichette_del_link_in_tre_lingue():
    t = leggi("templates/home-nuova.html")
    assert ('n_norme: {it:"%(it)s", en:"%(en)s", es:"%(es)s"},' % ETICHETTE) in t


@pytest.mark.parametrize("lang", LINGUE)
def test_la_pagina_norme_risponde_nella_lingua(client, lang):
    r = client.get("/norme?lang=" + lang)
    assert r.status_code == 200
    assert '<html lang="%s"' % lang in r.get_data(as_text=True)


# ── nel browser vero (telefono 412x915) ────────────────────────────────────────

@pytest.fixture(scope="module")
def browser_esiti():
    sync_api = pytest.importorskip("playwright.sync_api")
    from werkzeug.serving import make_server
    srv = make_server("127.0.0.1", 0, _app(), threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % srv.server_port
    out = {}
    try:
        with sync_api.sync_playwright() as p:
            try:
                b = p.chromium.launch()
            except Exception as e:  # Chromium non installato
                pytest.skip("Chromium non disponibile: %s" % e)
            for lang in LINGUE:
                pg = b.new_page(viewport={"width": 412, "height": 915})
                pg.set_default_timeout(8000)
                # solo GET verso il server locale: niente rete esterna, niente chiamate API
                pg.route("**/*", lambda r: r.continue_() if r.request.method == "GET"
                         and r.request.url.startswith(base) and "/v1/" not in r.request.url
                         else r.abort())
                pg.goto(base + "/nuovo?lang=" + lang)
                a = pg.locator("#h-norme")
                box = a.bounding_box()
                e = {"testo": a.inner_text().strip(), "href": a.get_attribute("href"),
                     "altezza": box["height"], "larghezza": box["width"],
                     "scroll": pg.evaluate("document.documentElement.scrollWidth > "
                                           "document.documentElement.clientWidth")}
                with pg.expect_navigation():
                    a.click()
                resp = pg.request.get(pg.url)
                e["url"], e["stato"] = pg.url, resp.status
                e["lang_pagina"] = pg.evaluate("document.documentElement.lang")
                # cambio lingua dalla home: l'href segue la lingua nuova
                pg.goto(base + "/nuovo?lang=" + lang)
                pg.evaluate("window.cycleLang()")
                e["href_dopo_cambio"] = pg.locator("#h-norme").get_attribute("href")
                e["lang_dopo_cambio"] = pg.evaluate("window._lang")
                out[lang] = e
                pg.close()
            b.close()
    finally:
        srv.shutdown()
    return out


@pytest.mark.parametrize("lang", LINGUE)
def test_link_norme_nel_browser(browser_esiti, lang):
    e = browser_esiti[lang]
    assert e["testo"] == ETICHETTE[lang]
    assert e["href"] == "/norme?lang=" + lang
    assert e["url"].endswith("/norme?lang=" + lang) and e["stato"] == 200
    assert e["lang_pagina"] == lang
    assert e["href_dopo_cambio"] == "/norme?lang=" + e["lang_dopo_cambio"]


@pytest.mark.parametrize("lang", LINGUE)
def test_link_norme_bersaglio_di_tocco_e_niente_scroll(browser_esiti, lang):
    e = browser_esiti[lang]
    assert e["altezza"] >= 44 and e["larghezza"] >= 44, e
    assert e["scroll"] is False
