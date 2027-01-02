"""Revisione interna #877 (chat-mai-vuote), primo giro di correzione, per CLASSE.

P1  Dopo un rifiuto o una risposta senza contenuto la chat non passa MAI a un altro fornitore (GPT-4o-mini),
    in nessun giro, neanche se il tentativo successivo fallisce per rete, timeout o 5xx: esce l'errore onesto.
    Ogni combinazione (rifiuto + rete, vuota + timeout, marcatori + 5xx), stream e non stream, primo giro e
    continuazioni.
A-D Titolare 29/12 13:03: dopo uno strumento la spiegazione deve arrivare. Causa alla radice (il secondo
    tentativo rimandava gli stessi messaggi; il turno dell'assistente perdeva il testo prima dello strumento;
    nessuna regola chiedeva di scrivere dopo il risultato) e catena unica: continuazione, istruzione esplicita,
    altro modello Anthropic collaudato; poi errore onesto (calcola) o riga onesta sotto il risultato (file,
    carta, food cost).
P2  1 regola tempo × temperatura (falsi positivi e negativi, regola 15 con latticini e riso cotto);
    2 nota del risultato; 3 orchestratore «avviso»; 4 stato fra i tentativi; 5 filtro «=»; 6 riferimenti di
    Matter e ricetta salvata; 7 /nodo, multimodale, foto sull'errore onesto; 8 i due mutanti sopravvissuti.

Frasi e domande sintetiche, scritte apposta, diverse da ogni domanda di collaudo. AI SIMULATA, nessuna rete.
Le prove sulle rotte usano il Postgres usa-e-getta dei test della chat; senza PostgreSQL vengono saltate."""
import json
import re
import urllib.error
from pathlib import Path

import pytest

import ai
import ai_gateway as GW
import routes.chat as RC

from quaderno_account_ambiente import pg_q  # noqa: F401
from test_chat_mai_vuote import (  # noqa: F401
    CALCOLA, CODICE, DOMANDA_CON_NUMERI, FINE, GIRO_VERO, LINGUE, MARCATORI, MENU, MSG_DOPO_STRUMENTO, RIFIUTO,
    SENZA_TESTO, TOOL_USE_CALL, VERA, VUOTA, _call, _chiedi, _copione_call, _copione_stream, _esegui,
    _orchestratore, _righe, _strumento, _stream, _testo, a, amb)

RADICE = Path(__file__).resolve().parent.parent
RETE = urllib.error.URLError("rete finta giù")
TIMEOUT = TimeoutError("timeout finto")
ERRORE_5XX = ValueError("Anthropic API 529: sovraccarico finto")
# (giro senza contenuto, eccezione del tentativo dopo): le tre combinazioni chieste
COMBINAZIONI = [(RIFIUTO, RETE), (VUOTA, TIMEOUT), (MARCATORI, ERRORE_5XX)]
ID_COMB = ["rifiuto+rete", "vuota+timeout", "marcatori+5xx"]
FILE = _strumento("genera_file", {"tipo": "pdf", "titolo": "Scheda sintetica",
                                  "blocchi": [{"tipo": "p", "testo": "Riga sintetica."}]})


@pytest.fixture
def gpt(monkeypatch):
    """GPT-4o-mini pronto a rispondere: registra ogni chiamata (deve restare vuoto)."""
    chiamate = []

    def finto(prompt, history=None, max_tokens=1500, sistema=None):
        chiamate.append(prompt)
        return "RISPOSTA DI GPT-4O-MINI, MODELLO NON COLLAUDATO"
    monkeypatch.setattr(GW, "_gpt_chat", finto)
    return chiamate


def _claude_call(monkeypatch, risposte):
    """_anthropic_call finto: una risposta (o un'eccezione) per chiamata; registra modello e messaggi."""
    chiamate = []

    def call(model, messages, **k):
        chiamate.append({"model": model, "messages": messages, "tools": bool(k.get("tools"))})
        r = risposte[min(len(chiamate), len(risposte)) - 1]
        if isinstance(r, Exception):
            raise r
        return r, {}
    monkeypatch.setattr(GW, "_anthropic_call", call)
    return chiamate


def _call_da_giro(giro):
    """Lo stesso giro senza contenuto, in forma non stream."""
    stop = next((e["stop_reason"] for e in giro if e.get("tipo") == "stop"), "end_turn")
    return _call("".join(e.get("delta", "") for e in giro if e.get("tipo") == "testo"), stop)


# ═════════════════════════ P1: mai un altro fornitore dopo un giro senza contenuto ═════════════════════════

