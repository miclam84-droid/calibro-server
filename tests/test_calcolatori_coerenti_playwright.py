"""C3 «Calcolatori coerenti» nel browser vero (Playwright), telefono 412x915.

Le tre pagine toccate (Calcolatori, Panificazione, Cocktail) servite dall'app VERA (Flask, rotte vere,
nessuna AI, nessun database): stesso impasto (4 h a 24 °C → 16 °C) = 8 h nel calcolatore e nello
sbalzo; fuori 12-32 °C nessun numero; regole e fonti lette da /v1/regole-calcolo; niente gergo.
Screenshot in docs/sprint6/calcolatori-screenshot/ se la cartella esiste (solo per il revisore).
Senza Playwright o senza Chromium il test viene saltato."""
import os
import threading

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

FOTO = "/home/claude/docs/sprint6/calcolatori-screenshot"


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


@pytest.fixture()
def pagina(browser, server):
    ctx = browser.new_context(viewport={"width": 412, "height": 915}, locale="it-IT", is_mobile=True, has_touch=True)
    pg = ctx.new_page()
    pg.set_default_timeout(8000)
    errori = []
    pg.on("pageerror", lambda e: errori.append(str(e)))

    def instrada(route):
        u = route.request.url
        if u.startswith(server):
            return route.continue_()
        return route.abort()   # niente rete esterna
    pg.route("**/*", instrada)
    pg.errori = errori
    yield pg
    ctx.close()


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
    pg.wait_for_function("document.querySelector('#out .res-card') || !document.getElementById('state').hidden")


def test_calcolatore_lievitazione_8_ore_e_fonte(pagina, server):
    pg = pagina
    pg.goto(server + "/banco/calcolatori#c=q10_fermentazione")
    pg.wait_for_selector("#out .res-card")
    _calcola(pg, {"tempo_base_h": 4, "temp_ref_c": 24, "temp_reale_c": 16})
    pg.wait_for_selector("text=Tempo previsto (h)")
    riga = pg.locator(".res-row", has_text="Tempo previsto (h)")
    assert riga.locator(".res-v").inner_text().strip() == "8"
    testo = pg.inner_text("body")
    assert "Da dove viene il numero." in testo and "Salvadó" in testo
    # regole e fonti dal server, nel piè di pagina
    pg.wait_for_function("document.querySelectorAll('#regole li').length >= 6")
    assert "12 e 32 °C" in pg.inner_text("#regole")
    for parola in ("Mirino", "motore deterministico", "Hamelman", "Leva d'azione", "formule verificate"):
        assert parola not in testo, parola
    _niente_scroll_orizzontale(pg)
    _foto(pg, "01-calcolatori-lievitazione-8h.png")
    assert not pg.errori, pg.errori


def test_calcolatore_fuori_intervallo_nessun_numero(pagina, server):
    pg = pagina
    pg.goto(server + "/banco/calcolatori#c=q10_fermentazione")
    pg.wait_for_selector("#out .res-card")
    _calcola(pg, {"tempo_base_h": 2, "temp_ref_c": 24, "temp_reale_c": 4})
    pg.wait_for_selector("text=Fuori da 12–32 °C")
    assert pg.locator(".res-row", has_text="Tempo previsto").count() == 0
    _foto(pg, "02-calcolatori-fuori-intervallo.png")


def test_calcolatori_caffe_idratazione_vino(pagina, server):
    pg = pagina
    pg.goto(server + "/banco/calcolatori#c=estrazione_caffe")
    pg.wait_for_selector("#out .res-card")
    _calcola(pg, {"metodo": "filtro", "dose_g": 15, "bevanda_g": 250, "tds_perc": "1,35"})
    pg.wait_for_selector("text=Sovraestratto, forza nel box SCA.")
    assert "debole" not in pg.inner_text("#out").lower()
    assert "Dove sei" in pg.inner_text("#out")
    _foto(pg, "03-calcolatori-caffe-filtro.png")

    pg.goto(server + "/banco/calcolatori#c=idratazione_pane")
    pg.wait_for_selector("#out .res-card")
    _calcola(pg, {"farina_g": 1000, "acqua_g": 550})
    pg.wait_for_selector("text=Idratazione bassa")
    out = pg.inner_text("#out")
    assert "media-alta" not in out and "bersaglio" not in out and pg.locator("#out .mir").count() == 0
    _foto(pg, "04-calcolatori-idratazione-55.png")

    pg.goto(server + "/banco/calcolatori#c=temperatura_servizio_vino")
    pg.wait_for_selector("#out .res-card")
    _calcola(pg, {"tipo_vino": "bianco", "temp_attuale_c": 20, "metodo": "frigo"})
    pg.wait_for_selector("text=ci vogliono ore")
    out = pg.inner_text("#out")
    assert "Fuori dalla finestra" in out and "30 min" not in out
    _niente_scroll_orizzontale(pg)
    _foto(pg, "05-calcolatori-vino-frigo.png")
    assert not pg.errori, pg.errori


def test_calcolatori_regole_in_inglese(pagina, server):
    pg = pagina
    pg.goto(server + "/banco/calcolatori?lang=en")
    pg.wait_for_function("document.querySelectorAll('#regole li').length >= 6")
    assert "Valid from 12 to 32 °C" in pg.inner_text("#regole")
    assert pg.inner_text(".kind").strip().lower() == "calculators"
    _foto(pg, "06-calcolatori-en.png")


def test_panificazione_sbalzo_8_ore_e_biga(pagina, server):
    pg = pagina
    pg.goto(server + "/banco/panificazione")
    pg.wait_for_selector("#out .res-card")
    pg.fill("#tamb", "24")
    pg.fill("#ore", "8")
    pg.click("#form button[type=submit]")
    pg.wait_for_selector("#sb-go")
    pg.fill("#sb-temp", "16")
    pg.fill("#sb-ore", "4")
    pg.click("#sb-go")
    pg.wait_for_selector("#sb-out .acqua .n")
    assert pg.inner_text("#sb-out .acqua .n").strip() == "8 h"      # prima: 10,6 h
    assert "Hamelman" not in pg.inner_text("body") and "Q10" not in pg.inner_text("body")
    pg.wait_for_function("document.querySelectorAll('#regole li').length >= 2")
    _foto(pg, "07-panificazione-sbalzo-8h.png")

    pg.fill("#sb-temp", "5")
    pg.click("#sb-go")
    pg.wait_for_selector("#sb-out >> text=Niente numero.")
    assert "12–32 °C" in pg.inner_text("#sb-out")
    _foto(pg, "08-panificazione-sbalzo-fuori.png")

    pg.select_option("#metodo", "biga")
    pg.click("#form button[type=submit]")
    pg.wait_for_selector(".pre")
    riga = pg.locator(".res-row", has_text="Lievito fresco")
    assert "da decidere al banco" in riga.inner_text()
    assert "Lievito nel prefermento" in pg.inner_text(".pre")
    _niente_scroll_orizzontale(pg)
    _foto(pg, "09-panificazione-biga.png")
    assert not pg.errori, pg.errori


def test_cocktail_diluizione_orientativa(pagina, server):
    pg = pagina
    pg.goto(server + "/banco/cocktail")
    pg.wait_for_function("document.querySelectorAll('#regole li').length >= 1")
    testo = pg.inner_text("body")
    assert "orientativ" in pg.inner_text("#regole") and "Arnold" not in testo
    _niente_scroll_orizzontale(pg)
    _foto(pg, "10-cocktail.png")
    assert not pg.errori, pg.errori
