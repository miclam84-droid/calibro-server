# Test della verifica del riallineamento #878 (P2-1, P2-2, limiti di gc.callbacks): g1-g5.
"""Verifica riallineamento #878 (verificatore): attacchi mirati a gc.callbacks (P2-a). Temporaneo, fuori dal repo."""
import gc
import json
import subprocess
import sys
import threading
import time
import timeit

import ai_gateway as GW
import banco_prova as B


class _Risp:
    def __init__(self, testo="dal banco", status=200):
        self.status = status
        self._b = json.dumps({"model": "claude-opus-5-5", "content": [{"type": "text", "text": testo}],
                              "stop_reason": "end_turn", "usage": {"input_tokens": 3, "output_tokens": 2}}).encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self._b


class _Stream:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def __iter__(self):
        return iter([b'data: {"type": "message_start", "message": {"usage": {"input_tokens": 11, "output_tokens": 1}}}\n',
                     b'data: {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Ciao"}}\n',
                     b'data: {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "x"}}\n'])


def _stream_utente_in_ciclo():
    """In un altro thread: uno stream utente fermo a metà, lasciato in un ciclo (spazzatura ciclica)."""
    def utente():
        g = GW._anthropic_stream(GW._MODEL_HAIKU, [{"role": "user", "content": "x"}])
        next(g)
        c = {"g": g}
        c["io"] = c
    t = threading.Thread(target=utente)
    t.start(); t.join()


def _prepara(monkeypatch, righe):
    import urllib.request as U
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    monkeypatch.setattr(GW, "_log_db", lambda *a, **k: righe.append(a))
    monkeypatch.setattr(U, "urlopen", lambda req, timeout=None: _Stream())
    B.installa()


def test_g1_callback_mai_duplicata(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    monkeypatch.setattr(B, "_urlopen", lambda req, timeout=None: _Risp())
    for _ in range(30):
        B.installa()
        with B.Sessione("opus"):
            GW._anthropic_call(GW._MODEL_HAIKU, [{"role": "user", "content": "c"}], max_tokens=5)
    assert gc.callbacks.count(B._fase_gc) == 1
    assert B._in_raccolta_gc() is False


def test_g2_gc_che_parte_dentro_una_chiamata_del_banco(monkeypatch):
    """Il GC scatta DENTRO una chiamata del banco (nel suo _urlopen): la chiamata resta del banco (intercettata,
    al modello in prova), la riga dell'utente finalizzato arriva a _log_db, il _log del banco resta non scritto."""
    righe = []
    _prepara(monkeypatch, righe)
    chiamate_vere = []

    def urlopen_con_gc(req, timeout=None):
        chiamate_vere.append(json.loads(req.data)["model"])
        _stream_utente_in_ciclo()
        gc.collect()                                   # GC nel thread del banco, a metà della chiamata del banco
        return _Risp()
    monkeypatch.setattr(B, "_urlopen", urlopen_con_gc)
    gc.collect(); gc.disable()
    try:
        with B.Sessione("opus") as s:
            out = GW.route_fast("Traduci: ciao")       # due livelli di gateway, GC a metà
            GW._log("anthropic", GW._MODEL_OPUS, "dal banco", 1.0, 1, 1)
            assert B._in_raccolta_gc() is False
    finally:
        gc.enable()
    assert out == "dal banco"
    assert chiamate_vere == [GW._MODEL_OPUS]           # al modello in prova, mai a Haiku del prodotto
    assert [(r[1], r[2]) for r in righe] == [(GW._MODEL_HAIKU, "chiedi_stream")]
    assert [v["funzione"] for v in s.registro] == ["_anthropic_call", "_log_db"]


def test_g3_gc_in_un_altro_thread_non_apre_il_banco(monkeypatch):
    """Mentre un ALTRO thread è dentro una raccolta (finalizzatore fermo, GIL rilasciato), il thread del banco
    fa chiamate: devono restare tutte intercettate (flag per thread)."""
    righe = []
    _prepara(monkeypatch, righe)
    monkeypatch.setattr(B, "_urlopen", lambda req, timeout=None: _Risp())
    dentro, via = threading.Event(), threading.Event()

    class Lento:
        def __del__(self):
            dentro.set(); via.wait(10)

    def altro():
        x = Lento(); x.io = x
        del x
        gc.collect()
    gc.collect(); gc.disable()
    try:
        t = threading.Thread(target=altro); t.start()
        assert dentro.wait(10)
        with B.Sessione("opus") as s:
            for _ in range(50):
                GW._log("anthropic", GW._MODEL_OPUS, "banco", 1.0, 1, 1)
                GW._anthropic_call(GW._MODEL_HAIKU, [{"role": "user", "content": "c"}], max_tokens=5)
        via.set(); t.join()
    finally:
        gc.enable()
    assert righe == []                                 # nessuna riga costi del banco
    assert sum(v["funzione"] == "_log_db" for v in s.registro) == 50


def test_g4_residuo_finalizzatore_del_banco_passa_all_originale(monkeypatch):
    """Residuo dichiarabile: un oggetto CREATO dal banco, finalizzato dal GC nel thread del banco, che chiamasse
    il gateway andrebbe all'originale. Qui lo si dimostra con un oggetto finto (nel prodotto non ce n'è)."""
    righe = []
    _prepara(monkeypatch, righe)

    class DelBanco:
        def __del__(self):
            GW._log("anthropic", GW._MODEL_OPUS, "finalizzatore del banco", 1.0, 1, 1)
    gc.collect(); gc.disable()
    try:
        with B.Sessione("opus"):
            x = DelBanco(); x.io = x
            del x
            gc.collect()
    finally:
        gc.enable()
    assert [r[2] for r in righe] == ["finalizzatore del banco"]


def test_g5_callback_tolta_da_altri_reinstallata_alla_sessione_dopo(monkeypatch):
    monkeypatch.setattr(B, "_urlopen", lambda req, timeout=None: _Risp())
    B.installa()
    salvate = list(gc.callbacks)
    try:
        gc.callbacks.clear()
        assert not B.installato()
        with B.Sessione("opus"):
            assert B.installato()
    finally:
        gc.callbacks[:] = salvate if B._fase_gc in salvate else salvate + [B._fase_gc]
