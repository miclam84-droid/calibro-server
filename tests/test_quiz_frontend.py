"""Quiz della lezione nell'app (static/matter-lezioni.js), rilievi del revisore 17/12.
- Aprire una lezione il cui quiz non è in cache fa SOLO un GET (cache): nessun POST.
  Compare il pulsante «Genera il quiz» con una riga che dice che usa l'AI.
- Il POST parte solo al clic; se risponde 429 si legge il messaggio del server.
Funzioni VERE estratte dal file, eseguite con node e un fetch finto."""
from js_funzioni import esegui, estrai_funzione, leggi

MSG = "Troppe generazioni in poco tempo. Attendi un minuto."
NON_PRONTO = {"status": 200, "corpo": {"quiz": None, "pronto": False, "generabile": True,
                                        "messaggio": "Il quiz di questa lezione non è ancora pronto."}}
QUIZ = {"status": 200, "corpo": {"quiz": {"domanda": "Quanto sale?", "opzioni": ["2%", "5%"],
                                          "corretta": 0, "spiegazione": "2 g ogni 100 g."}}}


def _js():
    t = leggi("static/matter-lezioni.js")
    pezzi = [estrai_funzione(t, "function _quizTxt("),
             estrai_funzione(t, "window.caricaQuizLezione = async function("),
             estrai_funzione(t, "function _mostraGeneraQuiz("),
             estrai_funzione(t, "async function _generaQuizLezione("),
             estrai_funzione(t, "window.renderQuizLezione = function(")]
    return ("const window = globalThis; const _lang = 'it'; const Matter = {nodoCorrente: 'fen-x'};\n"
            "function _statoHeaders(){ return {}; } function esc(s){ return String(s); }\n"
            "window.caricaQuizLezione = null; window.renderQuizLezione = null;\n"
            + ";\n".join(pezzi) + ";\n")


_VISITA = """
await caricaQuizLezione('fen-x');
const figli = document.getElementById('quiz-opzioni')._figli;
esito({chiamate: _chiamate, box: document.getElementById('les-quiz-box').style.display,
       testi: figli.map(function(f){ return f.textContent; }),
       domanda: document.getElementById('quiz-domanda').textContent});
"""


def test_visita_senza_quiz_in_cache_nessun_post_e_pulsante_con_riga_ai():
    e = esegui(_js(), _VISITA, {"GET": NON_PRONTO, "POST": QUIZ})
    assert e["chiamate"] == [{"url": "/quiz/fen-x?lang=it", "metodo": "GET"}]
    assert e["box"] == "block"
    assert e["testi"][0] == "Genera il quiz"
    assert any("AI" in t for t in e["testi"][1:]), e["testi"]


def test_visita_con_quiz_in_cache_solo_get():
    e = esegui(_js(), _VISITA, {"GET": QUIZ, "POST": QUIZ})
    assert [c["metodo"] for c in e["chiamate"]] == ["GET"]
    assert e["domanda"] == "Quanto sale?"


_CLIC = """
await caricaQuizLezione('fen-x');
const btn = document.getElementById('quiz-opzioni')._figli[0];
await btn.onclick();
await new Promise(function(r){ setImmediate(r); });
esito({chiamate: _chiamate.map(function(c){ return c.metodo; }),
       domanda: document.getElementById('quiz-domanda').textContent});
"""


def test_clic_su_genera_fa_un_post():
    e = esegui(_js(), _CLIC, {"GET": NON_PRONTO, "POST": QUIZ})
    assert e["chiamate"] == ["GET", "POST"]
    assert e["domanda"] == "Quanto sale?"


def test_clic_429_mostra_il_messaggio_del_server():
    e = esegui(_js(), _CLIC, {"GET": NON_PRONTO,
                              "POST": {"status": 429, "corpo": {"errore": "rate_limit", "messaggio": MSG}}})
    assert e["chiamate"] == ["GET", "POST"]
    assert e["domanda"] == MSG
