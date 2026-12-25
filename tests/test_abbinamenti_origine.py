"""Abbinamenti: origine di ogni relazione (attivita' separate indicate dal revisore, 25/12).

Principio: l'interfaccia distingue sempre dato da fonte, dato ereditato, relazione stimata
dall'AI, informazione non disponibile. Nessun cambio di punteggio ne' di dati.
1. Contrasti: l'origine si legge da e.data->>'fonte' (stima_AI = AI; «dataset Matter Lab
   (vettori estesi)» = elenco scritto a mano); altrimenti «origine non registrata».
2. Il perche' scritto a mano (oggi scartato) arriva alla pagina; quello dell'AI no.
3. Ahn et al. si cita solo se si mostrano legami molecolari, non su una rete di soli contrasti.
4. Legenda della Rete: la tradizione non e' piu' «abbinamento documentato» per tutti.
5. Lab: il titolo non promette «Con cosa si abbina» su una lista di ingredienti simili.
Playwright 412x915 su /scopri-nuovo e /lab/pomodoro: template veri, API finte."""
import contextlib
import json
import threading

import flask
import pytest

import db
import routes.criteri as criteri
from js_funzioni import RADICE, leggi

SCOPRI = leggi("templates/scopri-nuovo.html")
LAB = leggi("templates/lab-esperimento.html")
MANO = "L'acidità taglia la patina dei grassi saturi e resetta il palato."
TESTO_AI = "TESTO-GENERATO-DALL-AI"
ARCO_MANO = {"tipo": "grasso_taglia_acido", "fonte": "dataset Matter Lab (vettori estesi)", "perche": MANO}
ARCO_AI = {"tipo": "acido", "perche": TESTO_AI, "fonte": "stima_AI", "stato": "stimato_AI"}


# ---------- 1-2) origine e perche' dei contrasti ----------

@pytest.mark.parametrize("dati, atteso", [
    (ARCO_AI, "stima_ai"),
    ({"stato": "stimato_AI"}, "stima_ai"),
    (ARCO_MANO, "a_mano"),
    ({"fonte": "qualcos'altro"}, "non_registrata"),
    ({}, "non_registrata"),
    (None, "non_registrata"),
])
def test_origine_arco_contrasto(dati, atteso):
    assert criteri._origine_arco_contrasto(dati) == atteso


class _Cur:
    def __init__(self, righe):
        self.righe, self.sql, self.params = righe, None, None

    def execute(self, sql, params=()):
        self.sql, self.params = sql, params

    def fetchall(self):
        return self.righe


def test_contrasto_legge_l_arco_e_porta_il_perche_a_mano():
    cur = _Cur([
        ("aceto", [ARCO_MANO]),
        ("limone", [ARCO_AI]),
        ("sale", [ARCO_AI, ARCO_MANO]),               # due archi (A->B e B->A) di origine diversa
        ("zucchero", [json.dumps(ARCO_MANO)]),          # data salvato come testo JSON
        ("miele", [{}]),
    ])
    out = {r["ingrediente"]: r for r in criteri._contrasto(cur, "ing-x")}
    assert list(out) == ["aceto", "limone", "sale", "zucchero", "miele"]
    assert out["aceto"]["evidenza"] == {"tipo": "qualitativo", "origine": "a_mano", "origini": ["a_mano"],
                                        "perche_a_mano": MANO}
    assert out["aceto"]["perche"].endswith(MANO)
    assert out["limone"]["evidenza"]["origine"] == "stima_ai"
    assert "perche_a_mano" not in out["limone"]["evidenza"]
    assert TESTO_AI not in json.dumps(out, ensure_ascii=False)     # il testo dell'AI non esce mai
    assert out["sale"]["evidenza"]["origini"] == ["a_mano", "stima_ai"]
    assert out["zucchero"]["evidenza"]["perche_a_mano"] == MANO
    assert out["miele"]["evidenza"]["origine"] == "non_registrata"
    for r in out.values():
        assert "documentat" not in r["perche"] and "curat" not in r["perche"]


def test_contrasto_stessi_partner_di_prima():
    """Una riga per nome (GROUP BY = il DISTINCT di prima), ordine esplicito, stesso limite."""
    cur = _Cur([])
    criteri._contrasto(cur, "ing-x", limit=6)
    sql = " ".join(cur.sql.split())
    assert "SELECT n.name, json_agg(e.data)" in sql
    assert "GROUP BY n.name ORDER BY n.name LIMIT %s" in sql
    assert cur.params == ("ing-x",) * 4 + (6,)


