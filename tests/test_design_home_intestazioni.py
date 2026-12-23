"""Audit design 19/12 — home, etichetta di /laboratorio, intestazione e piè di pagina uguali.

Prima:
- la home (/nuovo) non porta a Impara, Scienza né Rete dei sapori (le etichette n_impara/d_impara
  e n_rete/d_rete esistono nel dizionario ma nessun link le usa);
- /laboratorio («Il laboratorio sensoriale») ha in testa l'etichetta «Analizza»;
- «BENCH» del logo è rame nelle pagine matter-v5 e NERO in quelle matter3 (impara, causa, menu…):
  matter3.css non definisce --ind-testo; nella Guida è un altro rame (#B5651D);
- il bottone lingua è a pillola o quadrato: lo stile usa var(--r-pill), che nelle pagine
  matter-v5 senza ridefinizione non esiste (landing, scienza, profilo), e la Guida ha 6px;
- otto pagine non hanno il piè di pagina legale.
Dopo: link nella home, etichetta giusta, stesso colore di BENCH, stessa pillola, stesso piè di pagina.
Parte statica (sempre, anche in CI) + parte nel browser vero (Playwright, saltata senza Chromium)."""
import os
import re
import threading

import flask
import pytest

from js_funzioni import RADICE, leggi

SENZA_PIE = ["esperimenti.html", "causa-nuovo.html", "foto-nuovo.html", "quaderno-nuovo.html",
             "banco-conversioni.html", "banco-profilo.html", "analizza.html"]   # laboratorio.html tolto 22/12: unificato in /lab


def _home():
    from routes.home_nuova import bp_home_nuova
    app = flask.Flask("home_prova", root_path=RADICE, template_folder="templates", static_folder="static")
    app.register_blueprint(bp_home_nuova)
    return app.test_client().get("/nuovo").get_data(as_text=True)


# ── home ────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("href,chiave", [("/impara", "n_impara"), ("/scienza", "n_scienza"),
                                         ("/scopri-nuovo", "n_rete")])
def test_home_porta_a_impara_scienza_rete(href, chiave):
    html = _home()
    assert re.search(r'<a class="c4" href="%s"><span class="c4-n" data-i18n="%s">' % (re.escape(href), chiave), html), href


def test_home_etichette_nelle_tre_lingue():
    html = _home()
    for k in ("n_scienza", "d_scienza", "n_impara", "d_impara", "n_rete", "d_rete", "grp_impara"):
        riga = re.search(r"^\s*%s:\s*\{(.*)\},?\s*$" % k, html, re.M)
        assert riga, k
        for lingua in ("it:", "en:", "es:"):
            assert lingua in riga.group(1), (k, lingua)
    # la sezione usa le descrizioni che esistevano gia'
    for k in ("d_impara", "d_scienza", "d_rete"):
        assert 'data-i18n="%s"' % k in html, k


# ── /laboratorio ───────────────────────────────────────────────────────────────

def test_laboratorio_etichetta_non_e_analizza():
    # 22/12: /laboratorio non è più una pagina, reindirizza alla pagina unica /lab/<ingrediente>,
    # che in testa dice «Laboratorio» (IT/EN/ES) e mai «Analizza».
    assert not os.path.exists(os.path.join(RADICE, "templates", "laboratorio.html"))
    t = leggi("templates/lab-esperimento.html")
    assert ">Analizza<" not in t
    assert '_L({it:"Laboratorio",en:"Lab",es:"Laboratorio"})' in t


# ── intestazione e piè di pagina (statico) ─────────────────────────────────────

def test_matter3_definisce_il_rame_del_logo():
    css = leggi("static/matter3.css")
    radice = css[css.index(":root{"):css.index("}", css.index(":root{"))]
    scuro = css[css.index(':root[data-theme="dark"]{'):]
    scuro = scuro[:scuro.index("}")]
    assert "--ind-testo:#985417" in radice      # stesso valore di matter-v5.css
    assert "--ind-testo:#E0A878" in scuro


def test_bottone_lingua_sempre_a_pillola():
    js = leggi("static/i18n-nuovo.js")
    assert "border-radius:var(--r-pill,999px)" in js
    assert "border-radius:var(--r-pill);" not in js
    assert "border-radius:6px" not in leggi("templates/help.html").split('id="lang-switch"')[1][:600]


