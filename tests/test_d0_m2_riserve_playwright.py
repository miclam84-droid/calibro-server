"""Riserve del revisore su M2 (25/12) nel browser vero, telefono 390×844.

  riserva 1: il link col frammento (#richiesta=) apre il consenso e l'id non arriva MAI al server
             (nessuna richiesta HTTP lo porta nell'indirizzo; il registro del server di prova
             non lo vede);
  riserva 2: l'avviso dopo il reset compare su un dispositivo che NON ha fatto il reset (niente
             localStorage), e sparisce ovunque dopo la pagina Sicurezza;
  riserva 4: «Revoca tutti i collegamenti esterni» cliccata nella pagina, contro un rinnovo
             concorrente, nei due ordini forzati tenendo il lucchetto sul collegamento: la revoca
             prevale sempre (nessun token vivo alla fine).

Server e ambiente di tests/test_d0_m2_pagine_playwright.py (Flask vero in un thread, Postgres
locale usa e getta, rete esterna bloccata). Senza Playwright/Chromium o PostgreSQL: saltati.
"""
import threading
import time

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from test_cancella_account import pg  # noqa: E402,F401
from test_d0_m2_collegamento import amb, base, _avvia, _flusso, _sql, _uno, _rinnova  # noqa: E402,F401
from test_d0_m2_pagine_playwright import browser, _telefono  # noqa: E402,F401
from app import app as APP  # noqa: E402


@pytest.fixture
def srv(amb):  # noqa: F811
    """Come in test_d0_m2_pagine_playwright, ma registra le righe di richiesta che il server riceve."""
    from werkzeug.serving import make_server, WSGIRequestHandler
    viste = []

    class Registra(WSGIRequestHandler):
        def log_request(self, *a, **k):
            viste.append(self.requestline)

    server = make_server("127.0.0.1", 0, APP.wsgi_app, threaded=True, request_handler=Registra)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    server.viste = viste
    yield server
    server.shutdown()


def _url(server):
    return "http://127.0.0.1:%d" % server.server_port


def _in_coda(nuova, n, limite=15.0):
    """Aspetta che `n` sessioni del database siano ferme su un lucchetto (la richiesta è arrivata
    ed è in coda dietro il lucchetto, non solo partita dal browser)."""
    fine = time.time() + limite
    while time.time() < fine:
        if _uno(nuova, "SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock'") >= n:
            return
        time.sleep(0.05)
    raise AssertionError("richieste non arrivate in coda sul lucchetto")


def _tutto_revocato(nuova, cid):
    return (_uno(nuova, "SELECT stato FROM collegamento WHERE id = %s", (cid,)) == "revocato"
            and _uno(nuova, "SELECT count(*) FROM collegamento_token WHERE collegamento_id = %s "
                            "AND revocato_il IS NULL", (cid,)) == 0)


# ═══════════════════ riserva 1 ═══════════════════

def test_r1_link_col_frammento_l_id_non_arriva_al_server(browser, srv, amb):  # noqa: F811
    r, _v = _avvia(attivita="att-frammento")
    pagina = r.get_json()["pagina"]
    rid = r.get_json()["richiesta_id"]
    assert pagina == "/collega#richiesta=" + rid
    ctx, p, reg = _telefono(browser, _url(srv))
    p.goto(_url(srv) + pagina)
    p.wait_for_selector("#cl-consenso:not([hidden])")
    assert "Bar att-frammento" in p.inner_text("#cl-consenso")
    assert "richiesta" not in p.url and rid not in p.url                       # tolto da barra e cronologia
    p.click("#cl-si")
    p.wait_for_selector("#cl-ritorno:not([hidden])")
    assert not [u for u in reg["url"] if rid in u]                             # nessuna richiesta HTTP lo porta
    assert srv.viste and not [v for v in srv.viste if rid in v]                # il server non l'ha mai visto
    # A1 R1: la conferma registra il consenso sulla richiesta; il collegamento nasce allo scambio
    assert _uno(amb, "SELECT count(*) FROM collegamento_richiesta WHERE cifra_attivita_id = 'att-frammento' "
                     "AND confermata_da = 1") == 1
    assert not reg["errori"]
    ctx.close()


# ═══════════════════ riserva 2 ═══════════════════

