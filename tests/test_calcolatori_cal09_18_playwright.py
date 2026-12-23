"""C3, seconda parte, nel browser vero (Playwright), telefono 412x915.

Pagine toccate: Calcolatori (lingua mandata a /calcola, risultati EN/ES, Brix OIV, sour senza verdetto,
teglia tonda, avvisi e valori impossibili), Panificazione (napoletana STG, limiti dichiarati),
Conversioni (calo senza segno doppio, sciroppo con rapporto), Cocktail (limiti dichiarati).
App VERA (Flask), nessuna AI, nessun database, niente rete esterna.
Screenshot in docs/sprint6/calcolatori2-screenshot/ se la cartella esiste (solo per il revisore)."""
import os
import threading

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

FOTO = "/home/claude/docs/sprint6/calcolatori2-screenshot"


@pytest.fixture(scope="module")
def server():
    os.environ.setdefault("ADMIN_SECRET", "chiave-di-prova")
    from werkzeug.serving import make_server
    from app import app
    srv = make_server("127.0.0.1", 0, app, threaded=True)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield "http://127.0.0.1:%d" % srv.server_port
    srv.shutdown()


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:  # Chromium non installato
            pytest.skip("Chromium non disponibile: %s" % e)
        yield b
        b.close()


def _apri(browser, server, lingua="it"):
    ctx = browser.new_context(viewport={"width": 412, "height": 915}, locale="it-IT", is_mobile=True, has_touch=True)
    ctx.add_init_script("try{localStorage.setItem('matter_lang','%s')}catch(e){}" % lingua)
    pg = ctx.new_page()
    pg.set_default_timeout(8000)
    pg.errori = []
    pg.richieste = []
    pg.on("pageerror", lambda e: pg.errori.append(str(e)))
    pg.on("request", lambda r: pg.richieste.append((r.url, r.post_data)) if r.url.endswith("/calcola") else None)

    def instrada(route):
        if route.request.url.startswith(server):
            return route.continue_()
        return route.abort()   # niente rete esterna
    pg.route("**/*", instrada)
    return ctx, pg


@pytest.fixture()
def apri(browser, server):
    aperti = []

    def _f(lingua="it"):
        ctx, pg = _apri(browser, server, lingua)
        aperti.append(ctx)
        return pg
    yield _f
    for c in aperti:
        c.close()


def _foto(pg, nome):
    if os.path.isdir(FOTO):
        pg.screenshot(path=os.path.join(FOTO, nome), full_page=True)


def _niente_scroll_orizzontale(pg):
    assert pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")


def _calcola(pg, valori):
    for k, v in valori.items():
        el = pg.locator(f'#form [data-k="{k}"]')
        if el.evaluate("e => e.tagName") == "SELECT":
            el.select_option(v)
        else:
            el.fill(str(v))
    pg.click("#form button[type=submit]")
    pg.wait_for_function("document.querySelector('#out .res-card') || "
                         "(document.getElementById('state').className.indexOf('err')>=0)")


def test_brix_in_inglese_dalla_tabella_oiv(apri, server):
    pg = apri("en")
    pg.goto(server + "/banco/calcolatori#c=brix_to_abv")
    pg.wait_for_selector("text=Potential strength (% vol)")
    riga = pg.locator(".res-row", has_text="Potential strength (% vol)")
    assert riga.locator(".res-v").inner_text().strip() == "12.8"
    testo = pg.inner_text("body")
    assert "Must at 22 °Bx" in testo and "OIV-MA-AS2-02" in testo and "potential strength" in testo
    # la lingua è arrivata al server
    assert any('"lang":"en"' in (d or "") for _, d in pg.richieste)
    _niente_scroll_orizzontale(pg)
    _foto(pg, "01-brix-en-oiv.png")
    # fuori dalla tabella: nessun numero, messaggio in inglese
    _calcola(pg, {"brix": 35})
    assert "The OIV table runs from 10 to 30 °Bx" in pg.inner_text("#state")
    assert not pg.errori, pg.errori


def test_sour_in_spagnolo_tre_numeri_nessun_verdetto(apri, server):
    pg = apri("es")
    pg.goto(server + "/banco/calcolatori#c=bilanciamento_sour")
    pg.wait_for_selector("text=Azúcar en el vaso (g/100 ml)")
    testo = pg.inner_text("body")
    assert "En el vaso:" in testo and "ningún juicio" in testo
    assert "equilibrio —" not in testo and "Brix finale" not in testo and "Nel bicchiere" not in testo
    _niente_scroll_orizzontale(pg)
    _foto(pg, "02-sour-es.png")
    assert not pg.errori, pg.errori


def test_cambio_lingua_ricalcola_nella_lingua_nuova(apri, server):
    pg = apri("it")
    pg.goto(server + "/banco/calcolatori#c=q10_fermentazione")
    pg.wait_for_selector("text=Tempo previsto (h)")
    assert "la lievitazione dura circa" in pg.inner_text("#out")
    pg.evaluate("window.cycleLang()")            # come il bottone della lingua: it -> en
    pg.wait_for_selector("text=Expected time (h)")
    pg.wait_for_function("document.getElementById('out').innerText.indexOf('rising takes about')>=0")
    assert "la lievitazione dura" not in pg.inner_text("#out")
    assert not pg.errori, pg.errori


