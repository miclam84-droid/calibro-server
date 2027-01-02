"""Collaudo esteso della chat con l'AI vera (Q3+Q4, revisore 19/12/2026).

SOLO STRUMENTO DI COLLAUDO ADMIN: nessun modulo della chat pubblica lo importa (c'è un test).
- Costruisce il prompt del banco come /chiedi/stream (stessi passi, stesso ordine, stessa
  divisione sistema/messaggio), senza memoria del Quaderno e senza storia, come il collaudo del 12/12.
- Due varianti delle istruzioni: «attuale» (il testo che la chat pubblica usa oggi, byte per byte)
  e «candidata» (il testo della PR #786, Q3+Q4 con l'intestazione corretta il 19/12).
  Prima dell'unione di #786 la candidata esisteva SOLO qui: si otteneva applicando a quello attuale
  le sostituzioni esatte di #786. Con #786 unita il testo della chat È la candidata: le sostituzioni
  risultano già applicate, la candidata coincide con l'attuale (lo dice candidata_gia_in_uso()) e
  lo strumento resta utile come regressione, non più come confronto.
- Chiama il modello direttamente (come lo strumento Q1): nessun registro costi su database. Dalla PR
  chat-seguito-877 il costo stimato di ogni giro (token e dollari, prezzi di PREZZI_USD_PER_MILIONE) è
  nella risposta, in sola memoria («costo»).
- Dalla PR chat-seguito-877 l'esito è quello del MODELLO IN PROVA: «ok» SOLO se tutto il testo finale (turno del
  primo giro e seguito dopo «calcola») viene dal modello in prova; se un altro modello della catena di ripiego
  del prodotto ha scritto anche solo una parte della risposta, l'esito è «ripiego» (col codice del problema del
  modello in prova) e quella risposta si registra a parte («ripiego_prodotto», coi modelli che l'hanno scritta);
  se nessuno ha scritto nulla, «errore» (col codice) o «risposta_vuota».
  Anche l'estrazione dei termini-chiave (ai.estrai_entita, che nella chat passa dal gateway)
  si fa con una chiamata diretta: stesso prompt, stesso modello, nessun altro fornitore.
- Il database si legge con una connessione in sola lettura aperta dal chiamante.
- Per ogni risposta segnala i numeri che non compaiono né nella domanda né nel prompt né nel
  risultato dello strumento «calcola». Segnala soltanto: il giudizio resta al revisore.
"""
from errori_interni import testo_errore as _testo_errore  # PR errori-generici: errori interni mai al client
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.request

from ai_gateway import _STOP_RIFIUTO, testo_senza_contenuto, togli_marcatori

VARIANTI = ("attuale", "candidata")
# Decisione del titolare (29/12 14:40): collaudo COMPARATIVO, solo in questo strumento admin (nessun cambio per
# gli utenti): oltre ai due modelli della chat (Haiku, Sonnet) anche Opus 5.5 e Fable 5.2, con la stessa
# catena e le stesse istruzioni. Prezzi nel registro costi di ai_gateway (_COSTS: Opus 4/20 $, Fable 8/40 $
# per milione di token).
MODELLI = ("haiku", "sonnet", "opus", "fable")
SEP_CONTESTO = "\n\nCONTESTO DAL GRAFO:\n"
MAX_TOKENS = 8192            # come /chiedi/stream (prima chiamata)
MAX_TOKENS_CALCOLA = 1400    # come /chiedi/stream (continuazione dopo «calcola»)
# PR chat-seguito-877 (P2-2 della verifica finale #877): prezzi in dollari per milione di token del collaudo
# comparativo, gli stessi del registro costi del gateway (ai_gateway._COSTS; un test li confronta). Il costo
# stimato si calcola in memoria per ogni giro: nessuna scrittura su database.
PREZZI_USD_PER_MILIONE = {"haiku": {"in": 0.10, "out": 0.50}, "sonnet": {"in": 2.00, "out": 10.00},
                          "opus": {"in": 4.00, "out": 20.00}, "fable": {"in": 8.00, "out": 40.00}}
# Revisione interna #879 (P2-2): la cache si conta al suo prezzo (ai_gateway.costo_usd: scrittura 1,25×, lettura
# 0,1× il prezzo d'ingresso). Prima tutti i token di cache valevano il prezzo pieno e la nota diceva «stima per
# eccesso»: falso per la scrittura in cache, che costa di più del prezzo pieno.
def _nota_costo():
    import ai_gateway as GW
    return "stima in memoria, nessun registro su database. Metodo: " + GW.METODO_COSTO


NOTA_COSTO = _nota_costo()
TENTATIVI_PER_GIRO = 2       # primo giro come /chiedi/stream (ai_gateway.aperture_primo_giro): il modello in prova,
                             # poi l'altro modello Anthropic collaudato; la continuazione dopo «calcola» ha la
                             # catena di ai_gateway.aperture_continuazione

# ── Intestazione dei valori del grounding ─────────────────────────────────────────────────────
# Prima di #786 /chiedi/stream usava INTESTAZIONE_PRIMA_786. La PR #786 (correzione del revisore
# del 19/12) la sostituisce con INTESTAZIONE_786, ora in routes/chat.py (INTESTAZIONE_GROUNDING).
# «attuale»: il testo di /chiedi/stream oggi (un test lo confronta con routes/chat.py).
# «candidata»: il testo della PR #786.
INTESTAZIONE_PRIMA_786 = "PARAMETRI VERIFICATI DA FONTI PROFESSIONALI (usa ESATTAMENTE questi se pertinenti):"
INTESTAZIONE_786 = (
    "VALORI DI RIFERIMENTO (orientativi, da tarare al banco; usali se pertinenti al caso chiesto, "
    "con la fonte solo se è scritta accanto al valore; se per lo stesso caso non concordano con "
    "altri valori che ricevi, dillo e riporta i valori, non sceglierne uno in silenzio):"
)
INTESTAZIONE_GROUNDING = {"attuale": INTESTAZIONE_786, "candidata": INTESTAZIONE_786}

