"""Q2 — prova deterministica del contesto: quale guida di settore entra nel prompt della chat.

Nessuna chiamata AI, nessun database, nessuna rete, niente Flask.
Prende da routes/chat.py solo tre pezzi (con ast, senza importare il modulo):
  _KNOWLEDGE_MODULES, _dominio_domanda, _contesto_knowledge_module
e li esegue due volte:
  PRIMA = routes/chat.py del commit base (default: merge-base con origin/master)
  DOPO  = routes/chat.py della cartella di lavoro
Per ogni caso passa la domanda e i settori dei fenomeni del contesto, nell'ordine
in cui la chat li riceve (stessa forma di contesto["fenomeni"]).

Casi:
  casi_noti_q2.json  — i 72 casi della diagnosi: 60 prompt reali del collaudo 12/12
                       (settori letti dalle intestazioni «### Fenomeno: nome (settore)»)
                       + 12 risposte del 16/12 (solo il primo fenomeno è noto).
  casi_nuovi_q2.json — 16 domande di panificazione inventate (la guida DEVE entrare),
                       ognuna con fenomeno di panificazione e con fenomeno neutro,
                       + 2 domande di sfoglia/croissant
                       + 15 domande negative (revisore 19/12): «mollica» e
                       «idratazione/idratare» fuori dal pane, la guida pane NON deve entrare.

Uso (dalla radice del repo):
  python docs/audit/q2/prova_contesto_q2.py [--prima <commit>]
Scrive tabella_q2.md e risultati_q2.json accanto a questo file.
Esce con codice 1 se un controllo fallisce.
"""
import argparse
import ast
import json
import os
import re
import subprocess
import sys

QUI = os.path.dirname(os.path.abspath(__file__))
RADICE = os.path.abspath(os.path.join(QUI, "..", "..", ".."))
NOMI = ("_KNOWLEDGE_MODULES", "_dominio_domanda", "_contesto_knowledge_module")
R2426 = re.compile(r"24\s*[-–]\s*26")


def carica(src):
    ns = {}
    for node in ast.parse(src).body:
        nome = getattr(node, "name", None)
        if isinstance(node, ast.Assign):
            nome = next((t.id for t in node.targets if isinstance(t, ast.Name)), None)
        if nome in NOMI:
            exec(compile(ast.Module([node], []), "routes/chat.py", "exec"), ns)
    assert all(n in ns for n in NOMI), "pezzi mancanti in routes/chat.py"
    return ns


def guida(ns, domanda, domini):
    testo = ns["_contesto_knowledge_module"](domanda, {"fenomeni": [{"domain": d} for d in domini]})
    m = re.search(r"GUIDA (BAR|PANE|PASTICCERIA|CUCINA|CAFFÈ)", testo)
    return (m.group(1) if m else ""), testo