def test_r2_avviso_dal_server_su_un_altro_dispositivo(browser, srv, amb):  # noqa: F811
    _flusso()
    _sql(amb, "INSERT INTO collegamento_avviso_reset (user_id) VALUES (1)")    # come dopo reset-conferma
    ctx, p, reg = _telefono(browser, _url(srv), lingua="it")                   # niente localStorage dell'avviso
    p.goto(_url(srv) + "/account")
    p.wait_for_selector("#acc-avviso-reset:not([hidden])")
    assert "restano collegati" in p.inner_text("#acc-avviso-reset")
    p.click("#acc-avviso-reset a")
    p.wait_for_url("**/account/sicurezza")
    p.wait_for_function("document.getElementById('si-conta').textContent.indexOf('1') >= 0")
    fine = time.time() + 10
    while time.time() < fine and _uno(amb, "SELECT count(*) FROM collegamento_avviso_reset") != 0:
        time.sleep(0.05)
    assert _uno(amb, "SELECT count(*) FROM collegamento_avviso_reset") == 0    # visto: tolto sul server
    ctx.close()
    ctx2, p2, _r = _telefono(browser, _url(srv), lingua="it")                  # un terzo dispositivo
    p2.goto(_url(srv) + "/account")
    p2.wait_for_load_state("networkidle")
    assert p2.locator("#acc-avviso-reset").is_hidden()
    assert not reg["errori"]
    ctx2.close()


# ═══════════════════ riserva 4 ═══════════════════

def _pagina_sicurezza_pronta(browser, srv):  # noqa: F811
    ctx, p, reg = _telefono(browser, _url(srv))
    p.goto(_url(srv) + "/account/sicurezza")
    p.wait_for_function("document.getElementById('si-conta').textContent.indexOf('1') >= 0")
    p.click("#si-apri")
    return ctx, p, reg


def test_r4_rinnovo_prima_poi_revoca_dalla_pagina_la_revoca_prevale(browser, srv, amb):  # noqa: F811
    cid, tok = _flusso(attivita="att-o1")
    ctx, p, reg = _pagina_sicurezza_pronta(browser, srv)
    tieni = amb()
    tieni.cursor().execute("SELECT id FROM collegamento WHERE id = %s FOR UPDATE", (cid,))
    esiti = {}
    t = threading.Thread(target=lambda: esiti.__setitem__("rinnovo", _rinnova(tok)))
    t.start()
    _in_coda(amb, 1)                                   # il rinnovo è in coda per primo
    p.click("#si-conferma")                            # poi la revoca totale dalla pagina
    _in_coda(amb, 2)
    tieni.commit()
    tieni.close()
    t.join(30)
    p.wait_for_selector("#si-msg:not([hidden])")
    assert "revocati: 1" in p.inner_text("#si-msg")
    rinnovo = esiti["rinnovo"]
    assert rinnovo.status_code == 200                  # il rinnovo è passato per primo…
    assert _tutto_revocato(amb, cid)                   # …ma la revoca uccide anche il token appena emesso
    assert _rinnova(rinnovo.get_json()["token"]).status_code == 401
    assert _rinnova(tok).status_code == 401
    assert not reg["errori"]
    ctx.close()


def test_r4_revoca_dalla_pagina_prima_poi_rinnovo_nessun_token_nuovo(browser, srv, amb):  # noqa: F811
    cid, tok = _flusso(attivita="att-o2")
    prima = _uno(amb, "SELECT count(*) FROM collegamento_token")
    ctx, p, reg = _pagina_sicurezza_pronta(browser, srv)
    tieni = amb()
    tieni.cursor().execute("SELECT id FROM collegamento WHERE id = %s FOR UPDATE", (cid,))
    p.click("#si-conferma")                            # la revoca totale dalla pagina è in coda per prima
    _in_coda(amb, 1)
    esiti = {}
    t = threading.Thread(target=lambda: esiti.__setitem__("rinnovo", _rinnova(tok)))
    t.start()
    _in_coda(amb, 2)
    tieni.commit()
    tieni.close()
    t.join(30)
    p.wait_for_selector("#si-msg:not([hidden])")
    assert "revocati: 1" in p.inner_text("#si-msg")
    rinnovo = esiti["rinnovo"]
    assert rinnovo.status_code == 401 and rinnovo.get_json()["codice"] == "collegamento_revocato"
    assert _uno(amb, "SELECT count(*) FROM collegamento_token") == prima      # nessun token nuovo
    assert _tutto_revocato(amb, cid)
    assert not reg["errori"]
    ctx.close()