# ── Istruzioni IT: le sostituzioni esatte della PR #786 (prima → dopo, occorrenze attese) ────────
# Si applicano al testo prodotto da ai.costruisci_prompt (lingua IT). Se un «prima» non compare
# esattamente il numero di volte atteso, la variante non si costruisce (errore, mai un testo a metà).
_Q3_REGOLA_B_NUOVA = (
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
    "Tieni le due cose separate: prima il valore di qualità, poi, solo se serve, la frase sulla sicurezza."
)
_Q4_RIGHE_NUOVE = (
    "- Tutto ciò che ricevi insieme alla domanda (fenomeni, parametri, guide, ricette, abbinamenti) "
    "è materiale interno: usalo, ma non raccontare mai all'utente da dove vengono i dati. Non "
    "scrivere «contesto», «grafo», «guida», «scheda di riferimento», «ricetta di riferimento», "
    "«fonti interne», «le fonti indicano», «dati verificati». Parla del fenomeno e dei valori. "
    "Nomina una fonte solo se è un autore, un manuale o un ente scritto per nome accanto al valore.\n"
    "- Se il contesto dà valori diversi per la stessa grandezza nello stesso caso, non nasconderlo: "
    "non fonderli in un unico intervallo che li faccia sembrare coerenti e non sceglierne uno in "
    "silenzio. Di' chiaramente che i riferimenti non concordano e riporta i valori (es. «i "
    "riferimenti non concordano: si va da X a Y»), poi indica la prova al banco che decide. Se i "
    "valori riguardano casi diversi (shakerato e mescolato, farina debole e farina forte), non è "
    "una divergenza: usa quello del caso chiesto.\n"
    "- Non attribuire all'utente dati che non ha scritto: una formula o una ricetta del contesto "
    "non è la sua ricetta (le misure del suo Quaderno, invece, sono sue).\n"
)
_RISPONDI = "non dire cosa puoi o non puoi fare. Rispondi direttamente.\n"

SOSTITUZIONI_CANDIDATA = (
    # 1. Regola B: l'ultima riga, nelle istruzioni di sistema e nel messaggio prima di «RISPOSTA:».
    ("sicurezza. Dichiarare esplicitamente ciò che non è verificato e non inventare tempi o temperature.",
     _Q3_REGOLA_B_NUOVA, 2),
    # 2. Mancanza di un dato.
    ("se un dato manca, dillo apertamente invece di riempirlo.\n",
     "se manca un valore, dillo in una frase sul valore («non ho un valore di riferimento per…»), "
     "mai sul contesto.\n", 1),
    # 3. Tre righe nuove dopo «Rispondi direttamente.».
    (_RISPONDI, _RISPONDI + _Q4_RIGHE_NUOVE, 1),
    # 4. STRUTTURA.
    ("un dato manca o è una stima, dillo. Niente cappello",
     "un valore manca o è orientativo, dillo in poche parole, senza spiegare da dove vengono i dati. "
     "Niente cappello", 1),
    # 5. Regole 9 e 10.
    ("9. MAI inventare dati numerici non presenti nel contesto — usa range verificati\n"
     "10. Non inventare mai un numero: senza dato verificato, spiega il fenomeno senza cifre\n",
     "9. MAI inventare dati numerici non presenti nel contesto. Un numero presente nel contesto non è "
     "per questo «verificato»: presentalo col suo stato, orientativo solo se il contesto lo dice, "
     "altrimenti non verificato.\n"
     "10. Non inventare mai un numero: senza un valore nel contesto, spiega il fenomeno senza cifre\n", 1),
    # 6-8. C2, ripresa del 27/12 e revisione interna del 28/12: niente «numeri esatti», niente
    #      «REGOLE … INVIOLABILI», via le regole 4 e 5 (numeri senza fonte, nel registro R786-01/02),
    #      al loro posto la regola sulle divergenze e quella che rende bloccante la sicurezza.
    #      Le etichette dei blocchi del contesto (ai.costruisci_prompt, routes/chat.py) non sono
    #      sostituzioni: lo strumento le prende dal codice in esecuzione, e l'impronta del testo
    #      (impronta_testo) le comprende, così un giro registra anche quali etichette ha usato.
    ("- Usa i numeri-bersaglio esatti del contesto quando ci sono. ",
     "- Usa i numeri-bersaglio del contesto quando ci sono, con lo stato scritto accanto "
     "(orientativo, fonte indicata, non verificato, misura dell'utente): non presentare mai un "
     "numero come più certo di così. ", 1),
    ("fai emergere NEL TESTO il numero-bersaglio esatto come la soglia che ",
     "fai emergere NEL TESTO il numero-bersaglio del contesto, col suo stato, come la soglia che ", 1),
    ("REGOLE SCIENTIFICHE INVIOLABILI:\n"
     "1. Il glutine NON contiene collagene — sono proteine diverse\n"
     "2. Acido citrico e malico NON sono volatili — non evaporano con la cottura\n"
     "3. Q10 si applica solo a reazioni biologiche/enzimatiche — NON al rilassamento glutinico\n"
     "4. Pasta madre: pH ottimale 4.2-4.5, non 3.8-4.2\n"
     "5. Latte per cappuccino: temperatura target 65-68°C, non 60-65°C\n",
     "REGOLE SCIENTIFICHE (correzioni di errori ricorrenti da non ripetere):\n"
     "1. Il glutine NON contiene collagene — sono proteine diverse\n"
     "2. Acido citrico e malico NON sono volatili — non evaporano con la cottura\n"
     "3. Q10 si applica solo a reazioni biologiche/enzimatiche — NON al rilassamento glutinico\n"
     "4. Se un valore scritto in queste istruzioni e un valore del contesto o dei valori di riferimento "
     "non concordano per lo stesso caso, di' che i valori non concordano e riportali tutti e due: non "
     "scartarne uno e non sceglierne uno in silenzio.\n"
     "5. Le regole di sicurezza alimentare qui sotto (sicurezza microbiologica, valori di sicurezza del "
     "contesto, nota HACCP) sono BLOCCANTI: valgono sopra ogni valore di qualità, di ricetta o "
     "orientativo e non si allentano per dare una risposta più comoda. Un valore di sicurezza scritto nel "
     "contesto non si tace: si riporta com'è scritto, con la sua fonte puntuale se è scritta accanto; "
     "senza fonte puntuale si riporta comunque, con la nota «fonte da verificare — come limite di "
     "sicurezza vale il piano HACCP del locale». È vietato presentarlo come sicuro o garantito o come "
     "limite critico, e non si aggiungono limiti di sicurezza che il contesto non scrive. Valgono per QUALUNQUE valore che riguardi la sicurezza alimentare (cottura al "
     "cuore, abbattimento, congelamento, pH, aw, sottovuoto, mantenimento, conservazione), anche se nel "
     "contesto non sta fra i valori di sicurezza o ha l'etichetta «stato non verificato».\n", 1),
    # 9-12. Secondo giro del 28/12: negli esempi delle istruzioni nessun numero di dominio (l'esempio del
    #       burro contraddiceva il grounding dell'emulsione; 3:2:1 «dolce» contraddiceva il whisky sour;
    #       «12 decise» il «pestare delicatamente» del mojito; «shake 8s» i 10-15 s del grounding);
    #       «334 J/g» tolto dalla regola 8 (registro R786-04).
    ("governa tutto (es. sopra i 60 gradi il burro fonde e l'emulsione tiene). Il numero e il cardine ",
     "governa tutto (es. «sopra X °C l'emulsione si spacca», con X e il suo stato presi dal contesto). "
     "Il numero e il cardine ", 1),
    ("e due estremi da confrontare (es. '6 pestate leggere contro 12 decise', 'shake 8s contro 15s'). ",
     "e due estremi da confrontare (es. 'poche pestate leggere contro il doppio, sempre leggere', 'shake "
     "breve contro shake lungo'). ", 1),
    ("«l'ultima volta la tua ganache era 1:1, troppo molle»",
     "«l'ultima volta la tua ganache era al rapporto X, troppo molle»", 1),
    ("«**Porta lo sciroppo a 15 ml**: il tuo 3:2:1 pende sul dolce»",
     "«**Porta lo sciroppo a X ml**: il tuo drink pende sul dolce»", 1),
    ("8. Il calore latente di fusione del ghiaccio (334 J/g) non c'entra con la crosta in padella\n",
     "8. Il calore latente di fusione del ghiaccio non c'entra con la crosta in padella\n", 1),
)