@pytest.mark.parametrize("senza, errore", COMBINAZIONI, ids=ID_COMB)
def test_p1_non_stream_continuazione_senza_contenuto_poi_errore_niente_gpt(monkeypatch, gpt, senza, errore):
    monkeypatch.setattr("motore.esegui", lambda *x, **k: {"ok": True})
    claude = _claude_call(monkeypatch, [TOOL_USE_CALL, _call_da_giro(senza), errore])
    esito = {}
    out = GW.route_chat("REGOLE\n\nCONTESTO DAL GRAFO:\nctx\n\nDOMANDA: 500 g e 350 g?", modello=GW._MODEL_HAIKU,
                        esito=esito)
    assert out is None and gpt == []
    assert esito["senza_contenuto"] is True and esito["continuazione"] is True
    assert len(claude) == 4                                   # strumento + tre tentativi Anthropic
    assert {c["model"] for c in claude} <= {GW._MODEL_HAIKU, GW._MODEL_SONNET}


def test_p1_non_stream_continuazione_solo_errori_niente_gpt(monkeypatch, gpt):
    """Una volta eseguito lo strumento, nemmeno tre errori di rete portano a GPT (prima: sì)."""
    monkeypatch.setattr("motore.esegui", lambda *x, **k: {"ok": True})
    claude = _claude_call(monkeypatch, [TOOL_USE_CALL, RETE, TIMEOUT, ERRORE_5XX])
    esito = {}
    assert GW.route_chat("REGOLE\n\nCONTESTO DAL GRAFO:\nctx\n\nDOMANDA: 500 g e 350 g?", esito=esito) is None
    assert gpt == [] and esito["senza_contenuto"] is True and len(claude) == 4


@pytest.mark.parametrize("senza, errore", COMBINAZIONI, ids=ID_COMB)
def test_p1_chiedi_primo_giro_senza_contenuto_poi_errore_niente_gpt(a, monkeypatch, gpt, senza, errore):
    claude = _claude_call(monkeypatch, [_call_da_giro(senza), errore])
    st, d = _chiedi(a)
    assert gpt == [] and len(claude) == 2
    assert st == 503 and d["codice"] in ("ai_non_disponibile", "risposta_vuota") and "risposta" not in d
    assert _righe(a) == 0


@pytest.mark.parametrize("senza, errore", COMBINAZIONI, ids=ID_COMB)
def test_p1_chiedi_continuazione_senza_contenuto_poi_errore_niente_gpt(a, monkeypatch, gpt, senza, errore):
    monkeypatch.setattr("motore.esegui", lambda *x, **k: {"ok": True, "idratazione_pct": 70})
    claude = _claude_call(monkeypatch, [TOOL_USE_CALL, _call_da_giro(senza), errore])
    st, d = _chiedi(a)
    assert gpt == [] and len(claude) == 4
    assert st == 503 and d["codice"] == "risposta_vuota" and re.search(CODICE["it"], d["messaggio"])
    assert _righe(a) == 0


@pytest.mark.parametrize("senza, errore", COMBINAZIONI, ids=ID_COMB)
def test_p1_stream_primo_giro_senza_contenuto_poi_errore(a, monkeypatch, gpt, senza, errore):
    chiamate = _copione_stream(monkeypatch, [senza, errore])
    ev = _stream(a)
    err = [e for e in ev if e.get("tipo") == "error"]
    assert gpt == [] and len(chiamate) == 2
    assert len(err) == 1 and err[0]["codice"] == "risposta_vuota" and err[0]["quota_rimborsata"] is True
    assert _testo(ev) == "" and _righe(a) == 0


@pytest.mark.parametrize("senza, errore", COMBINAZIONI, ids=ID_COMB)
def test_p1_stream_continuazione_calcola_senza_contenuto_poi_errore(a, monkeypatch, gpt, senza, errore):
    chiamate = _copione_stream(monkeypatch, [CALCOLA, senza, errore])
    ev = _stream(a)
    err = [e for e in ev if e.get("tipo") == "error"]
    assert gpt == [] and len(chiamate) == 4
    assert len(err) == 1 and err[0]["codice"] == "risposta_vuota" and MSG_DOPO_STRUMENTO["it"] in err[0]["messaggio"]
    assert err[0]["quota_rimborsata"] is True and _righe(a) == 0


@pytest.mark.parametrize("senza, errore", COMBINAZIONI, ids=ID_COMB)
def test_p1_stream_continuazione_menu_senza_contenuto_poi_errore_nota(a, monkeypatch, gpt, senza, errore):
    chiamate = _copione_stream(monkeypatch, [MENU, senza, errore])
    ev = _stream(a)
    assert gpt == [] and len(chiamate) == 4 and not [e for e in ev if e.get("tipo") == "error"]
    assert [e["codice"] for e in ev if e.get("tipo") == "nota_risultato"] == ["spiegazione_mancante"]
    assert _righe(a) == 1


