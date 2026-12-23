"""Criterio di lancio C6 (blocco E): nessuna richiesta a domini esterni prima del consenso.
Questa parte riguarda SOLO i font.

Prima: le pagine caricavano Google Fonts (fonts.googleapis.com per il CSS, fonts.gstatic.com
per i file). Il browser del visitatore contattava Google (indirizzo IP, pagina di provenienza)
appena apriva la pagina, prima di qualsiasi consenso.
Dopo: gli stessi font (stesse famiglie, stessi pesi, stessi fallback) sono serviti dal nostro
server da static/fonts/ (file woff2 da @fontsource, licenza SIL OFL 1.1).

Parte statica (sempre, anche in CI) + parte nel browser vero (Playwright, saltata senza
Chromium). Nel browser ogni richiesta che non va al server locale viene bloccata e registrata."""
import glob
import os
import re
import threading

import flask
import pytest

from js_funzioni import RADICE, leggi

DOMINI_FONT_ESTERNI = ("fonts.googleapis.com", "fonts.gstatic.com")


def _file_serviti():
    """Tutto quello che può finire nel browser: template, file statici di testo e il codice
    Python che genera HTML (routes/*.py e i moduli alla radice). I test sono esclusi."""
    modelli = ["templates/**/*.html", "static/**/*.html", "static/**/*.css", "static/**/*.js",
               "static/**/*.json", "routes/**/*.py", "*.py"]
    visti = set()
    for m in modelli:
        for p in glob.glob(os.path.join(RADICE, m), recursive=True):
            if os.path.isfile(p):
                visti.add(os.path.relpath(p, RADICE))
    return sorted(visti)


# ── (a) statico: nessun riferimento a Google Fonts ─────────────────────────────

def test_nessun_riferimento_a_google_fonts():
    trovati = []
    for rel in _file_serviti():
        with open(os.path.join(RADICE, rel), encoding="utf-8", errors="ignore") as f:
            for n, riga in enumerate(f, 1):
                if any(d in riga for d in DOMINI_FONT_ESTERNI):
                    trovati.append("%s:%d" % (rel, n))
    assert trovati == [], "Google Fonts ancora caricato da: " + ", ".join(trovati)


def _url_font_nei_css():
    """(file css, url relativo, percorso risolto) per ogni url(...) dei CSS dei font."""
    out = []
    css = glob.glob(os.path.join(RADICE, "static/fonts/**/*.css"), recursive=True)
    css += [os.path.join(RADICE, "static", n) for n in ("matter.css", "matter-ds-reset.css")]
    for p in css:
        testo = open(p, encoding="utf-8").read()
        for u in re.findall(r"url\(['\"]?([^'\")]+\.woff2)['\"]?\)", testo):
            if u.startswith("/static/"):
                risolto = os.path.join(RADICE, u.lstrip("/"))
            else:
                risolto = os.path.normpath(os.path.join(os.path.dirname(p), u))
            out.append((os.path.relpath(p, RADICE), u, risolto))
    return out


def test_ogni_url_dei_font_esiste():
    voci = _url_font_nei_css()
    assert len(voci) > 20, voci
    mancanti = ["%s -> %s" % (c, u) for c, u, r in voci if not os.path.isfile(r)]
    assert mancanti == [], mancanti


def _url_di_font_face():
    """(file, url, percorso risolto o None) per ogni url() dentro una @font-face di qualunque
    CSS in static/ e dei template (stili in linea). Gli url relativi si risolvono rispetto al
    CSS che li contiene, come fa il browser; quelli /static/... rispetto alla radice."""
    out = []
    sorgenti = glob.glob(os.path.join(RADICE, "static/**/*.css"), recursive=True)
    sorgenti += glob.glob(os.path.join(RADICE, "templates/**/*.html"), recursive=True)
    for p in sorgenti:
        testo = open(p, encoding="utf-8", errors="ignore").read()
        for blocco in re.findall(r"@font-face\s*\{([^}]*)\}", testo):
            for u in re.findall(r"url\(\s*['\"]?([^'\")]+?)['\"]?\s*\)", blocco):
                if u.startswith("data:") or re.match(r"^(https?:)?//", u):
                    continue                                   # esterni: li guarda l'altro test
                u = u.split("?")[0].split("#")[0]
                if u.startswith("/static/"):
                    risolto = os.path.join(RADICE, u.lstrip("/"))
                elif p.endswith(".css") and not u.startswith("/"):
                    risolto = os.path.normpath(os.path.join(os.path.dirname(p), u))
                else:
                    risolto = None                             # relativo in un template: ambiguo
                out.append((os.path.relpath(p, RADICE), u, risolto))
    return out


