"""Abbinamenti: testi onesti (verifica flavour network 25/12, «passo 1» approvato dal titolare).
Solo testi: nessun cambio di algoritmo, dati o rotte.
a) Rete dei sapori (/scopri-nuovo): i contrasti non sono più detti «documentati e curati a mano».
   Il codice non legge l'origine dell'arco (stima AI o elenco a mano), quindi la dicitura è la
   stessa per tutti: «qualitativa, da verificare», con l'origine dichiarata come non distinta.
   Lo stesso per il «perché» che /v1/criteri manda alla scheda ingrediente.
b) Lab ingrediente e Rete dei sapori: una frase fissa IT/EN/ES sui due modi di abbinare
   (analogia e contrasto) e sul limite dell'affinità molecolare, fedele ad Ahn et al. 2011
   (Sci Rep 1:196, PMC3240947): cucine nordamericane ed europee occidentali tendono a usare
   coppie con composti in comune, quelle dell'Asia orientale e dell'Europa meridionale tendono
   a evitarle (Results; tabella S2: Southern European = Greek, Italian, Mediterranean,
   Spanish, Portuguese).
c) Aiuto (FAQ a13): aggiunta l'Europa meridionale, tolto «pubblico dominio» (il dataset di Ahn
   su Zenodo è CC BY 4.0), aggiunto il limite dichiarato dagli autori (niente concentrazioni
   né soglie) e il contrasto.
Playwright 412x915: template VERI serviti da Flask, API finte intercettate nel browser."""
import json
import threading

import flask
import pytest

from js_funzioni import RADICE, leggi

SCOPRI = leggi("templates/scopri-nuovo.html")
LAB = leggi("templates/lab-esperimento.html")
HELP = leggi("templates/help.html")
CRITERI = leggi("routes/criteri.py")

DUE_MODI = {
    "it": ("<strong>Due modi di abbinare.</strong> Per <strong>analogia</strong>: ingredienti con aromi in "
           "comune — è ciò che misura la parentela molecolare. Per <strong>contrasto</strong>: sapori opposti "
           "che si bilanciano — acido/grasso, dolce/amaro, sapido/dolce, fresco/caldo, croccante/cremoso. "
           "L’affinità molecolare è un suggerimento, non una legge: secondo Ahn et al. (2011) le cucine "
           "nordamericane ed europee occidentali tendono a usare coppie con composti in comune, quelle "
           "dell’Asia orientale e dell’Europa meridionale (compresa l’italiana) tendono a evitarle."),
    "en": ("<strong>Two ways to pair.</strong> By <strong>analogy</strong>: ingredients with aromas in common "
           "— what molecular kinship measures. By <strong>contrast</strong>: opposite tastes that balance each "
           "other — acid/fat, sweet/bitter, savoury/sweet, cool/warm, crunchy/creamy. Molecular affinity is a "
           "suggestion, not a law: according to Ahn et al. (2011), North American and Western European "
           "cuisines tend to use pairs that share compounds, while East Asian and Southern European cuisines "
           "(Italian included) tend to avoid them."),
    "es": ("<strong>Dos maneras de combinar.</strong> Por <strong>analogía</strong>: ingredientes con aromas en "
           "común — es lo que mide el parentesco molecular. Por <strong>contraste</strong>: sabores opuestos que "
           "se equilibran — ácido/graso, dulce/amargo, salado/dulce, fresco/cálido, crujiente/cremoso. La "
           "afinidad molecular es una sugerencia, no una ley: según Ahn et al. (2011), las cocinas "
           "norteamericanas y de Europa occidental tienden a usar pares con compuestos en común; las de Asia "
           "oriental y del sur de Europa (incluida la italiana) tienden a evitarlos."),
}

FALSI_CONTRASTO = [
    "documentata e curata a mano", "documented and hand-curated", "documentada y curada a mano",
    "contrasto documentato nel grafo", "relazione curata, non euristica",
]


# ---------- a) contrasto: nessun «documentato / curato» ----------

def test_rete_contrasto_non_si_dice_documentato_ne_curato():
    for f in FALSI_CONTRASTO:
        assert f not in SCOPRI, f
        assert f not in CRITERI, f


