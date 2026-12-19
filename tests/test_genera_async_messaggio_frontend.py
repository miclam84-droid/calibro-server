"""PR #804 (correzione del revisore 19/12): quando /v1/genera-ricetta-async rifiuta la richiesta
(503 fail-closed perché il conteggio non è verificabile, 429 per tetto giornaliero o limite al
minuto) la PWA deve mostrare il messaggio del server, non il generico «Non riesco ad avviare la
creazione.». Funzioni VERE estratte da static/matter.js, eseguite con node e un fetch finto."""
from js_funzioni import esegui, estrai_funzione, leggi

GENERICO = "Non riesco ad avviare la creazione."
MSG_503 = "Servizio momentaneamente non disponibile, riprova tra poco."
MSG_CAP = "Laboratorio saturo: hai raggiunto il limite di generazioni per oggi. Riprova domani."
MSG_MIN = "Troppe generazioni. Attendi un minuto."


def _js():
    t = leggi("static/matter.js")
    # _generaRicettaAsync ha un commento con apostrofo («l'intero»): estrai_funzione non salta i
    # commenti, quindi qui si taglia dal suo inizio fino alla funzione che la segue nel file.
    i = t.index("async function _generaRicettaAsync(")
    funzioni = [t[i:t.index("function _genRicErrore(", i)],
                estrai_funzione(t, "function _genRicErrore("),
                estrai_funzione(t, "function _escV(")]
    finti = """
var FREE_LIMIT = 5, _domandeIncrementate = 0;
function _isPro(){ return true; }
function _getDomande(){ return 0; }
function apriPaywall(){}
function _apriVista(t, h){ document.getElementById('vista-body').innerHTML = h; }
function _mirinoLoaderHtml(){ return ''; }
function _statoHeaders(h){ return h || {}; }
function _incDomande(){ _domandeIncrementate++; }
function mostraRicettaGen(){}
"""
    return finti + "\n".join(funzioni)


_CORPO = """
await _generaRicettaAsync('una ricetta con le zucchine', 'Creo la ricetta…');
esito({html: document.getElementById('vista-body').innerHTML,
       incrementate: _domandeIncrementate, chiamate: _chiamate.length, timer: _timer.length});
"""


def _esegui(status, corpo):
    return esegui(_js(), _CORPO, {"status": status, "corpo": corpo})


def test_503_fail_closed_mostra_il_messaggio_del_server():
    e = _esegui(503, {"errore": "cap_non_verificabile", "messaggio": MSG_503})
    assert MSG_503 in e["html"]
    assert GENERICO not in e["html"]
    assert e["incrementate"] == 0          # rifiutata: non consuma domande gratuite
    assert e["timer"] == 0                 # nessun polling avviato


def test_429_tetto_giornaliero_mostra_il_messaggio_del_server():
    e = _esegui(429, {"errore": "cap_giornaliero", "messaggio": MSG_CAP})
    assert MSG_CAP in e["html"]
    assert GENERICO not in e["html"]
    assert e["incrementate"] == 0


def test_429_limite_al_minuto_mostra_il_messaggio_del_server():
    e = _esegui(429, {"errore": "rate_limit", "messaggio": MSG_MIN})
    assert MSG_MIN in e["html"]
    assert GENERICO not in e["html"]


def test_messaggio_del_server_viene_escapato():
    e = _esegui(503, {"errore": "x", "messaggio": "<img src=x onerror=alert(1)>"})
    assert "<img" not in e["html"]
    assert "&lt;img src=x onerror=alert(1)&gt;" in e["html"]


def test_senza_messaggio_resta_il_testo_generico():
    for corpo in ({}, {"errore": "cap_non_verificabile"}, {"messaggio": ""}, {"messaggio": 42}):
        e = _esegui(503, corpo)
        assert GENERICO in e["html"], corpo
        assert "cap_non_verificabile" not in e["html"]   # il codice tecnico non va all'utente


def test_202_invariato_avvia_il_polling():
    e = _esegui(202, {"job_id": "job-abc123", "stato": "in_corso", "messaggio": "Generazione avviata."})
    assert GENERICO not in e["html"]
    assert "Generazione avviata." not in e["html"]
    assert e["incrementate"] == 1
    assert e["timer"] == 1                 # polling programmato