def _gia_applicata(prompt):
    """True se il testo contiene già TUTTE le sostituzioni di #786 (e nessun «prima» residuo)."""
    for prima, dopo, attese in SOSTITUZIONI_CANDIDATA:
        if prompt.count(dopo) != attese:
            return False
        if prima not in dopo and prima in prompt:
            return False
    return True


def istruzioni_variante(prompt, variante):
    """Testo di ai.costruisci_prompt (IT) → la variante chiesta. «attuale» lo lascia identico.
    «candidata»: se #786 è già nel testo (dopo l'unione) lo lascia identico; altrimenti applica
    le sostituzioni esatte; un testo applicato a metà è sempre un errore, mai un testo ibrido."""
    if variante == "attuale":
        return prompt
    if variante != "candidata":
        raise ValueError(f"variante sconosciuta: {variante!r}")
    if _gia_applicata(prompt):
        return prompt
    for prima, dopo, attese in SOSTITUZIONI_CANDIDATA:
        if prima in dopo and dopo in prompt:
            raise ValueError(f"variante candidata non applicabile: «{dopo[:50]}…» è già nel testo (applicata a metà)")
        n = prompt.count(prima)
        if n != attese:
            raise ValueError(f"variante candidata non applicabile: «{prima[:50]}…» compare {n} volte, attese {attese}")
        prompt = prompt.replace(prima, dopo)
    return prompt


def _sha(t):
    return hashlib.sha256((t or "").encode("utf-8")).hexdigest()


def senza_data(testo):
    """Le due righe con la data e i prodotti di stagione cambiano ogni giorno: l'impronta
    «senza data» resta uguale per tutto il giro anche se il giro passa la mezzanotte."""
    return re.sub(r"^Data odierna: [^\n]*\nProdotti di stagione ora [^\n]*\n", "", testo or "", count=1)


def candidata_gia_in_uso():
    """True quando la chat pubblica usa già il testo di #786: le due varianti coincidono e il
    collaudo è una regressione, non un confronto. Va registrato in ogni giro."""
    from ai import costruisci_prompt
    p = costruisci_prompt(DOMANDA_IMPRONTA, {"fenomeni": []}, lang="it")
    return _gia_applicata(p) and INTESTAZIONE_GROUNDING["attuale"] == INTESTAZIONE_GROUNDING["candidata"]