def test_teglia_tonda_e_spessore(apri, server):
    pg = apri("it")
    pg.goto(server + "/banco/calcolatori#c=conversione_teglie")
    pg.wait_for_selector("#out .res-card")
    _calcola(pg, {"forma1": "tonda", "base1_cm": 28, "alt1_cm": "", "forma2": "rettangolare",
                  "base2_cm": 20, "alt2_cm": 30})
    pg.wait_for_selector("text=Area teglia attuale (cm²)")
    riga = pg.locator(".res-row", has_text="Area teglia attuale (cm²)")
    assert riga.locator(".res-v").inner_text().strip() == "615.8"
    assert "parità di spessore" in pg.inner_text("#out")
    _niente_scroll_orizzontale(pg)
    _foto(pg, "03-teglia-tonda.png")
    assert not pg.errori, pg.errori


def test_valori_insoliti_avviso_e_impossibili_messaggio(apri, server):
    pg = apri("it")
    pg.goto(server + "/banco/calcolatori#c=idratazione_pane")
    pg.wait_for_selector("#out .res-card")
    _calcola(pg, {"farina_g": 100, "acqua_g": 800})
    pg.wait_for_selector("text=Ricontrolla.")
    assert "oltre 110% è insolito" in pg.inner_text("#out")
    _foto(pg, "04-idratazione-avviso.png")
    pg.goto(server + "/banco/calcolatori#c=estrazione_caffe")
    pg.wait_for_selector("#out .res-card")
    _calcola(pg, {"dose_g": 18, "bevanda_g": 288, "tds_perc": 50})
    assert "La resa esce oltre il 100%" in pg.inner_text("#state")
    assert pg.locator("#out .res-card").count() == 0
    _foto(pg, "05-caffe-impossibile.png")
    assert not pg.errori, pg.errori


def test_food_cost_resa_e_regole_in_fondo(apri, server):
    pg = apri("it")
    pg.goto(server + "/banco/calcolatori#c=resa_calo_peso")
    pg.wait_for_selector("text=Peso finito (g)")
    pg.wait_for_function("document.querySelectorAll('#regole li').length >= 10")
    regole = pg.inner_text("#regole")
    assert "OIV-MA-AS2-02" in regole and "a parità di spessore" in regole and "stima di mestiere" in regole
    _foto(pg, "06-regole.png")
    assert not pg.errori, pg.errori


def test_panificazione_napoletana_stg_e_limiti(apri, server):
    pg = apri("it")
    pg.goto(server + "/banco/panificazione")
    pg.wait_for_selector("#tipo")
    pg.select_option("#tipo", "pizza_napoletana")
    pg.fill("#n", "6")
    pg.click("form button[type=submit]")
    pg.wait_for_selector("text=Tabella di marcia")
    testo = pg.inner_text("body")
    assert "idratazione 55.6%" in testo and "Reg. UE 97/2010" in testo and "fattore 3" in testo
    _niente_scroll_orizzontale(pg)
    _foto(pg, "07-panificazione-napoletana.png")
    pg.fill("#n", "300")
    pg.click("form button[type=submit]")
    pg.wait_for_function("document.body.innerText.indexOf('limite del planner')>=0")
    _foto(pg, "08-panificazione-limite.png")
    assert not pg.errori, pg.errori


def test_conversioni_calo_e_sciroppo(apri, server):
    pg = apri("it")
    pg.goto(server + "/banco/conversioni")
    pg.wait_for_selector("#c-tec")
    pg.fill("#c-crudo", "1000")
    pg.fill("#c-tec", "arrosto")
    pg.click("#c-go")
    pg.wait_for_selector("#c-out .big")
    sub = pg.inner_text("#c-out")
    assert "perde 30%" in sub and "-30" not in sub
    pg.fill("#d-ing", "ginger beer")
    pg.fill("#d-val", "100")
    pg.click("#d-go")
    pg.wait_for_selector("#d-out .err")
    pg.fill("#d-ing", "sciroppo di zucchero 2:1")
    pg.click("#d-go")
    pg.wait_for_selector("#d-out .big")
    assert "1.33" in pg.inner_text("#d-out")
    _niente_scroll_orizzontale(pg)
    _foto(pg, "09-conversioni.png")
    assert not pg.errori, pg.errori


def test_cocktail_volume_fuori_limite_messaggio(apri, server):
    pg = apri("it")
    pg.goto(server + "/banco/cocktail")
    pg.wait_for_selector("#vol")
    pg.fill("#vol", "5000")
    pg.click("#form button[type=submit]")
    pg.wait_for_function("document.body.innerText.indexOf('limite dello strumento')>=0")
    _foto(pg, "10-cocktail-limite.png")
    assert not pg.errori, pg.errori


def test_giro2_napoletana_stg_3_g_per_litro_e_stima_fuori(apri, server):
    pg = apri("it")
    pg.goto(server + "/banco/panificazione")
    pg.wait_for_selector("#tipo")
    pg.select_option("#tipo", "pizza_napoletana")
    pg.fill("#n", "6")
    pg.fill("#ore", "7")
    pg.fill("#tamb", "25")
    pg.click("form button[type=submit]")
    # aspetto il testo del risultato nuovo, non un risultato precedente già in pagina
    pg.wait_for_function("document.body.innerText.indexOf(\"per litro d'acqua\")>=0")
    testo = pg.inner_text("body")
    assert "3 g di lievito di birra per litro d'acqua" in testo and "conversione derivata" in testo
    _foto(pg, "11-napoletana-stg.png")
    pg.fill("#tamb", "8")
    pg.click("form button[type=submit]")
    pg.wait_for_function("document.body.innerText.indexOf('Stima non disponibile a questa temperatura')>=0")
    assert "da decidere al banco" in pg.inner_text("body")
    _foto(pg, "12-napoletana-8-gradi.png")
    assert not pg.errori, pg.errori
