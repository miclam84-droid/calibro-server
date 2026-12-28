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
from test_haccp_t1_locale import EMAIL, SESS, _invito_sql, amb, base, membro  # noqa: E402,F401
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


@pytest.mark.parametrize("lingua", ["it", "en", "es"])
def test_senza_accesso_il_token_d_invito_non_si_perde(browser, srv, lingua):
    """Revisione interna #873 (P2): chi apre il link senza aver fatto l'accesso non perde l'invito.
    Il token esce dall'indirizzo, resta in sessionStorage (solo questa scheda), NON va al server
    prima dell'accesso; dopo l'accesso, tornando alla pagina nella stessa scheda, si accetta."""
    tok, _iid = _invito_sql(amb_db(), 1, ruolo="verificatore", email=EMAIL[10], creato_da=1, n="pw-" + lingua)
    ctx, p, reg = _telefono(browser, srv, lingua, None)
    p.goto(srv + "/account/persone#invito=" + tok)
    p.wait_for_selector("#pe-msg:not([hidden])")
    assert p.evaluate("location.hash") == ""
    assert p.evaluate("sessionStorage.getItem('matter_invito_locale')") == tok
    assert p.query_selector("#pe-accetta") is None
    assert {"it": "accedi", "en": "sign in", "es": "inicia sesión"}[lingua] in p.text_content("#pe-msg").lower()
    _controlli_telefono(p)
    assert not any("/v1/" in u for u in reg["url"])                    # niente al server prima dell'accesso
    # «accesso» fatto (stessa scheda), si torna alla pagina senza frammento
    p.evaluate("t => localStorage.setItem('matter_token', t)", SESS[10])
    p.goto(srv + "/account/persone")
    p.wait_for_selector("#pe-accetta")
    _controlli_telefono(p)
    p.click("#pe-accetta")
    p.wait_for_selector("#pe-esci")
    assert membro(amb_db(), 1, 10) is not None
    assert p.evaluate("sessionStorage.getItem('matter_invito_locale')") is None
    assert all(tok not in u for u in reg["url"])                       # mai in un indirizzo
    assert reg["errori"] == []
    ctx.close()


def test_con_accesso_il_token_resta_anche_ricaricando_la_pagina(browser, srv):
    """Con l'accesso già fatto: il link si apre, la pagina si ricarica prima di accettare (il
    frammento non c'è più) e l'invito resta; dopo un 404 il token si dimentica."""
    tok, _iid = _invito_sql(amb_db(), 1, ruolo="operatore", email=EMAIL[10], creato_da=1, n="pw-ricarica")
    ctx, p, reg = _telefono(browser, srv, "it", SESS[10])
    p.goto(srv + "/account/persone#invito=" + tok)
    p.wait_for_selector("#pe-accetta")
    p.reload()
    p.wait_for_selector("#pe-accetta")
    sql(amb_db(), "UPDATE locale_invito SET revocato_il = now(), email_hmac = NULL, email_mascherata = NULL "
                  "WHERE id = %s", (_iid,))
    p.click("#pe-accetta")
    p.wait_for_selector("#pe-msg.err")
    assert p.evaluate("sessionStorage.getItem('matter_invito_locale')") is None
    assert p.query_selector("#pe-accetta") is None
    assert all(tok not in u for u in reg["url"])
    ctx.close()


def test_titolare_chiude_il_locale_con_il_nome_esatto(browser, srv):
    ctx, p, reg = _telefono(browser, srv, "it", SESS[1])
    p.goto(srv + "/account/persone")
    p.click("#pe-apri-1")
    p.wait_for_selector("#pe-chiudi")
    _controlli_telefono(p)
    p.fill("#pe-chiudi-nome", "Forno sbagliato")
    p.click("#pe-chiudi-si")
    p.wait_for_selector("#pe-msg.err")
    assert "nome esatto" in p.text_content("#pe-msg")
    p.fill("#pe-chiudi-nome", "Forno A")
    p.click("#pe-chiudi-si")
    p.wait_for_selector("#pe-nuovo")
    assert p.query_selector("#pe-apri-1") is None
    assert sql(amb_db(), "SELECT chiuso_il IS NOT NULL FROM locale WHERE id = 1") == [(True,)]
    assert reg["errori"] == []
    ctx.close()


def test_chi_non_e_titolare_non_vede_chiudi(browser, srv):
    ctx, p, _reg = _telefono(browser, srv, "it", SESS[2])
    p.goto(srv + "/account/persone")
    p.click("#pe-apri-1")
    p.wait_for_selector("#pe-esci")
    assert p.query_selector("#pe-chiudi") is None
    ctx.close()


def test_regola2_su_un_altro_titolare_nessun_cambio_di_ruolo_ne_rimuovi(browser, srv):
    """Regola 2 (decisione del titolare 28/12): con due titolari la pagina dell'1 non offre «Cambia
    ruolo» né «Rimuovi» sulla riga dell'altro titolare; li offre sulla propria riga (solo il cambio
    di ruolo: per uscire c'è «Esci») e sugli altri membri."""
    from test_haccp_t1_locale import prepara
    prepara(amb_db(), secondo_titolare=True)
    m1, m9, m10 = (membro(amb_db(), 1, n) for n in (1, 9, 10))
    ctx, p, reg = _telefono(browser, srv, "it", SESS[1])
    p.goto(srv + "/account/persone")
    p.click("#pe-apri-1")
    p.wait_for_selector("#pe-ruolo-%d" % m9)
    assert p.query_selector("#pe-ruolo-%d" % m10) is None
    assert p.query_selector("#pe-ruolo-%d" % m1) is not None
    righe = p.evaluate("""() => Array.from(document.querySelectorAll('.pe-membro')).map(r => ({
        t: r.querySelector('.pe-chip').textContent, rimuovi: Array.from(r.querySelectorAll('button'))
        .some(b => b.textContent.trim() === 'Rimuovi'), tu: r.textContent.indexOf('(tu)') >= 0}))""")
    titolari = [x for x in righe if x["t"].startswith("Titolare")]
    assert len(titolari) == 2 and not any(x["rimuovi"] for x in titolari), titolari
    assert any(x["rimuovi"] for x in righe if not x["t"].startswith("Titolare"))
    _controlli_telefono(p)
    assert reg["errori"] == []
    ctx.close()


_DB = {}


@pytest.fixture(autouse=True)
def _ricorda_db(amb):  # noqa: F811
    _DB["nuova"] = amb
    yield


def amb_db():
    return _DB["nuova"]
