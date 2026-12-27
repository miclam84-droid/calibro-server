"""Planner: portate giuste e motivo del food cost mancante (giro in produzione del 23/12, difetto A).

Prima (master fd58beb):
- il Planner prendeva la portata dalla colonna `ricette.portata` così com'è. Quella colonna è stata
  riempita da /admin/categorizza-portate con parole nel nome controllate nell'ordine «primo» per
  primo: «zuppa» -> Zuppa Inglese tra i primi, «pasta» -> Baklava con pasta fillo, Pasta Frolla e
  Pâte à choux (pasta bignè) tra i primi, «genovese» -> Pesto alla Genovese tra i primi; Salsa
  Mornay e Salsa Mustarda tra i contorni;
- circa 14 piatti su 90 mostravano solo «n.d.», senza dire se mancava il prezzo o la dose.
Dopo: regola esplicita in portate_planner.py (dolci -> dolce, salse/fondi/brodi/basi -> «base», fuori
dal menu), applicata quando il Planner legge; il database non si tocca. Ogni piatto senza costo porta
il motivo (prezzo mancante / dose mancante), le righe e il totale parziale dichiarato come tale.
Dati FINTI scritti qui: nessun Postgres, nessuna rete, nessuna AI."""
import json
import threading

import flask
import pytest

from js_funzioni import RADICE
from portate_planner import portata_effettiva


# ── 1. la regola ───────────────────────────────────────────────────────────────

# casi visti nel giro del 23/12 (nome, portata nel DB, disciplina nel dump del 19/12) -> portata giusta
CASI_GIRO = [
    ("Zuppa Inglese al Caffè", "primo", "pasticceria", "dolce"),
    ("Zuppa Inglese al Pistacchio", "primo", "pasticceria", "dolce"),
    ("Baklava con pasta fillo", "primo", "pasticceria", "dolce"),
    ("Pasta Frolla Sablée alle Nocciole", "primo", "pasticceria", "base"),
    ("Pâte à choux (pasta bignè)", "primo", "pasticceria", "base"),
    ("Pesto alla Genovese", "primo", "cucina", "base"),
    ("Salsa Mornay", "contorno", "cucina", "base"),
    ("Salsa Mustarda", "contorno", "cucina", "base"),
    ("Brodo di carne", "primo", "cucina", "base"),
    ("Fondo di vitello (estrazione gelatina ottimale)", "secondo", "cucina", "base"),
]


@pytest.mark.parametrize("nome,pdb,disc,attesa", CASI_GIRO)
def test_casi_del_giro(nome, pdb, disc, attesa):
    p, motivo = portata_effettiva(nome, pdb, disc)
    assert p == attesa and motivo


def test_dolce_riconosciuto_dal_nome_anche_senza_disciplina():
    assert portata_effettiva("Baklava con pasta fillo", "primo", None)[0] == "dolce"
    assert portata_effettiva("Zuppa Inglese", "primo", "")[0] == "dolce"
    assert portata_effettiva("Tiramisù", "secondo", "cucina")[0] == "dolce"


# piatti veri che NON devono spostarsi (parole simili, ma sono piatti)
FERMI = [
    ("Tortellini in brodo di carne", "primo", "cucina"),
    ("Trofie al Pesto", "primo", "cucina"),
    ("Polpo alla griglia con salsa romesco", "secondo", "cucina"),
    ("Salsiccia e friarielli", "secondo", "cucina"),
    ("Genovese napoletana", "primo", "cucina"),
    ("Ragù alla Genovese", "primo", "cucina"),
    ("Pasta e Fagioli", "primo", "cucina"),
    ("Pasta al Pomodoro", "primo", "cucina"),
    ("Brodetto all'anconetana", "secondo", "cucina"),
    ("Zuppa di pesce", "primo", "cucina"),
    ("Fonduta valdostana", "antipasto", "cucina"),
    ("Patate al forno alle erbe aromatiche", "contorno", "cucina"),
    ("Crème Brûlée al Foie Gras", "dolce", "pasticceria"),
    ("Basbousa", "dolce", "dolce"),
    ("Pane integrale", "pane", "panificazione"),
]


@pytest.mark.parametrize("nome,pdb,disc", FERMI)
def test_piatti_veri_restano_dove_sono(nome, pdb, disc):
    assert portata_effettiva(nome, pdb, disc) == (pdb, None)


def test_base_gia_base_nessun_motivo():
    assert portata_effettiva("Salsa Verde", "base", "cucina") == ("base", None)


# ── 2. API del Planner su dati finti ───────────────────────────────────────────

def _r(rid, nome, disciplina, *ingr):
    """ingr: (nome, quantita, unita); quantita None = dose mancante."""
    return (rid, nome, json.dumps([{"nome": n, "quantita": "" if q is None else q, "unita": u}
                                   for n, q, u in ingr]), 1, disciplina)


