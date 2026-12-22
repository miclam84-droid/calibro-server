# -*- coding: utf-8 -*-
"""Esclusioni del Planner (collaudo 22/12, P-2).

Prima: «Escludi ingredienti» confrontava solo i nomi degli ingredienti. Con «crostacei» escluso
il menu conteneva «Ceviche di gamberi» e «Jiaozi ai Gamberetti».

Ora:
- se una parola esclusa nomina uno dei 14 allergeni UE (es. «crostacei», «arachidi»,
  «frutta a guscio»), il piatto passa dal motore allergeni dell'app
  (routes/allergeni.py, analizza_allergeni: ingredienti E nome del piatto);
- PRUDENZA: il piatto resta fuori se ha l'allergene (certo), se lo ha «possibile», oppure se il
  motore segnala «informazione insufficiente» (un ingrediente che non sa giudicare);
- le altre parole (es. «maiale») restano un confronto di testo, ora anche sul nome del piatto e
  con singolare/plurale; i nomi di ingrediente vuoti sono ignorati.
Deterministico, nessuna AI, nessuna query."""
import re
import unicodedata

from routes.allergeni import ALLERGENI_UE, analizza_allergeni

# parola scritta nella pagina (già normalizzata) -> id allergene UE (Reg. UE 1169/2011, Allegato II)
# 1 glutine, 2 crostacei, 3 uova, 4 pesce, 5 arachidi, 6 soia, 7 latte, 8 frutta a guscio,
# 9 sedano, 10 senape, 11 sesamo, 12 solfiti, 13 lupini, 14 molluschi
TERMINI_ALLERGENE = {
    "glutine": 1, "gluten": 1, "cereali con glutine": 1, "celiachia": 1, "celiaci": 1, "celiaco": 1,
    "crostacei": 2, "crostaceo": 2,
    "uova": 3, "uovo": 3,
    "pesce": 4, "pesci": 4,
    "arachidi": 5, "arachide": 5, "noccioline": 5, "nocciolina": 5,
    "soia": 6, "soja": 6,
    "latte": 7, "lattosio": 7, "latticini": 7, "latticino": 7, "derivati del latte": 7,
    "frutta a guscio": 8, "frutti a guscio": 8, "frutta secca": 8,
    "sedano": 9,
    "senape": 10,
    "sesamo": 11,
    "solfiti": 12, "solfito": 12, "anidride solforosa": 12,
    "lupini": 13, "lupino": 13,
    "molluschi": 14, "mollusco": 14,
}

_NOMI_IT = {a["id"]: a["it"] for a in ALLERGENI_UE}


def _norm(testo):
    t = unicodedata.normalize("NFKC", str(testo or "")).lower().strip()
    t = re.sub(r"\s+", " ", t)
    t = re.sub(r"^(senza|niente|no)\s+", "", t)          # «senza glutine» -> «glutine»
    return t.strip(" .;:")


def _radice(t):
    """«gamberi» -> «gamber» (prende gamberetti), «maiale» -> «maial». Solo parole lunghe."""
    return t[:-1] if len(t) >= 5 and t[-1] in "aeiou" else t


def prepara(escludi):
    """Lista scritta dall'utente -> (id allergeni UE, termini di testo). Voci vuote ignorate."""
    ids, testo = set(), []
    for x in (escludi or []):
        t = _norm(x)
        if not t:
            continue
        if t in TERMINI_ALLERGENE:
            ids.add(TERMINI_ALLERGENE[t])
        elif t not in testo:
            testo.append(t)
    return ids, testo


def nomi_allergeni(ids):
    return [{"id": i, "nome": _NOMI_IT[i]} for i in sorted(ids)]


def motivo_esclusione(nome_piatto, nomi_ingredienti, ids_allergeni, termini_testo):
    """None se il piatto può entrare; altrimenti 'allergene' | 'dubbio' | 'testo'.
    'dubbio' = allergene possibile o informazione insufficiente: nel dubbio fuori."""
    nomi = [n.strip() for n in (nomi_ingredienti or []) if n and str(n).strip()]
    nome_l = (nome_piatto or "").lower()
    if ids_allergeni:
        a = analizza_allergeni(nomi, nome_piatto or "")
        if set(a["allergeni"]) & ids_allergeni:
            return "allergene"
        if any(p["id"] in ids_allergeni for p in a["possibili"]) or a["informazione_insufficiente"]:
            return "dubbio"
    if termini_testo:
        nomi_l = [n.lower() for n in nomi]
        for t in termini_testo:
            r = _radice(t)
            if r in nome_l or any(r in n or (len(n) >= 3 and n in t) for n in nomi_l):
                return "testo"
    return None
