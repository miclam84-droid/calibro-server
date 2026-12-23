"""PR #824, secondo giro (revisore 23/12, verdetto «separare allergeni certi da dati insufficienti»).

Prima (primo giro, commit 0735f73): con un allergene escluso usciva ogni piatto con l'allergene
certo, possibile O con «informazione insufficiente» (un ingrediente qualunque che il motore non
riconosce): circa il 40 % delle ricette perse con i soli crostacei.
Dopo: il motore allergeni NON cambia (routes/allergeni.py identico a master). Cambia solo la
decisione del Planner, a tre stati:
  1) allergene CERTO -> il piatto esce;
  2) NON VERIFICATO (allergene possibile o dati insufficienti) -> resta, segnato «non verificato»
     con il motivo; esce solo con la MODALITÀ RIGOROSA (interruttore, spento di default);
  3) nessun allergene individuato -> resta, mai detto «sicuro».
Conteggi per causa e avvertenza sempre visibili.
Dati FINTI scritti qui: nessun Postgres, nessuna rete, nessuna AI."""
import json
import re
import threading

import flask
import pytest

from js_funzioni import RADICE, leggi
from routes.allergeni import analizza_allergeni
from routes.planner_esclusioni import AVVERTENZA, motivo_esclusione, valuta

NOTA = {
    "it": "Controllo basato sui dati disponibili: non garantisce l'assenza di contaminazioni crociate. "
          "Non è una certificazione di sicurezza alimentare.",
    "en": "Check based on the available data: it does not guarantee the absence of cross-contamination. "
          "It is not a food safety certification.",
    "es": "Control basado en los datos disponibles: no garantiza la ausencia de contaminación cruzada. "
          "No es una certificación de seguridad alimentaria.",
}


# ── 1. il motore non cambia ────────────────────────────────────────────────────

def test_motore_allergeni_invariato():
    a = analizza_allergeni(["gamberi", "zorbaflex", "pesto"], "Linguine")
    assert set(a) == {"allergeni", "possibili", "informazione_insufficiente", "warning"}


# ── 2. tre stati ───────────────────────────────────────────────────────────────

def test_tre_stati():
    assert valuta("Ceviche", ["gamberi", "lime"], {2}, []) == ("allergene", None)
    stato, v = valuta("Uramaki", ["riso", "surimi"], {2}, [])
    assert stato == "non_verificata" and v["causa"] == "possibile"
    assert v["possibili"] == [{"id": 2, "nome": "Crostacei", "en": "Crustaceans", "es": "Crustáceos",
                               "termine": "surimi"}]
    stato, v = valuta("Bibimbap", ["riso", "manzo", "zorbaflex"], {2}, [])
    assert stato == "non_verificata" and v["causa"] == "dati_insufficienti"
    assert v["ingredienti"] == [{"ingrediente": "zorbaflex", "tipo": "non_riconosciuto"}]
    stato, v = valuta("Polpette", ["carne", "preparato per brodo"], {2}, [])
    assert v["ingredienti"] == [{"ingrediente": "preparato per brodo", "tipo": "composto"}]
    assert valuta("Pollo arrosto", ["pollo", "rosmarino", "sale"], {2}, []) == (None, None)


def test_possibile_di_un_altro_allergene_non_conta():
    # «pesto» rende possibili latte e frutta a guscio, non i crostacei
    assert valuta("Trofie al pesto", ["riso", "pesto"], {2}, []) == (None, None)
    assert valuta("Trofie al pesto", ["riso", "pesto"], {8}, [])[0] == "non_verificata"


def test_certo_e_testo_vincono_sul_non_verificato():
    assert valuta("X", ["gamberi", "zorbaflex"], {2}, [])[0] == "allergene"
    assert valuta("Porchetta", ["maiale", "zorbaflex"], {2}, ["maiale"])[0] == "testo"
    # senza allergeni esclusi un ingrediente sconosciuto non rende nulla «non verificato»
    assert valuta("X", ["zorbaflex"], set(), ["maiale"]) == (None, None)


