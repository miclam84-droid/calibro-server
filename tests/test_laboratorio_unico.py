"""Un solo Laboratorio dell'ingrediente (decisione di Michele, 22/12).

Prima:
- c'erano due pagine: la scheda /lab/<ingrediente> (porta «Ingrediente» della home) e il vecchio
  /laboratorio («Il laboratorio sensoriale»), un doppione senza ingressi;
- «Sostituisci» del vecchio Laboratorio e «Cosa gli somiglia» della scheda proponevano sostituti
  per molecole d'aroma in comune: uovo -> vongola, manzo; pomodoro -> tè, cognac, orata;
- nella scheda «Cosa gli somiglia» ripeteva la stessa lista delle «Affinità aromatiche»;
- le voci del Quaderno salvate da «Perché funziona» e «Confronta» non avevano un pulsante per
  riaprirle (vicolo cieco).
Dopo:
- /laboratorio e /laboratorio/<x> rimandano con 302 a /lab/<x> (o alla ricerca della home);
- /lab/<x> dice «Laboratorio» in testa e contiene «Confrontalo con un altro ingrediente»
  (profili di gusto affiancati + molecole d'aroma in comune), salvabile nel Quaderno;
- «Sostituisci» / «Cosa gli somiglia» e i «vicini per aroma» del twist non ci sono più;
- il Quaderno mostra il contenuto delle voci laboratorio_* e le riapre nella pagina unica;
- nessuna chiamata AI nelle GET di queste pagine.
Nessun Postgres, nessuna rete, nessuna AI: le API sono finte (intercettate nel browser)."""
import ast
import json
import os
import threading

import flask
import pytest

import db
from js_funzioni import RADICE, leggi

LAB = "templates/lab-esperimento.html"


# ── 1. redirect ───────────────────────────────────────────────────────────────

@pytest.fixture
def client_bp():
    from routes.pagina_laboratorio import bp_pag_lab
    app = flask.Flask("lab_unico_prova")
    app.register_blueprint(bp_pag_lab)
    return app.test_client()


@pytest.mark.parametrize("percorso,atteso", [
    ("/laboratorio", "/nuovo#p-ingr-h"),
    ("/laboratorio?ingrediente=uovo", "/lab/uovo"),
    ("/laboratorio?ing=burro", "/lab/burro"),
    ("/laboratorio?a=pomodoro&b=basilico", "/lab/pomodoro?con=basilico"),
    ("/laboratorio/pomodoro", "/lab/pomodoro"),
    ("/laboratorio/pomodoro/", "/lab/pomodoro"),
    ("/laboratorio/pomodoro/basilico", "/lab/pomodoro?con=basilico"),
    ("/laboratorio/pomodoro?con=basilico", "/lab/pomodoro?con=basilico"),
    ("/laboratorio/olio d'oliva", "/lab/olio%20d%27oliva"),
    ("/laboratorio/pomodoro/pomodoro", "/lab/pomodoro"),   # niente confronto con se stesso
])
def test_laboratorio_rimanda_alla_pagina_unica(client_bp, percorso, atteso):
    r = client_bp.get(percorso)
    assert r.status_code == 302, (percorso, r.status_code)
    assert r.headers["Location"] == atteso, (percorso, r.headers["Location"])


@pytest.mark.parametrize("percorso", ["/laboratorio?ingrediente=//sito-esterno.it",
                                      "/laboratorio?a=https://sito-esterno.it"])
def test_redirect_resta_nel_sito(client_bp, percorso):
    loc = client_bp.get(percorso).headers["Location"]
    assert loc.startswith("/lab/") and "//" not in loc, loc


@pytest.fixture
def db_vietato(monkeypatch):
    def _vietato(*a, **k):
        raise AssertionError("questa rotta non deve toccare il database")
    import psycopg2
    for nome in ("_get_conn", "_connetti_postgres", "carica_grafo"):
        if hasattr(db, nome):
            monkeypatch.setattr(db, nome, _vietato)
    monkeypatch.setattr(psycopg2, "connect", _vietato)


