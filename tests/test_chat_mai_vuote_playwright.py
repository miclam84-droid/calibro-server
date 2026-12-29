"""PR chat-mai-vuote nel browser vero, telefono 412×915 (TEST-4), pagina /chiedi-nuovo.

Lo strumento ha già mostrato il suo risultato (anteprima della carta) e la continuazione resta senza testo
anche dopo tutta la catena (continuazione, istruzione esplicita, altro modello Anthropic): l'anteprima resta
ed è la risposta; sotto compare la riga onesta del server («La spiegazione non è arrivata: il menu qui sopra è
valido.»), senza «Riprova» (rigenererebbe e farebbe pagare di nuovo) e senza rimborso (revisione interna
#877, P2-2: proposta dello sviluppo in attesa del sì del titolare). Prima la pagina chiudeva muta.

Postgres VERO usa-e-getta, pagine e API vere servite da Flask; AI SIMULATA, nessuna rete esterna.
Domanda sintetica. Senza Playwright/Chromium o senza PostgreSQL i test vengono saltati."""
import pytest

sync_api = pytest.importorskip("playwright.sync_api")

import ai_gateway as GW  # noqa: E402
from quaderno_account_ambiente import pg_q  # noqa: E402,F401
from test_onesta_utente_playwright import (  # noqa: E402,F401
    _righe_trial, _senza_scroll_orizzontale, _telefono, browser, s, srv)


def test_anteprima_resta_e_la_spiegazione_mancante_si_dice_senza_riprova(browser, s, monkeypatch):  # noqa: F811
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
    p.wait_for_selector(".bolla--nota")
    nota = p.inner_text(".bolla--nota")
    assert nota == "La spiegazione non è arrivata: il menu qui sopra è valido."
    assert p.locator(".bolla--errore").count() == 0                     # nessun errore, nessun «Riprova»
    assert p.locator(".menu-ant").count() == 1                         # l'anteprima resta visibile
    assert "Piatto sintetico" in p.inner_text(".menu-ant")
    assert chiamate == [True, False, False, False] and _righe_trial(s) == 1   # conta una volta, nessun rimborso
    _senza_scroll_orizzontale(p)
    assert errori == []
    ctx.close()


def test_errore_dopo_il_testo_si_mostra_e_non_va_nella_storia(browser, s, monkeypatch):  # noqa: F811
    """Revisione interna #877 (P2-3): un errore che arriva DOPO del testo (rete caduta a metà) vuol dire
    risposta interrotta: la pagina lo mostra con «Riprova» invece di ignorarlo e salvare il testo a metà."""
    vera = "Testo sintetico che scorre sulla pagina, abbastanza lungo da superare la soglia, e poi"

    def stream(model, messages, **k):
        yield {"tipo": "testo", "delta": vera}
        raise ValueError("rete finta caduta a metà")
    monkeypatch.setattr(GW, "_anthropic_stream", stream)
    ctx, p, errori = _telefono(browser, s)
    p.goto(s["base"] + "/chiedi-nuovo?lang=it")
    p.fill("#domanda", "Domanda sintetica di prova per un testo interrotto.")
    p.click("#invia")
    p.wait_for_selector(".bolla--errore")
    assert p.locator(".bolla--errore .bolla--errore-retry").count() == 1
    _senza_scroll_orizzontale(p)
    assert errori == []
    ctx.close()