@pytest.mark.parametrize("dati, origine", [
    ({"piatto": "cacio e pepe", "da_ricette": 3}, "fonte"),
    ({"piatto": "x", "fonte": "ai_validato", "da_ricette": 5}, "stima_ai"),
    ({"da_ricette": 9, "verificato": False}, "stima_ai"),
    ({"piatto": "boh", "tradizione": "italiana", "confidenza": "alta"}, "non_registrata"),
    (None, "non_registrata"),
])
def test_origine_tradizione(dati, origine):
    assert criteri._classifica_tradizione(dati)["evidenza"]["origine"] == origine


@pytest.mark.parametrize("info, base_ai, atteso", [
    ({"stato": "da_fonte", "fonte": "doi:10.1/x"}, False, "fonte"),
    ({"stato": "da_fonte"}, False, "non_registrata"),        # «da fonte» senza la fonte: non lo si dice
    ({"stato": "derivato", "fonte": "doi"}, False, "ereditato"),
    ({"stato": "stimato"}, False, "stimato"),
    ({}, True, "stima_ai"),
    ({}, False, "non_registrata"),
])
def test_origine_composto(info, base_ai, atteso):
    assert criteri._origine_composto(info, base_ai) == atteso


# ---------- 3) citazione di Ahn ----------

@pytest.fixture
def criteri_finti(monkeypatch):
    class _C:
        def execute(self, sql, params=()):
            self.sql = sql

        def fetchone(self):
            return (1,)

        def fetchall(self):
            return []

        def close(self):
            pass

    class _Conn:
        def cursor(self):
            return _C()

    @contextlib.contextmanager
    def conn():
        yield _Conn()

    monkeypatch.setattr(criteri, "DATABASE_URL", "postgres://finto")
    monkeypatch.setattr(criteri, "connessione", conn)
    monkeypatch.setattr(criteri, "_risolvi_nodo", lambda cur, x: ("ing-x", x))
    monkeypatch.setattr(criteri, "_struttura_gusto", lambda *a, **k: [])
    monkeypatch.setattr(criteri, "_tradizione", lambda *a, **k: [])
    monkeypatch.setattr(criteri, "_contrasto", lambda *a, **k: [
        {"ingrediente": "aceto", "criterio": "contrasto", "evidenza": {"tipo": "qualitativo", "origine": "a_mano"}}])
    app = flask.Flask("t")
    app.register_blueprint(criteri.bp)
    return app.test_client(), monkeypatch


def _base(n):
    nomi = ["basilico", "fragola", "menta", "origano", "rosmarino", "salvia"][:n]
    return [{"ingrediente": x, "criterio": "base_aromatica", "robustezza": "debole",
             "evidenza": {"composti_condivisi": 5}} for x in nomi]


def test_soli_contrasti_niente_ahn(criteri_finti):
    client, mp = criteri_finti
    mp.setattr(criteri, "_base_aromatica", lambda *a, **k: [])
    for lang, inizio in (("it", "Contrasti: elenchi scritti a mano"), ("en", "Contrasts: lists written by hand"),
                         ("es", "Contrastes: listas escritas a mano")):
        f = client.get("/v1/criteri/pomodoro?lang=" + lang).get_json()["fonte"]
        assert "composti" not in f and "licenza" not in f
        assert f["contrasto"].startswith(inizio)


def test_con_legami_molecolari_ahn_resta(criteri_finti):
    client, mp = criteri_finti
    mp.setattr(criteri, "_base_aromatica", lambda *a, **k: _base(4))
    f = client.get("/v1/criteri/pomodoro").get_json()["fonte"]
    assert "Ahn, Ahnert, Bagrow, Barabasi (2011)" in f["composti"] and f["licenza"] == "CC-BY-4.0"
    assert "contrasto" in f


# ---------- 4-5) testi delle pagine ----------

def test_legenda_rete_senza_documentato():
    for vecchio in ("abbinamento documentato", "documented pairing", "maridaje documentado",
                    "accostamento documentato dalla cultura", "Dato curato", "non distinguiamo ancora"):
        assert vecchio not in SCOPRI, vecchio
    assert SCOPRI.count("· accostamento d’uso, origine su ogni legame") == 2      # HTML + dizionario
    assert "· pairing in use, origin on each link" in SCOPRI
    assert "· maridaje de uso, origen en cada vínculo" in SCOPRI