def test_ogni_url_di_font_face_punta_a_un_file_esistente():
    """Tutte le @font-face del progetto (CSS in static/ e template), non solo i woff2 dei CSS
    dei font: anche i .ttf di matter.css e gli stili in linea di templates/index2.html."""
    voci = _url_di_font_face()
    assert len(voci) >= 120, len(voci)
    sbagliati = ["%s -> %s" % (f, u) for f, u, r in voci if r is None or not os.path.isfile(r)]
    assert sbagliati == [], sbagliati


def test_leggimi_elenca_ogni_file_di_font():
    """static/fonts/LEGGIMI.md documenta ogni file di font (chi lo carica, peso, licenza,
    residui): un file nuovo senza riga nel LEGGIMI fa fallire il test."""
    leggimi = leggi("static/fonts/LEGGIMI.md")
    righe = re.findall(r"`([^`]+\.(?:woff2|ttf))`", leggimi)
    coperti = set()
    for r in righe:
        for variante in (r.replace("[-ext]", ""), r.replace("[-ext]", "-ext")):
            m = re.search(r"\{([\d,]+)\}", variante)
            for peso in (m.group(1).split(",") if m else [None]):
                coperti.add(variante.replace(m.group(0), peso) if m else variante)
    file_font = sorted(os.path.relpath(p, os.path.join(RADICE, "static/fonts"))
                       for p in glob.glob(os.path.join(RADICE, "static/fonts/**/*"), recursive=True)
                       if p.endswith((".woff2", ".ttf", ".otf", ".woff")))
    mancanti = [f for f in file_font if f not in coperti]
    assert mancanti == [], mancanti


def test_font_display_swap_ovunque():
    for c in glob.glob(os.path.join(RADICE, "static/fonts/**/*.css"), recursive=True):
        testo = open(c, encoding="utf-8").read()
        assert testo.count("@font-face") == testo.count("font-display:swap"), c


def test_licenza_ofl_in_ogni_cartella():
    cartelle = [d for d in glob.glob(os.path.join(RADICE, "static/fonts/*")) if os.path.isdir(d)
                and glob.glob(os.path.join(d, "*.woff2"))]
    assert len(cartelle) >= 11, cartelle
    for d in cartelle:
        lic = os.path.join(d, "OFL.txt")
        assert os.path.isfile(lic), d
        assert "SIL OPEN FONT LICENSE Version 1.1" in open(lic, encoding="utf-8").read(), d


def test_solo_sottoinsiemi_latin_e_pesi_misurati():
    """Solo latin e latin-ext; il peso dei file è sotto controllo (prima un solo TTF era 335 KB)."""
    tutti = glob.glob(os.path.join(RADICE, "static/fonts/*/*.woff2"))
    for p in tutti:
        nome = os.path.basename(p)
        assert "-latin-" in nome or "-latin-ext-" in nome, nome
        assert os.path.getsize(p) < 90 * 1024, (nome, os.path.getsize(p))
    # le due famiglie del sistema di design (quasi tutte le pagine): sottoinsieme latin
    base = sum(os.path.getsize(os.path.join(RADICE, "static/fonts", f)) for f in (
        "hanken-grotesk/hanken-grotesk-latin-wght-normal.woff2",
        "schibsted-grotesk/schibsted-grotesk-latin-wght-normal.woff2"))
    assert base < 100 * 1024, base


def test_famiglie_e_pesi_di_fonts_css():
    """fonts.css dichiara gli stessi pesi che prima si chiedevano a Google (unione di tutte
    le pagine): Hanken Grotesk 400-700, Schibsted Grotesk 500-800."""
    testo = leggi("static/fonts/fonts.css")
    facce = re.findall(r"font-family:'([^']+)';font-style:(\w+);font-weight:(\d+)", testo)
    hanken = sorted({int(w) for f, s, w in facce if f == "Hanken Grotesk" and s == "normal"})
    schib = sorted({int(w) for f, s, w in facce if f == "Schibsted Grotesk" and s == "normal"})
    assert hanken == [400, 500, 600, 700]
    assert schib == [500, 600, 700, 800]


def test_pagine_con_link_locale():
    """Le pagine che prima linkavano Google ora linkano fonts.css (o lo importano dal CSS)."""
    assert '@import url("fonts/fonts.css")' in leggi("static/matter-v5.css")
    # laboratorio.html non c'è più: unificato in /lab con la #830 (decisione di Michele 22/12)
    for nome in ("account-nuovo.html", "impara.html", "help.html", "tassonomia.html"):
        assert '<link rel="stylesheet" href="/static/fonts/fonts.css">' in leggi("templates/" + nome), nome
    for mod in ("routes/legal.py", "routes/protocollo.py", "routes/scheda_gusto.py"):
        assert "/static/fonts/fonts.css" in leggi(mod), mod


