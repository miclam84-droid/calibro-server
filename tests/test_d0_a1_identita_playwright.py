"""D0 A1: pagina di consenso (collega.html) nel browser vero, telefono 390×844 (§6, Playwright).

Email della sessione visibile (R5), «Non è il tuo account?», riquadro, titolo e pulsante della
sostituzione (R3), «No» → POST /v1/collegamento/annulla, messaggio fisso del 409 account_diverso.
Pagine e API vere (werkzeug in un thread), Postgres locale usa e getta. Niente rete esterna.
"""
import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from test_cancella_account import pg  # noqa: E402,F401
from test_d0_m2_collegamento import amb, base, _avvia, _flusso, _uno, S1, S2  # noqa: E402,F401
from app import app as APP  # noqa: E402
from test_d0_m2_pagine_playwright import browser, srv, _telefono, _senza_scorrimento_orizzontale  # noqa: E402,F401


def test_pagina_account_visibile_non_sei_tu_e_no_chiama_annulla(browser, srv, amb):  # noqa: F811
    r, _v = _avvia(attivita="att-pw1")
    rid = r.get_json()["richiesta_id"]
    ctx, p, reg = _telefono(browser, srv, token=S2)
    p.goto(srv + "/collega#richiesta=" + rid)
    p.wait_for_selector("#cl-consenso:not([hidden])")
    testo = p.inner_text("#cl-consenso")
    assert "due@example.com" in testo                                     # l'account della sessione
    assert "Non è il tuo account? Esci e accedi con quello giusto." in p.inner_text("#cl-non-tu")
    assert p.get_attribute("#cl-non-tu", "href") == "/account"
    assert "identificativo anonimo" in p.inner_text("#cl-riceve") and "du•••@example.com" in p.inner_text("#cl-riceve")
    assert p.is_hidden("#cl-sost") and p.is_hidden("#cl-ritorno")         # richiesta ordinaria
    assert "due@example.com" not in p.url                                 # mai nell'indirizzo
    assert "@" not in APP.test_client().get("/collega").get_data(as_text=True).replace("@example", "")
    _senza_scorrimento_orizzontale(p)
    p.click("#cl-no")
    p.wait_for_selector("#cl-msg:not([hidden])")
    assert "Non hai collegato niente" in p.inner_text("#cl-msg")
    assert [u for u in reg["url"] if u.endswith("/v1/collegamento/annulla")]
    assert _uno(amb, "SELECT esito FROM collegamento_richiesta") == "annullata"
    assert not reg["errori"]
    ctx.close()


def test_pagina_sostituzione_titolo_riga_e_pulsante_propri(browser, srv, amb):  # noqa: F811
    r, _v = _avvia(attivita="att-pw2", sostituisci_account=True)
    rid = r.get_json()["richiesta_id"]
    ctx, p, reg = _telefono(browser, srv, token=S2)
    p.goto(srv + "/collega#richiesta=" + rid)
    p.wait_for_selector("#cl-consenso:not([hidden])")
    assert p.inner_text("#cl-titolo") == "Richiesta di SOSTITUZIONE dell'account Matter collegato"
    assert p.is_visible("#cl-sost")
    assert "quel collegamento sarà revocato" in p.inner_text("#cl-sost")
    assert "anche se poi, in Cifra, rispondi «No»" in p.inner_text("#cl-sost")
    assert p.inner_text("#cl-si") == "Sì, sostituisci e collega"
    _senza_scorrimento_orizzontale(p)
    p.click("#cl-si")
    p.wait_for_selector("#cl-ritorno:not([hidden])")
    assert "Consenso registrato" in p.inner_text("#cl-msg")
    assert _uno(amb, "SELECT confermata_da FROM collegamento_richiesta WHERE sostituisci_account") == 2
    assert not reg["errori"]
    ctx.close()


def test_pagina_409_account_diverso_messaggio_fisso(browser, srv, amb):  # noqa: F811
    _flusso(sess=S1, attivita="att-pw3")                                  # attività già collegata (accettata)
    r, _v = _avvia(attivita="att-pw3")
    rid = r.get_json()["richiesta_id"]
    ctx, p, reg = _telefono(browser, srv, token=S2)
    p.goto(srv + "/collega#richiesta=" + rid)
    p.wait_for_selector("#cl-consenso:not([hidden])")
    p.click("#cl-si")
    p.wait_for_selector("#cl-msg.err")
    assert p.inner_text("#cl-msg") == ("Questa attività di Cifra è collegata a un altro account Matter: "
                                       "hai fatto l'accesso con quello giusto?")
    assert p.is_hidden("#cl-consenso") and p.is_hidden("#cl-ritorno")
    assert "uno@example.com" not in p.content()                          # non rivela l'altro account
    assert _uno(amb, "SELECT count(*) FROM collegamento WHERE cifra_attivita_id = 'att-pw3'") == 1
    assert not reg["errori"]
    ctx.close()
