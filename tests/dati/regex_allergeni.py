# -*- coding: utf-8 -*-
"""Raccolta AUTOMATICA di tutte le regex di routes/allergeni.py (verifica interna #871, A2, SEC) e testi ostili.

Tre fonti, nessun elenco scritto a mano:
  1. ogni oggetto regex compilato raggiungibile dai nomi globali del modulo (anche dentro tuple, liste, dizionari,
     insiemi);
  2. ogni stringa raggiungibile da un nome globale che comincia con «_RE_» (convenzione del modulo);
  3. ogni regex passata come testo a re.search/re.sub/re.finditer/… da codice di routes/allergeni.py mentre il
     motore lavora su un campione di voci e di procedimenti (re._compile intercettato per la durata della prova).
Limite (TEST-5): una regex costruita in un ramo di codice che il campione non percorre sfugge alla terza fonte."""
import os
import re

N = 100_000


def _raggiungibili(obj, visti):
    """(tipo, testo): «rx» per ogni regex compilata, «str» per ogni stringa, dentro tuple, liste, dizionari, insiemi."""
    if id(obj) in visti:
        return
    visti.add(id(obj))
    if isinstance(obj, re.Pattern):
        yield "rx", obj.pattern
    elif isinstance(obj, str):
        yield "str", obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from _raggiungibili(k, visti)
            yield from _raggiungibili(v, visti)
    elif isinstance(obj, (list, tuple, set, frozenset)):
        for v in obj:
            yield from _raggiungibili(v, visti)


def _compilabile(p):
    try:
        re.compile(p)
        return True
    except (re.error, TypeError):
        return False


def raccogli(al, voci=(), procedimenti=()):
    """Insieme dei testi delle regex del modulo `al` (routes.allergeni)."""
    pats = set()
    for nome, obj in vars(al).items():
        if nome.startswith("__"):
            continue
        for tipo, x in _raggiungibili(obj, set()):
            if tipo == "rx" or nome.startswith("_RE_"):
                pats.add(x)
    fname = os.path.abspath(al.__file__)
    originale = re._compile
    visti = set()

    def spia(pattern, flags):
        if isinstance(pattern, str) and pattern not in visti:
            import sys
            f = sys._getframe(1)
            while f is not None and f.f_code.co_filename.endswith(os.path.join("re", "__init__.py")):
                f = f.f_back
            if f is not None and os.path.abspath(f.f_code.co_filename) == fname:
                visti.add(pattern)
        return originale(pattern, flags)

    re._compile = spia
    try:
        for v in voci:
            al.analizza_allergeni([v])
            al.analizza_dieta([v], nome_piatto=v)
        for p in procedimenti:
            al.analizza_allergeni(["acqua"], procedimento=[p])
    finally:
        re._compile = originale
    pats |= visti
    return sorted(p for p in pats if _compilabile(p))


def ostili(esempi=()):
    """Testi ostili da N caratteri: generici e, per la regex in prova, i suoi esempi ripetuti (interi e senza
    l'ultimo carattere, il caso in cui la regex non trova la fine e torna indietro)."""
    def rip(s):
        return (s * (N // max(len(s), 1) + 1))[:N]
    base = ["a", " ", "(", "( a", "a ", "'", "e-", "0", "né ", "senza ", "di ", "pastaburrolattefarinapane",
            "uova di ", "pasta di ", "(a, ", "\u00a0", "à"]
    testi = {repr(b)[:20]: rip(b) for b in base}
    testi["x+gran"] = "x" * (N - 4) + "gran"
    for e in esempi:
        testi["es " + e[:20]] = rip(e + " ")
        if len(e) > 1:
            testi["es- " + e[:20]] = rip(e[:-1])
            testi["es1 " + e[:20]] = rip(e.replace(" ", ""))
    return testi