OK = [("riso", 100, "g"), ("burro", 20, "g")]
RICETTE = {
    "primo": [
        _r("p-risotto", "Risotto al burro", "cucina", *OK),
        _r("p-zuppa", "Zuppa Inglese al Caffè", "pasticceria", *OK),
        _r("p-baklava", "Baklava con pasta fillo", "pasticceria", *OK),
        _r("p-frolla", "Pasta Frolla Sablée alle Nocciole", "pasticceria", *OK),
        _r("p-choux", "Pâte à choux (pasta bignè)", "pasticceria", *OK),
        _r("p-pesto", "Pesto alla Genovese", "cucina", *OK),
        _r("p-tortellini", "Tortellini in brodo di carne", "cucina", *OK),
    ],
    "secondo": [
        _r("s-pollo", "Pollo arrosto", "cucina", ("pollo", 200, "g"), ("burro", 10, "g")),
        # prezzo mancante: zorbafrutto non ha prezzo da nessuna parte
        _r("s-prezzo", "Stufato di zorbafrutto", "cucina", ("zorbafrutto", 300, "g"), ("zorbaradice", 100, "g"),
           ("burro", 10, "g")),
    ],
    "contorno": [
        _r("c-spinaci", "Spinaci al burro", "cucina", ("spinaci", 200, "g"), ("burro", 10, "g")),
        _r("c-mornay", "Salsa Mornay", "cucina", *OK),
        _r("c-mustarda", "Salsa Mustarda", "cucina", *OK),
        # dose mancante: i prezzi ci sono, le dosi no
        _r("c-dose", "Finocchi gratinati", "cucina", ("finocchi", None, ""), ("burro", 10, "g")),
    ],
}
PREZZI = {"riso": 3.0, "burro": 10.0, "pollo": 8.0, "spinaci": 4.0, "finocchi": 2.0}


class _Cur:
    def __init__(self):
        self.righe = []

    def execute(self, sql, params=None):
        self.righe = list(RICETTE.get(params[0], [])) if "portata = %s" in sql else []

    def fetchall(self):
        return self.righe

    def close(self):
        pass


class _Conn:
    def cursor(self):
        return _Cur()

    def close(self):
        pass


def _bp(mp):
    import psycopg2
    import routes.api as api
    mp.setattr(psycopg2, "connect", lambda *a, **k: _Conn())
    mp.setattr(api, "_release_conn", lambda c: None)
    mp.setattr(api, "_carica_prezzi_cache", lambda: dict(PREZZI))
    mp.setattr(api, "_carica_prezzi_utente", lambda: {})
    mp.setattr(api, "_PREZZI_FC", {})          # solo i prezzi qui sopra: il test non dipende da ISMEA
    return api.bp


@pytest.fixture
def client(monkeypatch):
    app = flask.Flask(__name__)
    app.register_blueprint(_bp(monkeypatch))
    return app.test_client()


def _genera(client, **corpo):
    base = {"giorni": 30, "slot": ["primo", "secondo", "contorno"], "no_ripeti_giorni": 1, "mese": 7}
    base.update(corpo)
    j = client.post("/v1/planner/genera", json=base).get_json()
    assert "errore" not in j, j
    return j


def _piatti(j):
    return [sp for g in j["calendario"] for sp in g["slot_piatti"]]


def test_niente_dolci_ne_salse_nelle_portate_salate(client):
    j = _genera(client)
    per_portata = {}
    for sp in _piatti(j):
        per_portata.setdefault(sp["portata"], set()).add(sp["ricetta_id"])
    assert per_portata["primo"] == {"p-risotto", "p-tortellini"}
    assert per_portata["contorno"] == {"c-spinaci", "c-dose"}
    pc = j["meta_config"]["portate_corrette"]
    assert pc["spostati"] == 7 and pc["fuori_dal_menu"] == 7      # senza «dolce» tra le portate scelte
    assert {(x["nome"], x["da"], x["a"]) for x in pc["esempi"]} >= {
        ("Zuppa Inglese al Caffè", "primo", "dolce"), ("Salsa Mornay", "contorno", "base")}


def test_con_la_portata_dolce_i_dolci_vanno_li(client):
    j = _genera(client, slot=["primo", "dolce"])
    dolci = {sp["ricetta_id"] for sp in _piatti(j) if sp["portata"] == "dolce"}
    primi = {sp["ricetta_id"] for sp in _piatti(j) if sp["portata"] == "primo"}
    assert dolci == {"p-zuppa", "p-baklava"}
    assert not primi & {"p-zuppa", "p-baklava", "p-frolla", "p-choux", "p-pesto"}


