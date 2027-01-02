"""HACCP T3a — PR-A: schermata «Oggi» nel browser vero, telefono 412×915 (TEST-4), con la T3a nel DB.

Prove: abbattitore con la partenza nel limite → la pagina chiede ingresso e uscita, «35 → 8 °C in 40 min»
dà «non valutabile» con l'avviso della partenza (mai verde); limite senza partenza → avviso sempre
visibile (IT/EN/ES); il titolare crea un punto di cottura dal modulo (temperatura minima al cuore e tempo
minimo) e l'operatore lo registra con i minuti; niente scorrimento orizzontale, tocchi ≥ 44 px.
Senza Playwright/Chromium o PostgreSQL i test si saltano.
"""
import pytest

sync_api = pytest.importorskip("playwright.sync_api")

import routes.registri_haccp as RH  # noqa: E402
from haccp_t3a_ambiente import pg_haccp, sql  # noqa: E402,F401
from test_haccp_t2_oggi_playwright import _controlli_telefono, _telefono, browser  # noqa: E402,F401
from test_haccp_t2_registri import ABBATTITORE, SESS  # noqa: E402
from test_haccp_t3a_registri import MOT, _soglia, amb, base  # noqa: E402,F401
from app import app as APP  # noqa: E402


@pytest.fixture
def srv(amb):  # noqa: F811
    import threading
    from werkzeug.serving import make_server
    server = make_server("127.0.0.1", 0, APP.wsgi_app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield "http://127.0.0.1:%d" % server.server_port, amb
    server.shutdown()


@pytest.mark.parametrize("lingua", ["it", "en", "es"])
def test_avviso_limite_senza_partenza_visibile(browser, srv, lingua):  # noqa: F811
    url, _nuova = srv
    ctx, p, reg = _telefono(browser, url, lingua, SESS[3])
    p.goto(url + "/haccp/oggi")
    sel = "#ho-avviso-senza_partenza-%d" % ABBATTITORE
    p.wait_for_selector(sel)
    assert p.text_content(sel) == RH.AVVISI["senza_partenza"][lingua]
    assert p.is_visible(sel)
    _controlli_telefono(p)
    assert reg["errori"] == []
    ctx.close()


def test_partenza_sotto_la_soglia_non_valutabile_con_avviso(browser, srv):  # noqa: F811
    url, nuova = srv
    assert _soglia(ABBATTITORE, {"origine": "scelta_osa", "max": 10.0, "tempo_max_min": 90, "inizio": 65.0,
                                 "misura": "cuore", "motivazione": MOT}).status_code == 200
    ctx, p, reg = _telefono(browser, url, "it", SESS[3])
    p.goto(url + "/haccp/oggi")
    p.wait_for_selector("#ho-vi-%d" % ABBATTITORE)
    assert p.query_selector("#ho-avviso-senza_partenza-%d" % ABBATTITORE) is None
    _controlli_telefono(p)
    p.tap("#ho-prep-%d" % ABBATTITORE); p.keyboard.type("ragù")
    p.tap("#ho-vi-%d" % ABBATTITORE); p.keyboard.type("35")
    p.tap("#ho-v-%d" % ABBATTITORE); p.keyboard.type("8")
    p.tap("#ho-min-%d" % ABBATTITORE); p.keyboard.type("40")
    p.tap("#ho-reg-%d" % ABBATTITORE)
    p.wait_for_selector("[id^=ho-ravviso-partenza_bassa-]")
    assert "non valutabile" in p.text_content("#ho-msg")
    assert sql(nuova, "SELECT valore_inizio::text, valore::text, esito FROM haccp_registrazione") == \
        [("35.0", "8.0", "non_valutabile")]
    assert sql(nuova, "SELECT count(*) FROM haccp_nc")[0][0] == 0
    assert "La misura non parte dal punto fissato nel limite" in p.text_content("[id^=ho-ravviso-partenza_bassa-]")
    _controlli_telefono(p)
    assert reg["errori"] == [] and len(reg["post"]) == 1
    ctx.close()


def test_titolare_crea_punto_cottura_e_operatore_registra(browser, srv):  # noqa: F811
    url, nuova = srv
    ctx, p, reg = _telefono(browser, url, "it", SESS[1])
    p.goto(url + "/haccp/oggi")
    p.wait_for_selector("#ho-cfg-tipo")
    p.select_option("#ho-cfg-tipo", "cottura")
    p.wait_for_selector("#ho-cfg-tmin")
    p.fill("#ho-cfg-nome", "Forno con sonda")
    p.check("#ho-cfg-s-osa")
    p.fill("#ho-cfg-min", "75")
    p.fill("#ho-cfg-tmin", "2")
    p.fill("#ho-cfg-mot", MOT)
    p.tap("#ho-cfg-salva")
    p.wait_for_function("document.querySelector('#ho-msg') && document.querySelector('#ho-msg').textContent === 'Fatto.'")
    pid, tmin, smin, misura = sql(nuova, "SELECT id, tempo_min_min, soglia_min::text, misura FROM haccp_punto "
                                         "WHERE tipo = 'cottura'")[0]
    assert (tmin, smin, misura) == (2, "75.0", "cuore")
    _controlli_telefono(p)
    ctx.close()
    ctx, p, reg = _telefono(browser, url, "it", SESS[3])
    p.goto(url + "/haccp/oggi")
    p.wait_for_selector("#ho-min-%d" % pid)
    p.tap("#ho-prep-%d" % pid); p.keyboard.type("salsiccia")
    p.tap("#ho-v-%d" % pid); p.keyboard.type("80")
    p.tap("#ho-min-%d" % pid); p.keyboard.type("3")
    p.tap("#ho-reg-%d" % pid)
    p.wait_for_function("document.querySelector('#ho-msg') && document.querySelector('#ho-msg').textContent.length > 0")
    assert "entro il limite del piano" in p.text_content("#ho-msg")
    assert sql(nuova, "SELECT tipo, valore::text, durata_min, esito FROM haccp_registrazione") == \
        [("cottura", "80.0", 3, "entro_limite")]
    _controlli_telefono(p)
    assert reg["errori"] == []
    ctx.close()