def test_modalita_rigorosa_in_motivo_esclusione():
    assert motivo_esclusione("Bibimbap", ["riso", "zorbaflex"], {2}, []) is None
    assert motivo_esclusione("Bibimbap", ["riso", "zorbaflex"], {2}, [], rigorosa=True) == "non_verificata"


# ── 3. API del Planner ─────────────────────────────────────────────────────────

def _r(rid, nome, *ingr):
    return (rid, nome, json.dumps([{"nome": i, "quantita": 100, "unita": "g"} for i in ingr]), 4)


POOL = [_r("a1", "Ceviche di gamberi", "gamberi", "lime", "sale"),
        _r("a2", "Mazzancolle alla griglia", "mazzancolle", "aglio"),
        _r("b1", "Uramaki al surimi", "riso", "surimi"),                 # crostacei possibili
        _r("c1", "Bibimbap", "riso", "manzo", "zorbaflex"),              # non riconosciuto
        _r("c2", "Polpette in brodo", "carne", "preparato per brodo"),   # prodotto composto
        _r("ok1", "Pollo arrosto", "pollo", "rosmarino", "sale"),
        _r("ok2", "Patate al forno", "patate", "rosmarino", "sale")]
TUTTE = {r[0]: r for r in POOL}
NV = {"b1", "c1", "c2"}


class _Cur:
    def __init__(self):
        self.righe = []

    def execute(self, sql, params=None):
        if "portata = %s" in sql:
            self.righe = list(POOL)
        elif "ANY(%s)" in sql:
            self.righe = [TUTTE[i][:3] for i in params[0] if i in TUTTE]
        else:
            self.righe = []

    def fetchall(self):
        return self.righe

    def close(self):
        pass


class _Conn:
    def cursor(self):
        return _Cur()

    def close(self):
        pass


def _app_planner(mp):
    import psycopg2
    import routes.api as api
    mp.setattr(psycopg2, "connect", lambda *a, **k: _Conn())
    mp.setattr(api, "_release_conn", lambda c: None)
    mp.setattr(api, "_carica_prezzi_cache", lambda: {})
    mp.setattr(api, "_carica_prezzi_utente", lambda: {})
    return api.bp


@pytest.fixture
def client(monkeypatch):
    app = flask.Flask(__name__)
    app.register_blueprint(_app_planner(monkeypatch))
    return app.test_client()


def _genera(client, **corpo):
    base = {"giorni": 20, "slot": ["primo"], "no_ripeti_giorni": 1, "mese": 7,
            "escludi_ingredienti": ["crostacei"]}
    base.update(corpo)
    j = client.post("/v1/planner/genera", json=base).get_json()
    assert "errore" not in j, j
    return j


def _piatti(j):
    return [sp for g in j["calendario"] for sp in g["slot_piatti"]]


def test_modalita_normale_tiene_i_non_verificati_segnati(client):
    j = _genera(client)
    usati = {sp["ricetta_id"] for sp in _piatti(j)}
    assert not usati & {"a1", "a2"}                          # certi: mai
    assert usati & NV                                        # 20 giorni su 5 piatti: entrano anche loro
    for sp in _piatti(j):
        if sp["ricetta_id"] in NV:
            assert sp["allergeni_stato"] == "non_verificata" and sp["allergeni_verifica"]["causa"]
        else:
            assert "allergeni_stato" not in sp
    ea = j["meta_config"]["esclusione_allergeni"]
    assert ea["modalita_rigorosa"] is False
    assert ea["piatti_valutati"] == 7
    assert ea["esclusi_allergene_certo"] == 2 and ea["piatti_esclusi"] == 2
    assert ea["non_verificati"] == 3 and ea["non_verificati_esclusi"] == 0
    assert ea["non_verificati_per_possibile_presenza"] == 1
    assert ea["non_verificati_per_dati_insufficienti"] == 2
    assert ea["avvertenza"] == AVVERTENZA == NOTA["it"]


