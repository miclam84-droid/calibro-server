# affiliati_libri.py - libri scientifici di riferimento per disciplina ("Approfondisci").
# I link Amazon li costruisce SOLO affiliati.py (tag da AMAZON_TAG, nessun tag nel codice).
# Un link a dp/<ASIN> esce solo se il libro ha "verificato": True (titolo, autore ed
# edizione controllati a mano sulla pagina amazon.it). Oggi NESSUN libro e' verificato:
# la lista da spuntare e' in docs/sprint6/AFFILIATI-STATO-E-PIANO-22-12.md, §1.3.

import affiliati

# I libri di riferimento per disciplina (ASIN = codice prodotto Amazon).
# "verificato": False finche' Michele non ha aperto la pagina amazon.it e confermato
# titolo, autore, edizione e ASIN. "nota_verifica": cosa controllare.
LIBRI = {
    "panificazione": {
        "titolo": "Il pane. Tecniche e ricette (Hamelman)",
        "autore": "Jeffrey Hamelman",
        "asin": "8858014707",
        "verificato": False,
        "nota_verifica": "placeholder: non sappiamo se esista un'edizione italiana con questo titolo",
        "perche": "Il riferimento tecnico per la panificazione professionale.",
    },
    "pasticceria": {
        "titolo": "La scienza della pasticceria",
        "autore": "Dario Bressanini",
        "asin": "8858018745",
        "verificato": False,
        "nota_verifica": "libro esistente (Gribaudo); ASIN da verificare",
        "perche": "La chimica della pasticceria spiegata con rigore.",
    },
    "cucina": {
        "titolo": "Il cibo e la cucina (McGee)",
        "autore": "Harold McGee",
        "asin": "8865207981",
        "verificato": False,
        "nota_verifica": "CONFLITTO: in routes/misc.py (_BIBLIO_LIBRI) lo stesso libro ha ASIN 8865207108; almeno uno e' sbagliato",
        "perche": "La bibbia della scienza in cucina.",
    },
    "bar": {
        "titolo": "Liquid Intelligence (Dave Arnold)",
        "autore": "Dave Arnold",
        "asin": "0393089037",
        "verificato": False,
        "nota_verifica": "edizione inglese (W. W. Norton); ASIN da verificare",
        "perche": "La scienza e la tecnica della miscelazione d'avanguardia.",
    },
    "gelateria": {
        "titolo": "La scienza del gelato",
        "autore": "Dario Bressanini",
        "asin": "8858021517",
        "verificato": False,
        "nota_verifica": "titolo e autore da verificare prima dell'ASIN",
        "perche": "Bilanciamento e struttura del gelato, spiegati.",
    },
    "caffetteria": {
        "titolo": "The World Atlas of Coffee (Hoffmann)",
        "autore": "James Hoffmann",
        "asin": "1784724297",
        "verificato": False,
        "nota_verifica": "edizione inglese (2a ed.); ASIN da verificare",
        "perche": "Estrazione, tostatura e origine del caffè specialty.",
    },
}

# mappa alcune parole-chiave dei fenomeni alla disciplina (per suggerire il libro giusto)
_KEYWORD_DISC = {
    "lievit": "panificazione", "glutine": "panificazione", "impasto": "panificazione",
    "maillard": "cucina", "coagul": "cucina", "emulsion": "cucina", "brasatura": "cucina",
    "caramell": "pasticceria", "temperagg": "pasticceria", "meringa": "pasticceria",
    "diluizion": "bar", "shakerato": "bar", "distill": "bar",
    "pac": "gelateria", "overrun": "gelateria",
    "estrazion": "caffetteria", "tostatura": "caffetteria",
}

def libro_per_disciplina(disciplina):
    """Ritorna il libro di riferimento per una disciplina.
    "link" (pagina prodotto dp/ASIN) e "url" (ricerca Amazon) sono None quando non si puo'
    dare un link: tag AMAZON_TAG assente, ASIN non verificato, ricerca spenta."""
    d = (disciplina or "").lower()
    libro = LIBRI.get(d)
    if not libro:
        return None
    verificato = libro.get("verificato") is True
    return {
        "titolo": libro["titolo"],
        "autore": libro["autore"],
        "perche": libro["perche"],
        "verificato": verificato,
        "link": affiliati.amazon_dp_url(libro.get("asin", ""), libro.get("verificato")),
        "url": affiliati.amazon_ricerca_url((libro["titolo"] + " " + libro["autore"]).strip()),
    }

def libro_per_fenomeno(nome_fenomeno, disciplina=None):
    """Suggerisce il libro giusto per un fenomeno (dalla disciplina o dalle keyword)."""
    if disciplina:
        l = libro_per_disciplina(disciplina)
        if l: return l
    nome = (nome_fenomeno or "").lower()
    for kw, disc in _KEYWORD_DISC.items():
        if kw in nome:
            return libro_per_disciplina(disc)
    return libro_per_disciplina("cucina")  # fallback: McGee, il più generale
