"""Prova di carico ripetibile (PR worker a thread).

Avvia gunicorn in locale con la configurazione indicata, apre N stream simultanei (come N chat
in corso) e, mentre scorrono, chiede M volte una pagina statica. Misura:
  - tempi della pagina statica durante gli stream (il difetto: con 2 worker sincroni resta in coda);
  - continuità degli stream: ogni stream deve ricevere 30 eventi + fine, senza buchi > 1,5 s.
Uso: python tests/carico/prova_carico.py "<argomenti gunicorn>" [n_stream] [n_pagine]
"""
import json, os, socket, subprocess, sys, threading, time, urllib.request

ARGS = sys.argv[1]
N_STREAM = int(sys.argv[2]) if len(sys.argv) > 2 else 2
N_PAGINE = int(sys.argv[3]) if len(sys.argv) > 3 else 10
PORTA = 18000 + os.getpid() % 1000
BASE = f"http://127.0.0.1:{PORTA}"
QUI = os.path.dirname(os.path.abspath(__file__))
RADICE = os.path.dirname(os.path.dirname(QUI))

env = dict(os.environ, PYTHONPATH=RADICE + os.pathsep + QUI)
env.pop("DATABASE_URL", None)
cmd = ["gunicorn", "app_prova:app", "-b", f"127.0.0.1:{PORTA}"] + ARGS.split()
srv = subprocess.Popen(cmd, cwd=RADICE, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

def pronto():
    for _ in range(120):
        try:
            urllib.request.urlopen(BASE + "/banco/calcolatori", timeout=2).read(); return True
        except Exception:
            time.sleep(0.5)
    return False

esiti_stream = []
def stream(k):
    t0 = time.time(); arrivi = []; fine = False
    try:
        with urllib.request.urlopen(BASE + "/_prova/stream", timeout=60) as r:
            for riga in r:
                riga = riga.decode().strip()
                if not riga.startswith("data:"): continue
                d = json.loads(riga[5:])
                arrivi.append(time.time() - t0)
                if d.get("fine"): fine = True
    except Exception as e:
        esiti_stream.append({"stream": k, "errore": str(e)}); return
    buchi = [round(b - a, 2) for a, b in zip(arrivi, arrivi[1:])]
    esiti_stream.append({"stream": k, "eventi": len(arrivi), "fine": fine,
                         "primo_evento_s": round(arrivi[0], 2) if arrivi else None,
                         "buco_max_s": max(buchi) if buchi else None, "durata_s": round(time.time() - t0, 1)})

try:
    assert pronto(), "gunicorn non è partito"
    th = [threading.Thread(target=stream, args=(k,)) for k in range(N_STREAM)]
    for t in th: t.start()
    time.sleep(2)  # gli stream sono in corso
    tempi = []
    for _ in range(N_PAGINE):
        t0 = time.time()
        try:
            urllib.request.urlopen(BASE + "/banco/calcolatori", timeout=30).read()
            tempi.append(round(time.time() - t0, 2))
        except Exception as e:
            tempi.append(f"errore: {e}")
        time.sleep(0.3)
    for t in th: t.join()
    ok_t = [t for t in tempi if isinstance(t, float)]
    print(json.dumps({"config": ARGS, "stream_simultanei": N_STREAM,
                      "pagina_statica_s": tempi,
                      "pagina_mediana_s": sorted(ok_t)[len(ok_t)//2] if ok_t else None,
                      "pagina_max_s": max(ok_t) if ok_t else None,
                      "stream": sorted(esiti_stream, key=lambda x: x["stream"])}, ensure_ascii=False, indent=1))
finally:
    srv.terminate(); srv.wait(10)
