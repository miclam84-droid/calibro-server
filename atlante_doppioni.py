# -*- coding: utf-8 -*-
# ============================================================
# ATLANTE — DOPPIONI ing-/bio- (seed gemella del lotto 13e, giro 23/12).
#
# Lo stesso prodotto entra nell'Atlante da due strade:
#   - le mappe di routes/admin_migrazioni.py (nodi ing-*, nome con «DOP/IGP»,
#     regione da /admin/aggiungi-territorio);
#   - data/biodiversita_seed.json (/admin/importa-biodiversita), che cercava solo il nome
#     ESATTO: «Fico Bianco del Cilento» ≠ «Fico bianco del Cilento DOP» -> nuovo nodo bio-*.
# Il lotto 13e toglie data.regione al doppione (senza cancellare nodi né archi). Senza questo
# modulo, rilanciare una delle due rotte rimetterebbe la regione e annullerebbe il lotto.
#
# Regola: due nodi con la stessa CHIAVE (nome senza accenti, punteggiatura e sigle di tutela,
# più gli alias espliciti qui sotto) sono lo stesso prodotto dell'Atlante. Se uno dei due ha già
# data.regione, è quello che si arricchisce; all'altro la regione non si rimette.
# Funzioni pure, niente DB: le rotte passano le righe (id, name, ha_regione).
# ============================================================
import re
import unicodedata

# sigle di tutela che non cambiano il prodotto
_TUTELE = {"dop", "igp", "stg", "pat", "pdo", "pgi"}

# stesso prodotto con nomi diversi (non risolvibili con le sigle). Una riga ciascuno, con il perché.
ALIAS = {
    # IGP «Limone Costa d'Amalfi»: la varietà è lo sfusato amalfitano (coppia del lotto 13e)
    "limone di amalfi sfusato": "limone costa d amalfi",
}


def chiave_atlante(nome):
    """«Fico bianco del Cilento DOP» e «Fico Bianco del Cilento» -> «fico bianco del cilento».
    «'Nduja di Spilinga» -> «nduja di spilinga». Mai solleva."""
    if not isinstance(nome, str):
        return ""
    s = unicodedata.normalize("NFKD", nome)
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = re.sub(r"[^a-z0-9]+", " ", s)
    parole = [p for p in s.split() if p not in _TUTELE]
    k = " ".join(parole)
    return ALIAS.get(k, k)


def indice_nodi(righe):
    """righe: (id, name, ha_regione) -> {chiave: [{"id", "name", "regione": bool}, ...]}."""
    indice = {}
    for r in (righe or []):
        try:
            nid, nome, ha_reg = r[0], r[1], bool(r[2])
        except Exception:
            continue
        k = chiave_atlante(nome)
        if not k or not nid:
            continue
        indice.setdefault(k, []).append({"id": nid, "name": nome or "", "regione": ha_reg})
    return indice


def _ordine(c, nome):
    # 1) chi è già nell'Atlante; 2) nome identico (come la ricerca di prima); 3) ahn_ prima
    #    (come «ORDER BY id LIKE 'ahn_%' DESC» di prima); 4) id, per avere sempre lo stesso esito
    return (not c["regione"], (c["name"] or "").lower() != (nome or "").lower(),
            not str(c["id"]).startswith("ahn_"), str(c["id"]))


def scegli_nodo(indice, nome):
    """Il nodo da arricchire per una voce del seed, o None se va creato.
    Prima il nodo con la stessa chiave che è già nell'Atlante (ha la regione)."""
    cand = (indice or {}).get(chiave_atlante(nome)) or []
    if not cand:
        return None
    return sorted(cand, key=lambda c: _ordine(c, nome))[0]["id"]


def gemello_con_regione(indice, nid, nome):
    """True se un ALTRO nodo con la stessa chiave ha già la regione: a questo non va rimessa."""
    for c in (indice or {}).get(chiave_atlante(nome)) or []:
        if c["id"] != nid and c["regione"]:
            return True
    return False


def segna_regione(indice, nid, nome=None):
    """Dopo una scrittura: il nodo ora ha la regione (le voci seguenti lo vedono)."""
    for lista in (indice or {}).values():
        for c in lista:
            if c["id"] == nid:
                c["regione"] = True
                return
    if nome is not None:
        indice.setdefault(chiave_atlante(nome), []).append({"id": nid, "name": nome, "regione": True})
