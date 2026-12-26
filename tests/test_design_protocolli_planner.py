"""Audit design 19/12, punto 3 (voto 3/10) — /protocolli-nuovo e /planner-nuovo.

Prima:
- tutte e due caricano static/matter.css (vecchio tema scuro, monospace, pulsanti squadrati);
  niente intestazione comune (logo Matter/Bench) né piè di pagina legale;
- /protocolli-nuovo dice «Tutte 596» e poi «200 protocolli» senza dire che sono solo i primi
  (l'API taglia a 200, in ordine alfabetico);
- mostra la nota interna «(è una BIRRA, classificata per errore in panificazione)» nella
  variabile critica di Altbier, e lo segna «Verificato · con fonte» grazie al riferimento
  interno «classificazione errata: spostare in 'birra'»; il riquadro Riferimenti esce vuoto
  (legge fonte/testo/titolo, ma il dato usa `source`);
- obiettivi a volte «Voglio ottenere…», a volte «ottenere…» minuscolo;
- /planner-nuovo: «Avanti · Regole» va in errore (`_t is not defined`), il planner si ferma al passo 1.
Dopo: matter3.css, intestazione e piè di pagina comuni, conteggio onesto, nota interna filtrata
in visualizzazione (regola stretta), maiuscola iniziale, planner completo fino all'analisi.
Parte statica (sempre, anche in CI) + parte nel browser vero (Playwright, saltata senza Chromium).
Nel browser: dati FINTI scritti qui, nessuna rete, POST mai inoltrate."""
import json
import re
import threading

import flask
import pytest

from js_funzioni import RADICE, leggi

PAGINE = ["protocolli-nuovo.html", "planner-nuovo.html"]


# ── statico ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("nome", PAGINE)
def test_niente_vecchio_tema(nome):
    t = leggi("templates/" + nome)
    assert "/static/matter.css" not in t, nome
    assert "/static/matter3.css" in t, nome
    assert "--pl-bg" not in t and "#0f1a14" not in t, nome          # variabili del tema scuro vecchio
    assert "monospace" not in t and "Plex Mono" not in t, nome


@pytest.mark.parametrize("nome", PAGINE)
def test_intestazione_e_pie_comuni(nome):
    t = leggi("templates/" + nome)
    assert '<header class="topbar">' in t
    assert '<a class="wm" href="/nuovo"' in t and '<span class="bench">Bench</span>' in t
    assert t.count('<footer class="mt-footer-legale"') == 1
    piede = t.split('<footer class="mt-footer-legale"')[1]
    for link in ('href="/privacy"', 'href="/cookie-policy"', 'href="/termini"', 'href="/trust"'):
        assert link in piede, (nome, link)


def test_planner_tutte_le_classi_pl_definite():
    """Ogni classe pl-* che matter-planner.js scrive deve avere uno stile nel template
    (prima arrivavano da matter.css)."""
    js = leggi("static/matter-planner.js")
    usate = set(re.findall(r"\b(pl-[a-z0-9-]+)\b", " ".join(re.findall(r'class="([^"]*)"', js))))
    usate.discard("pl-head3")         # modificatore senza stile proprio, anche in matter.css
    css = leggi("templates/planner-nuovo.html").split("<style>")[1].split("</style>")[0]
    mancanti = sorted(c for c in usate if "." + c not in css)
    assert mancanti == [], mancanti


def test_planner_fornisce_t():
    t = leggi("templates/planner-nuovo.html")
    assert "_t('ph_escludi')" in leggi("static/matter-planner.js")
    assert "window._t" in t and "ph_escludi" in t


def test_planner_linkato_solo_dalla_home():
    """Giro 23/12 (PR home-ingressi): il Planner ha il suo ingresso nella home, porta «Progetta».
    Prima nessuna pagina lo linkava; ora lo linka la home, e solo lei."""
    import glob
    import os
    linkato = [os.path.basename(p) for p in glob.glob(os.path.join(RADICE, "templates", "*.html"))
               if 'href="/planner-nuovo"' in open(p, encoding="utf-8").read()]
    assert linkato == ["home-nuova.html"], linkato


def test_regola_nota_interna_dichiarata_e_stretta():
    t = leggi("templates/protocolli-nuovo.html")
    m = re.search(r"var NOTA_INTERNA = /(.+)/i;", t)
    assert m, "regola non trovata"
    assert m.group(1) == r"classificat[aoie]\s+per\s+errore|classificazione\s+errata|spostare\s+in\s"