@pytest.mark.parametrize("senza, errore", COMBINAZIONI, ids=ID_COMB)
def test_p1_orchestratore_continuazione_senza_contenuto_poi_errore(a, monkeypatch, gpt, senza, errore):
    _orchestratore(monkeypatch)
    chiamate = _copione_stream(monkeypatch, [CALCOLA, senza, errore])
    ev = _stream(a)
    assert gpt == [] and len(chiamate) == 4
    assert [e["codice"] for e in ev if e.get("tipo") == "error"] == ["risposta_vuota"]


# ═════════════════ A-D: la spiegazione dopo uno strumento arriva (causa alla radice + catena) ═════════════════

def _modello_come_d5(monkeypatch, modello_che_risponde=None):
    """Modello finto che imita D5: chiama «calcola»; dopo un tool_result chiude il turno senza testo (come
    descrive la guida Anthropic sulle risposte vuote con end_turn); risponde solo se l'ultimo messaggio
    utente è l'istruzione esplicita, oppure (modello_che_risponde) solo se è quel modello a rispondere."""
    chiamate = []

    def stream(model, messages, **k):
        chiamate.append({"model": model, "messages": messages, "tools": bool(k.get("tools"))})
        if k.get("riporta_modello"):
            yield {"tipo": "modello", "model": model}
        ultimo = messages[-1]["content"]
        if k.get("tools"):
            yield from CALCOLA
        elif modello_che_risponde is not None:
            yield from (GIRO_VERO if model == modello_che_risponde else [FINE])
        elif isinstance(ultimo, str) and ultimo in GW.ISTRUZIONE_CONTINUAZIONE.values():
            yield from GIRO_VERO
        else:
            yield FINE                                    # end_turn senza testo dopo il tool_result
    monkeypatch.setattr(GW, "_anthropic_stream", stream)
    return chiamate


@pytest.mark.parametrize("lang", LINGUE)
def test_d5_istruzione_esplicita_fa_arrivare_la_spiegazione(a, monkeypatch, lang):
    chiamate = _modello_come_d5(monkeypatch)
    ev = _stream(a, lang)
    assert _testo(ev) == VERA and ev[-1]["tipo"] == "done" and not [e for e in ev if e.get("tipo") == "error"]
    assert len(chiamate) == 3 and chiamate[2]["tools"] is False
    assert chiamate[2]["messages"][-1] == {"role": "user", "content": GW.ISTRUZIONE_CONTINUAZIONE[lang]}
    assert chiamate[1]["messages"][-1]["content"][0]["type"] == "tool_result"   # niente testo dopo il risultato
    assert len(chiamate[1]["messages"][-1]["content"]) == 1
    assert _righe(a) == 1


def test_d5_terzo_tentativo_con_l_altro_modello_collaudato(a, monkeypatch, gpt):
    chiamate = _modello_come_d5(monkeypatch, modello_che_risponde=GW._MODEL_SONNET)
    ev = _stream(a)                                        # piano gratuito: il giro è di Haiku
    assert _testo(ev) == VERA and ev[-1]["tipo"] == "done" and gpt == []
    assert [c["model"] for c in chiamate] == [GW._MODEL_HAIKU] * 3 + [GW._MODEL_SONNET]
    assert chiamate[3]["messages"] == chiamate[2]["messages"]         # stesse istruzioni, stesso contesto
    meta = [e for e in ev if e.get("tipo") == "meta"]
    assert meta and meta[0]["modello_di_riserva"] == GW._MODEL_SONNET
    assert meta[0]["passi_continuazione"] == list(GW.PASSI_CONTINUAZIONE)


def test_d5_collaudo_registra_l_altro_modello(a, monkeypatch):
    monkeypatch.setenv("ADMIN_SECRET", "segreto-finto-per-il-test-9876543210")
    _modello_come_d5(monkeypatch, modello_che_risponde=GW._MODEL_HAIKU)
    ev = _stream(a, intestazioni={"X-Admin-Secret": "segreto-finto-per-il-test-9876543210"}, query="&collaudo=sonnet")
    fine = [e for e in ev if e.get("tipo") == "collaudo_fine"][0]
    assert fine["esito_server"] == "ok" and fine["passi_continuazione"] == list(GW.PASSI_CONTINUAZIONE)
    assert fine["modelli_effettivi"] == [GW._MODEL_SONNET] * 3 + [GW._MODEL_HAIKU]
    assert fine["stop_reasons"]["continuazione"] == ["end_turn"] * 3


def test_d5_altro_modello_dopo_errori_di_rete(a, monkeypatch, gpt):
    """Anche se il secondo tentativo fallisce per la rete, il terzo è dell'altro modello Anthropic."""
    chiamate = _copione_stream(monkeypatch, [CALCOLA, VUOTA, RETE, GIRO_VERO])
    ev = _stream(a)
    assert _testo(ev) == VERA and gpt == [] and chiamate[3]["model"] == GW._MODEL_SONNET


