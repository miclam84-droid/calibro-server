"""Q3 + Q4 (direzione approvata dal revisore il 19/12/2026, da approvare e testare insieme).

Q3: qualità gastronomica e sicurezza microbiologica sono separate. Un valore di qualità si dà
come orientativo SOLO se è scritto nel contesto, con la fonte quando c'è; mai numeri dalla
memoria. Le tre condizioni di sicurezza restano parola per parola.
Q4: la chat non racconta all'utente da dove vengono i dati (niente «contesto», «guida»,
«scheda di riferimento», «grafo», «fonti interne»), ma NON nasconde le contraddizioni: se i
valori divergono lo dice, invece di fonderli in un intervallo unico rassicurante.

Test deterministici sul solo testo del prompt: nessuna chiamata al modello.
"""
import ai

SEP = "\n\nCONTESTO DAL GRAFO:\n"

# Parte di sicurezza della regola B approvata il 15/12: deve restare identica, parola per parola.
SICUREZZA_INVARIATA = (
    "Un numero-bersaglio riferito a consistenza, qualità o ricetta non costituisce automaticamente "
    "un parametro di sicurezza alimentare.\n"
    "Per formulare un'indicazione di sicurezza microbiologica servono almeno:\n"
    "- temperatura effettiva al cuore del prodotto;\n"
    "- tempo di mantenimento a quella temperatura;\n"
    "- fonte scientifica o normativa pertinente alle condizioni considerate.\n"
    "Se queste informazioni mancano, non trasformare il valore gastronomico in una garanzia di "
    "sicurezza"
)
NOTA_HACCP = ("HACCP: questo è un principio generale — verifica sempre col tuo piano HACCP e con "
              "un consulente qualificato.")


def _parti(lang="it", domanda="domanda di prova", contesto=None):
    p = ai.costruisci_prompt(domanda, contesto or {"fenomeni": []}, lang=lang)
    assert p.count("CONTESTO DAL GRAFO") == 1  # il separatore della cache resta unico
    return p.split(SEP, 1)


# ---------------- Q3: sicurezza invariata ----------------

def test_sicurezza_parola_per_parola_nella_costante_nel_sistema_e_nel_messaggio():
    sistema, utente = _parti()
    assert SICUREZZA_INVARIATA in ai.REGOLA_B_SICUREZZA
    assert SICUREZZA_INVARIATA in sistema
    assert SICUREZZA_INVARIATA in utente
    assert sistema.count("Per formulare un'indicazione di sicurezza microbiologica") == 1
    assert utente.count("Per formulare un'indicazione di sicurezza microbiologica") == 1


def test_non_inventare_tempi_o_temperature_resta():
    assert "non inventare tempi o temperature" in ai.REGOLA_B_SICUREZZA


def test_nota_haccp_invariata():
    sistema, _ = _parti()
    assert NOTA_HACCP in sistema


# ---------------- Q3: valori di qualità ----------------

def test_qualita_distinta_e_orientativa_solo_se_nel_contesto():
    r = ai.REGOLA_B_SICUREZZA
    assert "VALORI DI QUALITÀ" in r
    # quarto giro della #786 (28/12): col suo stato, come la regola 9 (non più «come valore orientativo»)
    assert "dallo col suo stato (orientativo solo se il contesto lo dice, altrimenti non verificato)" in r
    assert "come valore orientativo" not in r
    assert "Se il valore chiesto è scritto nel contesto" in r
    assert "non rifiutarlo perché non è un dato di sicurezza" in r
    assert "Tieni le due cose separate" in r


def test_qualita_con_fonte_solo_se_scritta_mai_inventata():
    r = ai.REGOLA_B_SICUREZZA
    assert "con la fonte se il contesto la scrive accanto al valore" in r
    assert "mai una fonte inventata" in r


def test_nessun_numero_dalla_memoria_nemmeno_orientativo():
    r = ai.REGOLA_B_SICUREZZA
    assert "Se il valore di qualità non è scritto nel contesto, non darlo" in r
    assert "nessun numero dalla tua memoria o dalla tua conoscenza generale, nemmeno come orientativo" in r


