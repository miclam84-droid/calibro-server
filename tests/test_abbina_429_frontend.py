"""Abbinamenti da provare (rilievo del revisore 17/12): quando il POST di generazione risponde
429 l'utente deve leggere il messaggio del server. Funzione VERA estratta da
templates/lab-esperimento.html, eseguita con node e un fetch finto."""
from js_funzioni import esegui, estrai_funzione, leggi

MSG = "Troppe generazioni in poco tempo. Attendi un minuto."


def _js():
    t = leggi("templates/lab-esperimento.html")
    return ("function el(id){ return document.getElementById(id); }\n"
            "function _devId(){ return 'dev-prova'; }\n"
            "let _render = 0; function renderAbbinamenti(){ _render++; }\n"
            + estrai_funzione(t, "function generaEsplorativi("))


_CORPO = """
const btn = document.getElementById('abbina-genera');
generaEsplorativi('zenzero', document.getElementById('abbinamenti-slot'), btn);
await new Promise(function(r){ setImmediate(r); }); await new Promise(function(r){ setImmediate(r); });
esito({msg: document.getElementById('abbina-genera-msg').textContent, btn: btn.textContent,
       btn_disabilitato: btn.disabled, render: _render, chiamate: _chiamate});
"""


def test_429_mostra_il_messaggio_del_server():
    e = esegui(_js(), _CORPO, {"status": 429, "corpo": {"errore": "rate_limit", "messaggio": MSG}})
    assert e["msg"] == MSG
    assert e["btn"] == "Riprova" and e["btn_disabilitato"] is False
    assert e["render"] == 0
    assert e["chiamate"] == [{"url": "/v1/abbina-esteso/zenzero", "metodo": "POST"}]


def test_429_senza_messaggio_usa_il_testo_di_riserva():
    e = esegui(_js(), _CORPO, {"status": 429, "corpo": {}})
    assert e["msg"] == "Troppe richieste in poco tempo. Attendi un minuto e riprova."


def test_200_invariato():
    e = esegui(_js(), _CORPO, {"status": 200, "corpo": {"esplorativi": [{"ingrediente": "limone"}]}})
    assert e["render"] == 1 and e["msg"] == ""
