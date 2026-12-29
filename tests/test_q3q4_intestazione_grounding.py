"""Q3 + Q4 — correzione chiesta dal revisore il 19/12/2026: l'intestazione dei valori del grounding.

Prima diceva «PARAMETRI VERIFICATI DA FONTI PROFESSIONALI (usa ESATTAMENTE questi se pertinenti…)»
e in /chiedi anche «sono corretti e NON negoziabili». Contraddiceva le istruzioni nuove: valori
orientativi, fonte solo se scritta, divergenze dichiarate. Ora le due rotte della chat usano la
stessa intestazione, coerente con le istruzioni.

Test sul prompt che arriva davvero al modello, dalle due rotte: il modello è sostituito da una
funzione che registra il prompt. Nessuna chiamata all'API.
"""
import hashlib
import re

import pytest

import ai
import ai_gateway as GW
import routes.chat as RC

DOMANDA = "Il mio Negroni mescolato è troppo acquoso, perché?"   # domanda pubblica del collaudo 12/12 (Q1)
NOTA_NEGRONI = "COCKTAIL NEGRONI (IBA)"                            # riga di grounding che questa domanda fa arrivare
PAROLE_VECCHIE = ("PARAMETRI VERIFICATI", "ESATTAMENTE", "NON negoziabili", "sono corretti", "FONTI PROFESSIONALI")

INTESTAZIONE_ATTESA = (
    "VALORI DI RIFERIMENTO (orientativi, da tarare al banco; usali se pertinenti al caso chiesto, "
    "con la fonte solo se è scritta accanto al valore; se per lo stesso caso non concordano con "
    "altri valori che ricevi, dillo e riporta i valori, non sceglierne uno in silenzio):"
)


@pytest.fixture
def app_client(monkeypatch):
    monkeypatch.delenv("ADMIN_SECRET", raising=False)
    monkeypatch.setattr(ai, "_haiku_raw", lambda prompt, max_tokens=600: "")   # estrazione termini: nessuna rete
    import app as A
    return A.app.test_client()


def _prompt_chiedi(app_client, monkeypatch):
    visti = []

    def finto_modello(prompt, history=None, **k):
        visti.append(prompt)
        return "risposta di prova"
    monkeypatch.setattr(RC, "chiedi_mistral", finto_modello)
    r = app_client.post("/chiedi", json={"domanda": DOMANDA, "lang": "it"})
    assert r.status_code == 200, r.data[:300]
    assert len(visti) == 1
    return visti[0]


def _prompt_stream(app_client, monkeypatch):
    visti = []

    def finto_stream(model, messages, **k):
        visti.append({"system": k.get("system") or "", "utente": messages[-1]["content"]})
        yield {"tipo": "testo", "delta": "risposta di prova"}
        yield {"tipo": "stop", "stop_reason": "end_turn"}
    monkeypatch.setattr(GW, "_anthropic_stream", finto_stream)
    r = app_client.post("/chiedi/stream?lang=it", json={"domanda": DOMANDA})
    assert r.status_code == 200
    r.get_data()                      # consuma tutto lo stream
    assert len(visti) == 1
    return visti[0]["system"] + "\n\nCONTESTO DAL GRAFO:\n" + visti[0]["utente"].split("CONTESTO DAL GRAFO:\n", 1)[1]


def test_l_intestazione_e_una_costante_unica():
    assert RC.INTESTAZIONE_GROUNDING == INTESTAZIONE_ATTESA


@pytest.mark.parametrize("rotta", ["chiedi", "stream"])
def test_la_chat_non_dice_piu_verificati_ne_esattamente(app_client, monkeypatch, rotta):
    p = (_prompt_chiedi if rotta == "chiedi" else _prompt_stream)(app_client, monkeypatch)
    assert NOTA_NEGRONI in p                       # il grounding arriva ancora al modello
    for parola in PAROLE_VECCHIE:
        assert parola not in p, f"{rotta}: resta «{parola}»"


@pytest.mark.parametrize("rotta", ["chiedi", "stream"])
def test_intestazione_nuova_subito_prima_dei_valori(app_client, monkeypatch, rotta):
    p = (_prompt_chiedi if rotta == "chiedi" else _prompt_stream)(app_client, monkeypatch)
    assert ("\n\n" + INTESTAZIONE_ATTESA + "\n- " + NOTA_NEGRONI) in p


def test_intestazione_coerente_con_le_istruzioni():
    t = RC.INTESTAZIONE_GROUNDING
    assert "orientativi" in t                       # come la regola B nuova: valore orientativo
    assert "solo se è scritta accanto al valore" in t   # fonte solo se scritta, mai inventata
    assert "non concordano" in t and "non sceglierne uno in silenzio" in t   # Q4 del revisore
    for parola in ("contesto", "grafo", "guida", "verificat", "CONTESTO DAL GRAFO"):
        assert parola not in t                      # niente parole che la chat non deve ripetere