def test_carta_menu_usa_font_locali():
    from routes import menu_grafica as mg
    dati = {"titolo": "Prova", "sezioni": [("Antipasti", [{"nome": "Bruschetta", "prezzo": "5"}])]}
    for t in mg.TEMPLATES:
        html = mg.render_carta(t["id"], dati)
        assert not any(d in html for d in DOMINI_FONT_ESTERNI), t["id"]
        for u in re.findall(r'href="(/static/fonts/[^"]+)"', html):
            assert os.path.isfile(os.path.join(RADICE, u.lstrip("/"))), u
        assert "/static/fonts/carta/" in html, t["id"]
    for fid in mg._FONT_PRESETS:
        html = mg.render_carta("essenziale", dict(dati, font=fid))
        assert "/static/fonts/carta/" in html and "googleapis" not in html, fid


def test_service_worker_non_mette_in_cache_domini_esterni():
    sw = leggi("static/sw.js")
    assert "googleapis" not in sw and "gstatic" not in sw


# ── (b) nel browser vero: nessuna richiesta esterna per i font ─────────────────

@pytest.fixture(scope="module")
def server():
    from werkzeug.serving import make_server
    from routes.legal import bp as legal_bp
    from routes.menu_grafica import render_carta
    from routes.pwa import bp as pwa_bp
    app = flask.Flask("font_locali_prova", root_path=RADICE, template_folder="templates",
                      static_folder="static")
    app.register_blueprint(pwa_bp)
    app.register_blueprint(legal_bp)

    @app.route("/_prova/carta/<tmpl>")
    def _carta(tmpl):
        dati = {"titolo": "Carta di prova", "locale": "Prova",
                "sezioni": [("Antipasti", [{"nome": "Bruschetta al pomodoro", "prezzo": "5",
                                            "descrizione": "Pane, pomodoro, basilico"}])]}
        return render_carta(tmpl, dati)

    srv = make_server("127.0.0.1", 0, app, threaded=True)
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


# pagina -> famiglie che devono risultare caricate da document.fonts
PAGINE = [
    ("/", {"Hanken Grotesk", "Schibsted Grotesk"}),
    ("/scienza", {"Hanken Grotesk", "Schibsted Grotesk"}),
    ("/privacy", {"Hanken Grotesk", "Schibsted Grotesk"}),
    ("/help", {"Hanken Grotesk", "Schibsted Grotesk"}),
    ("/_prova/carta/essenziale", {"Space Grotesk", "Inter"}),
    ("/_prova/carta/osteria", {"Fraunces"}),
    ("/_prova/carta/griglia", {"Archivo", "Space Mono"}),
]


@pytest.mark.parametrize("percorso,famiglie", PAGINE)
def test_font_dal_nostro_server(browser, server, percorso, famiglie):
    ctx = browser.new_context(viewport={"width": 1280, "height": 800}, locale="it-IT")
    pg = ctx.new_page()
    pg.set_default_timeout(10000)
    esterne, font_locali = [], []

    def instrada(route):
        r = route.request
        if not r.url.startswith(server):
            esterne.append((r.resource_type, r.url))
            return route.abort()                      # niente rete esterna
        if r.url.startswith(server + "/v1/"):
            return route.fulfill(status=200, content_type="application/json", body="{}")
        return route.continue_()

    pg.route("**/*", instrada)
    pg.on("response", lambda resp: font_locali.append((resp.status, resp.url))
          if resp.request.resource_type == "font" else None)
    pg.goto(server + percorso, wait_until="load")
    caricate = pg.evaluate("""async () => {
        await document.fonts.ready;
        return [...document.fonts].filter(f => f.status === 'loaded')
                                  .map(f => f.family.replace(/["']/g, ''));
    }""")
    ctx.close()
    # nessuna richiesta esterna per i font (né CSS di Google né file)
    font_esterni = [u for t, u in esterne
                    if t in ("font", "stylesheet") or any(d in u for d in DOMINI_FONT_ESTERNI)]
    assert font_esterni == [], font_esterni
    # i file dei font arrivano dal server locale, tutti con 200
    assert font_locali, "nessun font richiesto"
    assert all(s == 200 and u.startswith(server + "/static/fonts/") for s, u in font_locali), font_locali
    mancano = famiglie - set(caricate)
    assert not mancano, (percorso, mancano, caricate)