def test_rete_contrasto_dicitura_vera_in_tre_lingue():
    assert "Relazione di <strong>contrasto</strong> qualitativa, da verificare al banco" in SCOPRI
    assert "A qualitative <strong>contrast</strong> relation, to be checked at the bench" in SCOPRI
    assert "Relación de <strong>contraste</strong> cualitativa, por verificar en la mesa" in SCOPRI
    # dal 25/12 (abbinamenti-origine) l'origine si legge dall'arco: la frase «non distinguiamo
    # ancora» e' sostituita dall'origine di ogni legame (test_abbinamenti_origine.py)
    assert "non distinguiamo ancora" not in SCOPRI


def test_sottotitolo_rete_dice_mappate_non_documentate():
    assert "relazioni documentate finora" not in SCOPRI
    assert SCOPRI.count("Mostriamo le relazioni mappate finora") == 2      # HTML + dizionario
    assert "relations mapped so far" in SCOPRI and "relaciones mapeadas hasta ahora" in SCOPRI


class _CurFinto:
    def __init__(self, righe):
        self.righe = righe

    def execute(self, *a, **k):
        pass

    def fetchall(self):
        return self.righe


def test_criteri_contrasto_perche_onesto():
    # archi senza data: dal 25/12 l'origine e' «non registrata» (mai indovinata)
    from routes.criteri import _contrasto
    out = _contrasto(_CurFinto([("aceto", None), ("limone", [{}])]), "ing-x")
    assert [r["ingrediente"] for r in out] == ["aceto", "limone"]
    for r in out:
        assert r["criterio"] == "contrasto"
        assert r["evidenza"]["tipo"] == "qualitativo"
        assert r["evidenza"]["origine"] == "non_registrata"
        assert "documentato" not in r["perche"] and "curat" not in r["perche"]
        assert r["perche"].startswith("contrasto qualitativo, origine non registrata")


# ---------- b) i due modi di abbinare: stessa frase nelle due pagine ----------

@pytest.mark.parametrize("lingua", ["it", "en", "es"])
def test_frase_due_modi_nelle_due_pagine(lingua):
    assert DUE_MODI[lingua] in SCOPRI, lingua
    assert DUE_MODI[lingua] in LAB, lingua


def test_frase_due_modi_statica_nella_rete():
    # nell'HTML (si vede anche prima delle API) e nel dizionario i18n
    assert SCOPRI.count(DUE_MODI["it"]) == 2
    assert 'data-i18n-html="due_modi"' in SCOPRI


def test_frase_fedele_al_paper():
    for t in DUE_MODI.values():
        assert "Ahn et al. (2011)" in t
    assert "nordamericane ed europee occidentali" in DUE_MODI["it"]
    assert "Asia orientale e dell’Europa meridionale" in DUE_MODI["it"]
    assert "North American and Western European" in DUE_MODI["en"]
    assert "East Asian and Southern European" in DUE_MODI["en"]
    assert "suggerimento, non una legge" in DUE_MODI["it"]


# ---------- c) aiuto FAQ a13 ----------

def test_aiuto_a13_dice_quanto_il_paper():
    for vecchio in ("I composti sono di pubblico dominio", "The compounds are public domain",
                    "Los compuestos son de dominio público",
                    "le cucine occidentali tendono ad accostare ingredienti con molti composti in comune, quelle dell"):
        assert vecchio not in HELP, vecchio
    it = ("Secondo Ahn et al. le cucine nordamericane ed europee occidentali tendono ad accostare "
          "ingredienti con composti in comune, mentre quelle dell’Asia orientale e dell’Europa "
          "meridionale, compresa l’italiana, tendono a evitarli.")
    assert HELP.count(it) == 2                                   # HTML + dizionario a13
    assert "while East Asian and Southern European cuisines, Italian included, tend to avoid them" in HELP
    assert "las de Asia oriental y del sur de Europa, incluida la italiana, tienden a evitarlos" in HELP
    assert HELP.count("licenza CC BY 4.0") == 2
    assert "senza concentrazioni né soglie di percezione" in HELP


# ---------- Playwright 412x915 ----------

