"""Regola B (S01), approvata dal revisore il 15/12/2026; testo aggiornato con Q3 (qualità vs sicurezza,
direzione approvata il 19/12/2026, insieme a Q4). Testo identico nei tre punti, solo nelle istruzioni IT.
La parte di sicurezza (prime 6 righe) è invariata parola per parola: vedi test_q3q4_istruzioni_chat.py.
Quarto giro della #786 (28/12, proposta dello sviluppo da approvare): «dallo come valore orientativo» diventa «dallo col suo
stato (orientativo solo se il contesto lo dice, altrimenti non verificato)», come la regola 9: un valore senza
stato è «non verificato», non «orientativo». Nessun'altra parola cambia."""
import ai

TESTO_APPROVATO = (
    "Un numero-bersaglio riferito a consistenza, qualità o ricetta non costituisce automaticamente "
    "un parametro di sicurezza alimentare.\n"
    "Per formulare un'indicazione di sicurezza microbiologica servono almeno:\n"
    "- temperatura effettiva al cuore del prodotto;\n"
    "- tempo di mantenimento a quella temperatura;\n"
    "- fonte scientifica o normativa pertinente alle condizioni considerate.\n"
    "Se queste informazioni mancano, non trasformare il valore gastronomico in una garanzia di "
    "sicurezza e non inventare tempi o temperature: di' in una frase che la sicurezza non si "
    "stabilisce con quel valore e va verificata con il piano HACCP.\n"
    "VALORI DI QUALITÀ: una temperatura o un tempo scelti per consistenza, colore o resa (es. il rosa "
    "di un petto d'anatra, il riposo della carne, quanto uno sciroppo resta buono in frigo) sono valori "
    "di qualità, non di sicurezza; anche una durata d'uso data per la qualità non è una scadenza sicura. "
    "Se il valore chiesto è scritto nel contesto, dallo col suo stato (orientativo solo se il contesto "
    "lo dice, altrimenti non verificato), con la fonte se il contesto la scrive accanto al valore (mai una fonte inventata) e con la leva per tararlo al banco: "
    "non rifiutarlo perché non è un dato di sicurezza.\n"
    "Se il valore di qualità non è scritto nel contesto, non darlo: nessun numero dalla tua memoria o "
    "dalla tua conoscenza generale, nemmeno come orientativo. Dillo in una frase sul valore, senza "
    "nominare il contesto, e dai la leva misurabile.\n"
    "Tieni le due cose separate: prima il valore di qualità, poi, solo se serve, la frase sulla sicurezza.\n"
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