def test_route_non_toccano_le_query():
    """Solo template: le due route restano un render_template senza DB."""
    for f in ("routes/protocolli_nuovo.py", "routes/planner_nuovo.py"):
        s = leggi(f)
        assert "connessione" not in s and "cursor" not in s and "SELECT" not in s.upper().replace("SELECTION", "")


# ── nel browser vero ───────────────────────────────────────────────────────────

FINTI = {
    "per_disciplina": {"cucina": 3, "panificazione": 2},   # 5 in tutto, l'API ne restituisce meno
    "protocolli": [
        {"id": "f-altbier", "nome": "Birra finta", "disciplina": "panificazione",
         "cosa_voglio_ottenere": "Voglio ottenere una prova",
         "variabile_critica": "temperatura di prova (è una BIRRA, classificata per errore in panificazione)",
         "bersaglio": {"valore": "18", "unita": "°C"},
         "il_punto": {"evidence": [{"claim": "bersaglio", "source": "classificazione errata: spostare in 'birra'"}]},
         "verificato": True, "fenomeni": [{"nome": "fermentazione"}], "ingredienti": []},
        {"id": "f-minuscolo", "nome": "Pesce finto", "disciplina": "cucina",
         "cosa_voglio_ottenere": "ottenere un pesce cotto di prova",
         "variabile_critica": "temperatura al cuore", "bersaglio": {"valore": "52", "unita": "°C"},
         "il_punto": {"evidence": [{"claim": "bersaglio", "source": "Fonte di prova — pagina 3"}]},
         "verificato": True, "fenomeni": [], "ingredienti": []},
        {"id": "f-davalidare", "nome": "Stile finto", "disciplina": "cucina",
         "cosa_voglio_ottenere": "Voglio ottenere uno stile di prova",
         "variabile_critica": "temperatura di servizio", "bersaglio": {"valore": "8", "unita": "°C"},
         "il_punto": {"evidence": [{"claim": "bersaglio", "source": "spec standard di stile — da validare al banco"}]},
         "verificato": True, "fenomeni": [], "ingredienti": []},
        {"id": "f-lungo", "nome": "Nome lunghissimo " + "senzaspazi" * 12, "disciplina": "cucina",
         "cosa_voglio_ottenere": "preparare " + "x" * 300, "variabile_critica": "",
         "bersaglio": {}, "il_punto": {}, "verificato": None, "fenomeni": [], "ingredienti": []},
    ],
}


@pytest.fixture(scope="module")
def server():
    from werkzeug.serving import make_server
    from routes.planner_nuovo import bp_planner_nuovo
    from routes.protocolli_nuovo import bp_protocolli_nuovo
    app = flask.Flask("protocolli_prova", root_path=RADICE, template_folder="templates", static_folder="static")
    app.register_blueprint(bp_protocolli_nuovo)
    app.register_blueprint(bp_planner_nuovo)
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


def _pagina(browser, server, larghezza, post):
    ctx = browser.new_context(viewport={"width": larghezza, "height": 800}, locale="it-IT")
    pg = ctx.new_page()
    pg.set_default_timeout(8000)
    errori = []
    pg.on("pageerror", lambda e: errori.append(str(e)))

    def instrada(route):
        r = route.request
        u = r.url
        if r.method != "GET":
            post.append(u)
            return route.abort()                      # nessuna POST esce dal browser
        if not u.startswith(server):
            return route.abort()                      # niente rete esterna (font compresi)
        p = u[len(server):]
        if p.startswith("/v1/protocolli"):
            return route.fulfill(status=200, content_type="application/json", body=json.dumps(FINTI))
        m = re.match(r"/v1/protocollo/(.+)", p)
        if m:
            x = next((x for x in FINTI["protocolli"] if x["id"] == m.group(1)), {})
            return route.fulfill(status=200, content_type="application/json", body=json.dumps(x))
        return route.continue_()
    pg.route("**/*", instrada)
    return ctx, pg, errori


