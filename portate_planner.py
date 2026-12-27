# -*- coding: utf-8 -*-
# ============================================================
# PORTATE DEL PLANNER — in che portata va un piatto, con una regola esplicita.
#
# Da dove viene la portata (giro in produzione del 23/12, difetto A):
#   il Planner (/v1/planner/genera) legge la colonna `ricette.portata`. Quella colonna è stata
#   riempita da /admin/categorizza-portate con PAROLE NEL NOME, controllate nell'ordine
#   primo → secondo → contorno → dolce → antipasto → base: la prima che compare vince. Così
#   «Zuppa Inglese» diventa primo per «zuppa», «Baklava con pasta fillo», «Pasta Frolla Sablée»
#   e «Pâte à choux (pasta bignè)» per «pasta», «Pesto alla Genovese» per «genovese» (la regola
#   «base» conteneva «pesto», ma arrivava dopo). Le salse senza parola utile sono passate da
#   /admin/categorizza-ai (AI, una parola) e qualcuna è finita tra i contorni (Salsa Mornay,
#   Salsa Mustarda). È un errore del DATO: qui NON si corregge il database (nessuna scrittura);
#   la regola sotto si applica quando il Planner legge, e gli ID da correggere stanno in
#   sql/P1_portate_ricette_ELENCO_SOLA_LETTURA.sql per un lotto futuro.
#
# Come decide portata_effettiva(nome, portata_db, disciplina), in quest'ordine:
#   1. BASE — il nome COMINCIA con una preparazione che non è un piatto da menu (salsa, pesto,
#      maionese, fondo, brodo, pasta frolla, pâte à choux, crema pasticcera, ganache…) -> "base".
#      Solo l'inizio del nome: «Tortellini in brodo», «Polpo con salsa romesco», «Trofie al
#      pesto» restano piatti.
#   2. DOLCE — la ricetta è di pasticceria/gelateria (campo `disciplina`) oppure il nome
#      contiene un dolce inequivocabile (zuppa inglese, baklava, tiramisù…), e il database la
#      mette tra antipasto/primo/secondo/contorno -> "dolce".
#   3. Altrimenti resta quella del database.
# Deterministica: nessuna AI, nessuna rete, nessun DB.
# ============================================================
import re
import unicodedata

BASE = "base"
DOLCE = "dolce"

# portate «salate» da menu: un dolce qui dentro è sicuramente fuori posto
PORTATE_SALATE = frozenset({"antipasto", "primo", "secondo", "contorno"})

# discipline della ricetta che producono solo dolci (viste nel dump del 19/12: tutte dolci)
DISCIPLINE_DOLCI = frozenset({"pasticceria", "gelateria", "dolce", "gelato"})

# 1. inizio del nome (normalizzato: minuscolo, senza accenti) -> preparazione di base
INIZI_BASE = (
    # salse e condimenti
    "salsa", "salse", "pesto", "maionese", "besciamella", "bechamel", "mornay",
    "hollandaise", "olandese", "demi-glace", "demi glace", "roux", "vinaigrette", "mostarda",
    "ketchup", "condimento", "salamoia",
    # fondi e brodi
    "fondo", "fumetto", "fumet", "brodo", "dashi", "court bouillon",
    # basi di pasticceria
    "pasta frolla", "frolla", "pasta sfoglia", "pasta choux", "pasta bigne", "pate a choux",
    "pate sucree", "pate brisee", "pate feuilletee", "pasta brisee", "crema pasticcera",
    "creme patissiere", "crema diplomatica", "creme diplomat", "crema mousseline",
    "creme mousseline", "crema inglese", "ganache", "glassa", "pan di spagna", "pralinato",
    "sciroppo", "confettura", "cioccolato temperato", "caramello salato",
)

# 2. dolci riconoscibili dal nome anche senza disciplina di pasticceria
DOLCI_NEL_NOME = (
    "zuppa inglese", "baklava", "tiramisu", "panna cotta", "pannacotta", "cassata", "pastiera",
    "profiterol", "cheesecake", "creme brulee", "semifreddo", "sorbetto", "cannoli", "cannolo",
    "babà", "baba al", "millefoglie", "sfogliatella", "zeppole", "struffoli", "torta della nonna",
    "sacher",
)


def norm(testo):
    """minuscolo, senza accenti, apostrofi e spazi uniformi: «Pâte à choux» -> «pate a choux»."""
    if not isinstance(testo, str):
        return ""
    s = unicodedata.normalize("NFKD", testo)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.replace("’", "'").replace("_", " ").lower()
    return re.sub(r"\s+", " ", s).strip()


def _comincia_con(nome_n, inizio):
    """True se il nome comincia con `inizio` come PAROLA intera («salsa» sì, «salsiccia» no)."""
    if not nome_n.startswith(inizio):
        return False
    resto = nome_n[len(inizio):]
    return resto == "" or not resto[0].isalnum()


def _contiene(nome_n, frase):
    f = norm(frase)
    return re.search(r"(?<![a-z0-9])" + re.escape(f) + r"(?![a-z0-9])", nome_n) is not None


def portata_effettiva(nome, portata_db, disciplina=None):
    """(portata, motivo). motivo è None se resta quella del database, altrimenti una frase breve
    che dice quale regola l'ha spostata (serve al conteggio e all'elenco per il lotto)."""
    pdb = (portata_db or "").strip().lower()
    nome_n = norm(nome)
    for inizio in INIZI_BASE:
        if _comincia_con(nome_n, inizio):
            if pdb == BASE:
                return BASE, None
            return BASE, "preparazione di base, non un piatto da menu («%s…»)" % inizio
    if pdb in PORTATE_SALATE:
        disc = norm(disciplina)
        if disc in DISCIPLINE_DOLCI:
            return DOLCE, "ricetta di %s: è un dolce" % disc
        for frase in DOLCI_NEL_NOME:
            if _contiene(nome_n, frase):
                return DOLCE, "dolce riconosciuto dal nome («%s»)" % frase
    return pdb, None
