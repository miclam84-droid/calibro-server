# ============================================================
# classificatore.py — riconoscimento dell'INTENTO per la chat unificata (step 2).
#
# ISOLATO: non ancora cablato nei gestori chat. Da collaudare prima del wire.
#
# Principio (richiesta del revisore): INTENTO != ARGOMENTO. Si legge il GESTO
# richiesto, non il tema. Stesso argomento "panna":
#   "perche' la panna impazzisce?"        -> scienza
#   "calcolami le proporzioni ... panna"  -> calcolo
#   "dove trovo lo strumento ... panna?"  -> navigazione
#
# Meccanismo IBRIDO (decisione del revisore):
#   1) fast-path deterministico sui segnali d'azione forti (incl. VETO SCIENZA,
#      che vince sempre);
#   2) LLM leggero SOLO quando il fast-path non e' sicuro (classifica sul
#      significato: regge parafrasi e colloquiale). Puo' AGGIUNGERE scienza, mai
#      toglierla.
#   3) MISTO: due azioni insieme -> lista ordinata di intenti (eseguiti in sequenza).
#
# Output (contratto): {"intenti":[{"tipo","confidenza","via","parametri"}], "motivo"}.
# ============================================================
import re

TIPI = ("scienza", "navigazione", "generale", "web", "calcolo", "file")

# ── Segnali d'AZIONE (non di argomento), trilingue IT/EN/ES ──────────────────
# VETO SCIENZA: segnali forti di spiegazione/comprensione/fenomeno. Vince sempre.
_SIG_SCIENZA = [
    "perche", "perché", "come mai", "spiega", "spiegami", "spiegare", "come si spiega",
    "cosa succede", "cosa provoca", "da cosa dipende", "e' normale che", "ipotesi",
    "why ", "why does", "why do", "why is", "explain", "what happens", "what causes",
    "por que", "por qué", "porque se", "explica", "explícame", "explicame", "qué pasa",
]
_SIG_NAV = [
    "dove trovo", "dove si trova", "dove sta", "dov'e", "dov'è", "come uso", "come si usa",
    "come faccio a usare", "in quest'app", "in questa app", "nell'app", "apri la",
    "qual e' lo strumento", "quale strumento", "in che sezione", "in che pagina",
    "where do i find", "where is", "how do i use", "how to use", "which tool", "in this app",
    "donde encuentro", "dónde encuentro", "donde esta", "dónde está", "como uso", "cómo uso",
    "que herramienta", "qué herramienta", "en esta app",
]
_SIG_CALCOLO = [
    "calcola", "calcolami", "calcolare", "quanto", "quanti", "quanta", "proporzion",
    "le dosi", "dosaggio", "bilancia", "bilanciami", "converti", "convertimi", "quant'e",
    "calculate", "how much", "how many", "proportion", "ratio", "dose", "dosage", "convert",
    "balance the", "work out",
    "calcula", "calcúlame", "calculame", "cuanto", "cuánto", "cuanta", "cuánta",
    "proporcion", "dosis", "convierte", "equilibra",
]
_SIG_FILE = [
    "genera", "generami", "generare", "fammi un", "creami", "crea un", "esporta",
    "in pdf", "in excel", "in word", "un file", "un foglio", "un documento", "una tabella",
    "scaricare", "da scaricare", "scaricabile",
    "generate", "make me a", "create a", "export", "a pdf", "an excel", "a word",
    "a file", "a spreadsheet", "a document", "a table", "download",
    "genera un", "hazme un", "crea un archivo", "un pdf", "un excel", "una hoja",
    "un documento", "una tabla", "descargar",
]
_SIG_WEB = [
    "prezzo", "prezzi", "quanto costa", "costo di", "oggi", "adesso", "in questo momento",
    "notizi", "meteo", "che tempo", "aggiornat", "ultim", "stasera", "domani", "quotazion",
    "cerca online", "sul web", "price", "how much is", "today", "right now", "news",
    "weather", "latest", "tonight", "tomorrow", "search online", "on the web",
    "precio", "cuesta", "hoy", "ahora", "noticias", "clima", "tiempo", "ultimas", "últimas",
    "esta noche", "mañana", "busca en",
]

_SIG = {"scienza": _SIG_SCIENZA, "navigazione": _SIG_NAV, "calcolo": _SIG_CALCOLO,
        "file": _SIG_FILE, "web": _SIG_WEB}


def _match(dl, segnali):
    return any(s in dl for s in segnali)


