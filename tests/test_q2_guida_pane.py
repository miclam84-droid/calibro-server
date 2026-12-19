"""Q2 — la GUIDA PANE (routes/chat.py) e il suo 24-26 °C (direzione approvata dal revisore il 19/12).

A) il 24-26 °C è detto per quello che è: temperatura dell'impasto a fine impastamento,
   impasti diretti; non dopo il frigo, non per sfoglia e croissant.
B) la guida del pane entra solo per le parole della domanda, mai per il settore del
   fenomeno scelto. Le altre guide (bar, pasticceria, cucina, caffè) non cambiano.

Casi presi da docs/audit/q2/ (72 casi della diagnosi Q2 + 18 domande nuove).
Nessuna AI, nessun database, nessuna rete."""
import json
import os
import re

import pytest

import routes.chat as chat

CARTELLA = os.path.join(os.path.dirname(__file__), "..", "docs", "audit", "q2")


def _casi():
    noti = json.load(open(os.path.join(CARTELLA, "casi_noti_q2.json"), encoding="utf-8"))
    nuovi = json.load(open(os.path.join(CARTELLA, "casi_nuovi_q2.json"), encoding="utf-8"))
    righe = []
    for c in noti:
        righe.append((c["id"], c["domanda"], c["domini_fenomeni"], c["atteso_guida_dopo"]))
    for c in nuovi:
        for scen, domini in c["scenari"].items():
            righe.append((f"{c['id']}-{scen}", c["domanda"], domini, c["atteso_guida_dopo"]))
    return righe


CASI = _casi()


def _guida(domanda, domini):
    testo = chat._contesto_knowledge_module(domanda, {"fenomeni": [{"domain": d} for d in domini]})
    m = re.search(r"GUIDA (BAR|PANE|PASTICCERIA|CUCINA|CAFFÈ)", testo)
    return m.group(1) if m else ""


@pytest.mark.parametrize("cid,domanda,domini,atteso", CASI, ids=[c[0] for c in CASI])
def test_guida_attesa(cid, domanda, domini, atteso):
    assert _guida(domanda, domini) == atteso


def test_numero_casi():
    # F1-F3, 8 fuori tema, 8 prompt di pane per parole, 16 domande nuove di pane in 2 scenari
    gruppi = [c["gruppo"] for c in json.load(open(os.path.join(CARTELLA, "casi_noti_q2.json"), encoding="utf-8"))]
    assert sum(g in ("F", "F+fuori_tema") for g in gruppi) == 3
    assert sum(g in ("fuori_tema", "F+fuori_tema") for g in gruppi) == 8
    nuovi = json.load(open(os.path.join(CARTELLA, "casi_nuovi_q2.json"), encoding="utf-8"))
    assert sum(c["gruppo"] == "pane_nuove" for c in nuovi) >= 10


def test_pane_mai_per_settore_del_fenomeno():
    # domanda senza parole del pane + qualunque contesto di panificazione: nessuna guida
    for domini in (["panificazione"], ["matter", "panificazione"], ["panificazione", "cucina"]):
        assert chat._dominio_domanda("Il mio sciroppo di zucchero cristallizza, perché?",
                                     {"fenomeni": [{"domain": d} for d in domini]}) == ""
    # il ripiego per settore resta per le altre guide
    for dom in ("bar", "pasticceria", "cucina", "caffetteria"):
        assert chat._dominio_domanda("Perché succede?", {"fenomeni": [{"domain": dom}]}) == dom


def test_testo_24_26_qualificato():
    g = chat._KNOWLEDGE_MODULES["panificazione"]
    assert len(re.findall(r"24\s*[-–]\s*26", g)) == 1
    frase = next(p for p in g.split(";") if re.search(r"24\s*[-–]\s*26", p))
    for k in ("fine impastamento", "impasti diretti", "dopo il frigo", "sfoglia", "croissant"):
        assert k in frase, k
    assert "mira 24-26" not in g
