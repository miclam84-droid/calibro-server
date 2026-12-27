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
- Chiama il modello direttamente (come lo strumento Q1): nessun registro costi su database.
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

VARIANTI = ("attuale", "candidata")
MODELLI = ("haiku", "sonnet")
SEP_CONTESTO = "\n\nCONTESTO DAL GRAFO:\n"
MAX_TOKENS = 8192            # come /chiedi/stream (prima chiamata)
MAX_TOKENS_CALCOLA = 1400    # come /chiedi/stream (continuazione dopo «calcola»)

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
    "Se il valore chiesto è scritto nel contesto, dallo come valore orientativo, con la fonte se il "
    "contesto la scrive accanto al valore (mai una fonte inventata) e con la leva per tararlo al banco: "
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
     "per questo «verificato»: presentalo come valore di riferimento o orientativo.\n"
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
     "orientativo e non si allentano per dare una risposta più comoda. Non danno numeri: un limite di "
     "sicurezza si dà solo con la sua fonte puntuale scritta accanto, altrimenti si rimanda al piano "
     "HACCP del locale.\n", 1),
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


# ── Impronta del testo (revisione interna #786, 28/12) ───────────────────────────────────────
# Prima copriva solo istruzioni IT + intestazione, a contesto vuoto: le etichette dei blocchi (stato dei
# numeri, valori di sicurezza, ricetta, Quaderno, guide, scheda aperta, manifest) restavano fuori, e un
# giro non registrava con quali etichette era stato fatto. Ora l'impronta comprende anche quelle: il
# prompt costruito su un contesto finto fisso che attraversa ogni blocco di ai.costruisci_prompt, più le
# costanti dei blocchi che aggiunge routes/chat.py. Valori segnaposto, senza significato scientifico.
DOMANDA_IMPRONTA = "Domanda fissa per l'impronta del testo candidato."
CONTESTO_IMPRONTA = {
    "fenomeni": [{"name": "Fenomeno segnaposto", "domain": "cucina", "data": {},
                  "collegamenti": [{"verso": "Prodotto segnaposto", "dominio": "cucina",
                                    "relazione": "si_manifesta_in", "id": "p0", "tipo": "Prodotto",
                                    "data": {"target": "1 unità", "ruolo": "segnaposto"}}]}],
    "errori": ["Errore segnaposto (cucina): 2 unità"],
    "prodotti_fisici": [
        {"nome": "Riga con fonte", "brix": 3, "fonte": "Fonte segnaposto"},
        {"nome": "Riga senza fonte", "brix": 4},
        {"nome": "Riga di sicurezza", "t_sicurezza": "5 unità"},
        {"nome": "Riga di sicurezza con fonte", "t_sicurezza": "6 unità", "t_sicurezza_fonte": "Fonte segnaposto"},
    ],
}
ETICHETTE_CHAT = ("INTESTAZIONE_GROUNDING", "STATO_RICETTA", "STATO_MEMORIA", "STATO_GUIDA",
                  "STATO_SCHEDA_FENOMENO", "STATO_SCHEDA_INGREDIENTE", "STATO_PLANNER", "MANIFEST_RICETTE")


def impronta_testo(variante="attuale"):
    """Testo dell'impronta: istruzioni IT della variante, senza le righe della data, + ogni blocco del
    contesto con le sue etichette (da ai.costruisci_prompt su CONTESTO_IMPRONTA) + le etichette di
    routes/chat.py (l'intestazione del grounding della variante al posto di quella della chat)."""
    from ai import costruisci_prompt
    from routes import chat as RC
    p = istruzioni_variante(costruisci_prompt(DOMANDA_IMPRONTA, CONTESTO_IMPRONTA, lang="it"), variante)
    etichette = {k: getattr(RC, k) for k in ETICHETTE_CHAT}
    etichette["INTESTAZIONE_GROUNDING"] = INTESTAZIONE_GROUNDING[variante]
    return senza_data(p + "\n\n" + "\n".join(f"{k}={etichette[k]}" for k in ETICHETTE_CHAT))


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
            prompt = prompt + ("\n\n" + INTESTAZIONE_GROUNDING[variante] + "\n" + "\n".join(f"- {g}" for g in gnd) + "\n")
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
    return {"haiku": GW._MODEL_HAIKU, "sonnet": GW._MODEL_SONNET}[nome]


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