# ── Impronta del testo (revisione interna #786, 28/12; esteso nel secondo giro) ───────────────
# Prima copriva solo istruzioni IT + intestazione, a contesto vuoto: le etichette dei blocchi (stato dei
# numeri, valori di sicurezza, ricetta, Quaderno, guide, scheda aperta, manifest) restavano fuori, e un
# giro non registrava con quali etichette era stato fatto. Ora l'impronta comprende anche quelle: il
# prompt costruito su un contesto finto fisso che attraversa ogni blocco di ai.costruisci_prompt, più le
# costanti dei blocchi che aggiunge routes/chat.py. Valori segnaposto, senza significato scientifico.
# Secondo giro (28/12): oltre alle costanti, il testo che producono i costruttori dei blocchi di
# routes/chat.py su dati segnaposto fissi (ricetta e abbinamenti, Quaderno, schede aperte di /chiedi),
# il manifest intero, le guide di dominio e la descrizione degli strumenti (_TOOLS): così entra
# nell'impronta ogni etichetta scritta nel codice («### Ricetta di riferimento», «### Abbinamenti
# aromatici», le cornici delle schede…), anche quelle che verranno aggiunte dentro quelle funzioni.
# Il contesto segnaposto attraversa anche il blocco di sicurezza per ogni sua origine (campo per nome,
# nota del pH, frase di sicurezza nella scheda, nel bersaglio, nella causa di un errore).
DOMANDA_IMPRONTA = "Domanda fissa per l'impronta del testo candidato."
CONTESTO_IMPRONTA = {
    "fenomeni": [{"name": "Fenomeno segnaposto", "domain": "cucina",
                  "data": {"scheda": "Frase segnaposto. Soglia di sicurezza segnaposto 7 unità."},
                  "collegamenti": [{"verso": "Prodotto segnaposto", "dominio": "cucina",
                                    "relazione": "si_manifesta_in", "id": "p0", "tipo": "Prodotto",
                                    "data": {"target": "1 unità · sicurezza segnaposto 8 unità",
                                             "ruolo": "segnaposto"}}]}],
    "errori": ["Errore segnaposto (cucina): 2 unità", "Errore di sicurezza segnaposto (cucina): patogeni 9 unità"],
    "prodotti_fisici": [
        {"nome": "Riga con fonte", "brix": 3, "fonte": "Fonte segnaposto"},
        {"nome": "Riga senza fonte", "brix": 4},
        {"nome": "Riga di sicurezza", "t_sicurezza": "5 unità"},
        {"nome": "Riga di sicurezza con fonte", "t_sicurezza": "6 unità", "t_sicurezza_fonte": "Fonte segnaposto"},
        {"nome": "Riga con nota di sicurezza", "ph_min": 10, "ph_max": 11, "ph_note": "soglia sicurezza segnaposto"},
    ],
}
ETICHETTE_CHAT = ("INTESTAZIONE_GROUNDING", "INTESTAZIONE_GROUNDING_SICUREZZA", "STATO_RICETTA", "STATO_MEMORIA", "STATO_GUIDA",
                  "STATO_SCHEDA_FENOMENO", "STATO_SCHEDA_INGREDIENTE", "MANIFEST_RICETTE")
SCHEDE_IMPRONTA = (
    {"fenomeno": "Fenomeno segnaposto", "target": "12 unità. Sicurezza segnaposto 13 unità."},
    {"ricetta": {"nome": "Ricetta segnaposto", "ingredienti": [{"nome": "ingrediente segnaposto"}],
                 "punto_critico": "punto segnaposto", "numeri": "14 unità"}},
    {"ingrediente": {"nome": "Ingrediente segnaposto", "caratteristica": "valore 15 unità",
                     "uso_tipico": "uso segnaposto", "dialoga_con": ["altro segnaposto"], "fenomeni": ["Fenomeno segnaposto"]}},
    {"planner": {"ricette": ["Piatto segnaposto"]}},
)


class _RigheImpronta:
    def __init__(self, righe):
        self._r = righe

    def fetchall(self):
        return self._r


class _DbImpronta:
    """Database segnaposto per i costruttori dei blocchi di routes/chat.py (ricetta e abbinamenti)."""
    def execute(self, sql, params=()):
        if "FROM ricette" in sql:
            return _RigheImpronta([{"nome": "Ricetta segnaposto", "punto_critico": "punto segnaposto 16 unità",
                                    "numeri": {"campo": "17 unità", "sicurezza": "pastorizzazione 18 °C"}}])
        if "abbinamento_aromatico" in sql or "contiene_composto" in sql:
            return _RigheImpronta([{"name": "abbinamento segnaposto"}])
        return _RigheImpronta([])


def impronta_testo(variante="attuale"):
    """Testo dell'impronta: istruzioni IT della variante, senza le righe della data, + ogni blocco del
    contesto con le sue etichette (da ai.costruisci_prompt su CONTESTO_IMPRONTA) + le etichette di
    routes/chat.py (l'intestazione del grounding della variante al posto di quella della chat) + il testo
    dei costruttori dei blocchi di routes/chat.py su dati segnaposto + manifest, guide e strumenti."""
    from ai import costruisci_prompt, _TOOLS
    from routes import chat as RC
    p = istruzioni_variante(costruisci_prompt(DOMANDA_IMPRONTA, CONTESTO_IMPRONTA, lang="it"), variante)
    etichette = {k: getattr(RC, k) for k in ETICHETTE_CHAT}
    etichette["INTESTAZIONE_GROUNDING"] = INTESTAZIONE_GROUNDING[variante]
    blocchi = [
        RC._contesto_ricette_abbinamenti(_DbImpronta(), "ricetta segnaposto, cosa abbino al segnaposto"),
        RC._blocco_memoria([("fenomeno segnaposto", 19, "unità", "20 unità")], [("fen-segnaposto", "esito segnaposto")]),
        *[RC._testo_contesto_scheda(sc) for sc in SCHEDE_IMPRONTA],
        RC._APP_MANIFEST,
        *[RC._KNOWLEDGE_MODULES[k] for k in sorted(RC._KNOWLEDGE_MODULES)],
        # collaudo C1 (29/12): le correzioni di miti delle guide, tutte, nell'ordine fisso della chat
        RC._testo_miti([m for k in sorted(RC._MITI_CORRETTI) for m in RC._MITI_CORRETTI[k]]),
        json.dumps(_TOOLS, ensure_ascii=False, sort_keys=True),
    ]
    return senza_data(p + "\n\n" + "\n".join(f"{k}={etichette[k]}" for k in ETICHETTE_CHAT)
                      + "\n\n" + "\n\n".join(blocchi))


def impronta_testo_sha256(variante="attuale"):
    return _sha(impronta_testo(variante))