def _uno(client, rid):
    for sp in _piatti(_genera(client)):
        if sp["ricetta_id"] == rid:
            return sp
    raise AssertionError(rid)


def test_prezzo_mancante_detto_con_righe_e_totale_parziale(client):
    sp = _uno(client, "s-prezzo")
    assert sp["food_cost_teorico"] is None
    assert sp["food_cost_motivo"] == "prezzo_mancante"
    assert sp["food_cost_senza_prezzo"] == ["zorbafrutto", "zorbaradice"]
    assert sp["food_cost_senza_dose"] == []
    assert sp["food_cost_totale_parziale"] == 0.1                  # burro 10 g x 10 €/kg, 1 porzione


def test_dose_mancante_detta(client):
    sp = _uno(client, "c-dose")
    assert sp["food_cost_teorico"] is None
    assert sp["food_cost_motivo"] == "dose_mancante"
    assert sp["food_cost_senza_dose"] == ["finocchi"]


def test_analisi_conta_i_motivi(client):
    a = _genera(client)["analisi"]
    m = a["food_cost_senza_per_motivo"]
    assert set(m) == {"prezzo_mancante", "dose_mancante"}
    assert sum(m.values()) == a["food_cost_piatti_senza_prezzo"]


def test_costo_con_righe_senza_dose_e_parziale():
    import routes.api as api
    fc = api._food_cost_da_ingredienti(
        [{"nome": "riso", "quantita": 100, "unita": "g"}, {"nome": "burro", "quantita": 20, "unita": "g"},
         {"nome": "parmigiano", "quantita": "q.b.", "unita": ""}], 1, {"riso": 3.0, "burro": 10.0, "parmigiano": 20.0})
    out = api._food_cost_planner(fc)
    assert out["food_cost_teorico"] == 0.5
    assert out["food_cost_parziale"] is True and out["food_cost_senza_dose"] == ["parmigiano"]


# ── 3. nel browser vero (Playwright, telefono 412×915) ─────────────────────────

@pytest.fixture(scope="module")
def server():
    from werkzeug.serving import make_server
    from routes.planner_nuovo import bp_planner_nuovo
    with pytest.MonkeyPatch.context() as mp:
        app = flask.Flask("planner_portate", root_path=RADICE, template_folder="templates",
                          static_folder="static")
        app.register_blueprint(bp_planner_nuovo)
        app.register_blueprint(_bp(mp))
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


def _calendario(browser, server, lang="it"):
    ctx = browser.new_context(viewport={"width": 412, "height": 915}, device_scale_factor=2,
                              is_mobile=True, has_touch=True, locale="it-IT")
    pg = ctx.new_page()
    pg.set_default_timeout(8000)
    errori = []
    pg.on("pageerror", lambda e: errori.append(str(e)))
    pg.route("**/*", lambda route: route.continue_() if route.request.url.startswith(server) else route.abort())
    if lang != "it":
        pg.add_init_script("localStorage.setItem('matter_lang', '%s')" % lang)
    pg.goto(server + "/planner-nuovo")
    pg.click(".pl-avanti")
    pg.wait_for_selector(".pl-progetta")
    pg.locator("input.pl-range").fill("1")
    pg.click(".pl-progetta")
    pg.wait_for_selector(".pl-giorno")
    return ctx, pg, errori


@pytest.mark.parametrize("lang,prezzo,dose,parziale", [
    ("it", "prezzo mancante", "dose mancante", "totale parziale"),
    ("en", "price missing", "amount missing", "partial total"),
    ("es", "falta el precio", "falta la cantidad", "total parcial"),
])
def test_browser_motivo_al_posto_di_nd(browser, server, lang, prezzo, dose, parziale):
    ctx, pg, errori = _calendario(browser, server, lang)
    cal = pg.inner_text(".pl-cal")
    assert "n.d." not in cal
    for nome in ("Zuppa Inglese", "Baklava", "Frolla", "choux", "Pesto", "Salsa Mornay", "Salsa Mustarda"):
        assert nome not in cal, nome
    etichette = {pg.locator(".pl-fc-manca").nth(i).inner_text().strip() for i in range(pg.locator(".pl-fc-manca").count())}
    assert etichette == {prezzo, dose}
    riga = pg.locator(".pl-piatto", has_text="zorbafrutto").first
    perche = riga.locator(".pl-fc-perche")
    assert perche.is_visible()
    assert "zorbafrutto, zorbaradice" in perche.inner_text() and parziale in perche.inner_text()
    assert pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    assert errori == [], errori
    if lang == "it":
        pg.screenshot(path="/tmp/planner-portate-412.png", full_page=False)
        pg.click(".pl-analisi-btn")
        testo = pg.inner_text("#vista-body")
        assert "Senza food cost" in testo and "Portata corretta" in testo
    ctx.close()