# ── Una domanda, un modello, una variante ─────────────────────────────────────────────────────
def esegui_domanda(db, voce, modello, variante, chiama=None):
    chiama = chiama or _chiama_modello
    from ai import _TOOLS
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
            rec["secondi"] = round(time.time() - t0, 2)
            return rec
        sistema, messaggio = p["sistema"], p["messaggio"]
        rec.update(sistema_testo=sistema, prompt_testo=messaggio, grounding=p["grounding"],
                   fenomeni_grafo=p["fenomeni_grafo"], termini_estratti=p["termini_estratti"], sistema_sha256=_sha(sistema),
                   sistema_sha256_senza_data=_sha(senza_data(sistema)), prompt_sha256=_sha(messaggio),
                   strumenti_sha256=_sha(json.dumps(_TOOLS, ensure_ascii=False, sort_keys=True)))
        messages = [{"role": "user", "content": messaggio}]
        r1 = chiama(rec["modello_richiesto"], messages, MAX_TOKENS, system=sistema, tools=_TOOLS)
        rec["modelli_effettivi"].append(r1.get("model", ""))
        testo = "".join(b.get("text", "") for b in r1.get("content", []) if b.get("type") == "text")
        usi = [b for b in r1.get("content", []) if b.get("type") == "tool_use"]
        strumenti, calcoli = [], []
        if usi:
            tu = usi[-1]                     # come /chiedi/stream: si esegue l'ultima richiesta di strumento
            nome, inp = tu.get("name") or "calcola", tu.get("input") or {}
            if nome == "calcola":
                ris = Motore.esegui(inp.get("calcolo", ""), inp.get("parametri", {}))
                calcoli.append(ris)
                strumenti.append({"nome": nome, "input": inp, "risultato": ris, "eseguito": True})
                messages2 = messages + [
                    {"role": "assistant", "content": [{"type": "tool_use", "id": tu.get("id"), "name": tu.get("name"), "input": inp}]},
                    {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tu.get("id"),
                                                  "content": json.dumps(ris, ensure_ascii=False)}]},
                ]
                r2 = chiama(rec["modello_richiesto"], messages2, MAX_TOKENS_CALCOLA, system=sistema)
                rec["modelli_effettivi"].append(r2.get("model", ""))
                testo += "".join(b.get("text", "") for b in r2.get("content", []) if b.get("type") == "text")
            else:
                # File, menu e food cost scrivono file o leggono altri archivi: nel collaudo non si eseguono.
                strumenti.append({"nome": nome, "input": inp, "eseguito": False,
                                  "nota": "strumento non eseguito nel collaudo: risposta incompleta, da segnalare"})
        rec.update(esito="ok", risposta=testo, strumenti=strumenti, stop_reason=r1.get("stop_reason"),
                   controllo_numeri=controllo_numeri(testo, voce["q"], sistema + "\n\n" + messaggio, calcoli))
    except Exception as e:  # l'errore si riporta, non si nasconde
        # l'errore si riporta, non si nasconde: al registro il messaggio generico col codice
        # (dettaglio nel log del server) più il SOLO codice HTTP del fornitore, se c'è (es. 529)
        _st = __import__("re").search(r"API (\d{3})\b", str(e))
        rec.update(esito="errore", errore=_testo_errore(e) + (f" [HTTP {_st.group(1)}]" if _st else ""))
    rec["secondi"] = round(time.time() - t0, 2)
    return rec