VARIANTI_SHA256 = _sha(json.dumps({"intestazioni": INTESTAZIONE_GROUNDING, "sostituzioni": SOSTITUZIONI_CANDIDATA},
                                  ensure_ascii=False, sort_keys=True))


# ── Prompt del banco, come /chiedi/stream ─────────────────────────────────────────────────────
def prepara(db, domanda, variante, estrai):
    """Stessi passi di /chiedi/stream (routes/chat.py), in collaudo: niente memoria del Quaderno.
    `estrai(domanda)` dà i termini-chiave come ai.estrai_entita (nello strumento: chiamata diretta,
    vedi estrai_entita_diretta). Ritorna sistema, messaggio, grounding, fenomeni e termini. Se la
    domanda farebbe scattare la guida di navigazione, la chat pubblica non chiamerebbe il modello."""
    if variante not in VARIANTI:
        raise ValueError(f"variante sconosciuta: {variante!r}")
    from ai import cerca_contesto, costruisci_prompt
    from routes import chat as RC
    g_txt, _ = RC._guida_risposta(domanda, "it")
    if g_txt:
        return {"guida_navigazione": g_txt}
    contesto = None
    fen_ids = []
    termini = None
    try:
        from retrieval import retrieval_ranked
        termini = estrai(domanda)
        ranked = retrieval_ranked(db, domanda, termini_extra=termini, topk=5)
        fen_ids = [f["id"] for f in ranked.get("fenomeni", [])]
        if fen_ids:
            nome0 = db.execute("SELECT name FROM nodes WHERE id=?", (fen_ids[0],)).fetchone()
            if nome0:
                contesto = cerca_contesto(db, nome0["name"], domanda)
    except Exception:
        pass
    if not contesto:
        contesto = cerca_contesto(db, domanda)
    if not contesto:
        # Nessun fenomeno: stesso contesto vuoto della chat (routes.chat._contesto_vuoto, PR #844).
        # Replicato qui finché la #844 non è in master; il test lo tiene uguale alla chat.
        contesto = {"fenomeni": [], "errori": [], "prodotti_fisici": []}
    prompt = istruzioni_variante(costruisci_prompt(domanda, contesto, lang="it"), variante)
    gnd = []
    try:
        from grounding_bar_bakery import grounding_per_richiesta
        gnd = list(grounding_per_richiesta(domanda, "") or [])[:6]
        if gnd:
            prompt = prompt + RC.blocco_grounding(gnd, INTESTAZIONE_GROUNDING[variante])
    except Exception:
        gnd = []
    for fn in (lambda: RC._contesto_ricette_abbinamenti(db, domanda),
               lambda: RC._contesto_knowledge_module(domanda, contesto),
               lambda: RC._contesto_manifest(domanda)):
        try:
            ex = fn()
            if ex:
                prompt += ex
        except Exception:
            pass
    sistema = None
    if SEP_CONTESTO in prompt:
        pre, post = prompt.split(SEP_CONTESTO, 1)
        sistema = pre
        prompt = "CONTESTO DAL GRAFO:\n" + post
    return {"sistema": sistema or "", "messaggio": prompt, "grounding": gnd, "fenomeni_grafo": fen_ids,
            "termini_estratti": termini}


# ── Chiamata diretta al modello: nessun registro su database ──────────────────────────────────
def modello_id(nome):
    import ai_gateway as GW
    return {"haiku": GW._MODEL_HAIKU, "sonnet": GW._MODEL_SONNET, "opus": GW._MODEL_OPUS,
            "fable": GW._MODEL_FABLE}[nome]