@pytest.mark.parametrize("valore", [True, "true", 1])
def test_modalita_rigorosa_toglie_anche_i_non_verificati(client, valore):
    j = _genera(client, modalita_rigorosa=valore)
    assert {sp["ricetta_id"] for sp in _piatti(j)} == {"ok1", "ok2"}
    ea = j["meta_config"]["esclusione_allergeni"]
    assert ea["modalita_rigorosa"] is True
    assert ea["non_verificati"] == 3 and ea["non_verificati_esclusi"] == 3 and ea["piatti_esclusi"] == 5


@pytest.mark.parametrize("valore", [False, None, "no", 0])
def test_rigorosa_spenta_se_non_chiesta(client, valore):
    corpo = {} if valore is None else {"modalita_rigorosa": valore}
    assert _genera(client, **corpo)["meta_config"]["esclusione_allergeni"]["modalita_rigorosa"] is False


def test_piatto_fisso_non_verificato(client):
    j = _genera(client, giorni=2, lock={"1": {"primo": "c1"}})
    sp = j["calendario"][0]["slot_piatti"][0]
    assert sp["ricetta_id"] == "c1" and sp["locked"] and sp["allergeni_stato"] == "non_verificata"
    j = _genera(client, giorni=2, lock={"1": {"primo": "c1"}}, modalita_rigorosa=True)
    sp = j["calendario"][0]["slot_piatti"][0]
    assert sp["ricetta_id"] != "c1" and not sp.get("locked")
    assert j["meta_config"]["esclusione_allergeni"]["fissi_ignorati"] == 1


# ── 4. testi della pagina ──────────────────────────────────────────────────────

def test_testi_mai_sicuro():
    js = leggi("static/matter-planner.js").replace("\\'", "'")
    for lang, testo in NOTA.items():
        assert testo in js, lang
    basso = js.lower()
    for testo in NOTA.values():                    # la nota NEGA la certificazione: fuori dal controllo
        basso = basso.replace(testo.lower(), "")
    for parola in ("sicuro", "sicura", "sicuri", "garantit", "certificat", "safe ", "seguro"):
        assert parola not in basso, parola
    assert "nel dubbio" not in basso and "di_cui_nel_dubbio" not in js


# ── 5. nel browser vero (Playwright, telefono 412×915) ─────────────────────────

@pytest.fixture(scope="module")
def server():
    from werkzeug.serving import make_server
    from routes.planner_nuovo import bp_planner_nuovo
    with pytest.MonkeyPatch.context() as mp:
        app = flask.Flask("planner_tre_stati", root_path=RADICE, template_folder="templates",
                          static_folder="static")
        app.register_blueprint(bp_planner_nuovo)
        app.register_blueprint(_app_planner(mp))            # backend VERO del Planner su dati finti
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


def _apri(browser, server, lang="it"):
    ctx = browser.new_context(viewport={"width": 412, "height": 915}, device_scale_factor=2,
                              is_mobile=True, has_touch=True, locale="it-IT")
    pg = ctx.new_page()
    pg.set_default_timeout(8000)
    errori, corpi = [], []
    pg.on("pageerror", lambda e: errori.append(str(e)))

    def instrada(route):
        r = route.request
        if not r.url.startswith(server):
            return route.abort()                             # niente rete esterna
        if r.method == "POST":
            if "/v1/planner/genera" not in r.url:
                return route.abort()
            corpi.append(json.loads(r.post_data or "{}"))
        return route.continue_()
    pg.route("**/*", instrada)
    if lang != "it":
        pg.add_init_script("localStorage.setItem('matter_lang', '%s')" % lang)
    pg.goto(server + "/planner-nuovo")
    pg.click(".pl-avanti")
    pg.wait_for_selector("#pl-escludi")
    pg.fill("#pl-escludi", "crostacei")
    pg.locator("input.pl-range").fill("1")
    return ctx, pg, errori, corpi


def _progetta(pg):
    pg.click(".pl-progetta")
    pg.wait_for_selector(".pl-giorno")