def test_d5_il_testo_prima_dello_strumento_resta_nel_turno_dell_assistente(a, monkeypatch):
    prima = "Faccio il conto dell'idratazione con i tuoi numeri."
    chiamate = _copione_stream(monkeypatch, [[{"tipo": "testo", "delta": prima}] + CALCOLA, GIRO_VERO])
    _stream(a)
    turno = chiamate[1]["messages"][-2]
    assert turno["role"] == "assistant" and turno["content"][0] == {"type": "text", "text": prima}
    assert turno["content"][1]["type"] == "tool_use"


def test_d5_orchestratore_stessa_catena(a, monkeypatch):
    _orchestratore(monkeypatch)
    chiamate = _modello_come_d5(monkeypatch)
    ev = _stream(a)
    assert _testo(ev) == VERA and len(chiamate) == 3
    assert chiamate[2]["messages"][-1]["content"] == GW.ISTRUZIONE_CONTINUAZIONE["it"]


def test_d5_chiedi_istruzione_esplicita(a, monkeypatch):
    monkeypatch.setattr("motore.esegui", lambda *x, **k: {"ok": True})

    def call(model, messages, **k):
        chiamate.append(messages)
        if k.get("tools"):
            return TOOL_USE_CALL, {}
        if messages[-1]["content"] == GW.ISTRUZIONE_CONTINUAZIONE["en"]:
            return _call(VERA), {}
        return _call(""), {}
    chiamate = []
    monkeypatch.setattr(GW, "_anthropic_call", call)
    st, d = _chiedi(a, "en")
    assert st == 200 and d["risposta"] == VERA and len(chiamate) == 3


def test_d5_chiedi_altro_modello_nei_metadati(a, monkeypatch):
    monkeypatch.setattr("motore.esegui", lambda *x, **k: {"ok": True})

    def call(model, messages, **k):
        if k.get("tools"):
            return TOOL_USE_CALL, {}
        return (_call(VERA) if model == GW._MODEL_SONNET else _call("")), {}
    monkeypatch.setattr(GW, "_anthropic_call", call)
    st, d = _chiedi(a)
    assert st == 200 and d["risposta"] == VERA
    # secondo giro (titolare 29/12 14:40): «modelli_effettivi» elenca OGNI modello chiamato, anche il primo giro
    # (prima solo la continuazione): primo giro Haiku (strumento), poi Haiku, Haiku con l'istruzione, Sonnet
    assert d["modelli_effettivi"] == [GW._MODEL_HAIKU, GW._MODEL_HAIKU, GW._MODEL_HAIKU, GW._MODEL_SONNET]


def test_d5_collaudo_esteso_catena_e_testo_prima(monkeypatch):
    rec, chiama = _esegui(monkeypatch, [TOOL_USE_CALL, _call(""), _call(""), _call(VERA)])
    # PR chat-seguito-877 (P2-2 della verifica finale #877): il testo è dell'altro modello (ripiego del prodotto),
    # registrato a parte; l'esito è del modello in prova (prima «ok» con la risposta dell'altro modello)
    # revisione interna #879 (P2-1, cambiato di proposito): risposta del ripiego = esito «ripiego»
    assert rec["esito"] == "ripiego" and rec["ripiego_prodotto"]["risposta"] == VERA and chiama.n == 4
    assert rec["passi_continuazione"] == list(GW.PASSI_CONTINUAZIONE)
    assert rec["stop_reasons"]["continuazione"] == ["end_turn"] * 3


def test_d5_regola_dopo_lo_strumento_in_tre_lingue():
    attese = {"it": ai.REGOLA_DOPO_STRUMENTO, "en": ai.REGOLA_DOPO_STRUMENTO_EN, "es": ai.REGOLA_DOPO_STRUMENTO_ES}
    for lang, riga in attese.items():
        p = ai.costruisci_prompt("domanda di prova", {"fenomeni": []}, lang=lang)
        assert p.count(riga) == 1 and ai.PARITA_REGOLE["dopo_strumento"][lang] == [riga]
    assert "cosa fare al banco" in ai.REGOLA_DOPO_STRUMENTO


def test_catena_rispetta_il_tempo_massimo():
    t = iter([0, 101, 101, 101])
    aperti = []
    aperture = [(f"p{i}", (lambda i=i: aperti.append(i) or iter(VUOTA))) for i in range(3)]
    stato = {}
    ev = list(GW.giro_mai_vuoto(None, stato, aperture=aperture, riprova_su_eccezione=True, tempo_massimo=100,
                                orologio=lambda: next(t)))
    assert aperti == [0] and ev == [] and stato["vuoto"] is True


