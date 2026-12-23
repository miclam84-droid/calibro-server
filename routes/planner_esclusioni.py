# -*- coding: utf-8 -*-
"""Esclusioni del Planner (collaudo 22/12, P-2).

Prima: «Escludi ingredienti» confrontava solo i nomi degli ingredienti. Con «crostacei» escluso
il menu conteneva «Ceviche di gamberi» e «Jiaozi ai Gamberetti».

Ora:
- se una parola esclusa nomina uno dei 14 allergeni UE (es. «crostacei», «arachidi»,
  «frutta a guscio»), il piatto passa dal motore allergeni dell'app
  (routes/allergeni.py, analizza_allergeni: ingredienti E nome del piatto);
- TRE STATI per ogni piatto (revisore 23/12, verdetto su #824). Il motore NON cambia: cambia
  solo come il Planner trasforma il suo risultato in una decisione.
  1) ALLERGENE CERTO: un allergene escluso è tra quelli trovati dal motore -> il piatto esce;
  2) NON VERIFICATO: il motore segnala quell'allergene come POSSIBILE, oppure «informazione
     insufficiente» (ingrediente che non riconosce, prodotto composto) -> il piatto RESTA, ma
     segnato «non verificato» con il motivo. Con la MODALITÀ RIGOROSA (scelta dall'utente,
     spenta di default) esce anche lui;
  3) NESSUN ALLERGENE INDIVIDUATO con dati sufficienti -> il piatto resta, senza mai dirlo
     «sicuro»: il controllo usa solo i dati disponibili (niente contaminazioni crociate).
  Prima (primo giro) anche gli stati 2 uscivano sempre: circa il 40 % delle ricette perse.
- le altre parole (es. «maiale») restano un confronto di testo, ora anche sul nome del piatto e
  con singolare/plurale; i nomi di ingrediente vuoti sono ignorati.
Deterministico, nessuna AI, nessuna query."""
import re
import unicodedata

from routes.allergeni import ALLERGENI_UE, analizza_allergeni, _MOTIVO_COMPOSTO, _MOTIVO_SOLO_NOME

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


_NOMI = {a["id"]: a for a in ALLERGENI_UE}

# testo fisso del Planner (revisore 23/12): accanto a ogni esclusione di allergeni
AVVERTENZA = ("Controllo basato sui dati disponibili: non garantisce l'assenza di contaminazioni "
              "crociate. Non è una certificazione di sicurezza alimentare.")


def nomi_allergeni(ids):
    """Nome in italiano («nome», di sempre) più inglese e spagnolo per la pagina."""
    return [{"id": i, "nome": _NOMI[i]["it"], "en": _NOMI[i]["en"], "es": _NOMI[i]["es"]}
            for i in sorted(ids)]


def _tipo_insufficiente(motivo):
    if motivo == _MOTIVO_COMPOSTO:
        return "composto"
    if motivo == _MOTIVO_SOLO_NOME:
        return "solo_nome"
    return "non_riconosciuto"


def valuta(nome_piatto, nomi_ingredienti, ids_allergeni, termini_testo):
    """Decisione del Planner su un piatto. Ritorna (stato, verifica):
      ('allergene', None)  allergene escluso CERTO -> fuori;
      ('testo', None)      contiene una parola esclusa che non è un allergene UE -> fuori;
      ('non_verificata', {causa, possibili, ingredienti}) -> resta (fuori solo in modalità rigorosa);
         causa «possibile» se un allergene escluso è possibile, altrimenti «dati_insufficienti»;
      (None, None)         nessun allergene escluso individuato: resta (non vuol dire «sicuro»).
    Usa analizza_allergeni così com'è (in italiano), senza regole nuove."""
    nomi = [n.strip() for n in (nomi_ingredienti or []) if n and str(n).strip()]
    nome_l = (nome_piatto or "").lower()
    a = None
    if ids_allergeni:
        a = analizza_allergeni(nomi, nome_piatto or "")
        if set(a["allergeni"]) & ids_allergeni:
            return "allergene", None
    if termini_testo:
        nomi_l = [n.lower() for n in nomi]
        for t in termini_testo:
            r = _radice(t)
            if r in nome_l or any(r in n or (len(n) >= 3 and n in t) for n in nomi_l):
                return "testo", None
    if a is not None:
        poss = [{"id": p["id"], "nome": _NOMI[p["id"]]["it"], "en": _NOMI[p["id"]]["en"],
                 "es": _NOMI[p["id"]]["es"], "termine": p["termine"]}
                for p in a["possibili"] if p["id"] in ids_allergeni]
        ingr = [{"ingrediente": v["ingrediente"], "tipo": _tipo_insufficiente(v["motivo"])}
                for v in a["informazione_insufficiente"]]
        if poss or ingr:
            return "non_verificata", {"causa": "possibile" if poss else "dati_insufficienti",
                                      "possibili": poss, "ingredienti": ingr}
    return None, None


def motivo_esclusione(nome_piatto, nomi_ingredienti, ids_allergeni, termini_testo, rigorosa=False):
    """Compatibilità: None se il piatto entra, altrimenti 'allergene' | 'testo' | 'non_verificata'
    (quest'ultimo solo con rigorosa=True)."""
    stato, _ = valuta(nome_piatto, nomi_ingredienti, ids_allergeni, termini_testo)
    if stato == "non_verificata" and not rigorosa:
        return None
    return stato
