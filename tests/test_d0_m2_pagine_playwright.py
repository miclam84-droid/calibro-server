"""D0 M2: pagine Collega, Collegamenti e Sicurezza nel browser vero, telefono 390×844.

Pagine e API vere servite da Flask (werkzeug in un thread), Postgres locale usa e getta (ambiente
di tests/test_d0_m2_collegamento.py). Niente rete esterna: ogni richiesta fuori dal server di
prova è bloccata. Senza Playwright/Chromium o senza PostgreSQL i test vengono saltati.
"""
import json
import threading

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from test_cancella_account import pg  # noqa: E402,F401
from test_d0_m2_collegamento import (amb, base, _avvia, _dettagli, _conferma, _flusso,  # noqa: E402,F401
                                     _sql, _uno, _rinnova, S1)
from app import app as APP  # noqa: E402

TEL = {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True}


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:
            pytest.skip("Chromium non disponibile: %s" % e)
        yield b
        b.close()


@pytest.fixture
def srv(amb):  # noqa: F811
    from werkzeug.serving import make_server
    server = make_server("127.0.0.1", 0, APP.wsgi_app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield "http://127.0.0.1:%d" % server.server_port
    server.shutdown()


def _telefono(browser, base_url, lingua="it", token=S1):
    ctx = browser.new_context(**TEL)
    init = "localStorage.setItem('matter_lang', %s);" % json.dumps(lingua)
    if token:
        init += "localStorage.setItem('matter_token', %s);" % json.dumps(token)
    ctx.add_init_script(init)
    p = ctx.new_page()
    p.set_default_timeout(30000)   # macchina condivisa: margine ampio
    reg = {"errori": [], "url": []}
    p.on("pageerror", lambda e: reg["errori"].append(str(e)))
    p.on("request", lambda r: reg["url"].append(r.url))
    p.route("**/*", lambda route: route.continue_() if route.request.url.startswith(base_url) else route.abort())
    return ctx, p, reg


def _senza_scorrimento_orizzontale(p):
    assert p.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1")


def test_collega_si_registra_il_consenso_e_toglie_la_richiesta_dall_indirizzo(browser, srv, amb):  # noqa: F811
    _flusso(attivita="att-gia")
    r, _v = _avvia(attivita="att-nuova")
    rid = r.get_json()["richiesta_id"]
    ctx, p, reg = _telefono(browser, srv)
    p.goto(srv + "/collega?richiesta=" + rid)
    p.wait_for_selector("#cl-consenso:not([hidden])")
    assert "richiesta" not in p.url                                  # tolta dalla barra e dalla cronologia
    testo = p.inner_text("#cl-consenso")
    for atteso in ("Collegare Cifra al tuo account Matter?", "Cifra", "Bar att-nuova", "Conto conto-1",
                   "leggere le tue ricette e i loro profili", "Ogni accesso viene registrato",
                   "non separa i dati per sede", "Bar att-gia — Conto conto-1",
                   "uno@example.com", "Non è il tuo account?", "un•••@example.com"):   # A1 R5
        assert atteso in testo, atteso
    _senza_scorrimento_orizzontale(p)
    p.click("#cl-si")
    p.wait_for_selector("#cl-ritorno:not([hidden])")
    assert "Consenso registrato" in p.inner_text("#cl-msg")
    assert p.get_attribute("#cl-ritorno", "href") == "https://cifra.example/torna?richiesta=" + rid
    # A1 R1: la conferma registra solo il consenso; il collegamento nasce allo scambio
    assert _uno(amb, "SELECT confermata_da FROM collegamento_richiesta WHERE cifra_attivita_id = 'att-nuova'") == 1
    assert _uno(amb, "SELECT count(*) FROM collegamento WHERE cifra_attivita_id = 'att-nuova'") == 0
    assert not reg["errori"]
    assert not [u for u in reg["url"] if "/v1/" in u and "?" in u]  # nessuna API con dati nell'indirizzo
    ctx.close()


def test_collega_in_inglese_senza_sessione_e_no(browser, srv, amb):  # noqa: F811
    r, _v = _avvia()
    rid = r.get_json()["richiesta_id"]
    ctx, p, _reg = _telefono(browser, srv, token=None)
    p.goto(srv + "/collega?richiesta=" + rid)
    p.wait_for_selector("#cl-accedi:not([hidden])")
    ctx.close()
    ctx, p, reg = _telefono(browser, srv, lingua="en")
    p.goto(srv + "/collega?richiesta=" + rid)
    p.wait_for_selector("#cl-consenso:not([hidden])")
    assert "Connect Cifra to your Matter account?" in p.inner_text("#cl-titolo")
    assert "does not separate data by location" in p.inner_text("#cl-avviso")
    p.click("#cl-no")
    p.wait_for_selector("#cl-msg:not([hidden])")                     # A1 R5: dopo POST /annulla
    assert "Nothing was connected" in p.inner_text("#cl-msg")
    assert _uno(amb, "SELECT count(*) FROM collegamento") == 0
    assert _uno(amb, "SELECT esito FROM collegamento_richiesta") == "annullata"
    assert not reg["errori"]
    ctx.close()


def test_collegamenti_scollega_e_sicurezza_revoca_tutti(browser, srv, amb):  # noqa: F811
    c1, t1 = _flusso(attivita="att-1")
    c2, _t2 = _flusso(attivita="att-2")
    _rinnova(t1)
    ctx, p, reg = _telefono(browser, srv)
    p.goto(srv + "/account/collegamenti")
    p.wait_for_selector(".co-card")
    assert p.locator(".co-card").count() == 2
    assert "Registro accessi" in p.inner_text("#co-elenco")
    _senza_scorrimento_orizzontale(p)
    p.locator(".co-card", has_text="Bar att-1").locator("button", has_text="Scollega").click()
    p.click("#co-si-%d" % c1)
    p.wait_for_selector("#co-msg:not([hidden])")
    p.wait_for_function("document.querySelectorAll('.co-chip.attivo').length === 1")
    assert _uno(amb, "SELECT stato FROM collegamento WHERE id = %s", (c1,)) == "revocato"
    p.goto(srv + "/account/sicurezza")
    p.wait_for_function("document.getElementById('si-conta').textContent.indexOf('1') >= 0")
    assert "Bar att-2" in p.inner_text("#si-lista")
    _senza_scorrimento_orizzontale(p)
    p.click("#si-apri")
    p.click("#si-conferma")
    p.wait_for_selector("#si-msg:not([hidden])")
    assert "revocati: 1" in p.inner_text("#si-msg")
    assert _uno(amb, "SELECT count(*) FROM collegamento WHERE stato = 'attivo'") == 0
    assert _uno(amb, "SELECT count(*) FROM collegamento_token WHERE revocato_il IS NULL") == 0
    assert not reg["errori"]
    ctx.close()


def test_account_mostra_collegamenti_e_avviso_dopo_il_reset(browser, srv, amb):  # noqa: F811
    ctx, p, _reg = _telefono(browser, srv, lingua="es")
    p.goto(srv + "/account")
    assert p.locator("#acc-avviso-reset").is_hidden()               # senza reset, niente avviso
    p.evaluate("localStorage.setItem('matter_avviso_reset', '1')")  # come dopo «Imposta la password»
    p.reload()
    p.wait_for_selector("#acc-avviso-reset:not([hidden])")
    assert "siguen conectados" in p.inner_text("#acc-avviso-reset")
    assert p.inner_text("#acc-collegamenti") == "Conexiones"
    p.click("#acc-avviso-reset a")
    p.wait_for_url("**/account/sicurezza")
    p.goto(srv + "/account")
    assert p.locator("#acc-avviso-reset").is_hidden()
    ctx.close()