@pytest.mark.parametrize("testo", ["origine non registrata", "origin not recorded", "origen no registrado",
                                   "scritto a mano da Matter, senza fonte citata", "stima AI",
                                   "ereditato da un altro ingrediente", "da fonte"])
def test_etichette_origine_uguali_nelle_due_pagine(testo):
    assert testo in SCOPRI and testo in LAB


def test_titolo_lab_onesto():
    assert '"Con cosa si abbina"' not in LAB and "What it pairs with" not in LAB
    for t in ("Ingredienti con aromi in comune", "Ingredients with aromas in common",
              "Ingredientes con aromas en común", "Abbinamenti d'uso e aromi in comune"):
        assert t in LAB, t


# ---------- Playwright 412x915 ----------

CRITERI_POMODORO = {
    "ingrediente": "pomodoro", "nodo_id": "ahn_tomato", "partner": [], "profilo_magro": False,
    "composti_centro": 150, "composti_centro_esempio": [],
    "relazioni": [
        {"ingrediente": "basilico", "criterio": "base_aromatica",
         "evidenza": {"composti_condivisi": 4, "indice_rarita": 0.3, "composti_caratterizzanti": ["linalool"],
                      "composti_dettaglio": [
                          {"nome": "linalool", "odore": "floreale", "fonte": "doi:10.1/x", "origine": "fonte"},
                          {"nome": "eugenol", "odore": "garofano", "fonte": "doi:10.1/y", "origine": "ereditato"}]}},
        {"ingrediente": "aceto", "criterio": "contrasto",
         "evidenza": {"tipo": "qualitativo", "origine": "a_mano", "origini": ["a_mano"], "perche_a_mano": MANO}},
        {"ingrediente": "limone", "criterio": "contrasto",
         "evidenza": {"tipo": "qualitativo", "origine": "stima_ai", "origini": ["stima_ai"]}},
        {"ingrediente": "mozzarella", "criterio": "tradizione",
         "evidenza": {"tipo": "proposta", "origine": "non_registrata", "piatto": "caprese"}},
    ],
    "fonte": {"composti": "Composti aromatici: Ahn et al. (2011)", "contrasto": "Contrasti: elenchi"},
}
SOLI_CONTRASTI = {
    "ingrediente": "sale", "nodo_id": "ing-sale", "partner": [], "profilo_magro": False,
    "composti_centro": 0, "composti_centro_esempio": [],
    "relazioni": [{"ingrediente": "aceto", "criterio": "contrasto",
                   "evidenza": {"tipo": "qualitativo", "origine": "a_mano", "origini": ["a_mano"],
                                "perche_a_mano": MANO}}],
    "fonte": {"contrasto": "Contrasti: elenchi scritti a mano da Matter e stime dell'AI, senza fonte pubblicata."},
}
ABBINA_POMODORO = {
    "verificati": [{"ingrediente": "basilico", "robustezza": "debole",
                    "perche": "condivide composti caratterizzanti \u2014 4 composti",
                    "origine_composti": {"fonte": 1, "ereditato": 1, "non_registrata": 2},
                    "composti_centro_ai": False}],
    "esplorativi": ["mozzarella"], "esplorativi_generabili": False,
}
API = {
    "/v1/criteri/pomodoro": CRITERI_POMODORO,
    "/v1/criteri/sale": SOLI_CONTRASTI,
    "/v1/abbina-esteso/pomodoro": ABBINA_POMODORO,
    "/v1/ingrediente/pomodoro": {"nome": "pomodoro", "categoria": "ortaggio"},
    "/v1/ingrediente/pomodoro/protocolli": {"esperimenti": [], "n_esperimenti": 0},
}


@pytest.fixture(scope="module")
def server():
    from werkzeug.serving import make_server
    from routes.lab_esperimento import bp_lab
    from routes.scopri_nuovo import bp_scopri_nuovo
    app = flask.Flask("abbinamenti_origine", root_path=RADICE, template_folder="templates", static_folder="static")
    app.register_blueprint(bp_lab)
    app.register_blueprint(bp_scopri_nuovo)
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