def test_altro_modello_collaudato():
    assert GW.altro_modello_collaudato(GW._MODEL_SONNET) == GW._MODEL_HAIKU
    assert GW.altro_modello_collaudato(GW._MODEL_HAIKU) == GW._MODEL_SONNET


# ═════════════════════════ P2-1: tempo × temperatura su alimento a rischio ═════════════════════════

@pytest.mark.parametrize("testo", [
    "Caffè macinato fine, acqua a 92°C per 3 min", "Cold brew di caffè macinato, 5°C per 14 h",
    "Pepe nero macinato in padella 150°C per 4 min", "Mermelada de manzana 80°C durante 15 min",
    "Té de manzanilla a 85°C durante 4 min", "Brioche con 4 uova, forno 175°C per 22 min",
    "Pizza con salsiccia, forno a 430°C per 80 s", "Pasta all'uovo in acqua a 100°C per 4 min",
    "Fish sauce reduced at 85°C for 12 min", "Meatless burger on the grill 190°C for 6 min",
    "Torta di ricotta e uova 170°C per 45 min", "Bizcocho con huevos 180°C durante 30 min",
])
def test_falsi_positivi_tolti(testo):
    assert not ai.frase_di_sicurezza(testo), testo


@pytest.mark.parametrize("testo", [
    "Petto di pollo per 3 ore a 62°C", "Cosce di tacchino: 5 h a 64 °C", "Duck legs: 6 hours at 70 °C",
    "Polpo 80°C per 4 h", "Calamari a 58°C per 90 min", "Baccalà 48°C per 25 min", "Coniglio 66°C per 2 h",
    "Crema pasticcera a 84°C per 2 min", "Latte a 73°C per 20 s", "Riso cotto mantenuto a 65°C per 2 h",
    "Pulpo 78°C durante 5 h", "Leche 74°C durante 20 s", "Custard 82°C for 2 min", "Cooked rice 63°C for 3 h",
    "Ostriche 3°C per 24 h", "Petto d'anatra 56°C, 2 h",
])
def test_falsi_negativi_aggiunti(testo):
    assert ai.frase_di_sicurezza(testo), testo


@pytest.mark.parametrize("testo", ["Ricetta di pollo al limone", "Manzanilla fría", "Uova sbattute", "Latte 4°C"])
def test_senza_coppia_resta_fuori(testo):
    assert not ai.coppia_tempo_temperatura_a_rischio(testo)


def test_confini_di_parola_nell_elenco():
    for parola in ("manzana", "manzanilla", "macinato", "meatless", "eggplant", "pescheto"):
        assert not re.fullmatch(ai._ALIMENTO_A_RISCHIO, parola, re.I), parola


@pytest.mark.parametrize("lang, attese", [
    ("it", ("latticini", "crema pasticcera", "riso cotto")),
    ("en", ("dairy", "pastry cream", "cooked rice")),
    ("es", ("lácteos", "crema pastelera", "arroz cocido")),
])
def test_regola_15_latticini_e_riso_cotto(lang, attese):
    r15 = {"it": ai.REGOLA_TEMPO_TEMPERATURA, "en": ai.REGOLA_TEMPO_TEMPERATURA_EN,
           "es": ai.REGOLA_TEMPO_TEMPERATURA_ES}[lang]
    assert all(x in r15 for x in attese)
    assert r15 in ai.costruisci_prompt("domanda di prova", {"fenomeni": []}, lang=lang)


# ═════════════════════════ P2-2: file, carta, food cost già mostrati ═════════════════════════

def test_file_mostrato_poi_spiegazione_mancante_nota(a, monkeypatch, tmp_path):
    monkeypatch.setattr("routes.genera_file.salva_file_temporaneo", lambda *x, **k: "file-sintetico-1")
    chiamate = _copione_stream(monkeypatch, [FILE, SENZA_TESTO])
    ev = _stream(a, "es")
    assert [e for e in ev if e.get("widget") == "download"]
    nota = [e for e in ev if e.get("tipo") == "nota_risultato"]
    assert len(nota) == 1 and nota[0]["messaggio"] == "La explicación no ha llegado: el archivo de arriba es válido."
    assert not [e for e in ev if e.get("tipo") in ("error", "avviso")] and len(chiamate) == 4
    assert _righe(a) == 1                                   # nessun rimborso, nessun secondo addebito