def _fast_path(dl):
    """Ritorna la lista dei tipi 'accesi' dai segnali forti, in ordine d'esecuzione
    (scienza prima = capire, poi l'operazione). Vuota se nessun segnale forte.
    Priorita' dello slot operazione: file > web > calcolo. Esempi del conflitto:
      'quanto costa oggi il burro' -> web (prezzo/oggi), non calcolo (nonostante 'quanto');
      'calcolami le dosi'          -> calcolo; 'fammi un pdf dei prezzi' -> file.
    Un GESTO di navigazione ('come uso / dove trovo ...') sopprime il calcolo: chiedere come
    usare 'i calcolatori' e' navigazione, non un calcolo, anche se il sostantivo-sezione
    'calcolatori' contiene il verbo 'calcola' (intento = gesto, non argomento)."""
    accesi = []
    nav = _match(dl, _SIG_NAV)
    if _match(dl, _SIG_SCIENZA):          # VETO SCIENZA: se c'e', va in testa.
        accesi.append("scienza")
    # Slot operazione/info: UNO solo, in ordine di priorita'.
    if _match(dl, _SIG_FILE):
        accesi.append("file")
    elif _match(dl, _SIG_WEB):            # web prima di calcolo: 'quanto costa oggi' = prezzo
        accesi.append("web")
    elif _match(dl, _SIG_CALCOLO) and not nav:   # un gesto di navigazione non e' un calcolo
        accesi.append("calcolo")
    # Navigazione: se c'e' il gesto e nessuno slot operazione ha vinto.
    if nav and not any(t in ("file", "web", "calcolo") for t in accesi):
        accesi.append("navigazione")
    return accesi


def _via_llm(domanda):
    """Classificazione sul SIGNIFICATO quando il fast-path non basta. Haiku/gpt-4o-mini.
    Ritorna un tipo tra TIPI, o None su errore (il chiamante fa fallback a 'generale')."""
    try:
        import ai_gateway as GW
        prompt = (
            "Sei il classificatore d'intento di Matter, app scientifica per cucina, bar e "
            "panificazione. Classifica l'INTENTO di questa richiesta in UNA parola tra: "
            "scienza, navigazione, generale, web, calcolo, file.\n"
            "Guarda l'AZIONE richiesta, non solo l'argomento.\n"
            "- scienza: vuole capire, spiegare o RISOLVERE un fenomeno o un problema di "
            "cucina/bar/panificazione (perche' succede, cosa non va, come rimediare: una salsa "
            "impazzita, un impasto che non lievita, un'emulsione separata). E' il dominio di "
            "Matter: nel dubbio tra scienza e generale su un tema di cucina/mestiere, scegli scienza.\n"
            "- navigazione: chiede dove/come usare una funzione dell'app.\n"
            "- calcolo: chiede un numero, proporzioni, dosi, una conversione.\n"
            "- file: chiede di generare un PDF/Excel/Word/documento.\n"
            "- web: chiede informazioni attuali (prezzi, oggi, notizie, meteo).\n"
            "- generale: SOLO se non riguarda cucina/bar/panificazione.\n"
            "Rispondi SOLO con la parola.\nRichiesta: " + str(domanda)[:500]
        )
        out = (GW.route_fast(prompt, max_tokens=6) or "").strip().lower()
        for t in TIPI:
            if t in out:
                return t
    except Exception:
        pass
    return None


def classifica(domanda, lingua="it", usa_llm=True):
    """Ritorna il RisultatoIntento del contratto:
      {"intenti":[{"tipo","confidenza","via","parametri"}...], "motivo"}
    intenti ha piu' elementi se la richiesta e' MISTA (eseguiti in sequenza)."""
    dl = " " + (domanda or "").lower().strip() + " "
    accesi = _fast_path(dl)

    if accesi:
        intenti = [{"tipo": t, "confidenza": 0.9, "via": "fast-path", "parametri": None}
                   for t in accesi]
        motivo = "fast-path: " + "+".join(accesi)
        return {"intenti": intenti, "motivo": motivo}

    # Niente segnale forte -> LLM sul significato (se abilitato), altrimenti generale.
    tipo = _via_llm(domanda) if usa_llm else None
    if tipo:
        return {"intenti": [{"tipo": tipo, "confidenza": 0.7, "via": "llm", "parametri": None}],
                "motivo": "llm: " + tipo}
    return {"intenti": [{"tipo": "generale", "confidenza": 0.5, "via": "fallback", "parametri": None}],
            "motivo": "fallback generale"}
