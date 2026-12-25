"""Strumento di collaudo esteso: caso cerca_contesto -> None (come /chiedi/stream con la #844).
Senza il ripiego lo strumento cadeva in costruisci_prompt e segnava come errore una domanda che la
chat vera (con la #844) gestisce. Modello finto, nessuna rete; grafo locale dei test."""
import pytest

import ai
import ai_gateway as GW
import collaudo_esteso as C
import retrieval
import routes.chat as RC
from tests.test_collaudo_esteso import ESTRATTI, PER_ID, _estrai

CON_844 = hasattr(RC, "_contesto_vuoto")
Q = PER_ID["Q3"]["q"]          # ha anche il grounding: si prova pure l'intestazione nel caso None


@pytest.fixture
def senza_fenomeni(monkeypatch):
    chiamate = []

    def none(*a, **k):
        chiamate.append(a[1:])
        return None
    monkeypatch.setattr(retrieval, "retrieval_ranked", lambda *a, **k: {"fenomeni": []})
    monkeypatch.setattr(ai, "cerca_contesto", none)       # quello che importa lo strumento
    monkeypatch.setattr(RC, "cerca_contesto", none)       # quello che usa la chat
    monkeypatch.setattr(ai, "_haiku_raw", lambda prompt, max_tokens=600: ESTRATTI)
    return chiamate


@pytest.mark.parametrize("variante", C.VARIANTI)
def test_lo_strumento_ripiega_su_contesto_vuoto(senza_fenomeni, variante):
    from db import carica_grafo
    p = C.prepara(carica_grafo(), Q, variante, _estrai)
    assert senza_fenomeni, "cerca_contesto non chiamato: caso non riprodotto"
    assert p["fenomeni_grafo"] == [] and p["sistema"] and p["messaggio"].startswith("CONTESTO DAL GRAFO:\n")


@pytest.mark.xfail(not CON_844, strict=True,
                   reason="senza la #844 /chiedi/stream va in errore nel caso None: si confronta sul ramo unito")
@pytest.mark.parametrize("variante", C.VARIANTI)
def test_byte_per_byte_come_la_chat_anche_nel_caso_none(senza_fenomeni, monkeypatch, variante):
    monkeypatch.setenv("ADMIN_SECRET", "segreto-test")
    monkeypatch.delenv("MATTER_ORCHESTRATORE_PAGINA", raising=False)
    import app as A
    visti, eventi = [], []

    def finto_stream(model, messages, **k):
        visti.append((k.get("system") or "", messages[-1]["content"]))
        yield {"tipo": "testo", "delta": "ok"}
        yield {"tipo": "stop", "stop_reason": "end_turn"}
    monkeypatch.setattr(GW, "_anthropic_stream", finto_stream)
    r = A.app.test_client().post("/chiedi/stream?lang=it&collaudo=haiku", json={"domanda": Q},
                                 headers={"X-Admin-Secret": "segreto-test"})
    eventi = r.get_data(as_text=True)
    assert '"tipo": "error"' not in eventi, eventi[-200:]
    from db import carica_grafo
    p = C.prepara(carica_grafo(), Q, variante, _estrai)
    assert visti == [(p["sistema"], p["messaggio"])]
    assert C.candidata_gia_in_uso()                       # #786 unita: candidata = attuale = chat
    if CON_844:
        assert RC._contesto_vuoto() == {"fenomeni": [], "errori": [], "prodotti_fisici": []}
