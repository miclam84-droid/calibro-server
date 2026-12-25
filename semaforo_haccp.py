"""Semaforo HACCP e stato allergeni per i dati operativi di un ingrediente (consumati da Cifra).

Regola: un dato MANCANTE non diventa mai «sicuro».
- shelf life assente, non numerica, negativa o non finita -> shelf_life_giorni = None,
  semaforo «non_valutabile» e un motivo leggibile in it/en/es. Mai «verde».
- shelf life presente e valida -> soglie invariate (<=2 rosso, <=7 giallo, altrimenti verde).
- allergeni assenti nel grafo -> la lista resta [] (stessa forma della risposta), ma lo stato
  dice «non_verificati»: una lista vuota per mancanza di dati non vuol dire «senza allergeni».

Funzioni pure, nessun I/O.
"""
import math

NON_VALUTABILE = "non_valutabile"

_MOTIVI_SHELF = {
    "mancante": {
        "it": "Shelf life non disponibile per questo ingrediente: non valutabile. Va stabilita dal titolare (OSA) con il proprio piano HACCP, le prove o i dati del produttore.",
        "en": "Shelf life not available for this ingredient: cannot be assessed. It must be set by the food business operator with their own HACCP plan, tests or manufacturer data.",
        "es": "Vida útil no disponible para este ingrediente: no evaluable. Debe establecerla el operador (OEA) con su propio plan APPCC, pruebas o datos del fabricante.",
    },
    "non_valido": {
        "it": "Shelf life presente ma non valida (non è un numero di giorni ≥ 0): non valutabile. Va verificata con il piano HACCP o i dati del produttore.",
        "en": "Shelf life present but not valid (not a number of days ≥ 0): cannot be assessed. Check it against the HACCP plan or manufacturer data.",
        "es": "Vida útil presente pero no válida (no es un número de días ≥ 0): no evaluable. Debe verificarse con el plan APPCC o los datos del fabricante.",
    },
}

_MOTIVO_ALLERGENI = {
    "it": "Allergeni non presenti nei dati di questo ingrediente: la lista vuota NON significa «senza allergeni». Verificare l'etichetta (Reg. UE 1169/2011).",
    "en": "Allergens are missing from this ingredient's data: the empty list does NOT mean «allergen-free». Check the label (Reg. EU 1169/2011).",
    "es": "Los alérgenos no figuran en los datos de este ingrediente: la lista vacía NO significa «sin alérgenos». Verificar la etiqueta (Reg. UE 1169/2011).",
}


def _giorni_validi(v):
    """True solo per un numero vero (non bool), finito e >= 0."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    return math.isfinite(v) and v >= 0


def valuta_shelf_life(op):
    """Da un dict `operativo` (o None) a (shelf_life_giorni, semaforo_haccp, motivo).

    motivo e' None quando il semaforo e' valutato, altrimenti {it, en, es}."""
    op = op if isinstance(op, dict) else {}
    if op.get("shelf_life_giorni") is None:
        return None, NON_VALUTABILE, dict(_MOTIVI_SHELF["mancante"])
    sl = op["shelf_life_giorni"]
    if not _giorni_validi(sl):
        return None, NON_VALUTABILE, dict(_MOTIVI_SHELF["non_valido"])
    if sl <= 2:
        semaforo = "rosso"
    elif sl <= 7:
        semaforo = "giallo"
    else:
        semaforo = "verde"
    return sl, semaforo, None


def stato_allergeni(op):
    """Da un dict `operativo` (o None) a (allergeni, allergeni_stato, allergeni_motivo).

    allergeni mantiene la forma di prima ([] se manca); lo stato e' «da_grafo» se il grafo
    ha una lista, «non_verificati» se il dato manca o non e' una lista."""
    op = op if isinstance(op, dict) else {}
    v = op.get("allergeni")
    if isinstance(v, list):
        return v, "da_grafo", None
    return (v if v is not None else []), "non_verificati", dict(_MOTIVO_ALLERGENI)