def test_browser_normale_non_verificati_segnati_e_nota(browser, server):
    ctx, pg, errori, corpi = _apri(browser, server)
    box = pg.locator("#pl-rigorosa")
    assert box.is_visible() and not box.is_checked()          # spento di default
    assert "Modalità rigorosa" in pg.inner_text(".pl-rigorosa")
    _progetta(pg)
    assert corpi[-1]["modalita_rigorosa"] is False and corpi[-1]["escludi_ingredienti"] == ["crostacei"]
    assert pg.inner_text(".pl-all-titolo").strip() == "Allergeni esclusi (crostacei)"
    # tre portate (primo, secondo, contorno): i dati finti danno lo stesso elenco a ognuna, quindi x3
    assert pg.inner_text(".pl-all-certi").strip() == "6 piatti esclusi perché contengono un allergene escluso."
    assert pg.inner_text(".pl-all-nv").strip() == ("9 piatti non verificati (3 per possibile presenza, "
                                                   "6 per dati insufficienti): restano nel menu, segnati "
                                                   "«non verificato».")
    nota = pg.locator(".pl-all-nota")
    assert nota.is_visible() and nota.inner_text().strip() == NOTA["it"]
    # ogni piatto non verificato mostra il segno e il motivo, visibili
    righe = pg.locator(".pl-piatto-nv")
    assert righe.count() > 0
    testi = set()
    for i in range(righe.count()):
        r = righe.nth(i)
        assert r.locator(".pl-nv-segno").is_visible()
        assert r.locator(".pl-nv-segno").inner_text().strip() == "non verificato"
        testi.add((r.locator(".pl-piatto-nome").inner_text().strip(), r.locator(".pl-nv-motivo").inner_text().strip()))
    attesi = {("Uramaki al surimi", "possibile crostacei (surimi)"),
              ("Bibimbap", "ingrediente non riconosciuto: zorbaflex"),
              ("Polpette in brodo", "prodotto composto: preparato per brodo")}
    assert testi <= attesi and testi, testi
    # i piatti senza problemi non hanno nessun segno (e nessuna parola «sicuro»)
    assert pg.locator(".pl-piatto:not(.pl-piatto-nv) .pl-nv").count() == 0
    assert "sicur" not in pg.inner_text("#vista-body").lower().replace("sicurezza alimentare", "")
    # nessun nome di piatto con allergene certo nel calendario
    cal = pg.inner_text(".pl-cal")
    assert "Ceviche" not in cal and "Mazzancolle" not in cal
    # niente esce dallo schermo del telefono
    assert pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    assert errori == [], errori
    ctx.close()


def test_browser_interruttore_rigoroso(browser, server):
    ctx, pg, errori, corpi = _apri(browser, server)
    pg.locator(".pl-rigorosa").tap()                          # tocco sul riquadro, come col dito
    assert pg.locator("#pl-rigorosa").is_checked()
    _progetta(pg)
    assert corpi[-1]["modalita_rigorosa"] is True
    assert pg.locator(".pl-piatto-nv").count() == 0
    cal = pg.inner_text(".pl-cal")
    for nome in ("Uramaki", "Bibimbap", "Polpette", "Ceviche", "Mazzancolle"):
        assert nome not in cal, nome
    assert "modalità rigorosa" in pg.inner_text(".pl-all-titolo")
    assert pg.inner_text(".pl-all-nv").strip().endswith("esclusi anche loro (modalità rigorosa).")
    assert pg.locator(".pl-all-nota").is_visible()
    # «↻ Rigenera» tiene l'interruttore acceso
    pg.click(".pl-genera-btn")
    pg.wait_for_function("document.querySelectorAll('.pl-giorno').length > 0")
    assert len(corpi) == 2 and corpi[1]["modalita_rigorosa"] is True
    assert errori == [], errori
    ctx.close()


@pytest.mark.parametrize("lang,segno", [("en", "not verified"), ("es", "no verificado")])
def test_browser_nota_tradotta(browser, server, lang, segno):
    ctx, pg, errori, corpi = _apri(browser, server, lang)
    _progetta(pg)
    assert pg.locator(".pl-all-nota").inner_text().strip() == NOTA[lang]
    assert pg.locator(".pl-nv-segno").first.inner_text().strip() == segno
    assert errori == [], errori
    ctx.close()