@pytest.fixture
def ai_contata(monkeypatch):
    """Ogni via verso un modello AI viene contata (e non parte)."""
    chiamate = []

    def _finta(nome):
        def f(*a, **k):
            chiamate.append(nome)
            raise AssertionError("chiamata AI in una GET: " + nome)
        return f
    import ai_gateway
    for nome in dir(ai_gateway):
        if nome.startswith(("route_", "_anthropic", "_openai", "_mistral", "_gemini", "compat_")):
            if callable(getattr(ai_gateway, nome)):
                monkeypatch.setattr(ai_gateway, nome, _finta(nome))
    import ai
    for nome in ("_haiku_raw", "_anthropic_raw", "_mistral_raw"):
        if hasattr(ai, nome):
            monkeypatch.setattr(ai, nome, _finta(nome))
    return chiamate


@pytest.fixture
def client_app(db_vietato, ai_contata):
    from app import app
    app.config["TESTING"] = True
    return app.test_client()


def test_redirect_nell_app_completa(client_app):
    r = client_app.get("/laboratorio/uovo")
    assert r.status_code == 302 and r.headers["Location"] == "/lab/uovo"
    r = client_app.get("/laboratorio")
    assert r.status_code == 302 and r.headers["Location"] == "/nuovo#p-ingr-h"


def test_get_senza_ai(client_app, ai_contata, monkeypatch):
    """Le GET della pagina unica e dei suoi dati non chiamano mai un modello.
    (Senza DATABASE_URL le API dati rispondono subito: qui si verifica il percorso del codice.)"""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    for percorso in ("/laboratorio", "/laboratorio/pomodoro", "/laboratorio/pomodoro/basilico",
                     "/lab/pomodoro", "/lab/pomodoro?con=basilico", "/lab/pomodoro?lang=en"):
        r = client_app.get(percorso)
        assert r.status_code in (200, 302), (percorso, r.status_code)
    for percorso in ("/v1/laboratorio/confronta/pomodoro/basilico",
                     "/v1/laboratorio/perche/pomodoro/basilico"):
        client_app.get(percorso)
    assert ai_contata == []


@pytest.mark.parametrize("modulo", ["routes/pagina_laboratorio.py", "routes/lab_esperimento.py",
                                    "routes/laboratorio_sensoriale.py"])
def test_rotte_del_laboratorio_non_importano_l_ai(modulo):
    albero = ast.parse(leggi(modulo))
    importati = set()
    for n in ast.walk(albero):
        if isinstance(n, ast.Import):
            importati.update(a.name.split(".")[0] for a in n.names)
        elif isinstance(n, ast.ImportFrom) and n.module:
            importati.add(n.module.split(".")[0])
    assert not importati & {"ai", "ai_gateway", "anthropic", "openai", "orchestratore"}, importati


# ── 2. pagina unica: cosa c'è e cosa non c'è più (statico) ─────────────────────

def test_vecchia_pagina_tolta():
    assert not os.path.exists(os.path.join(RADICE, "templates", "laboratorio.html"))


def test_sostituisci_non_entra_nella_pagina_unica():
    t = leggi(LAB)
    assert "/v1/laboratorio/sostituisci" not in t
    assert "Cosa gli somiglia" not in t and "caricaSostituti" not in t
    assert "vicini per aroma:" not in t          # i suggerimenti del twist
    assert ">Perché funziona<" not in t and '{it:"Perché funziona"' not in t   # titolo che presentava le molecole come causa


def test_confronta_e_trilingue():
    t = leggi(LAB)
    for s in ('h:      {it:"Confrontalo con un altro ingrediente",en:"Compare it with another ingredient",'
              'es:"Compáralo con otro ingrediente"}',
              '_L({it:"Laboratorio",en:"Lab",es:"Laboratorio"})'):
        assert s in t, s


# ── 3. nel browser vero, 412×915 ──────────────────────────────────────────────

sync_api = None
try:
    from playwright import sync_api  # noqa: F401
except Exception:  # pragma: no cover
    sync_api = None

PROT = {"id": "prot-1", "nome": "Passata di pomodoro", "ipotesi": "Voglio ottenere una passata densa",
        "bersaglio": {"valore": "8-10", "unita": "°Bx"},
        "fenomeni": [{"nome": "Concentrazione", "causalita": {"acceleranti": [{"fattore": "fuoco vivo"}]}}],
        "reagenti": [{"nome": "pomodoro", "quantita": 1000, "unita": "g"}]}