def test_file_non_generato_resta_errore_onesto(a, monkeypatch):
    """Senza file mostrato la riga «il file qui sopra è valido» sarebbe falsa: errore onesto."""
    def guasto(*x, **k):
        raise RuntimeError("generatore finto guasto")
    monkeypatch.setattr("generatore_file.genera", guasto)
    _copione_stream(monkeypatch, [FILE, SENZA_TESTO])
    ev = _stream(a)
    assert not [e for e in ev if e.get("tipo") == "nota_risultato"]
    assert [e["codice"] for e in ev if e.get("tipo") == "error"] == ["risposta_vuota"]


@pytest.mark.parametrize("lang", LINGUE)
@pytest.mark.parametrize("strumento, widget", [("genera_file", "download"), ("componi_menu", "menu_anteprima"),
                                              ("costo_voce", "costo_voce")])
def test_fine_giro_nota_per_i_tre_strumenti(monkeypatch, strumento, widget, lang):
    monkeypatch.setattr(RC, "_rimborsa_trial", lambda *x: pytest.fail("nessun rimborso per la nota"))
    esito, ev = RC._fine_giro_chat({"vuoto": True}, "continuazione", strumento, widget, False,
                                   {"trial_row_id": 7}, lang, "dettaglio")
    assert esito == "spiegazione_mancante" and ev["tipo"] == "nota_risultato"
    assert ev["messaggio"] == RC._SPIEGAZIONE_MANCANTE[widget][lang] and ev["quota_rimborsata"] is False


def test_testi_della_nota():
    assert RC._SPIEGAZIONE_MANCANTE["download"]["it"] == "La spiegazione non è arrivata: il file qui sopra è valido."
    assert RC._SPIEGAZIONE_MANCANTE["menu_anteprima"]["it"] == "La spiegazione non è arrivata: il menu qui sopra è valido."
    assert RC._SPIEGAZIONE_MANCANTE["costo_voce"]["it"] == (
        "La spiegazione non è arrivata: il calcolo dei costi qui sopra è valido.")


def test_calcola_resta_errore_con_rimborso():
    esito, ev = RC._fine_giro_chat({"vuoto": True}, "continuazione", "calcola", None, False, None, "it", "d")
    assert esito == "risposta_vuota" and ev["tipo"] == "error"


def test_pagina_nota_senza_riprova():
    t = (RADICE / "templates" / "chat-nuovo.html").read_text(encoding="utf-8")
    i = t.index("if(notaMsg && fileFatto){")
    blocco = t[i:t.index("return;", i)]
    assert "aggiungiNota(notaMsg)" in blocco and "aggiungiErrore" not in blocco and "inviaDomanda" not in blocco
    assert 'ev.tipo === "nota_risultato"' in t


# ═════════════════════════ P2-3: orchestratore, testo già inviato ═════════════════════════

def test_orchestratore_testo_prima_dello_strumento_poi_vuota_avviso(a, monkeypatch):
    _orchestratore(monkeypatch)
    _copione_stream(monkeypatch, [[{"tipo": "testo", "delta": VERA}] + CALCOLA, VUOTA])
    ev = _stream(a)
    assert _testo(ev) == VERA
    assert [e["codice"] for e in ev if e.get("tipo") == "avviso"] == ["risposta_vuota"]
    assert not [e for e in ev if e.get("tipo") == "error"]


def test_orchestratore_rifiuto_dopo_i_primi_token_avviso(a, monkeypatch):
    _orchestratore(monkeypatch)
    _copione_stream(monkeypatch, [[{"tipo": "testo", "delta": VERA}, {"tipo": "stop", "stop_reason": "refusal"}]])
    ev = _stream(a)
    assert [e["codice"] for e in ev if e.get("tipo") == "avviso"] == ["risposta_interrotta"]


def test_orchestratore_errore_dopo_i_primi_token_avviso(a, monkeypatch):
    _orchestratore(monkeypatch)

    def stream(model, messages, **k):
        yield {"tipo": "testo", "delta": VERA}
        raise RETE
    monkeypatch.setattr(GW, "_anthropic_stream", stream)
    ev = _stream(a)
    assert _testo(ev) == VERA and not [e for e in ev if e.get("tipo") == "error"]
    assert [e["codice"] for e in ev if e.get("tipo") == "avviso"] == ["risposta_interrotta"]


def test_pagina_errore_dopo_il_testo_non_salva_il_testo_a_meta():
    t = (RADICE / "templates" / "chat-nuovo.html").read_text(encoding="utf-8")
    assert "if(acc && erroreMsg && !avvisoMsg){" in t and "avvisoMsg = erroreMsg;" in t
    assert t.index("avvisoMsg = erroreMsg;") < t.index("if(avvisoMsg){")


# ═════════════════════════ P2-4: stato fra un tentativo e l'altro ═════════════════════════

