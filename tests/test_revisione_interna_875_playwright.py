"""Revisione interna della PR #875 nel browser vero, telefono 412×915 (TEST-4), pagina /chiedi-nuovo.

1. Ripiego su /chiedi con una risposta rimasta senza contenuto (rifiuto due volte): la pagina mostra il
   messaggio del server con il codice di riferimento e la quota rimborsata, non il testo generico.
2. Rifiuto arrivato dopo che il testo era già scorso: il testo resta, e sotto compare l'avviso
   «Risposta interrotta… Riprova» con il codice, invece di un testo troncato muto.

Postgres VERO usa-e-getta, pagine e API vere servite da Flask; AI SIMULATA, nessuna rete esterna.
Senza Playwright/Chromium o senza PostgreSQL i test vengono saltati."""
import pytest

sync_api = pytest.importorskip("playwright.sync_api")

import ai_gateway as GW  # noqa: E402
from quaderno_account_ambiente import pg_q  # noqa: E402,F401
from test_onesta_utente_playwright import (  # noqa: E402,F401
    _righe_trial, _senza_scroll_orizzontale, _telefono, browser, s, srv)


def test_chat_ripiego_risposta_vuota_mostra_il_messaggio_del_server(browser, s, monkeypatch):  # noqa: F811
    chiamate = []

    def call_rifiuto(model, messages, **k):
        chiamate.append(model)
        return {"content": [{"type": "text", "text": "<reasoning>"}], "stop_reason": "refusal"}, {}
    monkeypatch.setattr(GW, "_anthropic_call", call_rifiuto)
    ctx, p, errori = _telefono(browser, s)
    # lo stream non parte (500): la pagina ripiega sul percorso bloccante /chiedi
    p.route("**/chiedi/stream**", lambda route: route.fulfill(status=500, body="{}",
                                                              content_type="application/json"))
    p.goto(s["base"] + "/chiedi-nuovo?lang=it")
    p.fill("#domanda", "Perché la ganache si separa?")
    p.click("#invia")
    p.wait_for_selector(".bolla--errore")
    err = p.inner_text(".bolla--errore")
    assert "Non è arrivata una risposta utilizzabile a questa domanda" in err
    assert "Codice di riferimento: " in err
    assert "La domanda non è stata conteggiata tra quelle gratuite di oggi." in err
    assert "Il servizio di risposta non è disponibile in questo momento" not in err
    assert "<reasoning>" not in p.inner_text("#lista")
    assert p.locator(".bolla--errore .bolla--errore-retry").count() == 1
    assert len(chiamate) == 2 and _righe_trial(s) == 0
    _senza_scroll_orizzontale(p)
    assert errori == []
    ctx.close()


def test_chat_rifiuto_dopo_i_primi_token_mostra_l_avviso(browser, s, monkeypatch):  # noqa: F811
    testo = ("Il cioccolato si separa quando il grasso del burro di cacao esce dall'emulsione con "
             "l'acqua della panna, e poi")

    def stream_troncato(model, messages, **k):
        yield {"tipo": "testo", "delta": testo}
        yield {"tipo": "stop", "stop_reason": "refusal"}
    monkeypatch.setattr(GW, "_anthropic_stream", stream_troncato)
    ctx, p, errori = _telefono(browser, s)
    p.goto(s["base"] + "/chiedi-nuovo?lang=it")
    p.fill("#domanda", "Perché la ganache si separa?")
    p.click("#invia")
    p.wait_for_selector(".bolla--errore")
    err = p.inner_text(".bolla--errore")
    assert "Risposta interrotta: il testo qui sopra è incompleto, non usarlo. Riprova." in err
    assert "Codice di riferimento: " in err
    assert p.locator(".bolla--errore .bolla--errore-retry").count() == 1
    p.wait_for_function("document.querySelector('.bolla--matter') && "
                        "document.querySelector('.bolla--matter').innerText.indexOf('e poi') >= 0")
    assert _righe_trial(s) == 0
    _senza_scroll_orizzontale(p)
    assert errori == []
    ctx.close()