def test_guida_stesso_rame():
    h = leggi("templates/help.html")
    assert "color:#B5651D" not in h


@pytest.mark.parametrize("nome", SENZA_PIE)
def test_pie_di_pagina_presente(nome):
    t = leggi("templates/" + nome)
    assert t.count('<footer class="mt-footer-legale"') == 1, nome
    for link in ('href="/privacy"', 'href="/cookie-policy"', 'href="/termini"', 'href="/trust"'):
        assert link in t.split('<footer class="mt-footer-legale"')[1], (nome, link)


# ── nel browser vero ───────────────────────────────────────────────────────────

PAGINE = ["landing.html", "home-nuova.html", "chat-nuovo.html", "esperimenti.html", "impara.html",
          "principi.html", "atlante-fenomeni.html", "lab-esperimento.html", "scopri-nuovo.html",
          "componi-nuovo.html", "menu-nuovo.html", "causa-nuovo.html", "foto-nuovo.html",
          "quaderno-nuovo.html", "account-nuovo.html", "help.html",  # (community-nuova.html tolta 22/12: Vetrina rimossa)
          "banco-calcolatori.html", "banco-cocktail-nuovo.html", "banco-panificazione-nuovo.html",
          "creativita-bar-nuovo.html", "banco-conversioni.html", "banco-profilo.html", "scienza.html",
          "biodiversita-nuovo.html", "analizza.html"]

MISURA = """(tema) => {
  document.documentElement.setAttribute('data-theme', tema);
  const b = document.querySelector('.m-wm .b, .wm .bench, .nav-logo .bench, .lmark b');
  const ls = document.getElementById('lang-switch');
  return {bench: b ? getComputedStyle(b).color : null,
          pillola: ls ? getComputedStyle(ls).borderTopLeftRadius : null,
          piede: !!document.querySelector('footer.mt-footer-legale')};
}"""


@pytest.fixture(scope="module")
def server():
    from werkzeug.serving import make_server
    app = flask.Flask("intestazioni_prova", root_path=RADICE, template_folder="templates", static_folder="static")

    @app.route("/t/<nome>")
    def t(nome):
        return flask.render_template(nome, ingrediente="pomodoro", iniziale="")
    srv = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield "http://127.0.0.1:%d" % srv.server_port
    srv.shutdown()


@pytest.fixture(scope="module")
def misure(server):
    sync_api = pytest.importorskip("playwright.sync_api")
    out = {}
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:  # Chromium non installato
            pytest.skip("Chromium non disponibile: %s" % e)
        ctx = b.new_context(viewport={"width": 400, "height": 800}, locale="it-IT")
        pg = ctx.new_page()
        pg.set_default_timeout(8000)

        def instrada(route):
            u = route.request.url
            if route.request.method != "GET":
                return route.abort()
            if u.startswith(server + "/t/") or u.startswith(server + "/static/"):
                return route.continue_()
            if u.startswith(server):
                return route.fulfill(status=404, content_type="application/json", body="{}")
            return route.abort()   # niente rete esterna
        pg.route("**/*", instrada)
        for nome in PAGINE:
            pg.goto(server + "/t/" + nome)
            pg.wait_for_timeout(150)
            out[nome] = {"chiaro": pg.evaluate(MISURA, "light"), "scuro": pg.evaluate(MISURA, "dark")}
        b.close()
    return out


def test_bench_stesso_colore_ovunque(misure):
    for tema, atteso in (("chiaro", "rgb(152, 84, 23)"), ("scuro", "rgb(224, 168, 120)")):
        diversi = {n: m[tema]["bench"] for n, m in misure.items() if m[tema]["bench"] != atteso}
        assert diversi == {}, (tema, diversi)


def test_bottone_lingua_pillola_ovunque(misure):
    diversi = {n: m["chiaro"]["pillola"] for n, m in misure.items() if m["chiaro"]["pillola"] != "999px"}
    assert diversi == {}, diversi


def test_pie_di_pagina_ovunque(misure):
    senza = [n for n, m in misure.items() if not m["chiaro"]["piede"]]
    assert senza == [], senza