CONFRONTO = {"a": "pomodoro", "b": "basilico", "nodi": {"a": "ahn_tomato", "b": "ahn_basil"},
             "profilo_sensoriale": [], "assi_assenti": False,
             "composti": {"condivisi": 2, "condivisi_caratterizzanti": ["4 methyl 3 penten 2 one", "linalool"],
                          "solo_a": 148, "solo_a_caratterizzanti": ["2 isobutyl thiazole"],
                          "solo_b": 21, "solo_b_caratterizzanti": ["estragole"]},
             "nota": "Profili e composti dai dati reali del grafo."}
API = {
    "/v1/ingrediente/pomodoro": {"nome": "pomodoro", "categoria": "ortaggio",
                                 "categoria_cucina": {"slug": "ortaggi", "it": "Ortaggi",
                                                      "en": "Vegetables", "es": "Hortalizas"}},
    "/v1/composti/pomodoro": {"composti": [{"nome": "linalool", "aroma": "floreale"}], "nota": "Fonte: PubChem"},
    "/v1/profilo-gusto/pomodoro": {"nome": "pomodoro",
                                   "proprieta": {"dolce": 3.5, "acido": 6.0, "umami": 5.2},
                                   "proprieta_meta": {"dolce": {"fonte": "USDA FDC"}, "acido": {"stato": "stimato"},
                                                      "umami": {"fonte": "da glutammato FSANZ"}}},
    "/v1/profilo-gusto/basilico": {"nome": "basilico", "proprieta": {"amaro": 2.0, "dolce": 1.0},
                                   "proprieta_meta": {"amaro": {"stato": "stimato"}, "dolce": {"fonte": "USDA FDC"}}},
    "/v1/ingrediente/pomodoro/protocolli": {"esperimenti": [PROT], "n_esperimenti": 1},
    "/v1/protocollo/prot-1": PROT,
    "/v1/abbina-esteso/pomodoro": {"verificati": [{"ingrediente": "fragola", "robustezza": "debole",
                                                   "perche": "condivide composti"}],
                                   "esplorativi": [], "esplorativi_generabili": False},
    "/v1/laboratorio/confronta/pomodoro/basilico": CONFRONTO,
    "/v1/misure-sensoriali/pomodoro": {"misure": {}},
    "/v1/scala-sensoriale": {"scale": {}},
}


@pytest.fixture(scope="module")
def server():
    from werkzeug.serving import make_server
    from routes.lab_esperimento import bp_lab
    from routes.pagina_quaderno import bp_pag_quaderno
    app = flask.Flask("lab_unico_browser", root_path=RADICE, template_folder="templates", static_folder="static")
    app.register_blueprint(bp_lab)
    app.register_blueprint(bp_pag_quaderno)

    @app.route("/sw.js")
    def sw():   # il service worker vero sta in routes/pwa.py: qui basta che esista
        return flask.Response("", mimetype="application/javascript")
    srv = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield "http://127.0.0.1:%d" % srv.server_port
    srv.shutdown()


@pytest.fixture(scope="module")
def browser():
    if sync_api is None:
        pytest.skip("Playwright non disponibile")
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:  # Chromium non installato
            pytest.skip("Chromium non disponibile: %s" % e)
        yield b
        b.close()


def _pagina(browser, server, percorso, api=None, lingua=None):
    api = dict(API, **(api or {}))
    ctx = browser.new_context(viewport={"width": 412, "height": 915}, locale="it-IT", is_mobile=True, has_touch=True)
    if lingua:
        ctx.add_init_script("try{localStorage.setItem('matter_lang','%s')}catch(e){}" % lingua)
    pg = ctx.new_page()
    pg.set_default_timeout(8000)
    reg = {"richieste": [], "errori": [], "post": []}
    pg.on("pageerror", lambda e: reg["errori"].append(str(e)))
    pg.on("console", lambda m: reg["errori"].append(m.text)
          if m.type == "error" and not m.text.startswith("Failed to load resource") else None)

    def instrada(route):
        req = route.request
        url = req.url
        if not url.startswith(server):
            return route.abort()   # niente rete esterna (font ecc.)
        percorso_req = url[len(server):]
        if percorso_req.startswith(("/lab/", "/static/", "/quaderno")) and req.method == "GET" \
                and not percorso_req.startswith("/quaderno2"):
            return route.continue_()
        reg["richieste"].append((req.method, percorso_req))
        chiave = percorso_req.split("?")[0]
        if req.method == "POST" and chiave == "/v1/quaderno2/salva":
            reg["post"].append(json.loads(req.post_data or "{}"))
            return route.fulfill(status=200, content_type="application/json", body='{"ok":true,"id":"r1"}')
        corpo = api.get(chiave)
        if req.method != "GET" or corpo is None:
            return route.fulfill(status=404, content_type="application/json", body="{}")
        return route.fulfill(status=200, content_type="application/json", body=json.dumps(corpo))

    pg.route("**/*", instrada)
    pg.goto(server + percorso)
    return ctx, pg, reg


