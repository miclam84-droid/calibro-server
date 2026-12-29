"""Coerenza tra ciò che le pagine DICHIARANO e ciò che il codice FA (criterio C9, 23/12). Statico.

1. Causa: l'attesa dichiarata («fino a N secondi», IT/EN/ES, e ATTESA_MAX_S) è il timeout della
   chiamata AI di POST /v1/diagnosi (routes/api.py). Se uno dei due cambia, il test lo segnala.
   Il limite lato pagina (LIMITE_CLIENT_S) sta sopra il tetto dichiarato.
2. Quaderno: dalla PR quaderno-account (proposta P1 della #834) le sue pagine mandano il token
   quando hai fatto l'accesso, quindi il Quaderno è dell'account. Account e Quaderno devono dirlo,
   e non devono più dire che resta sul dispositivo. Se un giorno il token sparisse da _h(), questo
   test fallisce e ricorda di cambiare insieme i testi.
"""
import re

from js_funzioni import leggi, estrai_funzione


def _timeout_ai_diagnosi():
    api = leggi("routes/api.py")
    inizio = api.index("def diagnosi_interattiva(")
    fine = api.index("\n@bp.route(", inizio)
    corpo = api[inizio:fine]
    # #877 secondo giro (titolare 29/12 14:40, niente GPT): la chiamata AI è ai_gateway.route_fast (Haiku → Sonnet)
    # con tempo_totale = l'attesa dichiarata; prima era urlopen(rq, timeout=40) verso GPT-4o-mini
    trovati = re.findall(r"route_fast\([^)]*tempo_totale\s*=\s*(\d+)\s*\)", corpo)
    assert len(trovati) == 1, "attesa una sola chiamata AI con timeout in /v1/diagnosi: " + str(trovati)
    return int(trovati[0])


def test_attesa_di_causa_uguale_al_timeout_della_chiamata_ai():
    t = leggi("templates/causa-nuovo.html")
    n = _timeout_ai_diagnosi()
    m = re.search(r"var ATTESA_MAX_S = (\d+), LIMITE_CLIENT_S = (\d+);", t)
    assert m, "costanti dell'attesa non trovate"
    assert int(m.group(1)) == n
    assert int(m.group(2)) > n
    riga = re.search(r'\n  attesa: \{it:"([^"]+)", en:"([^"]+)", es:"([^"]+)"\}', t)
    assert riga, "testo dell'attesa (it/en/es) non trovato"
    it, en, es = riga.groups()
    assert f"fino a {n} secondi" in it and f"up to {n} seconds" in en and f"hasta {n} segundos" in es
    # il testo statico sotto il pulsante è lo stesso dell'italiano del dizionario
    assert f'id="causa-attesa" data-i18n="attesa">{it}</p>' in t


def test_quaderno_sull_account_e_le_pagine_lo_dicono():
    q = leggi("templates/quaderno-nuovo.html")
    h = estrai_funzione(q, "function _h(")
    assert "X-Device-Id" in h and "X-Token" in h and "localStorage.getItem('matter_token')" in h, (
        "il Quaderno non manda più il token: rimettere i testi di Account e Quaderno sul dispositivo")
    assert "Se hai fatto l'accesso, il tuo Quaderno è sull'account" in q
    assert "Per ora è salvato solo su questo dispositivo, anche se hai un account" not in q
    a = leggi("templates/account-nuovo.html")
    assert "Il tuo Quaderno è sull'account" in a
    assert "Il Quaderno, per ora, resta su questo dispositivo" not in a
    assert "resta su questo dispositivo anche con l'account" not in a
    assert "al sicuro sull'account" not in a          # promessa vaga di prima della #834
    assert "Cancelliamo: email e password, il Quaderno dell'account" in a
    b = leggi("templates/banco-profilo.html")
    assert "entra nel Quaderno" not in b   # le misure del banco non compaiono nel Quaderno


def test_pagine_delle_misure_mandano_il_token_se_c_e():
    for f in ("templates/banco-profilo.html", "templates/scienza.html"):
        h = estrai_funzione(leggi(f), "function H(")
        assert "localStorage.getItem('matter_token')" in h and "X-Token" in h, f
        assert "X-Device-Id" in h, f