def frase_24_26(testo):
    """La frase della guida che contiene 24-26 (tra due «;»)."""
    for pezzo in testo.split(";"):
        if R2426.search(pezzo):
            return pezzo.strip()
    return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--prima", default=None, help="commit di riferimento (default: merge-base HEAD origin/master)")
    a = ap.parse_args()
    ref = a.prima or subprocess.check_output(
        ["git", "-C", RADICE, "merge-base", "HEAD", "origin/master"], text=True).strip()
    prima = carica(subprocess.check_output(["git", "-C", RADICE, "show", f"{ref}:routes/chat.py"], text=True))
    dopo = carica(open(os.path.join(RADICE, "routes", "chat.py"), encoding="utf-8").read())

    noti = json.load(open(os.path.join(QUI, "casi_noti_q2.json"), encoding="utf-8"))
    nuovi = json.load(open(os.path.join(QUI, "casi_nuovi_q2.json"), encoding="utf-8"))

    righe, errori = [], []
    for c in noti:
        righe.append(dict(c, scenari={"contesto registrato": c["domini_fenomeni"]}))
    righe += nuovi

    risultati = []
    for c in righe:
        for scen, domini in c["scenari"].items():
            gp, tp = guida(prima, c["domanda"], domini)
            gd, td = guida(dopo, c["domanda"], domini)
            atteso = c["atteso_guida_dopo"]
            r = {"id": c["id"], "gruppo": c["gruppo"], "scenario": scen, "domanda": c["domanda"],
                 "domini_fenomeni": domini, "guida_prima": gp, "guida_dopo": gd, "atteso_dopo": atteso,
                 "ok": gd == atteso}
            # 1) fedeltà: sul codice di PRIMA la ricostruzione deve dare la guida vista nel prompt reale
            oss = c.get("guida_osservata", c.get("guida_prima_ricostruita"))
            if oss is not None and gp != oss:
                errori.append(f"{c['id']}: PRIMA dà {gp or '-'}, nel prompt reale c'era {oss or '-'}")
            # 2) esito atteso dopo
            if gd != atteso:
                errori.append(f"{c['id']} [{scen}]: DOPO dà {gd or '-'}, atteso {atteso or '-'}")
            # 3) le altre guide non cambiano: se PRIMA era BAR/PASTICCERIA/CUCINA/CAFFÈ, DOPO è uguale
            if gp and gp != "PANE" and gd != gp:
                errori.append(f"{c['id']} [{scen}]: guida {gp} cambiata in {gd or '-'}")
            # 4) nessuna guida nuova diversa dal pane
            if gd and gd != "PANE" and gd != gp:
                errori.append(f"{c['id']} [{scen}]: guida {gd} nuova")
            risultati.append(r)

    # 5) testo della guida pane (intervento A)
    tp = prima["_KNOWLEDGE_MODULES"]["panificazione"]
    td = dopo["_KNOWLEDGE_MODULES"]["panificazione"]
    frase_prima, frase_dopo = frase_24_26(tp), frase_24_26(td)
    for k in ("fine impastamento", "impasti diretti", "dopo il frigo", "sfoglia", "croissant"):
        if k not in frase_dopo:
            errori.append(f"guida pane: manca «{k}» nella frase del 24-26 °C")
    if len(R2426.findall(td)) != 1:
        errori.append("guida pane: il 24-26 °C deve comparire una sola volta")
    for k in ("bar", "pasticceria", "cucina", "caffetteria"):
        if prima["_KNOWLEDGE_MODULES"][k] != dopo["_KNOWLEDGE_MODULES"][k]:
            errori.append(f"guida {k}: testo cambiato")

    out = [f"# Q2 — guida pane nel contesto: prima → dopo\n",
           f"PRIMA = `routes/chat.py` al commit `{ref[:7]}`; DOPO = cartella di lavoro. "
           "Nessuna AI, nessun database: solo `_dominio_domanda` + `_contesto_knowledge_module`.\n",
           "## Testo della guida pane (intervento A)\n",
           f"- prima: «{frase_prima}»",
           f"- dopo: «{frase_dopo}»\n"]

    def sn(g):
        return "sì" if g == "PANE" else "no"

    def tab(titolo, filtro, colonna_guida=False):
        sel = [r for r in risultati if filtro(r)]
        out.append(f"## {titolo} ({len(sel)})\n")
        if colonna_guida:
            out.append("| Caso | Domanda | Settori fenomeni | Guida prima | Guida dopo | Attesa dopo | Esito |")
            out.append("|---|---|---|---|---|---|---|")
            for r in sel:
                out.append(f"| {r['id']} | {r['domanda'][:70]} | {', '.join(r['domini_fenomeni']) or '—'} | "
                           f"{r['guida_prima'] or '—'} | {r['guida_dopo'] or '—'} | {r['atteso_dopo'] or '—'} | "
                           f"{'ok' if r['ok'] else 'NO'} |")
        else:
            out.append("| Caso | Domanda | Scenario | Pane prima | Pane dopo | Atteso dopo | Esito |")
            out.append("|---|---|---|---|---|---|---|")
            for r in sel:
                out.append(f"| {r['id']} | {r['domanda'][:70]} | {r['scenario']} | {sn(r['guida_prima'])} | "
                           f"{sn(r['guida_dopo'])} | {sn(r['atteso_dopo'])} | {'ok' if r['ok'] else 'NO'} |")
        out.append("")

    tab("F1, F2, F3 (risposte del 16/12)", lambda r: r["gruppo"] in ("F", "F+fuori_tema"))
    tab("Gli 8 casi fuori tema (guida pane entrata per il settore del fenomeno)",
        lambda r: r["gruppo"] in ("fuori_tema", "F+fuori_tema"))
    tab("Panificazione nel collaudo (guida entrata per parole)", lambda r: r["gruppo"] == "pane_per_parole")
    tab("Panificazione: 16 domande nuove, la guida DEVE entrare", lambda r: r["gruppo"] == "pane_nuove")
    tab("Sfoglia e croissant: domande nuove", lambda r: r["gruppo"] == "sfoglia_nuove")
    tab("Negativi «mollica» fuori dal pane: la guida pane NON deve entrare",
        lambda r: r["gruppo"] == "negativi_mollica", colonna_guida=True)
    tab("Negativi «idratazione/idratare» fuori dal pane: la guida pane NON deve entrare",
        lambda r: r["gruppo"] == "negativi_idratazione", colonna_guida=True)
    tab("Tutti gli altri casi noti: la guida non deve cambiare",
        lambda r: r["gruppo"] in ("altre_guide", "altri_16_12", "nessuna_guida"), colonna_guida=True)

    n_ok = sum(r["ok"] for r in risultati)
    n_pane_prima = sum(r["guida_prima"] == "PANE" for r in risultati)
    n_pane_dopo = sum(r["guida_dopo"] == "PANE" for r in risultati)
    out.append("## Totali\n")
    out.append(f"- righe controllate: {len(risultati)}; esito atteso dopo: {n_ok}/{len(risultati)}")
    out.append(f"- guida pane presente: prima {n_pane_prima}, dopo {n_pane_dopo}")
    out.append(f"- controlli falliti: {len(errori)}")
    for e in errori:
        out.append(f"  - {e}")
    testo = "\n".join(out) + "\n"
    open(os.path.join(QUI, "tabella_q2.md"), "w", encoding="utf-8").write(testo)
    json.dump({"prima": ref, "risultati": risultati, "errori": errori},
              open(os.path.join(QUI, "risultati_q2.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(testo)
    return 1 if errori else 0


if __name__ == "__main__":
    sys.exit(main())