# Impronta condivisa con la PR dello strumento di collaudo esteso (ramo collaudo-esteso):
# là la variante «candidata» deve produrre ESATTAMENTE questo testo (istruzioni IT + intestazione).
# Se cambia qui, deve cambiare anche là, altrimenti si collauderebbe un testo diverso da questo.
# Le due righe con la data e i prodotti di stagione cambiano ogni giorno: si tolgono prima dell'impronta.
DOMANDA_IMPRONTA = "Domanda fissa per l'impronta del testo candidato."
# 27/12 (C2): era 426ef1d8…; cambia con «numeri esatti» tolti e le regole 4-5 etichettate (8ccdfec1…).
# 28/12 (revisione interna #786): copre anche le etichette dei blocchi del contesto, che lo strumento
# prende dal codice in esecuzione: prompt su un contesto finto fisso che passa per ogni blocco di
# ai.costruisci_prompt + le costanti dei blocchi di routes/chat.py (intestazione compresa) (a026b082…).
# 28/12, secondo giro: anche il testo dei costruttori dei blocchi di routes/chat.py su dati segnaposto
# (ricetta, abbinamenti, Quaderno, schede aperte), manifest, guide, strumenti; blocco di sicurezza esteso;
# esempi delle istruzioni senza numeri; regola 8 senza «334 J/g».
# 28/12, quarto giro: regola 5 (i valori non si tacciono, nota «fonte da verificare»), regola B col suo stato,
# etichetta del blocco senza fonte, schede con identificatori interi.
# 29/12 (correzioni del collaudo C1): regole 12-14, nota HACCP solo dove serve, leva con stima dichiarata,
# correzioni di miti delle guide nell'impronta (era 02ed6a94…).
# 29/12, revisione interna #875: regole 12 e 14 riscritte, precedenza della nota HACCP, mito dello shake
# «1–2 minuti» (era 39e737ae…).
# 29/12, PR chat-mai-vuote: regola 15 (tempo × temperatura su alimento a rischio, colore della carne), riga
# «nei riferimenti di Matter», intestazione dei riferimenti di sicurezza del grounding (era 532773d4…).
# 29/12, revisione interna #877: regola 15 con latticini e riso cotto, riga «nei riferimenti di Matter» che
# non zittisce la fonte, regola «dopo il risultato di uno strumento», cornice della ricetta salvata o no
# (era d3aec169…).
# 29/12, PR chat-seguito-877: regola «prima frase» in IT/EN/ES (la nota sulla fonte o sullo stato non apre mai
# la risposta) (era 6b10be24…).
IMPRONTA_Q3Q4 = "54cfe534064cd7b6e487dae5351fa343c30708d8b12241e8490901bfbd72a90e"


def _senza_data(testo):
    return re.sub(r"^Data odierna: [^\n]*\nProdotti di stagione ora [^\n]*\n", "", testo, count=1)


def _testo_per_impronta():
    import collaudo_esteso as C
    t = _senza_data(ai.costruisci_prompt(DOMANDA_IMPRONTA, C.CONTESTO_IMPRONTA, lang="it")
                    + "\n\n" + "\n".join(f"{k}={getattr(RC, k)}" for k in C.ETICHETTE_CHAT))
    # secondo giro (28/12): dopo istruzioni ed etichette, il testo dei costruttori dei blocchi di
    # routes/chat.py su dati segnaposto, il manifest, le guide e gli strumenti (vedi collaudo_esteso)
    assert C.impronta_testo().startswith(t + "\n\n")   # lo strumento parte dallo stesso testo
    assert RC._APP_MANIFEST in C.impronta_testo() and "### Ricetta di riferimento" in C.impronta_testo()
    return C.impronta_testo()


def test_impronta_condivisa_con_lo_strumento_di_collaudo():
    t = _testo_per_impronta()
    assert not t.startswith("Data odierna")
    assert hashlib.sha256(t.encode("utf-8")).hexdigest() == IMPRONTA_Q3Q4


# Orchestratore della pagina (adattatori.py, spento di default): ripete il blocco contesto di
# /chiedi/stream e aveva ancora la vecchia intestazione. Ora usa la stessa costante.
def test_orchestratore_stessa_intestazione(monkeypatch):
    import adattatori
    from db import carica_grafo
    monkeypatch.setattr(ai, "_haiku_raw", lambda prompt, max_tokens=600: "")
    out = adattatori.assembla_contesto_scienza(carica_grafo(), DOMANDA, "it", "")
    assert out["grounding"] and out["grounding"][0].startswith(NOTA_NEGRONI)
    assert ("\n\n" + INTESTAZIONE_ATTESA + "\n- " + NOTA_NEGRONI) in out["prompt"]
    for parola in PAROLE_VECCHIE:
        assert parola not in out["prompt"]
