"""HACCP T1: schermata «Persone» (/account/persone) nel browser vero, telefono 412×915 (TEST-4).

Pagina e API vere servite da Flask (werkzeug in un thread), Postgres usa e getta (ambiente di
tests/test_haccp_t1_locale.py). Niente rete esterna: ogni richiesta fuori dal server di prova è
bloccata. Prove: IT/EN/ES, niente scorrimento orizzontale, ogni elemento toccabile ≥ 44 px, crea
locale → invita → link nel frammento → accetta da un altro account, il token esce dall'indirizzo,
senza account solo l'invito ad accedere. Senza Playwright/Chromium o PostgreSQL i test si saltano.
"""
import json
import threading

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from haccp_t1_ambiente import pg_haccp, sql  # noqa: E402,F401
from test_haccp_t1_locale import SESS, amb, base, membro  # noqa: E402,F401
from app import app as APP  # noqa: E402

TEL = {"viewport": {"width": 412, "height": 915}, "is_mobile": True, "has_touch": True}
TITOLI = {"it": "Persone", "en": "People", "es": "Personas"}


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
def srv(amb, monkeypatch):  # noqa: F811
    from werkzeug.serving import make_server
    server = make_server("127.0.0.1", 0, APP.wsgi_app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = "http://127.0.0.1:%d" % server.server_port
    monkeypatch.setenv("MATTER_BASE_URL", url)
    yield url
    server.shutdown()


def _telefono(browser, base_url, lingua="it", token=None):
    ctx = browser.new_context(**TEL)
    init = "localStorage.setItem('matter_lang', %s);" % json.dumps(lingua)
    if token:
        init += "localStorage.setItem('matter_token', %s);" % json.dumps(token)
    ctx.add_init_script(init)
    p = ctx.new_page()
    p.set_default_timeout(30000)
    reg = {"errori": [], "url": []}
    p.on("pageerror", lambda e: reg["errori"].append(str(e)))
    p.on("request", lambda r: reg["url"].append(r.url))
    p.route("**/*", lambda route: route.continue_() if route.request.url.startswith(base_url) else route.abort())
    return ctx, p, reg


def _controlli_telefono(p):
    assert p.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1")
    piccoli = p.evaluate("""() => Array.from(document.querySelectorAll('a, button, select, input'))
        .filter(e => e.offsetParent !== null)
        .map(e => { const r = e.getBoundingClientRect(); return {t: e.textContent || e.id, h: r.height, w: r.width}; })
        .filter(x => x.h < 44 || x.w < 44)""")
    assert piccoli == [], piccoli


@pytest.mark.parametrize("lingua", ["it", "en", "es"])
def test_titolare_crea_e_invita_poi_l_invitato_accetta(browser, srv, lingua):
    ctx, p, reg = _telefono(browser, srv, lingua, SESS[7])
    p.goto(srv + "/account/persone")
    p.wait_for_selector("#pe-nuovo")
    assert p.text_content("h1").strip() == TITOLI[lingua]
    _controlli_telefono(p)
    p.fill("#pe-nome", "Forno <b>di prova</b>")
    p.select_option("#pe-tipo", "panificio_pasticceria")
    p.click("#pe-crea")
    p.wait_for_selector("#pe-invita")
    assert "Forno <b>di prova</b>" in p.text_content("h2")          # testo, mai HTML
    _controlli_telefono(p)
    p.fill("#pe-email", "persona10@example.com")
    p.select_option("#pe-ruolo-inv", "verificatore")
    p.click("#pe-crea-invito")
    p.wait_for_selector("#pe-link")
    link = p.text_content("#pe-link").strip()
    assert link.startswith(srv + "/account/persone#invito=minv1_")
    _controlli_telefono(p)
    lid = sql(amb_db(), "SELECT id FROM locale WHERE creato_da = 7")[0][0]
    ctx.close()

    ctx2, p2, reg2 = _telefono(browser, srv, lingua, SESS[10])
    p2.goto(link)
    p2.wait_for_selector("#pe-accetta")
    assert p2.evaluate("location.hash") == ""                         # token tolto dall'indirizzo
    _controlli_telefono(p2)
    p2.click("#pe-accetta")
    p2.wait_for_selector("#pe-invita, #pe-esci")
    assert membro(amb_db(), lid, 10) is not None
    assert all("invito=" not in u for u in reg2["url"] if "#" not in u)   # mai nell'indirizzo di una richiesta
    assert all(u.startswith(srv) for u in reg["url"] + reg2["url"])
    assert reg["errori"] == [] and reg2["errori"] == []
    ctx2.close()


def test_senza_account_solo_invito_ad_accedere(browser, srv):
    ctx, p, reg = _telefono(browser, srv, "it", None)
    p.goto(srv + "/account/persone")
    p.wait_for_selector("#pe-msg:not([hidden])")
    assert "Accedi" in p.text_content("#pe-msg")
    assert p.query_selector("#pe-nuovo") is None
    assert not any("/v1/locali" in u for u in reg["url"])
    ctx.close()


def test_operatore_vede_persone_ma_non_invita_ne_rimuove(browser, srv):
    ctx, p, reg = _telefono(browser, srv, "it", SESS[3])
    p.goto(srv + "/account/persone")
    p.click("#pe-apri-1")
    p.wait_for_selector("#pe-esci")
    assert p.query_selector("#pe-invita") is None
    assert p.query_selector("text=Rimuovi") is None and p.query_selector("select") is None
    assert "(tu)" in p.text_content("#pe-vista")
    _controlli_telefono(p)
    ctx.close()


_DB = {}


@pytest.fixture(autouse=True)
def _ricorda_db(amb):  # noqa: F811
    _DB["nuova"] = amb
    yield


def amb_db():
    return _DB["nuova"]
