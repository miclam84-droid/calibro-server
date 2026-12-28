# -*- coding: utf-8 -*-
"""Nomi della CLASSE N1 (verifica interna #871): «una sostituzione o un allergene certo rende riconosciuta tutta
la voce». Per OGNI sostituzione dei falsi amici (_RE_FALSE_FRIEND, _FALSE_FRIEND) e per OGNI radice che dà un
allergene certo o possibile (_MAPPA, _MAPPA_PAROLA, _POSSIBILI) si costruisce un esempio e lo si mette accanto a
una parola che il motore non conosce: «<voce> con naan», «naan alla <voce>», «<voce> e zrqxv», «<voce> zrqxv».

Gli esempi delle regex sono GENERATI dalla regex stessa (re._parser): una stringa per la regex e una per ogni
alternativa dei rami non annidati in un altro ramo (al più _MAX_PER_REGEX per regex), poi controllata con
re.search. Nessun elenco scritto a mano: una sostituzione nuova entra da sola nel test
(tests/test_allergeni_procedimento.py, test_n1_*) e il test fallisce finché il suo nome non è nel corpus del
riferimento congelato (tests/dati/corpus_mai_meno_severo.txt, rigenerato da master con
genera_riferimento_master.py)."""
import re

try:                                    # Python ≥ 3.11
    import re._constants as _C
    import re._parser as _P
except ImportError:                     # pragma: no cover
    import sre_constants as _C
    import sre_parse as _P

PAROLE_IGNOTE = ("naan", "zrqxv")
MODELLI = ("{v} con naan", "naan alla {v}", "{v} e zrqxv", "{v} zrqxv")
_MAX_PER_REGEX = 10
_CAT = {_C.CATEGORY_SPACE: " ", _C.CATEGORY_WORD: "a", _C.CATEGORY_DIGIT: "0"}


def _genera(sub, scelte):
    """Una stringa che soddisfa la sequenza `sub`; per i rami usa scelte[id(ramo)] (default la prima)."""
    out = []
    for op, av in sub:
        if op is _C.LITERAL:
            out.append(chr(av))
        elif op is _C.NOT_LITERAL:
            out.append("a" if av != ord("a") else "b")
        elif op is _C.ANY:
            out.append("a")
        elif op is _C.IN:
            ch = "a"
            for o, a in av:
                if o is _C.LITERAL:
                    ch = chr(a)
                elif o is _C.RANGE:
                    ch = chr(a[0])
                elif o is _C.CATEGORY:
                    ch = _CAT.get(a, "a")
                elif o is _C.NEGATE:
                    ch = "a"
                break
            out.append(ch)
        elif op is _C.BRANCH:
            out.append(_genera(av[1][scelte.get(id(av), 0)], scelte))
        elif op in (_C.MAX_REPEAT, _C.MIN_REPEAT):
            lo, _hi, s = av
            if lo == 0 and len(s) == 1 and s[0] == (_C.IN, [(_C.CATEGORY, _C.CATEGORY_SPACE)]):
                lo = 1                  # «\s*» → uno spazio, per leggibilità
            out.append(_genera(s, scelte) * lo)
        elif op is _C.SUBPATTERN:
            out.append(_genera(av[-1], scelte))
        elif op is _C.CATEGORY:
            out.append(_CAT.get(av, "a"))
        elif op is _C.ASSERT:
            if av[0] == 1:              # lookahead: il testo richiesto dopo fa parte dell'esempio
                out.append(_genera(av[1], scelte))
        elif op in (_C.AT, _C.ASSERT_NOT, _C.GROUPREF):
            pass
        else:                           # pragma: no cover
            raise ValueError(op)
    return "".join(out)


def _rami(sub, dentro_ramo=False):
    """I rami (BRANCH) non annidati in un altro ramo."""
    for op, av in sub:
        if op is _C.BRANCH:
            if not dentro_ramo:
                yield av
        elif op in (_C.MAX_REPEAT, _C.MIN_REPEAT):
            yield from _rami(av[2], dentro_ramo)
        elif op is _C.SUBPATTERN:
            yield from _rami(av[-1], dentro_ramo)
        elif op is _C.ASSERT:
            yield from _rami(av[1], dentro_ramo)


def esempi_regex(pat):
    """Esempi che fanno scattare la regex `pat` (controllati con re.search), senza doppioni."""
    albero = _P.parse(pat)
    candidati = [_genera(albero, {})]
    for ramo in _rami(albero):
        for i in range(1, len(ramo[1])):
            candidati.append(_genera(albero, {id(ramo): i}))
    out = []
    for c in candidati:
        c = " ".join(c.split())
        if c and c not in out and re.search(pat, " " + c + " "):
            out.append(c)
        if len(out) >= _MAX_PER_REGEX:
            break
    return out


def voci_sostituzioni(al):
    """{regola: [esempi]} per ogni sostituzione dei falsi amici."""
    voci = {}
    for pat, _repl in al._RE_FALSE_FRIEND:
        voci[pat] = esempi_regex(pat)
    for chiave in al._FALSE_FRIEND:
        voci[chiave] = [chiave.strip()]
    return voci


def voci_radici(al):
    """{regola: [esempi]} per ogni radice che dà un allergene certo (_MAPPA, _MAPPA_PAROLA) o possibile."""
    voci = {}
    for chiavi in al._MAPPA.values():
        for k in chiavi:
            voci[k] = [k.strip()]
    for pats in al._MAPPA_PAROLA.values():
        for p in pats:
            voci[p] = esempi_regex(p)
    for k in al._POSSIBILI:
        voci[k] = [k.strip()]
    return voci


def nomi_classe(al):
    """Tutti i nomi costruiti, nell'ordine e senza doppioni."""
    out, visti = [], set()
    for voci in (voci_sostituzioni(al), voci_radici(al)):
        for esempi in voci.values():
            for v in esempi:
                for m in MODELLI:
                    n = m.format(v=v)
                    if n not in visti:
                        visti.add(n)
                        out.append(n)
    return out