@pytest.mark.parametrize("larghezza", [400, 1280])
def test_protocolli_nel_browser(browser, server, larghezza):
    post = []
    ctx, pg, errori = _pagina(browser, server, larghezza, post)
    pg.goto(server + "/protocolli-nuovo")
    pg.wait_for_selector(".pcard")
    testo = pg.inner_text("body")
    assert not re.search(r"per errore|spostare in|classificazione errata", testo), testo
    assert "Voglio ottenere una prova" in testo
    assert "Ottenere un pesce cotto di prova" in testo and "ottenere un pesce" not in testo
    assert "Preparare " in testo
    # conteggio onesto: 3 caricati su 5 dichiarati
    assert pg.inner_text("#conta").startswith("Mostro 4 di 5 protocolli"), pg.inner_text("#conta")
    assert pg.inner_text(".chip.on").replace("\n", "").replace(" ", "") == "Tutte5"
    # niente scroll orizzontale della pagina (i filtri possono scorrere da soli)
    assert pg.evaluate("document.documentElement.scrollWidth") <= larghezza
    # badge: la nota interna NON vale come fonte; una fonte vera sì
    assert "Verificato · senza riferimento" in pg.inner_text('[data-id="f-altbier"]')
    assert "Verificato · con fonte" in pg.inner_text('[data-id="f-minuscolo"]')
    # scheda: niente nota interna, niente riquadro Riferimenti vuoto
    pg.click('[data-id="f-altbier"]')
    pg.wait_for_selector("#det.on .d-nome")
    det = pg.inner_text("#det")
    assert "temperatura di prova" in det and "per errore" not in det and "spostare" not in det
    assert pg.query_selector("#det .ev") is None          # unico riferimento = nota interna: nessun riquadro
    pg.evaluate("chiudiDet()")
    pg.click('[data-id="f-minuscolo"]')
    pg.wait_for_selector("#det.on .d-nome")
    det = pg.inner_text("#det")
    assert "Fonte: Fonte di prova — pagina 3" in det
    assert "Fonte di prova — pagina 3" in pg.inner_text("#det .ev")
    assert pg.evaluate("document.documentElement.scrollWidth") <= larghezza
    assert errori == [] and post == []
    ctx.close()


def test_regole_di_visualizzazione(browser, server):
    post = []
    ctx, pg, errori = _pagina(browser, server, 400, post)
    pg.goto(server + "/protocolli-nuovo")
    pg.wait_for_selector(".pcard")
    f = "window._protVista"
    casi = {
        "temperatura (è una BIRRA, classificata per errore in panificazione)": "temperatura",
        "temperatura (a 4 °C) di servizio": "temperatura (a 4 °C) di servizio",     # parentesi normali restano
        "classificazione errata: spostare in 'birra'": "",                         # fuori parentesi: campo nascosto
        "errore di cottura per eccesso": "errore di cottura per eccesso",           # «errore» da solo non basta
        "": "",
    }
    for dentro, atteso in casi.items():
        assert pg.evaluate("s => %s.senzaNoteInterne(s)" % f, dentro) == atteso, dentro
    assert pg.evaluate("%s.maiuscola('ottenere qualcosa')" % f) == "Ottenere qualcosa"
    assert pg.evaluate("%s.maiuscola('Voglio ottenere')" % f) == "Voglio ottenere"
    assert pg.evaluate("%s.maiuscola('  àncora')" % f) == "Àncora"
    assert errori == [] and post == []
    ctx.close()


def test_badge_verifica_e_riferimento(browser, server):
    """Revisore 22/12: «Verificato · con fonte» solo con verificato === true E un riferimento effettivo.
    Un riferimento «da validare» o solo generico resta «Riferimento presente · da validare»."""
    post = []
    ctx, pg, errori = _pagina(browser, server, 400, post)
    pg.goto(server + "/protocolli-nuovo")
    pg.wait_for_selector(".pcard")

    def badge(verificato, *fonti, bf=None):
        d = {"verificato": verificato, "il_punto": {"evidence": [{"source": f} for f in fonti]}}
        if bf is not None:
            d["bersaglio_fonte"] = bf
        return pg.evaluate("d => window._protVista.prov(d).txt", d)

    CON, RIF = "Verificato · con fonte", "Riferimento presente · da validare"
    SENZA, TODO = "Verificato · senza riferimento", "Da validare al banco"
    # i testi reali più frequenti nei 200 protocolli serviti oggi da /v1/protocolli
    assert badge(True, "spec standard di stile — da validare al banco") == RIF
    assert badge(True, "spec standard / sicurezza alimentare — da validare al banco") == RIF
    assert badge(True, "spec standard — da validare al banco") == RIF
    assert badge(True, "classico — spec standard") == RIF                  # solo etichette generiche
    assert badge(True, "IBA Official — spec standard") == CON
    assert badge(True, "IBA - International Bartenders Association") == CON
    assert badge(True, "ricetta classica (PDT/Difford's) — spec standard") == CON
    assert badge(True, "ThermoWorks — roast lamb (medium-rare 54–57°C)") == CON
    assert badge(True, "Jeffrey Morgenthaler (Punch/Difford's) — verificato") == CON
    # fonte presente ma protocollo NON segnato verificato: niente «Verificato»
    assert badge(None, "IBA Official — spec standard") == RIF
    assert badge(False, "Great British Chefs — how to cook rabbit (71°C)") == RIF
    # una fonte effettiva accanto a una da validare basta, se il protocollo è verificato
    assert badge(True, "spec standard — da validare al banco", "IBA Official — spec standard") == CON
    # la fonte del bersaglio conta come riferimento, con le stesse regole
    assert badge(True, bf="spec standard — da validare al banco") == RIF
    assert badge(True, bf="MasterClass — carciofi alla giudia") == CON
    # nota interna: non è un riferimento
    assert badge(True, "classificazione errata: spostare in 'birra'") == SENZA
    assert badge(True) == SENZA
    assert badge(False) == TODO and badge(None) == TODO
    assert badge("true", "IBA Official") == RIF                              # solo il booleano vero conta
    assert errori == [] and post == []
    ctx.close()


