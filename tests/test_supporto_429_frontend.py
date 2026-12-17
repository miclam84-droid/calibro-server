"""Supporto (rilievo del revisore 17/12): quando /v1/supporto risponde 429 l'utente deve
leggere il messaggio del server, non «Richiesta inviata». Funzioni VERE estratte da
static/matter.js e templates/help.html, eseguite con node e un fetch finto."""
from js_funzioni import esegui, estrai_funzione, leggi

MSG = "Hai inviato troppi messaggi al supporto in poco tempo. Aspetta un minuto e riprova."
R429 = {"status": 429, "corpo": {"errore": "troppe_richieste", "messaggio": MSG}}
R200 = {"status": 200, "corpo": {"risposta": "Ecco come fare."}}


def _app_js():
    t = leggi("static/matter.js")
    return estrai_funzione(t, "function chiudiSupporto(") + "\n" + estrai_funzione(t, "async function inviaSupporto(")


_APP_CORPO = """
document.getElementById('sup-testo').value = 'aiuto';
await inviaSupporto();
esito({fb: document.getElementById('sup-fb').textContent,
       testo: document.getElementById('sup-testo').value,
       btn_disabilitato: document.getElementById('sup-btn-inv').disabled,
       chiusura_programmata: _timer.length > 0, chiamate: _chiamate.length});
"""


def test_app_429_mostra_il_messaggio_del_server():
    e = esegui(_app_js(), _APP_CORPO, R429)
    assert e["fb"] == MSG
    assert e["testo"] == "aiuto"                 # il testo resta: si può riprovare
    assert e["chiusura_programmata"] is False    # il riquadro non si chiude da solo
    assert e["btn_disabilitato"] is False
    assert e["chiamate"] == 1


def test_app_200_invariato():
    e = esegui(_app_js(), _APP_CORPO, R200)
    assert e["fb"] == "Ecco come fare."
    assert e["testo"] == ""
    assert e["chiusura_programmata"] is True


def _help_js():
    return estrai_funzione(leggi("templates/help.html"), "async function inviaRichiestaSupporto(")


_HELP_CORPO = """
document.getElementById('support-text').value = 'aiuto';
await inviaRichiestaSupporto();
const b = document.querySelector('.support-btn');
esito({reply: document.getElementById('support-reply').textContent,
       btn: b.textContent, btn_disabilitato: b.disabled});
"""


def test_help_429_mostra_il_messaggio_del_server():
    e = esegui(_help_js(), _HELP_CORPO, R429)
    assert e["reply"] == MSG
    assert e["btn"] == "Riprova"
    assert e["btn_disabilitato"] is False


def test_help_200_invariato():
    e = esegui(_help_js(), _HELP_CORPO, R200)
    assert e["reply"] == "Ecco come fare."
    assert e["btn"] == "Inviato ✓"
