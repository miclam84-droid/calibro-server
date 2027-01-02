"""Controllo delle vulnerabilita' note sulle dipendenze FISSATE (requirements.txt, con hash).

Esegue pip-audit senza installare nulla (--disable-pip --require-hashes: legge versioni e hash dal file) e fallisce se:
  - c'e' una vulnerabilita' nota che non e' in .github/pip_audit/eccezioni.txt;
  - un'eccezione e' scaduta, senza motivo, o scritta male;
  - pip-audit non riesce a controllare un pacchetto (saltato) o non risponde.
Un'eccezione non piu' necessaria (la vulnerabilita' non c'e' piu') viene solo segnalata.
uso: python .github/pip_audit/controlla.py [requirements.txt] [eccezioni.txt]"""
import datetime
import json
import os
import re
import subprocess
import sys
import tempfile

QUI = os.path.dirname(os.path.abspath(__file__))
REQ = sys.argv[1] if len(sys.argv) > 1 else os.path.join(QUI, "..", "..", "requirements.txt")
ECC = sys.argv[2] if len(sys.argv) > 2 else os.path.join(QUI, "eccezioni.txt")
ID_VALIDO = re.compile(r"^(CVE-\d{4}-\d{4,}|GHSA(-[0-9a-z]{4}){3}|PYSEC-\d{4}-\d+)$")
DURATA_MAX = datetime.timedelta(days=92)


def leggi_eccezioni(percorso, oggi):
    eccezioni, errori = {}, []
    for n, riga in enumerate(open(percorso, encoding="utf-8"), 1):
        riga = riga.strip()
        if not riga or riga.startswith("#"):
            continue
        parti = [p.strip() for p in riga.split("|")]
        if len(parti) != 3:
            errori.append(f"riga {n}: servono 3 campi 'ID | AAAA-MM-GG | motivo': {riga}")
            continue
        vid, data, motivo = parti
        if not ID_VALIDO.match(vid):
            errori.append(f"riga {n}: identificativo non valido: {vid}")
            continue
        try:
            scade = datetime.date.fromisoformat(data)
        except ValueError:
            errori.append(f"riga {n}: data di scadenza non valida: {data}")
            continue
        if len(motivo) < 20:
            errori.append(f"riga {n}: motivo assente o troppo corto per {vid}")
        if scade < oggi:
            errori.append(f"riga {n}: eccezione {vid} SCADUTA il {scade}: rivederla (aggiornare o motivare di nuovo)")
        elif scade - oggi > DURATA_MAX:
            errori.append(f"riga {n}: eccezione {vid} scade il {scade}, oltre 3 mesi da oggi: accorciare")
        eccezioni[vid] = motivo
    return eccezioni, errori


def main():
    oggi = datetime.date.today()
    eccezioni, errori = leggi_eccezioni(ECC, oggi)
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "audit.json")
        cmd = [sys.executable, "-m", "pip_audit", "-r", REQ, "--require-hashes", "--disable-pip",
               "--progress-spinner", "off", "--desc", "off", "-f", "json", "-o", out]
        r = subprocess.run(cmd, capture_output=True, text=True)
        try:
            dati = json.load(open(out, encoding="utf-8"))
        except (OSError, ValueError):
            print("pip-audit non ha prodotto un risultato (codice %d):\n%s" % (r.returncode, r.stderr[-3000:]))
            return 2
    usate, nuove, saltati = set(), [], []
    for dip in dati.get("dependencies", []):
        if dip.get("skip_reason"):
            saltati.append(f"{dip.get('name')}: {dip['skip_reason']}")
            continue
        for v in dip.get("vulns", []):
            ids = [v["id"], *v.get("aliases", [])]
            trovata = next((i for i in ids if i in eccezioni), None)
            riga = f"{dip['name']} {dip['version']}  {' / '.join(ids)}  corretta in: {', '.join(v.get('fix_versions') or []) or 'nessuna versione'}"
            if trovata:
                usate.add(trovata)
                print(f"ECCEZIONE  {riga}\n           motivo: {eccezioni[trovata]}")
            else:
                nuove.append(riga)
    n = len(dati.get("dependencies", []))
    print(f"\nPacchetti controllati: {n - len(saltati)} su {n} (file: {os.path.relpath(REQ)})")
    for vid in sorted(set(eccezioni) - usate):
        print(f"AVVISO: l'eccezione {vid} non serve piu' (pip-audit non la trova): toglierla da eccezioni.txt")
    for s in saltati:
        errori.append(f"pacchetto NON controllato: {s}")
    for riga in nuove:
        errori.append(f"vulnerabilita' nota NON accettata: {riga}")
    if errori:
        print("\nFALLITO:")
        for e in errori:
            print("  - " + e)
        print("\nCosa fare: aggiornare il pacchetto in requirements.in e rigenerare requirements.txt (istruzioni in testa a "
              "requirements.in), oppure, se il codice vulnerabile non e' raggiungibile in Matter, aggiungere un'eccezione "
              "motivata con scadenza in .github/pip_audit/eccezioni.txt.")
        return 1
    print("OK: nessuna vulnerabilita' nota fuori dalle eccezioni motivate.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