def test_riferimento_effettivo_deterministico(browser, server):
    """Revisore 22/12: la stessa funzione applicata più volte, in ordine alternato, agli stessi testi
    deve dare sempre lo stesso risultato (nessuno stato residuo nelle espressioni regolari)."""
    post = []
    ctx, pg, errori = _pagina(browser, server, 400, post)
    pg.goto(server + "/protocolli-nuovo")
    pg.wait_for_selector(".pcard")
    attesi = {
        "IBA Official — spec standard": True,
        "classico — spec standard": False,
        "spec standard di stile — da validare al banco": False,
        "ricetta classica (PDT/Difford's) — spec standard": True,
        "classico (Wikipedia) — verificato": True,
        "verificato": False,
        "Classico CLASSICO classica": False,
        "IBA - International Bartenders Association": True,
    }
    testi = list(attesi)
    sequenza = testi + testi[::-1] + [t for coppia in zip(testi, testi[::-1]) for t in coppia]
    sequenza = sequenza * 25                                                    # 800 chiamate
    risultati = pg.evaluate("ts => ts.map(t => window._protVista.riferimentoEffettivo(t))", sequenza)
    assert risultati == [attesi[t] for t in sequenza]
    # e lo stesso testo chiamato di seguito molte volte
    for t, a in attesi.items():
        assert pg.evaluate("t => Array.from({length: 50}, () => window._protVista.riferimentoEffettivo(t))", t) == [a] * 50
    # la RegExp con il flag g non è più condivisa tra le chiamate
    html = leggi("templates/protocolli-nuovo.html")
    assert "function etichetteGeneriche()" in html and "var GENERICO" not in html
    assert errori == [] and post == []
    ctx.close()


def test_scheda_riferimento_da_validare(browser, server):
    post = []
    ctx, pg, errori = _pagina(browser, server, 400, post)
    pg.goto(server + "/protocolli-nuovo")
    pg.wait_for_selector(".pcard")
    assert "Riferimento presente · da validare" in pg.inner_text('[data-id="f-davalidare"]')
    pg.click('[data-id="f-davalidare"]')
    pg.wait_for_selector("#det .nota-fondo")
    nota = pg.inner_text("#det .nota-fondo")
    assert "la verifica non è ancora avvenuta" in nota and "riferimento verificabile" not in nota
    assert "spec standard di stile — da validare al banco" in pg.inner_text("#det")   # il riferimento resta leggibile
    assert errori == [] and post == []
    ctx.close()


@pytest.mark.parametrize("larghezza", [400, 1280])
def test_planner_nel_browser(browser, server, larghezza):
    post = []
    ctx, pg, errori = _pagina(browser, server, larghezza, post)
    pg.goto(server + "/planner-nuovo")
    pg.wait_for_selector(".pl-avanti")
    assert pg.evaluate("[...document.styleSheets].some(s => (s.href||'').includes('/static/matter.css'))") is False
    pg.click(".pl-avanti")
    pg.wait_for_selector(".pl-progetta")                 # prima: _t is not defined, si fermava qui
    assert pg.get_attribute("#pl-escludi", "placeholder") == "es. arachidi, crostacei, maiale"
    assert pg.evaluate("document.documentElement.scrollWidth") <= larghezza
    pg.click(".pl-progetta")                             # la POST viene bloccata: stato d'errore leggibile
    pg.wait_for_selector(".vista-empty")
    assert post and all(u.endswith("/v1/planner/genera") for u in post)
    assert errori == []
    ctx.close()
