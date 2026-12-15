"""Regola B (S01), approvata dal revisore il 15/12/2026: testo identico, solo nelle istruzioni IT del banco."""
import ai

TESTO_APPROVATO = (
    "Un numero-bersaglio riferito a consistenza, qualità o ricetta non costituisce automaticamente "
    "un parametro di sicurezza alimentare.\n"
    "Per formulare un'indicazione di sicurezza microbiologica servono almeno:\n"
    "- temperatura effettiva al cuore del prodotto;\n"
    "- tempo di mantenimento a quella temperatura;\n"
    "- fonte scientifica o normativa pertinente alle condizioni considerate.\n"
    "Se queste informazioni mancano, non trasformare il valore gastronomico in una garanzia di "
    "sicurezza. Dichiarare esplicitamente ciò che non è verificato e non inventare tempi o temperature.\n"
)


def _sistema(lang):
    p = ai.costruisci_prompt("domanda di prova", {"fenomeni": []}, lang=lang)
    return p.split("\n\nCONTESTO DAL GRAFO:\n", 1)[0]


def test_regola_b_presente_e_identica_nelle_istruzioni_it():
    s = _sistema("it")
    assert TESTO_APPROVATO in s
    assert s.count("Un numero-bersaglio riferito a consistenza") == 1


def test_regola_b_sta_nelle_istruzioni_di_sistema_non_nel_contesto():
    p = ai.costruisci_prompt("domanda di prova", {"fenomeni": []}, lang="it")
    pre, post = p.split("\n\nCONTESTO DAL GRAFO:\n", 1)
    assert "numero-bersaglio riferito" in pre
    # nel messaggio utente compare solo la ripetizione finale (dopo la domanda), mai nel contesto
    contesto_e_domanda = post.split("\n\nRispondi in italiano.", 1)[0]
    assert "numero-bersaglio riferito" not in contesto_e_domanda


# --- Ripetizione nel messaggio utente (approvata dal revisore il 15/12/2026, seconda PR) ---

def _parti(lang, domanda="domanda di prova", contesto=None):
    p = ai.costruisci_prompt(domanda, contesto or {"fenomeni": []}, lang=lang)
    return p.split("\n\nCONTESTO DAL GRAFO:\n", 1)


def test_costante_identica_al_testo_approvato():
    assert ai.REGOLA_B_SICUREZZA == TESTO_APPROVATO


def test_regola_b_una_volta_nel_messaggio_utente_subito_prima_di_risposta():
    _, utente = _parti("it")
    assert utente.count("Un numero-bersaglio riferito a consistenza") == 1
    assert utente.endswith("\n\n" + TESTO_APPROVATO.rstrip("\n") + "\n\nRISPOSTA:")


def test_nessuna_modifica_collaterale_al_messaggio_utente():
    _, utente = _parti("it")
    senza = utente.replace("\n\n" + TESTO_APPROVATO.rstrip("\n"), "", 1)
    assert senza.endswith("\n\nDOMANDA: domanda di prova\n\nRispondi in italiano.\n\nRISPOSTA:")


def test_en_es_invariati():
    for lang in ("en", "es"):
        sistema, utente = _parti(lang)
        assert "numero-bersaglio riferito" not in sistema + utente
