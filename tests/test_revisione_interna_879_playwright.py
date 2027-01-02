"""Revisione interna della PR #879 (P2-5) nel browser vero, telefono 412×915, pagina /chiedi-nuovo.

Lo stream ha già mandato un evento di QUESTA domanda (qui un solo «attesa», il battito del server) e poi si chiude
senza testo: la pagina NON rifà la domanda su /chiedi (doppio costo, doppia quota) ma dice che la risposta non è
arrivata, con «Riprova». Controprova: se lo stream non parte (500, nessun evento) il ripiego su /chiedi resta.

Postgres VERO usa-e-getta, pagine vere servite da Flask; lo stream è simulato con page.route, nessuna AI, nessuna
rete esterna. Senza Playwright/Chromium o senza PostgreSQL i test vengono saltati."""
import json

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

import ai_gateway as GW  # noqa: E402
from quaderno_account_ambiente import pg_q  # noqa: E402,F401
from test_onesta_utente_playwright import (  # noqa: E402,F401
    _senza_scroll_orizzontale, _telefono, browser, s, srv)


def _conta_chiedi(p):
    viste = []
    p.on("request", lambda r: viste.append(r.url) if r.url.split("?")[0].endswith("/chiedi") else None)
    return viste


def test_dopo_un_evento_dello_stream_niente_ripiego_su_chiedi(browser, s, monkeypatch):  # noqa: F811
    monkeypatch.setattr(GW, "_anthropic_call", lambda *a, **k: pytest.fail("/chiedi chiamato: doppia domanda"))
    ctx, p, errori = _telefono(browser, s)
    viste = _conta_chiedi(p)
    p.route("**/chiedi/stream**", lambda route: route.fulfill(
        status=200, content_type="text/event-stream", body="data: " + json.dumps({"tipo": "attesa"}) + "\n\n"))
    p.goto(s["base"] + "/chiedi-nuovo?lang=it")
    p.fill("#domanda", "Perché la ganache si separa?")
    p.click("#invia")
    p.wait_for_selector(".bolla--errore")
    err = p.inner_text(".bolla--errore")
    assert "La risposta non è arrivata: la connessione si è interrotta. Riprova." in err
    assert p.locator(".bolla--errore .bolla--errore-retry").count() == 1
    p.wait_for_timeout(500)
    assert viste == []
    _senza_scroll_orizzontale(p)
    assert errori == []
    ctx.close()


def test_stream_che_non_parte_ripiega_ancora_su_chiedi(browser, s, monkeypatch):  # noqa: F811
    def call(model, messages, **k):
        return {"content": [{"type": "text", "text": "Risposta simulata del percorso bloccante, abbastanza lunga."}],
                "stop_reason": "end_turn"}, {}
    monkeypatch.setattr(GW, "_anthropic_call", call)
    ctx, p, errori = _telefono(browser, s)
    viste = _conta_chiedi(p)
    p.route("**/chiedi/stream**", lambda route: route.fulfill(status=500, body="{}", content_type="application/json"))
    p.goto(s["base"] + "/chiedi-nuovo?lang=it")
    p.fill("#domanda", "Perché la ganache si separa?")
    p.click("#invia")
    p.wait_for_function("document.querySelector('.bolla--matter') && "
                        "document.querySelector('.bolla--matter').innerText.indexOf('percorso bloccante') >= 0")
    assert len(viste) == 1
    assert errori == []
    ctx.close()
