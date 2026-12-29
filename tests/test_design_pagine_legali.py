"""Sprint frontend 20/12, PR 2 di 3 — pagine legali sul sistema di design delle pagine buone.

Prima:
- /privacy e /termini erano HTML senza stile (Georgia/Times, link blu, nessuna intestazione
  né piè di pagina); /trust, /cookie-policy e /come-funziona-ai avevano il vecchio stile
  «Matter Lab» (Georgia, carta crema #FAF6EE, un <h1>Matter Lab</h1> fisso e il titolo vero in h2);
- nessuna delle cinque aveva l'intestazione col logo né il piè di pagina legale comune (PR #802);
- il prodotto si chiamava «Matter», «Matter Lab» o «Matter Bench» a seconda della pagina.
Dopo: matter3.css + Schibsted/Hanken Grotesk, intestazione col logo, piè di pagina identico a
quello della PR #802, un solo h1 e sezioni in h2, indice se le sezioni sono almeno 5, colonna di
testo di circa 65-75 caratteri, nessuno scroll orizzontale a 400px, nome «Matter Bench».

Il TESTO giuridico non cambia: tests/dati/legali_prima.json è il testo visibile delle pagine su
master (58e3ac5), estratto prima della modifica. Il test lo confronta con il testo di <main>
applicando l'UNICA sostituzione permessa (nome del servizio -> «Matter Bench»).
Parte statica (sempre, anche in CI) + parte nel browser vero (Playwright, saltata senza Chromium)."""
import json
import os
import re
import threading
from html.parser import HTMLParser

import flask
import pytest

from js_funzioni import RADICE, leggi

PAGINE = ["privacy", "termini",
          "trust?lang=it", "trust?lang=en", "trust?lang=es",
          "cookie-policy?lang=it", "cookie-policy?lang=en", "cookie-policy?lang=es",
          "come-funziona-ai?lang=it", "come-funziona-ai?lang=en", "come-funziona-ai?lang=es"]

with open(os.path.join(RADICE, "tests", "dati", "legali_prima.json"), encoding="utf-8") as _f:
    PRIMA = json.load(_f)


def _app():
    from routes.legal import bp
    app = flask.Flask("legali_prova", root_path=RADICE, static_folder="static")
    app.register_blueprint(bp)
    return app


@pytest.fixture(scope="module")
def risposte():
    c = _app().test_client()
    return {p: c.get("/" + p) for p in PAGINE}


class _Main(HTMLParser):
    """Testo e link dentro <main>, indice escluso (l'indice ripete i titoli, non è testo nuovo)."""

    def __init__(self):
        super().__init__()
        self.testo, self.href, self.in_main, self.in_nav = [], [], False, 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "main":
            self.in_main = True
        if tag == "nav" and "indice" in (a.get("class") or ""):
            self.in_nav += 1
        if tag == "a" and self.in_main and not self.in_nav:
            self.href.append(a.get("href"))

    def handle_endtag(self, tag):
        if tag == "main":
            self.in_main = False
        if tag == "nav" and self.in_nav:
            self.in_nav -= 1

    def handle_data(self, d):
        if self.in_main and not self.in_nav:
            self.testo.append(d)


def _main(html):
    p = _Main()
    p.feed(html)
    return " ".join("".join(p.testo).split()), p.href


def _solo_nome_uniformato(testo):
    """L'unica modifica permessa al contenuto: il nome del servizio diventa «Matter Bench»."""
    testo = testo.replace("Matter Lab", "Matter Bench")
    return re.sub(r"\bMatter\b(?! Bench)", "Matter Bench", testo)


# ── contenuto invariato ────────────────────────────────────────────────────────