def test_stato_prima_del_secondo_tentativo_primo_giro(a, monkeypatch):
    _copione_stream(monkeypatch, [VUOTA, GIRO_VERO])
    ev = _stream(a, "en")
    i = [k for k, e in enumerate(ev) if e.get("tipo") == "status" and e.get("testo") == RC._STATO_RIPROVA["en"]]
    assert len(i) == 1 and i[0] < next(k for k, e in enumerate(ev) if e.get("tipo") == "token")


def test_stato_prima_di_ogni_tentativo_della_continuazione(a, monkeypatch):
    _copione_stream(monkeypatch, [CALCOLA, VUOTA, VUOTA, GIRO_VERO])
    ev = _stream(a)
    assert sum(1 for e in ev if e.get("tipo") == "status" and e.get("testo") == RC._STATO_RIPROVA["it"]) == 2


def test_stato_fra_i_tentativi_nell_orchestratore(a, monkeypatch):
    _orchestratore(monkeypatch)
    _copione_stream(monkeypatch, [CALCOLA, VUOTA, GIRO_VERO])
    ev = _stream(a)
    assert any(e.get("tipo") == "status" and e.get("testo") == RC._STATO_RIPROVA["it"] for e in ev)


# ═════════════════════════ P2-5: filtro «=» ═════════════════════════

@pytest.mark.parametrize("testo, atteso", [
    ("continua ad=======arrivare", "continua ad arrivare"),
    ("parola=====altra parola", "parola altra parola"),
    ("fine riga=====\n", "fine riga\n"),
    ("```\nTOTAL========\n```", "```\nTOTAL========\n```"),
    ("prima ad======arrivare\n```\nA=======B\n```\npoi ad======arrivare", "prima ad arrivare\n```\nA=======B\n```\npoi ad arrivare"),
])
def test_filtro_uguali(testo, atteso):
    assert GW.togli_marcatori(testo) == atteso


def test_filtro_uguali_nello_stream_spezzato_e_codice():
    lungo = "Frase lunga di apertura con abbastanza lettere da superare la soglia, il calore continua ad"
    pezzi = [lungo + "==", "=====arrivare. Poi codice:\n``", "`\nSOMMA=======\n``", "`\nfine ad=====poi."]
    giro = [{"tipo": "testo", "delta": p} for p in pezzi] + [FINE]
    out = "".join(e["delta"] for e in GW.giro_trattenuto(iter(giro), {}) if e["tipo"] == "testo")
    assert out == lungo + " arrivare. Poi codice:\n```\nSOMMA=======\n```\nfine ad poi."


# ═════════════════════════ P2-6: riferimenti di Matter e ricetta salvata ═════════════════════════

@pytest.mark.parametrize("lang, fonte", [("it", "se accanto al valore è scritta una fonte, citala sempre"),
                                         ("en", "if a source is written next to the value, always cite it"),
                                         ("es", "si junto al valor está escrita una fuente, cítala siempre")])
def test_riga_matter_non_zittisce_la_fonte(lang, fonte):
    riga = ai.PARITA_REGOLE["dati_di_matter"][lang][0]
    assert fonte in riga and "unico modo" not in riga and "only allowed" not in riga and "único modo" not in riga
    assert riga in ai.costruisci_prompt("domanda di prova", {"fenomeni": []}, lang=lang)


@pytest.mark.parametrize("lang", LINGUE)
def test_cornice_ricetta_dice_se_e_salvata(lang):
    sua = RC._testo_contesto_scheda({"ricetta": {"nome": "Ricetta sintetica", "salvata_dall_utente": True}}, lang)
    non = RC._testo_contesto_scheda({"ricetta": {"nome": "Ricetta sintetica"}}, lang)
    assert RC._PROPRIETA_RICETTA[True][lang] in sua and RC._PROPRIETA_RICETTA[False][lang] in non
    falso = RC._testo_contesto_scheda({"ricetta": {"nome": "Ricetta sintetica", "salvata_dall_utente": "true"}}, lang)
    assert RC._PROPRIETA_RICETTA[False][lang] in falso      # solo il vero esplicito vale «sua»


def test_matter_js_manda_salvata_dall_utente():
    js = (RADICE / "static" / "matter.js").read_text(encoding="utf-8")
    i = js.index("function chiediSuRicetta(){")
    assert "salvata_dall_utente: !!d._ricetta_id" in js[i:i + 800]


# ═════════════════════════ P2-7: /nodo, multimodale, foto ═════════════════════════

