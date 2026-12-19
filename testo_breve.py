# -*- coding: utf-8 -*-
"""Accorciare un testo da mostrare senza tagliarlo a metà parola (audit design 19/12).

Prima le rotte facevano `testo[:280]`: il taglio cadeva dove capitava ("tuorlo 65-",
"gelato ricristalli", "fredd"). Qui il taglio cade:
  1. alla fine dell'ultima frase intera che entra nel limite (se non è troppo corta):
     la frase è finita, quindi niente «…»;
  2. altrimenti alla fine dell'ultima parola intera, con «…».
Il risultato non supera mai `limite` caratteri. Solo presentazione: non tocca dati né DB.
"""
import re

_FINE_FRASE = re.compile(r"[.!?](?=\s)")
_PUNTEGGIATURA_FINALE = " \t\n,;:–—-(«\"'"


def taglia(testo, limite):
    """Accorcia `testo` a non più di `limite` caratteri, a fine frase o a fine parola.

    Un testo che entra già nel limite torna com'è (solo senza spazi ai bordi)."""
    if not isinstance(testo, str):
        testo = "" if testo is None else str(testo)
    testo = testo.strip()
    if limite <= 0:
        return ""
    if len(testo) <= limite:
        return testo
    finestra = testo[:limite]
    # 1. ultima frase intera, se occupa almeno metà dello spazio (sennò resta troppo poco)
    fini = [m.end() for m in _FINE_FRASE.finditer(finestra + " ")]
    if fini and fini[-1] >= limite // 2:
        return finestra[:fini[-1]].rstrip()
    # 2. ultima parola intera, col «…» che conta nel limite
    corpo = testo[:limite - 1]
    if testo[limite - 1].isspace():
        taglio = corpo
    else:
        spazio = corpo.rfind(" ")
        taglio = corpo[:spazio] if spazio > 0 else corpo   # una parola sola più lunga del limite
    taglio = taglio.rstrip(_PUNTEGGIATURA_FINALE)
    return (taglio or corpo) + "…"