def _apri(browser, server, percorso, lingua="it-IT"):
    ctx = browser.new_context(viewport={"width": 412, "height": 915}, locale=lingua)
    pg = ctx.new_page()
    pg.set_default_timeout(8000)

    def instrada(route):
        req = route.request
        url = req.url
        if req.method != "GET":
            return route.abort()
        if url.startswith(server + "/lab/") or url.startswith(server + "/scopri-nuovo") \
                or url.startswith(server + "/static/"):
            return route.continue_()
        if url.startswith(server):
            corpo = API.get(url[len(server):].split("?")[0])
            if corpo is None:
                return route.fulfill(status=404, content_type="application/json", body="{}")
            return route.fulfill(status=200, content_type="application/json", body=json.dumps(corpo))
        return route.abort()

    pg.route("**/*", instrada)
    pg.goto(server + percorso)
    return ctx, pg


def _pannello(pg, nome):
    pg.locator(".barra", has_text=nome).first.click()
    pg.wait_for_selector("#velo[data-aperto='1']")
    testo = pg.inner_text("#sheet-corpo")
    pg.click("#sheet-chiudi")
    return testo


def test_rete_412_origine_su_ogni_legame(browser, server):
    ctx, pg = _apri(browser, server, "/scopri-nuovo")
    try:
        pg.wait_for_selector(".barra")
        assert pg.evaluate("document.documentElement.scrollWidth") <= 412
        legenda = pg.inner_text("#legenda")
        assert "documentato" not in legenda and "origine su ogni legame" in legenda
        barre = pg.inner_text("#barre").lower()      # il tipo e' in maiuscoletto via CSS
        assert "contrasto · scritto a mano da matter, senza fonte citata" in barre
        assert "contrasto · stima ai" in barre
        assert "tradizione · origine non registrata" in barre
        mano = _pannello(pg, "Aceto")
        assert MANO in mano and "Il perché" in mano
        assert "Origine: scritto a mano da Matter, senza fonte citata" in mano
        ai = _pannello(pg, "Limone")
        assert "Origine: stima AI" in ai and "Il perché" not in ai
        trad = _pannello(pg, "Mozzarella")
        assert "proposta, da verificare (caprese)" in trad and "Origine: origine non registrata" in trad
        assert "documentato" not in trad
        mol = _pannello(pg, "Basilico")
        assert "Da fonte" in mol and "Dato curato" not in mol
        assert "ereditato da un altro ingrediente" in mol
        pg.locator(".barra", has_text="Aceto").first.click()
        pg.wait_for_selector("#velo[data-aperto='1']")
        pg.screenshot(path="/tmp/abb_origine_scopri_412.png", full_page=True)
    finally:
        ctx.close()


def test_rete_412_soli_contrasti_non_cita_ahn(browser, server):
    ctx, pg = _apri(browser, server, "/scopri-nuovo/sale")
    try:
        pg.wait_for_selector(".barra")
        cred = pg.inner_text("#grafo-credito")
        assert "Ahn" not in cred and cred.startswith("Contrasti: elenchi scritti a mano")
    finally:
        ctx.close()


@pytest.mark.parametrize("lingua, titolo, origine", [
    ("it-IT", "Abbinamenti d'uso e aromi in comune", "Origine delle molecole più rare in comune: da fonte: 1"),
    ("en-US", "Common pairings and shared aromas", "Origin of the rarest shared molecules: from a source: 1"),
    ("es-ES", "Maridajes de uso y aromas en común", "Origen de las moléculas más raras en común: de fuente: 1"),
])
def test_lab_412_titolo_e_origine(browser, server, lingua, titolo, origine):
    ctx, pg = _apri(browser, server, "/lab/pomodoro?lang=" + lingua[:2], lingua)
    try:
        pg.wait_for_selector("#abbina-titolo")
        if pg.evaluate("window._lang") != lingua[:2]:
            pytest.skip("lingua non applicata dal browser di prova")
        assert pg.inner_text("#abbina-titolo") == titolo
        card = pg.inner_text(".sost-card")
        assert origine in card
        assert pg.evaluate("document.documentElement.scrollWidth") <= 412
        if lingua == "it-IT":
            assert "ereditato da un altro ingrediente: 1 · origine non registrata: 2" in card
            assert "stimati dall'AI" in pg.inner_text("#abbina-legenda")
            pg.locator("#abbina-titolo").scroll_into_view_if_needed()
            pg.screenshot(path="/tmp/abb_origine_lab_412.png")
    finally:
        ctx.close()