# Modifiche al testo decise dopo l'istantanea, una per una (testo di prima -> testo di dopo).
# 28/12, decisione del titolare: niente prezzo del piano Pro nei Termini finché non è attivabile
# (test dedicato: tests/test_termini_norme.py). L'istantanea resta il testo di PRIMA.
MODIFICHE_DECISE = {
    "termini": [
        ("Ultimo aggiornamento: luglio 2026", "Ultimo aggiornamento: dicembre 2026"),
        ("Il piano Pro è a pagamento (€19,99/mese) e include l'accesso completo al grafo, alla chat AI e "
         "al flavor network. L'abbonamento è rinnovabile mensilmente e cancellabile in qualsiasi momento.",
         "Il piano Pro è in arrivo e al momento non è attivabile. Il suo prezzo, i contenuti "
         "e le condizioni dell'abbonamento saranno comunicati prima dell'attivazione."),
    ],
}


def _con_modifiche_decise(pagina, testo):
    for prima, dopo in MODIFICHE_DECISE.get(pagina, []):
        assert testo.count(prima) == 1, (pagina, prima)
        testo = testo.replace(prima, dopo)
    return testo


@pytest.mark.parametrize("pagina", PAGINE)
def test_testo_giuridico_invariato(risposte, pagina):
    testo, _ = _main(risposte[pagina].get_data(as_text=True))
    atteso = _con_modifiche_decise(pagina, _solo_nome_uniformato(PRIMA[pagina]["testo"]))
    assert testo == atteso, pagina


@pytest.mark.parametrize("pagina", PAGINE)
def test_link_del_testo_invariati(risposte, pagina):
    _, href = _main(risposte[pagina].get_data(as_text=True))
    assert href == PRIMA[pagina]["href"], pagina


def test_istantanea_contiene_le_contraddizioni_da_decidere():
    """Le contraddizioni segnalate nella PR restano nel testo (le decide Michele/consulente)."""
    assert "Anthropic (USA) e Mistral (FR)" in PRIMA["privacy"]["testo"]
    assert "il soggetto che gestisce il servizio" in PRIMA["privacy"]["testo"]
    assert "P.IVA: in fase di registrazione" in PRIMA["trust?lang=it"]["testo"]
    assert "Whisper (OpenAI)" in PRIMA["trust?lang=it"]["testo"]


@pytest.mark.parametrize("pagina", PAGINE)
def test_nome_prodotto_uniformato(risposte, pagina):
    html = risposte[pagina].get_data(as_text=True)
    assert "Matter Lab" not in html
    testo, _ = _main(html)
    assert re.search(r"\bMatter\b(?! Bench)", testo) is None, pagina
    # l'indirizzo email (dominio matterlab.app) NON è il nome del servizio: resta com'era
    assert testo.count("matterlab.app") == PRIMA[pagina]["testo"].count("matterlab.app")


# ── sistema di design ──────────────────────────────────────────────────────────

def _piede_pr802():
    t = leggi("templates/esperimenti.html")
    i = t.index('<footer class="mt-footer-legale"')
    return t[i:t.index("</footer>", i) + len("</footer>")]


@pytest.mark.parametrize("pagina", PAGINE)
def test_stile_intestazione_e_piede_delle_pagine_buone(risposte, pagina):
    r = risposte[pagina]
    assert r.status_code == 200
    assert r.headers["Content-Type"] == "text/html; charset=utf-8"
    html = r.get_data(as_text=True)
    assert '<link rel="stylesheet" href="/static/matter3.css?v=5">' in html
    # font del sistema di design (Hanken/Schibsted Grotesk) serviti dal nostro server (criterio C6)
    assert '<link rel="stylesheet" href="/static/fonts/fonts.css">' in html
    assert "fonts.googleapis.com" not in html and "fonts.gstatic.com" not in html
    for vecchio in ("Georgia", "Times", "#FAF6EE", "font-family:sans-serif"):
        assert vecchio not in html, (pagina, vecchio)
    assert re.search(r'<header class="topbar">\s*<div class="topbar-in">\s*<a class="wm" href="/nuovo"'
                     r'[^>]*><span>Matter</span><span class="bench">Bench</span></a>', html), pagina
    assert html.count('<footer class="mt-footer-legale"') == 1
    assert _piede_pr802() in html, "piè di pagina diverso da quello della PR #802"
    assert html.index("</main>") < html.index("<footer")


