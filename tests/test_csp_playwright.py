"""CSP minima (PR sicurezza-admin) nel browser vero: le pagine principali si aprono senza NESSUNA
violazione della CSP bloccante in console. I messaggi «report-only» della CSP di sola misura
(script-src 'self') non bloccano niente: si contano e si stampano, non fanno fallire il test.

App vera (app.py) servita da werkzeug, senza database; richieste verso altri siti interrotte.
Senza Playwright o senza Chromium il test viene saltato (in CI non c'è)."""
import os
import threading

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

CHIAVE = "chiave-prova-csp-playwright-5d2e"
PAGINE = ["/nuovo", "/chiedi-nuovo", "/causa-nuovo", "/menu", "/menu-nuovo", "/haccp/oggi",
          "/account", "/admin/accesso"]
PAGINE_ADMIN = ["/admin/accesso", "/hq", "/admin/build"]


@pytest.fixture(scope="module")
def server():
    os.environ.setdefault("ADMIN_SECRET", CHIAVE)
    from werkzeug.serving import make_server
    import app as A
    srv = make_server("127.0.0.1", 0, A.app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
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


def _apri(browser, server, percorsi, prima=None):
    ctx = browser.new_context(locale="it-IT")
    ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(server) else r.abort())
    pg = ctx.new_page()
    pg.set_default_timeout(8000)
    bloccanti, misura = {}, {}
    def console(m):
        t = m.text
        if "Content Security Policy" not in t and "Content-Security-Policy" not in t:
            return
        solo_misura = "report-only" in t.lower() or "[report only]" in t.lower()
        (misura if solo_misura else bloccanti).setdefault(pg.url, []).append(t)
    pg.on("console", console)
    if prima:
        prima(pg)
    for p in percorsi:
        pg.goto(server + p, wait_until="load")
        pg.wait_for_timeout(600)
    ctx.close()
    return bloccanti, misura


def test_pagine_principali_senza_violazioni_csp(browser, server):
    bloccanti, misura = _apri(browser, server, PAGINE)
    print("\n[CSP di sola misura] report per pagina:",
          {k.replace(server, ""): len(v) for k, v in misura.items()})
    assert bloccanti == {}, bloccanti


def test_pagine_admin_con_sessione_senza_violazioni_csp(browser, server):
    def entra(pg):
        pg.goto(server + "/admin/accesso")
        pg.fill("#chiave", os.environ["ADMIN_SECRET"])
        pg.click("button[type=submit]")
        pg.wait_for_load_state("load")
    import admin_auth
    orig = (admin_auth.conta_tentativo_accesso,)
    admin_auth.conta_tentativo_accesso = lambda *a, **k: (True, 900)   # niente DB per il limite
    try:
        bloccanti, misura = _apri(browser, server, PAGINE_ADMIN, prima=entra)
    finally:
        admin_auth.conta_tentativo_accesso = orig[0]
    print("\n[CSP di sola misura] admin:", {k.replace(server, ""): len(v) for k, v in misura.items()})
    assert bloccanti == {}, bloccanti
