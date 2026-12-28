# -*- coding: utf-8 -*-
"""Genera il riferimento CONGELATO per il test «mai meno severo di master» (revisione interna #867, D5).

Uso (da una copia del repo ferma su master, mai dal ramo; ultimo: 0c3626d, PR allergeni-procedimento):
    python3 tests/dati/genera_riferimento_master.py <radice-repo-master> tests/dati/corpus_mai_meno_severo.txt \
        tests/dati/riferimento_master_0c3626d.json

Per ogni nome del corpus salva gli esiti VERI del motore di master: allergeni certi, possibili,
informazione insufficiente («da verificare»), presenza dell'avviso e stato dei quattro regimi (senza e
con nome del piatto). Il test poi
confronta il ramo con questo file, non con una copia della logica di master."""
import json
import sys


def main(radice, corpus, uscita):
    sys.path.insert(0, radice)
    from routes.allergeni import analizza_allergeni, analizza_dieta
    nomi = [r.rstrip("\n") for r in open(corpus, encoding="utf-8") if r.strip()]
    out = {}
    for n in nomi:
        r = analizza_allergeni([n])
        out[n] = {"certi": sorted(r["allergeni"]),
                  "possibili": sorted(p["id"] for p in r["possibili"]),
                  "insufficiente": bool(r["informazione_insufficiente"]),
                  "avviso": bool(r["warning"]),
                  "dieta": analizza_dieta([n])["stato"],
                  "dieta_con_nome": analizza_dieta([n], nome_piatto="Piatto")["stato"]}
    with open(uscita, "w", encoding="utf-8") as f:       # una riga per nome: diff leggibili
        f.write("{\n" + ",\n".join(json.dumps(k, ensure_ascii=False) + ": "
                                    + json.dumps(out[k], ensure_ascii=False, sort_keys=True,
                                                 separators=(",", ":"))
                                    for k in sorted(out)) + "\n}\n")
    print(len(out))


if __name__ == "__main__":
    main(*sys.argv[1:4])