@pytest.mark.parametrize("pagina", PAGINE)
def test_titoli_veri_e_indice(risposte, pagina):
    html = risposte[pagina].get_data(as_text=True)
    assert html.count("<h1") == 1, pagina
    assert "<h3" not in html, pagina
    ids = re.findall(r'<h2 id="([a-z0-9-]+)">', html)
    assert len(ids) == html.count("<h2"), pagina          # ogni sezione ha la sua ancora
    assert len(set(ids)) == len(ids)
    indice = re.search(r'<nav class="indice"[^>]*>(.*?)</nav>', html, re.S)
    if len(ids) >= 5:
        assert indice, pagina
        assert re.findall(r'href="#([a-z0-9-]+)"', indice.group(1)) == ids
        assert html.index('<nav class="indice"') < html.index("<h2")
    else:
        assert indice is None, pagina


def test_indice_dove_le_pagine_sono_lunghe(risposte):
    con = sorted(p for p in PAGINE if '<nav class="indice"' in risposte[p].get_data(as_text=True))
    assert con == ["privacy", "termini", "trust?lang=en", "trust?lang=es", "trust?lang=it"]


@pytest.mark.parametrize("pagina,lingua", [("trust?lang=en", "en"), ("trust?lang=es", "es"),
                                           ("cookie-policy?lang=it", "it"), ("privacy", "it")])
def test_attributo_lingua(risposte, pagina, lingua):
    assert '<html lang="%s">' % lingua in risposte[pagina].get_data(as_text=True)


def test_lingua_sconosciuta_non_viene_ripetuta():
    html = _app().test_client().get('/trust?lang="><script>x</script>').get_data(as_text=True)
    assert '<html lang="it">' in html and "<script>x" not in html


# ── nel browser vero ───────────────────────────────────────────────────────────

MISURA = """() => {
  const de = document.documentElement;
  const righe = [];
  for (const e of document.querySelectorAll('main p, main li')) {
    if (e.closest('nav')) continue;
    const per = {};
    const w = document.createTreeWalker(e, NodeFilter.SHOW_TEXT);
    let n;
    while ((n = w.nextNode())) for (let i = 0; i < n.length; i++) {
      const r = document.createRange(); r.setStart(n, i); r.setEnd(n, i + 1);
      const b = r.getBoundingClientRect(); if (!b.height) continue;
      const k = Math.round(b.top); per[k] = (per[k] || 0) + 1;
    }
    const v = Object.values(per); if (v.length > 1) righe.push(...v.slice(0, -1));
  }
  righe.sort((a, b) => a - b);
  return {scroll: de.scrollWidth > de.clientWidth, righe: righe.length,
          mediana: righe[Math.floor(righe.length / 2)] || 0, max: righe[righe.length - 1] || 0};
}"""


@pytest.fixture(scope="module")
def misure():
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
            for larg in (400, 1280):
                pg = b.new_page(viewport={"width": larg, "height": 900})
                pg.set_default_timeout(8000)
                # solo GET verso il server locale: niente rete esterna (i font cadono sul fallback)
                pg.route("**/*", lambda r: r.continue_() if r.request.method == "GET"
                         and r.request.url.startswith(base) else r.abort())
                for pag in PAGINE:
                    pg.goto(base + "/" + pag)
                    pg.evaluate("document.documentElement.setAttribute('data-theme','light')")
                    out[(pag, larg)] = pg.evaluate(MISURA)
                pg.close()
            b.close()
    finally:
        srv.shutdown()
    return out


def test_nessuno_scroll_orizzontale(misure):
    assert [k for k, m in misure.items() if m["scroll"]] == []


def test_righe_leggibili_su_schermo_largo(misure):
    """Colonna di testo di circa 65-75 caratteri (mediana delle righe piene, spazi compresi).
    Margine largo perché in CI i font Google non si scaricano e il fallback ha altra larghezza."""
    fuori = {k: m for k, m in misure.items() if k[1] == 1280 and m["righe"] and not 55 <= m["mediana"] <= 82}
    assert fuori == {}, fuori