def test_nessuna_frase_che_autorizzi_valori_da_manuale_o_dalla_memoria():
    sistema, utente = _parti()
    for testo in (ai.REGOLA_B_SICUREZZA, sistema, utente):
        basso = testo.lower()
        for frase in ("da manuale puoi", "valori da manuale", "valore da manuale", "valori tipici",
                      "dalla tua esperienza", "anche se non è nel contesto",
                      "anche se non sono nel contesto", "puoi usare la tua conoscenza"):
            assert frase not in basso, frase


def test_durata_d_uso_non_e_scadenza_sicura():
    assert "una durata d'uso data per la qualità non è una scadenza sicura" in ai.REGOLA_B_SICUREZZA


def test_via_la_frase_che_produceva_non_ho_dati_verificati():
    sistema, utente = _parti()
    assert "Dichiarare esplicitamente ciò che non è verificato" not in sistema + utente
    assert "sicurezza non si stabilisce con quel valore" in ai.REGOLA_B_SICUREZZA
    assert "piano HACCP" in ai.REGOLA_B_SICUREZZA


def test_regole_9_e_10_senza_lessico_verificato():
    sistema, _ = _parti()
    assert "usa range verificati" not in sistema
    assert "senza dato verificato" not in sistema
    assert "9. MAI inventare dati numerici non presenti nel contesto." in sistema
    assert "10. Non inventare mai un numero:" in sistema


# ---------------- Q4: non raccontare il grounding ----------------

def test_divieto_di_nominare_il_materiale_interno():
    sistema, _ = _parti()
    riga = next(r for r in sistema.split("\n") if "non raccontare mai all'utente da dove vengono i dati" in r)
    for parola in ("«contesto»", "«grafo»", "«guida»", "«scheda di riferimento»", "«fonti interne»",
                   "«le fonti indicano»", "«dati verificati»"):
        assert parola in riga, parola


def test_mancanza_detta_sul_valore_non_sul_contesto():
    sistema, _ = _parti()
    assert "se manca un valore, dillo in una frase sul valore" in sistema
    assert "se un dato manca, dillo apertamente invece di riempirlo" not in sistema
    assert "Se un dato manca o è una stima, dillo." not in sistema


def test_non_attribuire_all_utente_dati_del_contesto():
    sistema, _ = _parti()
    assert "Non attribuire all'utente dati che non ha scritto" in sistema


# ---------------- Q4 corretta dal revisore: contraddizioni dichiarate ----------------

def test_valori_divergenti_dichiarati_non_fusi():
    sistema, _ = _parti()
    assert "i riferimenti non concordano" in sistema
    assert "non fonderli in un unico intervallo" in sistema
    assert "non sceglierne uno in silenzio" in sistema
    assert "la prova al banco che decide" in sistema


def test_niente_intervallo_unico_della_proposta_originale():
    sistema, utente = _parti()
    tutto = sistema + utente
    for frase in ("dai un solo intervallo", "non mostrare la divergenza",
                  "non dire che i dati si contraddicono"):
        assert frase not in tutto, frase


def test_casi_diversi_non_sono_divergenza():
    sistema, _ = _parti()
    assert "Se i valori riguardano casi diversi" in sistema


# ---------------- posizione e lingue ----------------

def test_regole_q4_solo_nelle_istruzioni_di_sistema():
    sistema, utente = _parti()
    for frase in ("i riferimenti non concordano", "non raccontare mai all'utente da dove vengono i dati"):
        assert frase in sistema
        assert frase not in utente


def test_regola_b_resta_subito_prima_di_risposta():
    _, utente = _parti()
    assert utente.endswith("\n\n" + ai.REGOLA_B_SICUREZZA.rstrip("\n") + "\n\nRISPOSTA:")


def test_en_es_senza_testi_nuovi():
    for lang in ("en", "es"):
        sistema, utente = _parti(lang)
        tutto = sistema + utente
        for frase in ("VALORI DI QUALITÀ", "i riferimenti non concordano", "numero-bersaglio riferito",
                      "non raccontare mai all'utente"):
            assert frase not in tutto, (lang, frase)


def test_con_contesto_reale_la_struttura_non_cambia():
    contesto = {"fenomeni": [{"name": "Riposo della carne", "domain": "cucina", "data": {},
                               "collegamenti": []}]}
    sistema, utente = _parti(contesto=contesto)
    assert "### Fenomeno: Riposo della carne (cucina)" in utente
    assert "### Fenomeno:" not in sistema
