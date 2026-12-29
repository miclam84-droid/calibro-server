"""PR chat-mai-vuote nel browser vero, telefono 412×915 (TEST-4), pagina /chiedi-nuovo.

Lo strumento ha già mostrato il suo risultato (anteprima della carta) e la continuazione torna senza testo
due volte: l'anteprima resta, e sotto compare il messaggio del server («Il risultato dello strumento è qui
sopra, ma la spiegazione non è arrivata…») col codice di riferimento e la quota rimborsata. Prima la pagina
chiudeva muta (il widget contava come risposta) e metteva una risposta vuota nella storia.

Postgres VERO usa-e-getta, pagine e API vere servite da Flask; AI SIMULATA, nessuna rete esterna.
Domanda sintetica. Senza Playwright/Chromium o senza PostgreSQL i test vengono saltati."""
import pytest

sync_api = pytest.importorskip("playwright.sync_api")

import ai_gateway as GW  # noqa: E402
from quaderno_account_ambiente import pg_q  # noqa: E402,F401
from test_onesta_utente_playwright import (  # noqa: E402,F401
    _righe_trial, _senza_scroll_orizzontale, _telefono, browser, s, srv)


def test_anteprima_resta_e_la_risposta_mancante_si_dice(browser, s, monkeypatch):  # noqa: F811
    chiamate = []

    def stream(model, messages, **k):
        chiamate.append(bool(k.get("tools")))
        if len(chiamate) == 1:
            yield {"tipo": "tool_inizio", "name": "componi_menu"}
            yield {"tipo": "tool_use", "id": "tu1", "name": "componi_menu",
                   "input": {"titolo": "Carta sintetica", "voci": [{"nome": "Piatto sintetico", "prezzo": "9"}]}}
            yield {"tipo": "stop", "stop_reason": "tool_use"}
        else:
            yield {"tipo": "stop", "stop_reason": "end_turn"}        # continuazione senza testo
    monkeypatch.setattr(GW, "_anthropic_stream", stream)
    ctx, p, errori = _telefono(browser, s)
    p.goto(s["base"] + "/chiedi-nuovo?lang=it")
    p.fill("#domanda", "Preparami una carta sintetica di prova con un piatto.")
    p.click("#invia")
    p.wait_for_selector(".bolla--errore")
    err = p.inner_text(".bolla--errore")
    assert "Il risultato dello strumento è qui sopra, ma la spiegazione non è arrivata" in err
    assert "Codice di riferimento: " in err
    assert "La domanda non è stata conteggiata tra quelle gratuite di oggi." in err
    assert p.locator(".menu-ant").count() == 1                         # l'anteprima resta visibile
    assert "Piatto sintetico" in p.inner_text(".menu-ant")
    assert p.locator(".bolla--errore .bolla--errore-retry").count() == 1
    assert chiamate == [True, False, False] and _righe_trial(s) == 0
    _senza_scroll_orizzontale(p)
    assert errori == []
    ctx.close()
