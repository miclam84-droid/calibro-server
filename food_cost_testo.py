"""Grammature scritte a mano in una voce di menu → righe ingrediente (PR food-cost-piatto).

Il giro del 23/12 (passo 8): nel Menu una voce libera «Spaghetti al pomodoro» con la descrizione
«spaghetti 100 g, pomodoro 150 g, olio extravergine d'oliva 10 g, basilico 3 g, sale 2 g» dava
«serve una preparazione profilata con le dosi»: le grammature scritte non venivano lette.

Qui si leggono, senza AI e senza indovinare: una riga per pezzo separato da virgola (non quella
decimale tra due cifre), punto e virgola, «·» o a capo. Si riconosce «nome 100 g», «100 g nome», «100 g di nome», «nome: 100g».
Unità accettate: g, gr, grammi, kg, ml, cl, l, lt, litri, pz, pezzi. Un pezzo senza numero o
senza unità resta una riga col solo nome (quantità mancante): mai una dose inventata.
"""
import re

_UNITA = {
    "g": "g", "gr": "g", "grammi": "g", "grammo": "g", "gramos": "g", "grams": "g", "gram": "g",
    "kg": "kg", "chili": "kg", "chilo": "kg",
    "ml": "ml", "cl": "cl", "l": "l", "lt": "l", "litri": "l", "litro": "l", "litros": "l", "litres": "l",
    "pz": "pz", "pezzi": "pz", "pezzo": "pz", "pcs": "pz", "pieces": "pz", "piezas": "pz",
}
_U = r"(?P<u>kg|grammi|grammo|gramos|grams|gram|gr|g|ml|cl|litri|litro|litros|litres|lt|l|pezzi|pezzo|pieces|piezas|pcs|pz|chili|chilo)"
_NUM = r"(?P<q>\d+(?:[.,]\d+)?)"
# «nome 100 g» / «nome: 100g» / «nome - 100 g»
_NOME_QTA = re.compile(r"^(?P<nome>.*?\S)\s*[:\-–]?\s*" + _NUM + r"\s*" + _U + r"\.?$", re.I)
# «100 g nome» / «100g di nome» / «100 g de nombre» / «100 g of name»
_QTA_NOME = re.compile(r"^" + _NUM + r"\s*" + _U + r"\.?\s+(?:(?:di|d'|de|of)\s+)?(?P<nome>\S.*)$", re.I)
# la virgola tra due cifre è decimale («1,5 kg»), non un separatore
_SEP = re.compile(r"(?:(?<!\d),|,(?!\d)|[;\n·•])+")
MAX_RIGHE = 40


def _pulisci_nome(n):
    n = re.sub(r"\s+", " ", (n or "").strip(" .:-–\t"))
    return n


def grammature_da_testo(testo):
    """Lista di {nome, quantita, unita} (quantita/unita assenti se non scritte).
    quantita è un numero (virgola o punto), unita una tra g, kg, ml, cl, l, pz."""
    out = []
    if not testo or not isinstance(testo, str):
        return out
    for pezzo in _SEP.split(testo):
        p = pezzo.strip()
        if not p:
            continue
        m = _NOME_QTA.match(p) or _QTA_NOME.match(p)
        if m:
            nome = _pulisci_nome(m.group("nome"))
            if nome:
                q = float(m.group("q").replace(",", "."))
                out.append({"nome": nome, "quantita": q, "unita": _UNITA[m.group("u").lower()]})
                continue
        nome = _pulisci_nome(p)
        if nome:
            out.append({"nome": nome})
        if len(out) >= MAX_RIGHE:
            break
    return out[:MAX_RIGHE]


def ha_grammature(righe):
    return any(isinstance(r, dict) and r.get("quantita") not in (None, "", 0) for r in (righe or []))