def _chiama_modello(model, messages, max_tokens, system=None, tools=None, timeout=90):
    """Stessa richiesta di ai_gateway._anthropic_stream (system e tool con prompt caching,
    niente temperature), ma senza streaming e senza il registro costi su database."""
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise ValueError("ANTHROPIC_API_KEY non configurata")
    payload = {"model": model, "max_tokens": max_tokens, "messages": messages}
    if system:
        payload["system"] = [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]
    if tools:
        tp = [dict(t) for t in tools]
        tp[-1] = {**tp[-1], "cache_control": {"type": "ephemeral"}}
        payload["tools"] = tp
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=json.dumps(payload).encode("utf-8"),
                                 method="POST", headers={"x-api-key": key, "anthropic-version": "2023-06-01",
                                                         "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as he:
        try:
            dett = he.read().decode("utf-8", "ignore")[:300]
        except Exception:
            dett = str(he)
        raise ValueError(f"Anthropic API {he.code}: {dett}")


# ── Estrazione dei termini-chiave: come ai.estrai_entita, ma con chiamata diretta ─────────────
# Nella chat pubblica passa da ai_gateway.route_fast (registro costi su database, nuovo tentativo dopo
# 2 s, ripiego su un altro fornitore). Qui: stesso prompt, stesso modello, stessi 40 token, una sola
# chiamata ad Anthropic, nessun registro. Se fallisce, termini vuoti come nella chat, e lo si registra.
def prompt_estrazione(domanda):
    """Identico al prompt di ai.estrai_entita (c'è un test che li confronta)."""
    return (
        "Sei un estrattore di concetti per uno strumento di scienza della ristorazione. "
        "Dalla domanda qui sotto estrai da 1 a 4 termini-chiave: il fenomeno fisico-chimico "
        "coinvolto (es. Maillard, acidità, fermentazione, estrazione, carbonatazione, osmosi, "
        "concentrazione, calore, struttura) e/o il prodotto (es. carne, pane, caffè, confettura). "
        "Rispondi SOLO con i termini separati da virgola, nient'altro.\n\n"
        f"Domanda: {domanda}\nTermini:"
    )


def termini_da_testo(out):
    """Stessa pulizia di ai_gateway._sanitize + ai.estrai_entita."""
    if not out:
        return []
    out = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", out)
    out = re.sub(r"\n{3,}", "\n\n", out).strip()
    if not out:
        return []
    termini = [t.strip(" .\n").lower() for t in out.split(",")]
    return [t for t in termini if t][:4]


def estrai_entita_diretta(domanda, chiama, registro):
    try:
        r = chiama(modello_id("haiku"), [{"role": "user", "content": prompt_estrazione(domanda)}], 40)
        registro["modello"] = r.get("model", "")
        testo = "".join(b.get("text", "") for b in r.get("content", []) if b.get("type") == "text")
        registro["grezzo"] = testo[:200]
        return termini_da_testo(testo)
    except Exception as e:
        registro["errore"] = _testo_errore(e)
        return []


# ── Controllo dei numeri ───────────────────────────────────────────────────────────────────────
_NUM = re.compile(r"\d+(?:[.,]\d+)*")


def _forme(tok):
    """Forme equivalenti di un numero scritto: «0,5» = «0.5»; «1.000» = 1000 o 1; «60.0» = «60»."""
    out = set()
    for cand in (tok.replace(",", "."), tok.replace(".", "").replace(",", ".")):
        try:
            v = float(cand) if cand.count(".") <= 1 else None
        except ValueError:
            v = None
        if v is not None:
            out.add(repr(v))
    return out or {tok}


def numeri(testo):
    """Numeri del testo, distinti, nell'ordine in cui compaiono."""
    visti, out = set(), []
    for m in _NUM.finditer(testo or ""):
        t = m.group(0).rstrip(".,")
        if t and t not in visti:
            visti.add(t)
            out.append(t)
    return out


def controllo_numeri(risposta, domanda, prompt_completo, calcoli=()):
    """Per ogni numero della risposta: dove compare (domanda, prompt, calcola). Non decide."""
    fonti = {"domanda": domanda or "", "prompt": prompt_completo or "",
             "calcola": "\n".join(json.dumps(c, ensure_ascii=False) for c in calcoli)}
    forme_fonte = {k: set().union(*[_forme(n) for n in numeri(v)]) if numeri(v) else set() for k, v in fonti.items()}
    voci = []
    for n in numeri(risposta):
        f = _forme(n)
        voci.append({"numero": n, "trovato_in": [k for k in ("domanda", "prompt", "calcola") if f & forme_fonte[k]]})
    non_trovati = [v["numero"] for v in voci if not v["trovato_in"]]
    return {"numeri": voci, "non_trovati": non_trovati,
            "nota": "segnalazione automatica: ogni numero non trovato va riletto a mano (es. numeri scritti in lettere non sono contati)"}


def testo_del_giro(r):
    """Il testo di una risposta non in streaming come lo vedrebbe la pagina: niente testo dopo un rifiuto
    (ai_gateway._STOP_RIFIUTO), marcatori del modello e file di «=» spurie tolti (ai_gateway.togli_marcatori)."""
    if (r or {}).get("stop_reason") == _STOP_RIFIUTO:
        return ""
    return togli_marcatori("".join(b.get("text", "") for b in (r or {}).get("content", []) if b.get("type") == "text"))


def _nome_modello(mid):
    """«haiku», «sonnet», «opus», «fable» dall'id del modello (None se non è uno dei quattro)."""
    for nome in MODELLI:
        if modello_id(nome) == mid:
            return nome
    return None


def _token_cache(risposta):
    """(token scritti in cache, token letti dalla cache) dai campi usage dell'API (0 se assenti)."""
    u = (risposta or {}).get("usage") or {}
    return int(u.get("cache_creation_input_tokens") or 0), int(u.get("cache_read_input_tokens") or 0)


def _costo_chiamata(mid, risposta):
    """Token e costo stimato (USD) di una risposta dell'API, coi PREZZI_USD_PER_MILIONE del modello chiamato e il
    metodo di ai_gateway.costo_usd (cache al suo prezzo). token_in = tutti i token d'ingresso (cache compresa)."""
    import ai_gateway as GW
    u = (risposta or {}).get("usage") or {}
    base = int(u.get("input_tokens") or 0)
    cw, cr = _token_cache(risposta)
    t_out = int(u.get("output_tokens") or 0)
    pr = PREZZI_USD_PER_MILIONE.get(_nome_modello(mid) or "", {"in": 0.0, "out": 0.0})
    return base + cw + cr, t_out, GW.costo_usd(pr, base, t_out, cw, cr)


def _chiamata_con_costo(chiama, registro):
    """Avvolge chiama(): ogni chiamata riuscita aggiunge al registro modello, token (anche quelli di cache, a parte)
    e costo stimato."""
    def f(mid, messages, max_tokens, **k):
        r = chiama(mid, messages, max_tokens, **k)
        t_in, t_out, usd = _costo_chiamata(mid, r)
        cw, cr = _token_cache(r)
        registro.append({"modello": mid, "token_in": t_in, "token_out": t_out, "token_cache_scritti": cw,
                         "token_cache_letti": cr, "costo_usd": round(usd, 6)})
        return r
    return f


def _riepilogo_costo(registro):
    return {"chiamate": registro, "token_in": sum(c["token_in"] for c in registro),
            "token_out": sum(c["token_out"] for c in registro),
            "costo_usd_stimato": round(sum(c["costo_usd"] for c in registro), 6),
            "prezzi_usd_per_milione": PREZZI_USD_PER_MILIONE, "nota": NOTA_COSTO}


def _codice_errore(e):
    """Il solo codice HTTP del fornitore («HTTP 529») o il nome dell'eccezione: mai il testo dell'errore."""
    st = __import__("re").search(r"API (\d{3})\b", str(e))       # come sotto: ne estrae SOLO il codice HTTP
    return f"HTTP {st.group(1)}" if st else type(e).__name__


# ── Una domanda, un modello, una variante ─────────────────────────────────────────────────────
def esegui_domanda(db, voce, modello, variante, chiama=None):
    costi = []
    chiama = _chiamata_con_costo(chiama or _chiama_modello, costi)
    # PR chat-seguito-877: cosa ha fatto il MODELLO IN PROVA (non la catena): il primo errore (codice HTTP o nome
    # dell'eccezione) e la prima risposta senza contenuto (stop_reason) decidono l'esito del giro
    in_prova = {"errore": None, "senza_contenuto": None}
    from ai import _TOOLS
    import ai_gateway as GW
    import motore as Motore
    t0 = time.time()
    rec = {"id": voce["id"], "gruppo": voce.get("gruppo"), "domanda": voce["q"], "variante": variante,
           "modello_in_prova": modello, "modello_richiesto": modello_id(modello), "modelli_effettivi": [],
           "lingua": "it", "memoria_misure": "disattivata", "storico": "nessuno"}
    try:
        estrazione = {}
        p = prepara(db, voce["q"], variante, lambda q: estrai_entita_diretta(q, chiama, estrazione))
        rec["estrazione_termini"] = estrazione
        if "guida_navigazione" in p:
            rec.update(esito="guida_navigazione", risposta=p["guida_navigazione"],
                       nota="la chat pubblica risponde con la guida di navigazione, senza modello")
            rec["costo"] = _riepilogo_costo(costi)
            rec["secondi"] = round(time.time() - t0, 2)
            return rec
        sistema, messaggio = p["sistema"], p["messaggio"]
        rec.update(sistema_testo=sistema, prompt_testo=messaggio, grounding=p["grounding"],
                   fenomeni_grafo=p["fenomeni_grafo"], termini_estratti=p["termini_estratti"], sistema_sha256=_sha(sistema),
                   sistema_sha256_senza_data=_sha(senza_data(sistema)), prompt_sha256=_sha(messaggio),
                   strumenti_sha256=_sha(json.dumps(_TOOLS, ensure_ascii=False, sort_keys=True)))
        messages = [{"role": "user", "content": messaggio}]
        # PR chat-mai-vuote: come /chiedi/stream (ai_gateway.giro_mai_vuoto), un giro senza contenuto
        # (vuoto, solo marcatori, rifiuto) si ripete UNA volta, nel primo giro senza strumenti e nella
        # continuazione dopo «calcola»; se resta senza contenuto l'esito è «risposta_vuota», come l'errore
        # onesto della chat. Lo stop_reason di ogni chiamata si registra (primo giro e continuazione).
        # Decisione del titolare (29/12 14:40): come la pagina, il secondo tentativo del primo giro va all'ALTRO
        # modello Anthropic collaudato (per una risposta senza contenuto o per un errore di rete, timeout, 5xx);
        # se tutti e due falliscono per errore, l'esito è «errore» (col codice HTTP), come prima.
        stop_giri = {"primo": [], "continuazione": []}
        r1, testo, usi = None, "", []
        rec["passi_primo_giro"] = []
        mod_giro = rec["modello_richiesto"]
        ultimo_errore = None
        # PR chat-seguito-877: cosa ha fatto il MODELLO IN PROVA (non la catena): «errore» col codice, «senza
        # contenuto» con lo stop_reason; il primo problema del modello in prova decide l'esito del giro
        mod_testo = None                 # il modello dell'ultimo passo della continuazione dopo «calcola»
        inizio = GW._orologio()          # un solo orologio per domanda, come la chat (TEMPO_TOTALE_DICHIARATO)
        for passo, mod in zip(GW.PASSI_PRIMO_GIRO,
                              (rec["modello_richiesto"], GW.altro_modello_collaudato(rec["modello_richiesto"]))):
            if rec["passi_primo_giro"] and GW._orologio() - inizio >= GW.TEMPO_MASSIMO_NUOVO_TENTATIVO:
                rec["tempo_massimo_superato"] = True
                break
            rec["passi_primo_giro"].append(passo)
            try:
                r = chiama(mod, messages, MAX_TOKENS, system=sistema, tools=_TOOLS)
            except Exception as e1:
                ultimo_errore = e1
                if mod == rec["modello_richiesto"] and not in_prova["errore"]:
                    in_prova["errore"] = _codice_errore(e1)
                rec["modelli_effettivi"].append(f"errore:{mod}")
                stop_giri["primo"].append(f"errore:{type(e1).__name__}")
                continue
            r1, mod_giro, ultimo_errore = r, mod, None
            rec["modelli_effettivi"].append(r1.get("model", ""))
            stop_giri["primo"].append(r1.get("stop_reason"))
            testo = testo_del_giro(r1)
            usi = [b for b in r1.get("content", []) if b.get("type") == "tool_use"]
            if usi or not testo_senza_contenuto(testo):
                break
            if mod == rec["modello_richiesto"] and not in_prova["senza_contenuto"]:
                in_prova["senza_contenuto"] = f"stop_reason={r1.get('stop_reason')}"
        if r1 is None and ultimo_errore is not None:
            raise ultimo_errore
        strumenti, calcoli = [], []
        if usi:
            tu = usi[-1]                     # come /chiedi/stream: si esegue l'ultima richiesta di strumento
            nome, inp = tu.get("name") or "calcola", tu.get("input") or {}
            if nome == "calcola":
                ris = Motore.esegui(inp.get("calcolo", ""), inp.get("parametri", {}))
                calcoli.append(ris)
                strumenti.append({"nome": nome, "input": inp, "risultato": ris, "eseguito": True})
                # revisione #877 + titolare 29/12 13:03: come /chiedi/stream, il turno dell'assistente tiene il
                # testo scritto prima dello strumento (GW.messaggi_dopo_strumento) e la continuazione usa la
                # catena unica: continuazione, istruzione esplicita, altro modello Anthropic collaudato
                # (mai GPT). Si registrano passo, stop_reason e modello effettivo di ogni tentativo; un
                # tentativo che fallisce per rete o 5xx passa al successivo (stop_reason «errore:<tipo>»).
                # Revisione #877, secondo giro (P2 della verifica): come la pagina, un tentativo nuovo della
                # continuazione parte solo entro GW.TEMPO_MASSIMO_NUOVO_TENTATIVO secondi dal suo inizio, e la
                # catena parte dal modello che ha chiesto lo strumento.
                messages2 = GW.messaggi_dopo_strumento(messages, testo, tu, ris)
                m_istr = GW.messaggi_con_istruzione(messages2, rec["lingua"])
                passi = [("continuazione", mod_giro, messages2),
                         ("istruzione", mod_giro, m_istr),
                         ("altro_modello", GW.altro_modello_collaudato(mod_giro), m_istr)]
                seguito = ""
                rec["passi_continuazione"] = []
                for passo, mod, msgs in passi:
                    if rec["passi_continuazione"] and not GW.nuovo_tentativo_consentito(
                            GW._orologio() - inizio, len(rec["passi_continuazione"]), continuazione=True):
                        rec["tempo_massimo_superato"] = True
                        break
                    rec["passi_continuazione"].append(passo)
                    try:
                        r2 = chiama(mod, msgs, MAX_TOKENS_CALCOLA, system=sistema)
                    except Exception as e2:
                        if mod == rec["modello_richiesto"] and not in_prova["errore"]:
                            in_prova["errore"] = _codice_errore(e2)
                        rec["modelli_effettivi"].append(f"errore:{mod}")
                        stop_giri["continuazione"].append(f"errore:{type(e2).__name__}")
                        seguito = ""
                        continue
                    rec["modelli_effettivi"].append(r2.get("model", ""))
                    stop_giri["continuazione"].append(r2.get("stop_reason"))
                    seguito = testo_del_giro(r2)
                    mod_testo = mod
                    if not testo_senza_contenuto(seguito):
                        break
                    if mod == rec["modello_richiesto"] and not in_prova["senza_contenuto"]:
                        in_prova["senza_contenuto"] = f"stop_reason={r2.get('stop_reason')}"
                testo = (testo + seguito) if not testo_senza_contenuto(seguito) else ""
            else:
                # File, menu e food cost scrivono file o leggono altri archivi: nel collaudo non si eseguono.
                strumenti.append({"nome": nome, "input": inp, "eseguito": False,
                                  "nota": "strumento non eseguito nel collaudo: risposta incompleta, da segnalare"})
        vuota = testo_senza_contenuto(testo) and not (usi and strumenti and not strumenti[-1]["eseguito"])
        # Revisione interna #879 (P2-1): NESSUN mascheramento residuo. L'esito è «ok» SOLO se TUTTO il testo finale
        # viene dal modello in prova: il turno del primo giro (testo e richiesta dello strumento: mod_giro) e, dopo
        # «calcola», il passo della continuazione che ha scritto il seguito (mod_testo). Prima contava solo
        # l'ultimo autore: «529 al primo giro → l'altro modello chiede calcola → continuazione vuota ×2 → risponde il
        # modello in prova» usciva «ok», con la scelta dello strumento fatta dall'altro modello. Altrimenti l'esito
        # è «ripiego»: la risposta della catena del prodotto si registra in «ripiego_prodotto» coi modelli effettivi
        # che l'hanno scritta, non vale come risposta del modello in prova (risposta e controllo dei numeri vuoti).
        contributi = [mod_giro]
        if mod_testo and usi and strumenti and strumenti[-1].get("eseguito"):
            contributi.append(mod_testo)
        if not vuota and any(m != rec["modello_richiesto"] for m in contributi):
            rec["ripiego_prodotto"] = {"modelli": contributi, "modello": contributi[-1], "risposta": testo,
                                       "nota": "risposta (anche solo in parte) della catena di ripiego del prodotto, "
                                               "non del modello in prova: non conta come sua risposta"}
            codice = in_prova["errore"] or in_prova["senza_contenuto"] or "ripiego"
            rec.update(esito="ripiego", risposta="", codice=codice,
                       errore=f"il modello in prova {rec['modello_richiesto']} non ha scritto tutta la risposta "
                              f"({codice}); modelli della risposta: {', '.join(contributi)}",
                       strumenti=strumenti, stop_reason=r1.get("stop_reason"), stop_reasons=stop_giri,
                       controllo_numeri=controllo_numeri("", voce["q"], sistema + "\n\n" + messaggio, calcoli))
            rec["costo"] = _riepilogo_costo(costi)
            rec["secondi"] = round(time.time() - t0, 2)
            return rec
        esito = "ok"
        if vuota:
            # nessun testo da nessun modello: se il modello in prova ha fallito per errore, l'esito è «errore»
            esito = "errore" if in_prova["errore"] else "risposta_vuota"
            rec["codice"] = in_prova["errore"] or in_prova["senza_contenuto"] or "senza_contenuto"
            if in_prova["errore"]:
                rec["errore"] = f"il modello in prova {rec['modello_richiesto']} è fallito ({in_prova['errore']})"
        rec.update(esito=esito, risposta="" if vuota else testo,
                   strumenti=strumenti, stop_reason=r1.get("stop_reason"), stop_reasons=stop_giri,
                   controllo_numeri=controllo_numeri("" if vuota else testo, voce["q"],
                                                     sistema + "\n\n" + messaggio, calcoli))
    except Exception as e:  # l'errore si riporta, non si nasconde
        # l'errore si riporta, non si nasconde: al registro il messaggio generico col codice
        # (dettaglio nel log del server) più il SOLO codice HTTP del fornitore, se c'è (es. 529)
        _st = __import__("re").search(r"API (\d{3})\b", str(e))
        rec.update(esito="errore", errore=_testo_errore(e) + (f" [HTTP {_st.group(1)}]" if _st else ""))
        if rec.get("passi_primo_giro"):
            rec["codice"] = in_prova["errore"] or _codice_errore(e)
    rec["costo"] = _riepilogo_costo(costi)
    rec["secondi"] = round(time.time() - t0, 2)
    return rec
