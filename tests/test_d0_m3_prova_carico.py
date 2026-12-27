"""D0 M3 (25/12): prova di carico LOCALE del batch pesato (D0 v2 §2.9, CA12 ultimo punto).

Criterio del documento: p95 del batch da 200 articoli sotto 2000 ms (la soglia «lento» che
app.py già registra in app_logs). Confronto: 200 chiamate singole a /v1/sicurezza. Si misurano
tempo per chiamata (decoratore + rotta vera, Postgres vero locale) e picco di memoria Python
(tracemalloc) di un batch da 200.

Fuori produzione, su questa macchina: i numeri valgono come ordine di grandezza, non come misura
di Railway. I limiti al minuto per collegamento (10 batch, 600 articoli, 120 richieste) sono
alzati SOLO in questo test, per misurare il lavoro e non il 429; il limite di 200 articoli per
chiamata resta quello vero. `python3 -m pytest -s tests/test_d0_m3_prova_carico.py` stampa i numeri.
"""
import statistics
import time
import tracemalloc

import collegamento as C
from app import app as APP

from test_cancella_account import pg  # noqa: F401  (fixture)
from test_d0_m1_collegamento import base, amb, _nuovo_collegamento  # noqa: F401

GIRI_BATCH = 30
ARTICOLI = [{"nome": "Articolo %03d" % i, "ph": 3.5 + (i % 30) / 10, "aw": 0.80 + (i % 20) / 100,
             "brix": i % 70, "temperatura": (i % 25) - 5, "disciplina": "pasticceria"} for i in range(200)]


def _p95(valori):
    v = sorted(valori)
    return v[max(0, int(round(0.95 * len(v))) - 1)]


def test_prova_di_carico_batch_200_p95_sotto_2000_ms(amb, monkeypatch):
    for nome in ("LIMITE_RICHIESTE_MINUTO", "LIMITE_ARTICOLI_MINUTO", "LIMITE_BATCH_MINUTO"):
        monkeypatch.setattr(C, nome, 10 ** 7)
    assert C.MAX_ARTICOLI_BATCH == 200
    _cid, tok = _nuovo_collegamento(amb, ambiti=("sicurezza:leggi",))
    h = {"Authorization": "Bearer " + tok, "X-Real-IP": "10.55.0.1"}
    c = APP.test_client()
    assert c.post("/v1/sicurezza/batch", json={"articoli": ARTICOLI}, headers=h).status_code == 200  # riscaldamento

    tempi_batch = []
    for _ in range(GIRI_BATCH):
        t0 = time.perf_counter()
        r = c.post("/v1/sicurezza/batch", json={"articoli": ARTICOLI}, headers=h)
        tempi_batch.append((time.perf_counter() - t0) * 1000)
        assert r.status_code == 200 and r.get_json()["totale"] == 200

    t0 = time.perf_counter()
    for a in ARTICOLI:
        assert c.post("/v1/sicurezza", json=a, headers=h).status_code == 200
    singole_ms = (time.perf_counter() - t0) * 1000

    tracemalloc.start()
    c.post("/v1/sicurezza/batch", json={"articoli": ARTICOLI}, headers=h)
    _corrente, picco = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    p95 = _p95(tempi_batch)
    print("\n[prova di carico D0 M3] batch da 200, %d giri: mediana %.0f ms, p95 %.0f ms, massimo %.0f ms; "
          "200 chiamate singole: %.0f ms in tutto (%.1f ms l'una); picco memoria Python di un batch: %.1f MB"
          % (GIRI_BATCH, statistics.median(tempi_batch), p95, max(tempi_batch), singole_ms,
             singole_ms / 200, picco / 1e6))
    assert p95 < 2000, "p95 del batch da 200 = %.0f ms: il massimo per chiamata va abbassato" % p95
    # una riga di registro per chiamata anche sotto carico
    n = amb().cursor()
    n.execute("SELECT count(*) FROM collegamento_accessi")
    assert n.fetchone()[0] == 1 + GIRI_BATCH + 200 + 1