def _senza_scroll_laterale(pg):
    assert pg.evaluate("document.documentElement.scrollWidth") <= 412
    fuori = pg.evaluate("""Array.from(document.querySelectorAll('main *'))
        .filter(function(e){ var r=e.getBoundingClientRect(); return r.width>0 && r.right>412.5; })
        .map(function(e){ return e.tagName+'.'+e.className; })""")
    assert fuori == [], fuori


def test_pagina_unica_412_confronto_funziona(browser, server):
    ctx, pg, reg = _pagina(browser, server, "/lab/pomodoro")
    try:
        pg.wait_for_selector("#cf-b")
        testa = pg.inner_text(".lab-hero")
        # con la #829: «Laboratorio · <categoria di cucina pulita>», mai l'etichetta grezza
        assert "Laboratorio · Ortaggi" in testa and "ortaggio" not in testa
        corpo = pg.inner_text("main")
        assert "Cosa gli somiglia" not in corpo and "Chiedi a Matter del pomodoro" in corpo
        assert "Confrontalo con un altro ingrediente" in corpo
        # le sezioni che già funzionavano restano
        # titolo degli abbinamenti onesto dal 25/12 (abbinamenti-origine): non piu' «Con cosa si abbina»
        for s in ("Ingredienti con aromi in comune", "Cosa ci fai", "Passata di pomodoro", "Misura al banco"):
            assert s in corpo, s
        pg.fill("#cf-b", "basilico")
        pg.click("#cf-go")
        pg.wait_for_selector(".cf-card .cf-tab")
        card = pg.inner_text(".cf-card")
        assert "Pomodoro · Basilico".lower() in card.lower()
        # derivato = numero; stima = fascia in corsivo, mai un numero finto-preciso
        righe = pg.evaluate("""Array.from(document.querySelectorAll('.cf-tab tbody tr')).map(function(r){
            return Array.from(r.children).map(function(c){ return [c.textContent, c.className]; }); })""")
        per_asse = {r[0][0]: r for r in righe}
        assert per_asse["acido"][1] == ["medio", "est"]          # 6.0 stimato -> fascia
        assert per_asse["umami"][1] == ["5.2", ""]               # derivato -> numero
        assert per_asse["dolce"][1] == ["3.5", ""] and per_asse["dolce"][2] == ["1", ""]
        assert per_asse["amaro"][2] == ["basso", "est"] and per_asse["amaro"][1][0] == "—"
        assert list(per_asse)[0] == "acido"                      # ordinati dal valore più alto
        assert "2 in comune" in card and "148" in card and "21" in card
        assert "floreale" in card and "linalool" in card         # la nota che senti, poi la molecola
        assert "4 methyl 3 penten 2 one" in card
        _senza_scroll_laterale(pg)
        # solo letture GET, nessun endpoint dei sostituti, nessuna AI
        assert all(m == "GET" for m, _ in reg["richieste"]), reg["richieste"]
        assert not [p for _, p in reg["richieste"] if "sostituisci" in p or p.startswith("/chiedi")]
        # salva nel Quaderno: un solo POST, con la funzione del vecchio Laboratorio
        pg.click("#cf-salva")
        pg.wait_for_function("document.getElementById('cf-salva').textContent.indexOf('✓')>=0")
        assert len(reg["post"]) == 1
        rec = reg["post"][0]
        assert rec["funzione"] == "laboratorio_confronta" and rec["porta"] == "laboratorio"
        assert rec["stato_input"] == {"a": "pomodoro", "b": "basilico"}
        assert rec["stato_output"]["composti"]["condivisi"] == 2
        assert reg["errori"] == [], reg["errori"]
    finally:
        ctx.close()


def test_con_nell_indirizzo_apre_il_confronto(browser, server):
    ctx, pg, reg = _pagina(browser, server, "/lab/pomodoro?con=basilico")
    try:
        pg.wait_for_selector(".cf-card")
        assert pg.input_value("#cf-b") == "basilico"
        assert ("GET", "/v1/laboratorio/confronta/pomodoro/basilico") in reg["richieste"]
        assert reg["errori"] == [], reg["errori"]
    finally:
        ctx.close()