CRITERI_POMODORO = {
    "ingrediente": "pomodoro", "nodo_id": "ahn_tomato", "partner": [], "profilo_magro": False,
    "composti_centro": 150, "composti_centro_esempio": [],
    "relazioni": [
        {"ingrediente": "basilico", "criterio": "base_aromatica",
         "evidenza": {"composti_condivisi": 4, "indice_rarita": 0.3, "composti_caratterizzanti": ["linalool"]}},
        {"ingrediente": "aceto", "criterio": "contrasto", "evidenza": {"tipo": "qualitativo"}},
    ],
    "fonte": {"composti": "Composti aromatici: Ahn et al. (2011)"},
}
ABBINA_POMODORO = {
    "verificati": [{"ingrediente": "basilico", "robustezza": "debole", "perche": "linalool"}],
    "esplorativi": ["mozzarella"], "esplorativi_generabili": False,
}
API = {
    "/v1/criteri/pomodoro": CRITERI_POMODORO,
    "/v1/abbina-esteso/pomodoro": ABBINA_POMODORO,
    "/v1/ingrediente/pomodoro": {"nome": "pomodoro", "categoria": "ortaggio"},
    "/v1/ingrediente/pomodoro/protocolli": {"esperimenti": [], "n_esperimenti": 0},
}


@pytest.fixture(scope="module")
def server():
    from werkzeug.serving import make_server
    from routes.lab_esperimento import bp_lab
    from routes.scopri_nuovo import bp_scopri_nuovo
    app = flask.Flask("abbinamenti_testi", root_path=RADICE, template_folder="templates", static_folder="static")
    app.register_blueprint(bp_lab)
    app.register_blueprint(bp_scopri_nuovo)
    srv = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield "http://127.0.0.1:%d" % srv.server_port
    srv.shutdown()


@pytest.fixture(scope="module")
def browser():
    # importato qui: senza Playwright saltano solo i due test nel browser, non quelli sui testi
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:  # Chromium non installato
            pytest.skip("Chromium non disponibile: %s" % e)
        yield b
        b.close()


def _apri(browser, server, percorso):
    ctx = browser.new_context(viewport={"width": 412, "height": 915}, locale="it-IT")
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


def test_rete_412_frase_e_contrasto_onesto(browser, server):
    ctx, pg = _apri(browser, server, "/scopri-nuovo")
    try:
        pg.wait_for_selector(".barra")
        frase = pg.inner_text("#due-modi")
        assert frase.startswith("Due modi di abbinare.")
        assert "Europa meridionale (compresa l’italiana)" in frase
        assert pg.evaluate("document.documentElement.scrollWidth") <= 412
        # apre il pannello del contrasto (riga «aceto» nelle barre)
        pg.locator(".barra", has_text="Aceto").click()
        pg.wait_for_selector("#velo[data-aperto='1']")
        pannello = pg.inner_text("#sheet-corpo")
        assert "qualitativa, da verificare al banco" in pannello
        assert "curata a mano" not in pannello and "documentata" not in pannello
        pg.screenshot(path="/tmp/abb_testi_scopri_412.png", full_page=True)
    finally:
        ctx.close()


def test_lab_412_frase_due_modi(browser, server):
    ctx, pg = _apri(browser, server, "/lab/pomodoro")
    try:
        pg.wait_for_selector("#due-modi")
        frase = pg.inner_text("#due-modi")
        assert frase.startswith("Due modi di abbinare.")
        assert "acido/grasso, dolce/amaro, sapido/dolce, fresco/caldo, croccante/cremoso" in frase
        assert "suggerimento, non una legge" in frase
        assert "Abbinamenti d'uso e aromi in comune" in pg.inner_text("main")   # titolo onesto, 25/12
        assert pg.evaluate("document.documentElement.scrollWidth") <= 412
        fuori = pg.evaluate("""(function(){var r=document.getElementById('due-modi').getBoundingClientRect();
            return r.right > 412.5 || r.left < -0.5;})()""")
        assert fuori is False
        pg.locator("#due-modi").scroll_into_view_if_needed()
        pg.screenshot(path="/tmp/abb_testi_lab_412.png")
    finally:
        ctx.close()
