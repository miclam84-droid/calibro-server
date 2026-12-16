"""Confronta le righe del database ripristinato con quelle della produzione
contate subito prima e subito dopo la copia. Il registro del job è pubblico:
qui si stampano solo nomi di tabella e i numeri di nodi e prodotti, mai il
contenuto delle righe né il numero di utenti.

Esito:
  - tabella mancante o in più nel ripristino            -> FALLITO
  - nodes o edges diversi dalla produzione               -> FALLITO
  - righe uguali                                         -> identica
  - righe tra il conteggio di prima e quello di dopo     -> cambiata durante la copia (normale per i registri)
  - fuori da quell'intervallo                            -> FALLITO
"""
import os
import sys


def leggi(p):
    out = {}
    with open(p, encoding="utf-8") as f:
        for riga in f:
            riga = riga.rstrip("\n")
            if riga:
                t, n = riga.split("\t")
                out[t] = int(n)
    return out


def main(prima, dopo, ripristino, extra):
    a, b, r = leggi(prima), leggi(dopo), leggi(ripristino)
    ex = dict(l.split("=", 1) for l in open(extra, encoding="utf-8").read().split() if "=" in l)
    errori, cambiate, identiche = [], [], 0
    for t in sorted(set(a) | set(b) | set(r)):
        if t not in r:
            errori.append(f"{t}: manca nel ripristino")
            continue
        if t not in a and t not in b:
            errori.append(f"{t}: c'è nel ripristino ma non in produzione")
            continue
        lo, hi = min(a.get(t, 0), b.get(t, 0)), max(a.get(t, 0), b.get(t, 0))
        if t in ("nodes", "edges") and not (a.get(t) == b.get(t) == r[t]):
            errori.append(f"{t}: produzione {a.get(t)}/{b.get(t)}, ripristino {r[t]}")
        elif a.get(t) == b.get(t) == r[t]:
            identiche += 1
        elif lo <= r[t] <= hi:
            cambiate.append(t)
        else:
            errori.append(f"{t}: fuori dall'intervallo prima/dopo")
    righe = [
        "## Copia di sicurezza del database",
        "",
        f"- Tabelle in produzione: {len(set(a) | set(b))}; nel ripristino: {len(r)}",
        f"- Identiche: {identiche}",
        f"- Cambiate durante la copia (registri vivi): {len(cambiate)}"
        + (f" ({', '.join(cambiate)})" if cambiate else ""),
        f"- Nodi: produzione {a.get('nodes')}, ripristino {r.get('nodes')}",
        f"- Prodotti: produzione {ex.get('prodotti_prod')}, ripristino {ex.get('prodotti_rip')}",
        f"- Archi: produzione {a.get('edges')}, ripristino {r.get('edges')}",
        "",
        "**ESITO: " + ("FALLITO" if errori else "RIPRISTINO VERIFICATO") + "**",
    ]
    if ex.get("prodotti_prod") != ex.get("prodotti_rip"):
        errori.append("Prodotti diversi")
    righe += [f"- {e}" for e in errori]
    testo = "\n".join(righe)
    print(testo)
    s = os.environ.get("GITHUB_STEP_SUMMARY")
    if s:
        with open(s, "a", encoding="utf-8") as f:
            f.write(testo + "\n")
    return 1 if errori else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:5]))