def test_ingrediente_senza_molecole_lo_dice(browser, server):
    nuovo = {"/v1/laboratorio/confronta/pomodoro/basilico": {"a": "pomodoro", "b": "basilico",
                                                             "non_riconosciuto": ["basilico"]}}
    ctx, pg, reg = _pagina(browser, server, "/lab/pomodoro?con=basilico", api=nuovo)
    try:
        pg.wait_for_selector(".cf-card")
        assert "non ha ancora un profilo di molecole d'aroma" in pg.inner_text(".cf-card")
    finally:
        ctx.close()


def test_pagina_unica_in_inglese(browser, server):
    ctx, pg, reg = _pagina(browser, server, "/lab/pomodoro?con=basilico", lingua="en")
    try:
        pg.wait_for_selector(".cf-card")
        assert "Lab" in pg.inner_text(".lab-hero")
        corpo = pg.inner_text("main")
        assert "Compare it with another ingredient" in corpo and "Aroma molecules" in corpo
        _senza_scroll_laterale(pg)
        assert reg["errori"] == [], reg["errori"]
    finally:
        ctx.close()


# ── 4. Quaderno: le voci del vecchio Laboratorio si aprono e si riaprono ───────

VOCI = {
    "perche": {"id": "perche", "funzione": "laboratorio_perche", "porta": "laboratorio", "tipo": "calcolo",
               "titolo": "Perché: Pomodoro · Basilico", "stato_input": {"a": "pomodoro", "b": "basilico"},
               "stato_output": {"condividono": True, "composti_condivisi": 2, "robustezza": "Media",
                                "composti_caratterizzanti": ["4 methyl 3 penten 2 one"],
                                "perche": "condividono 2 composti aromatici reali"}},
    "confronta": {"id": "confronta", "funzione": "laboratorio_confronta", "porta": "laboratorio", "tipo": "calcolo",
                  "titolo": "Confronto: Fragola · Basilico", "stato_input": {"a": "fragola", "b": "basilico"},
                  "stato_output": {"a": "fragola", "b": "basilico",
                                   "profilo_sensoriale": [{"asse": "dolce", "a": 6, "b": 1, "delta": 5}],
                                   "composti": {"condivisi": 9, "condivisi_caratterizzanti": ["linalool"],
                                                "solo_a": 80, "solo_b": 14}}},
    "sostituisci": {"id": "sostituisci", "funzione": "laboratorio_sostituisci", "porta": "laboratorio",
                    "tipo": "calcolo", "titolo": "Sostituti di Uovo", "stato_input": {"ingrediente": "uovo"},
                    "stato_output": {"ingrediente": "uovo", "conteggio": 2,
                                     "sostituti": [{"ingrediente": "vongola"}, {"ingrediente": "manzo arrosto"}]}},
}


@pytest.mark.parametrize("voce,testi,link", [
    ("perche", ["Molecole in comune", "pomodoro · basilico", "4 methyl 3 penten 2 one"], "/lab/pomodoro?con=basilico"),
    ("confronta", ["Confronto", "fragola · basilico", "9", "linalool", "dolce 6 / 1"], "/lab/fragola?con=basilico"),
    ("sostituisci", ["Vicini per aroma", "vongola, manzo arrosto", "non fanno lo stesso lavoro in ricetta"], "/lab/uovo"),
])
def test_quaderno_apre_le_voci_del_vecchio_laboratorio(browser, server, voce, testi, link):
    api = {"/v1/quaderno2/lista": {"record": [dict(VOCI[voce], creato_at="2026-12-20T10:00:00")]},
           "/v1/quaderno2/" + voce: {"trovato": True, "record": VOCI[voce]}}
    ctx, pg, reg = _pagina(browser, server, "/quaderno", api=api)
    try:
        pg.click(".qd-item")
        pg.wait_for_selector("#qd-riapri-lab")
        dett = pg.inner_text("#dettaglio")
        for s in testi:
            assert s.lower() in dett.lower(), (s, dett)
        assert "si riapre nella funzione che l" not in dett          # niente vicolo cieco
        assert pg.get_attribute("#qd-riapri-lab", "href") == link
        _senza_scroll_laterale(pg)
        assert reg["errori"] == [], reg["errori"]
    finally:
        ctx.close()
