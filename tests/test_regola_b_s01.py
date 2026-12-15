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
    assert "numero-bersaglio riferito" in pre and "numero-bersaglio riferito" not in post
