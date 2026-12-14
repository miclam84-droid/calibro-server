"""Banco di prova per la PR worker a thread (solo test, MAI in produzione: non è nel Procfile).

Importa l'app vera e aggiunge una rotta /_prova/stream che si comporta come lo streaming della
chat (Response + stream_with_context, un evento ogni 0,5 s per 15 s) senza chiamare il modello:
così la prova non costa nulla e misura solo il comportamento dei worker.
"""
import time
from flask import Response, stream_with_context, request
from app import app


@app.route("/_prova/stream")
def _prova_stream():
    n = int(request.args.get("n", 30))  # eventi da 0,5 s (default 30 = 15 s)
    def genera():
        t0 = time.time()
        for i in range(n):
            yield "data: {\"i\": %d, \"t\": %.2f}\n\n" % (i, time.time() - t0)
            time.sleep(0.5)
        yield "data: {\"fine\": true}\n\n"
    return Response(stream_with_context(genera()), mimetype="text/event-stream")