@pytest.fixture
def nodo_senza_ai(monkeypatch):
    from test_nodo_lingue import GrafoFinto, NODO_VUOTO
    import flask
    grafo = GrafoFinto({"fen-emulsione": NODO_VUOTO})

    def ai_finta(prompt, esito=None, **k):
        if isinstance(esito, dict):
            esito["senza_contenuto"] = True
        return None
    monkeypatch.setattr(RC, "carica_grafo", lambda: grafo)
    monkeypatch.setattr(RC, "chiedi_mistral", ai_finta)
    monkeypatch.setattr(RC, "cerca_contesto", lambda d, t: {"fenomeni": [
        {"id": "fen-x", "name": t, "data": {}, "collegamenti": []}]})
    monkeypatch.setattr(RC, "costruisci_prompt", lambda *x, **k: "prompt")
    monkeypatch.setattr(RC, "log_evento", lambda *x, **k: None)
    app = flask.Flask(__name__)
    app.register_blueprint(RC.bp)
    return app.test_client(), grafo


def test_nodo_senza_risposta_ai_errore_onesto(nodo_senza_ai):
    c, grafo = nodo_senza_ai
    d = c.post("/nodo?lang=en", json={"id": "fen-emulsione"}).get_json()
    assert d["risposta"] is None and d["codice"] == "risposta_vuota"
    assert d["nota"].startswith("No usable answer arrived") and re.search(CODICE["en"], d["nota"])
    assert grafo.scritture == []                             # niente in cache


def test_multimodale_senza_risposta_errore_onesto(monkeypatch):
    import flask
    import routes.api as API
    monkeypatch.setattr(GW, "route_chat", lambda prompt, esito=None, **k: None)
    app = flask.Flask(__name__)
    app.register_blueprint(API.bp)
    r = app.test_client().post("/v1/chat-multimodale", data={"testo": "Domanda sintetica di prova?"})
    d = r.get_json()
    assert r.status_code == 503 and d["codice"] == "ai_non_disponibile" and re.search(CODICE["it"], d["messaggio"])
    assert "risposta" not in d and "(errore nel motore chat)" not in json.dumps(d)


@pytest.mark.parametrize("comportamento", ["nessuna", "eccezione"])
def test_foto_senza_analisi_nota_onesta(monkeypatch, comportamento):
    import foto

    def chiedi(prompt, esito=None, **k):
        if comportamento == "eccezione":
            raise RETE
        return None
    monkeypatch.setattr(GW, "route_vision", lambda *x, **k: '[{"nome": "pomodoro", "categoria": "verdura"}]')
    monkeypatch.setattr("db.carica_grafo", lambda: None)
    monkeypatch.setattr(foto, "_trova_nodo", lambda db, t: ({"id": "ing-x", "name": "Pomodoro"}, "esatto"))
    monkeypatch.setattr(foto, "_abbinamenti_tra", lambda *x, **k: [])
    monkeypatch.setattr(foto, "_top_abbinamenti_per_ingrediente", lambda *x, **k: [])
    monkeypatch.setattr(foto, "_fenomeni_rilevanti", lambda *x, **k: [])
    monkeypatch.setattr(ai, "chiedi_mistral", chiedi)
    r = foto.analizza_foto(b"immagine-finta", lang="it")
    assert r["output_scientifico"] is None
    assert "Codice di riferimento: " in r["nota_output"] and "rete finta" not in r["nota_output"]


# ═════════════════════════ P2-8: i due mutanti sopravvissuti ═════════════════════════

def test_m17_rifiuto_con_testo_breve_vero_non_si_mostra_e_si_riprova():
    breve = [{"tipo": "testo", "delta": "Risposta breve vera."}, {"tipo": "stop", "stop_reason": "refusal"}]
    stato = {}
    assert [e for e in GW.giro_trattenuto(iter(breve), stato) if e["tipo"] == "testo"] == []
    giri = iter([breve, GIRO_VERO])
    stato = {}
    ev = list(GW.giro_mai_vuoto(lambda: iter(next(giri)), stato))
    assert "".join(e.get("delta", "") for e in ev if e["tipo"] == "testo") == VERA and stato["tentativi"] == 2


def test_m17_stream_rifiuto_con_testo_breve_vero(a, monkeypatch):
    breve = [{"tipo": "testo", "delta": "Risposta breve vera."}, {"tipo": "stop", "stop_reason": "refusal"}]
    chiamate = _copione_stream(monkeypatch, [breve, breve])
    ev = _stream(a)
    assert _testo(ev) == "" and [e["codice"] for e in ev if e.get("tipo") == "error"] == ["risposta_vuota"]
    assert len(chiamate) == 2


def test_m22_chiedi_continuazione_di_soli_marcatori_dopo_lo_strumento(a, monkeypatch):
    monkeypatch.setattr("motore.esegui", lambda *x, **k: {"ok": True})
    chiamate = _copione_call(monkeypatch, [TOOL_USE_CALL, _call("<reasoning></reasoning>"), _call(VERA)])
    st, d = _chiedi(a)
    assert st == 200 and d["risposta"] == VERA and chiamate == [True, False, False]
