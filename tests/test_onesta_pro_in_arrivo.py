"""PR onesta-utente, difetto 3 (audit FE-05, 27/12): il paywall della chat mostrava «€19,99 /
mese», un elenco di vantaggi e il pulsante «Passa a Matter Pro →» per un piano che la pagina
Account dice «non ancora attivabile» (il checkout risponde «si attiva a breve»).

Atteso: finché il piano non è attivabile (routes.chat.PRO_ATTIVABILE = False) niente prezzo né
pulsante di acquisto, «Matter Pro: in arrivo» coerente in tutte le pagine servite.

Fuori da questo controllo, dichiarati nel testo della PR: templates/index.html e static/matter.js
(vecchio frontend, non più servito: /app reindirizza a /nuovo), static/matter-menubuilder.js
(caricato solo da /menu-builder-nuovo, che reindirizza a /menu-nuovo), oss.py (metriche interne,
mai mostrato all'utente) e i Termini di servizio (routes/legal.py: testo legale congelato da
tests/test_design_pagine_legali.py, la modifica spetta al titolare — CASO NON COPERTO)."""
import json
import pathlib
import re

import pytest

import routes.chat as chat
from quaderno_account_ambiente import pg_q, nuovo_db  # noqa: F401
from test_chiedi_token import _h, azzera, prepara

RADICE = pathlib.Path(__file__).resolve().parent.parent
# pagine e testi serviti all'utente in cui il prezzo o l'acquisto di Pro potevano comparire
SERVITI = ["templates/chat-nuovo.html", "templates/causa-nuovo.html", "templates/account-nuovo.html",
           "templates/landing.html", "templates/help.html", "templates/menu-nuovo.html",
           "templates/nuovo.html", "routes/chat.py", "routes/misc.py"]
PREZZO = re.compile(r"19[,.]99|€\s*\d+[,.]\d{2}\s*/\s*(mese|month|mes)\b|\d+\s*€\s*/\s*(anno|year|año)")
# pulsanti e inviti all'acquisto (il titolo della landing «Passa a Pro quando ti serve di più»
# non è un pulsante né un prezzo: segnalato al titolare nel testo della PR, non toccato)
ACQUISTO = ("Passa a Matter Pro", "Upgrade to Matter Pro", "Passa a Pro —", "Upgrade to Pro —",
            "Accedi per continuare con Matter Pro", "Continua con Matter →")
DEV = "88888888-8888-4888-8888-888888888888"
PRO_TXT = {"it": "Matter Pro: in arrivo", "en": "Matter Pro: coming soon", "es": "Matter Pro: próximamente"}


def test_il_piano_pro_non_e_attivabile_e_la_pagina_account_lo_dice():
    """Guardia di coerenza: se un giorno PRO_ATTIVABILE diventa True, va cambiata anche la pagina
    Account (e questo test), nella stessa PR."""
    assert chat.PRO_ATTIVABILE is False
    account = (RADICE / "templates/account-nuovo.html").read_text(encoding="utf-8")
    assert "Non è ancora attivabile" in account


@pytest.mark.parametrize("percorso", [p for p in SERVITI if (RADICE / p).exists()])
def test_nessun_prezzo_ne_pulsante_di_acquisto_nelle_pagine_servite(percorso):
    testo = (RADICE / percorso).read_text(encoding="utf-8")
    assert not PREZZO.search(testo), PREZZO.search(testo).group(0)
    for frase in ACQUISTO:
        assert frase not in testo, frase


def test_la_pagina_chat_non_disegna_prezzo_ne_acquisto_se_il_piano_non_e_attivabile():
    """Il riquadro della chat mostra prezzo, vantaggi e pulsante di acquisto solo con
    pro_attivabile === true dal server (regressione: test statico, non esaustivo)."""
    html = (RADICE / "templates/chat-nuovo.html").read_text(encoding="utf-8")
    i = html.index("function mostraPaywall(")
    corpo = html[i:html.index("window.mostraPaywall = mostraPaywall", i)]
    assert "pw.pro_attivabile === true" in corpo
    assert "attivabile ? (pw.prezzo" in corpo
    assert 'if(ctaBtn) ctaBtn.addEventListener("click", vaiAlCheckout)' in corpo


# ═════════ risposta vera del gate (Postgres usa-e-getta, API vere della chat) ═════════

@pytest.fixture(scope="module")
def amb(pg_q):  # noqa: F811
    nuova, dsn = nuovo_db(pg_q)
    with pytest.MonkeyPatch.context() as mp:
        app, reg, tok = prepara(mp, nuova, dsn, "http://127.0.0.1")
        yield {"c": app.test_client(), "reg": reg, "tok": tok, "nuova": nuova}


@pytest.mark.parametrize("lang", ["it", "en", "es"])
def test_paywall_senza_prezzo_ne_acquisto(amb, lang):
    azzera(amb["nuova"], amb["reg"])
    corpo = json.dumps({"domanda": "Perché la carne non rosola?", "lang": lang})
    for _ in range(3):
        assert amb["c"].post("/chiedi", headers=_h(DEV), data=corpo).status_code == 200
    r = amb["c"].post("/chiedi", headers=_h(DEV), data=corpo)
    assert r.status_code == 402
    pw = r.get_json()["paywall"]
    assert pw["pro_attivabile"] is False
    assert "prezzo" not in pw and "cta" not in pw and "vantaggi" not in pw
    assert pw["pro"].startswith(PRO_TXT[lang])
    testo = json.dumps(r.get_json(), ensure_ascii=False)
    assert not PREZZO.search(testo) and "passa a matter pro" not in testo.lower()
    # nella lingua della pagina (prima il paywall era solo in italiano)
    if lang != "it":
        assert "Torna domani" not in testo


def test_paywall_dello_stream_uguale(amb):
    azzera(amb["nuova"], amb["reg"])
    for _ in range(3):   # il browser legge lo stream fino in fondo: risposta vera, quota scalata
        r0 = amb["c"].post("/chiedi/stream?lang=en", headers=_h(DEV), data=json.dumps({"domanda": "Perché?"}))
        assert '"tipo": "done"' in r0.get_data(as_text=True)
    r = amb["c"].post("/chiedi/stream?lang=en", headers=_h(DEV), data=json.dumps({"domanda": "Perché?"}))
    assert r.status_code == 402
    pw = r.get_json()["paywall"]
    assert pw["pro_attivabile"] is False and "prezzo" not in pw and pw["pro"].startswith(PRO_TXT["en"])
