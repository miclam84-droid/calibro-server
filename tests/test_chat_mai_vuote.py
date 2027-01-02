"""PR chat-mai-vuote: correzioni per CLASSE dal collaudo C1 bis del 29/12
(docs/c1/collaudo-29-12-bis/VALUTAZIONE-C1-29-12-BIS.md).

1. Nessun giro della chat si chiude senza testo vero: primo giro, continuazione dopo «calcola», dopo
   «componi_menu» o gli altri strumenti, /chiedi e /chiedi/stream, collaudo esteso. Una sola funzione
   (ai_gateway.giro_mai_vuoto): testo trattenuto finché è vero, un secondo tentativo, poi errore onesto con
   codice di riferimento e quota rimborsata. Il widget resta visibile ma non conta come risposta.
2. Tempo × temperatura su un alimento a rischio: riferimento di sicurezza, mai «di qualità» (regola
   lessicale TEMPO_TEMPERATURA_RISCHIO, voci di sicurezza del grounding a parte, regola 15); il colore della
   carne non è un indicatore di sicurezza.
3. Dati del contesto mai attribuiti all'utente: «nei riferimenti di Matter» (IT/EN/ES, PARITA_REGOLE).
4. File di «=» spurie in mezzo al testo tolte, anche spezzate fra due pezzi dello stream.

Domande e frasi di questi test sono sintetiche, scritte apposta, diverse da ogni domanda di collaudo.
AI SIMULATA, nessuna rete. Le prove sulle rotte usano il Postgres usa-e-getta dei test della chat
(tests/test_chiedi_token.prepara); senza PostgreSQL vengono saltate."""
import json
import re

import pytest

import ai
import ai_gateway as GW
import collaudo_esteso as C
import routes.chat as RC

from quaderno_account_ambiente import pg_q  # noqa: F401

LINGUE = ["it", "en", "es"]
SEP = "\n\nCONTESTO DAL GRAFO:\n"
DEV = "77777777-7777-4777-8777-777777777777"
DOMANDA = "Domanda sintetica di prova per i giri senza testo."
VERA = "Spiegazione simulata del risultato, abbastanza lunga da superare la soglia dello streaming."

FINE = {"tipo": "stop", "stop_reason": "end_turn"}
VUOTA = [{"tipo": "testo", "delta": "  "}, FINE]
RIFIUTO = [{"tipo": "testo", "delta": "<reasoning>"}, {"tipo": "stop", "stop_reason": "refusal"}]
MARCATORI = [{"tipo": "testo", "delta": "<reasoning></reasoning>\n"}, FINE]
SENZA_TESTO = [FINE]
GIRO_VERO = [{"tipo": "testo", "delta": VERA[:25]}, {"tipo": "testo", "delta": VERA[25:]}, FINE]
MSG_DOPO_STRUMENTO = {
    "it": "Il risultato dello strumento è qui sopra, ma la spiegazione non è arrivata, nemmeno al secondo tentativo",
    "en": "The tool result is above, but the explanation did not arrive, not even on the second attempt",
    "es": "El resultado de la herramienta está arriba, pero la explicación no ha llegado, ni siquiera en el "
          "segundo intento"}
CODICE = {"it": r"Codice di riferimento: [0-9A-F]{8}", "en": r"Reference code: [0-9A-F]{8}",
          "es": r"Código de referencia: [0-9A-F]{8}"}


def _strumento(nome, inp):
    return [{"tipo": "tool_inizio", "name": nome},
            {"tipo": "tool_use", "id": "tu1", "name": nome, "input": inp},
            {"tipo": "stop", "stop_reason": "tool_use"}]


CALCOLA = _strumento("calcola", {"calcolo": "idratazione_pane", "parametri": {"farina_g": 1000}})
MENU = _strumento("componi_menu", {"titolo": "Carta di prova", "voci": [{"nome": "Piatto di prova", "prezzo": "9"}]})


# ═════════════════════════ 1a. la funzione unica, senza rotte ═════════════════════════

def _apri(giri):
    """apri_giro finto: a ogni chiamata il giro successivo (l'ultimo si ripete)."""
    n = []

    def apri():
        n.append(1)
        return iter(giri[min(len(n), len(giri)) - 1])
    return apri, n


@pytest.mark.parametrize("giro", [VUOTA, RIFIUTO, MARCATORI, SENZA_TESTO], ids=["vuota", "rifiuto", "marcatori", "nulla"])
def test_giro_mai_vuoto_due_giri_senza_contenuto(giro):
    apri, n = _apri([giro])
    stato = {}
    ev = list(GW.giro_mai_vuoto(apri, stato))
    # revisione #877 (P2-4): fra i due tentativi un evento «riprova» (la pagina lo riceve come stato)
    assert ev == [{"tipo": "riprova", "tentativo": 2}] and len(n) == 2
    assert stato["vuoto"] is True and stato["tentativi"] == 2 and not stato["interrotto"]
    assert len(stato["stop_reasons"]) == 2


def test_giro_mai_vuoto_secondo_tentativo_vero():
    apri, n = _apri([VUOTA, GIRO_VERO])
    stato = {}
    ev = list(GW.giro_mai_vuoto(apri, stato))
    assert "".join(e["delta"] for e in ev if e["tipo"] == "testo") == VERA
    assert len(n) == 2 and stato["vuoto"] is False and stato["stop_reasons"] == ["end_turn", "end_turn"]


def test_giro_mai_vuoto_con_strumento_non_si_ripete():
    apri, n = _apri([CALCOLA])
    stato = {}
    ev = list(GW.giro_mai_vuoto(apri, stato))
    assert [e["tipo"] for e in ev] == ["tool_inizio", "tool_use"]
    assert len(n) == 1 and stato["tool"] is True and stato["vuoto"] is False


def test_giro_mai_vuoto_rifiuto_dopo_il_testo_e_interrotto():
    apri, n = _apri([[{"tipo": "testo", "delta": VERA}, {"tipo": "stop", "stop_reason": "refusal"}]])
    stato = {}
    list(GW.giro_mai_vuoto(apri, stato))
    assert stato["interrotto"] is True and stato["vuoto"] is False and len(n) == 1


# ═════════════════════════ 4. file di «=» spurie ═════════════════════════

@pytest.mark.parametrize("testo, atteso", [
    ("il calore continua ad======= arrivare al centro", "il calore continua ad arrivare al centro"),
    ("parola=====\naltra", "parola\naltra"),
])
def test_uguali_spuri_tolti(testo, atteso):
    assert GW.togli_marcatori(testo) == atteso


@pytest.mark.parametrize("testo", [
    "Titolo\n=====\ntesto", "a = b", "x == y", "| a | b |\n|---|---|\n| 1 | 2 |", "==== riga di separazione",
    "valore 5 ===== altro", "2 + 2 = 4",
])
def test_uguali_che_restano(testo):
    assert GW.togli_marcatori(testo) == testo


def test_uguali_spuri_spezzati_fra_due_pezzi_dello_stream():
    lungo = "Frase lunga di apertura con abbastanza lettere da superare la soglia, poi il calore continua ad"
    giro = [{"tipo": "testo", "delta": lungo + "==="}, {"tipo": "testo", "delta": "==== arrivare."}, FINE]
    stato = {}
    out = "".join(e["delta"] for e in GW.giro_trattenuto(iter(giro), stato) if e["tipo"] == "testo")
    assert out == lungo + " arrivare."


def test_uguali_in_coda_al_giro_restano_se_non_attaccati():
    lungo = "Frase lunga di apertura con abbastanza lettere da superare la soglia dello streaming. "
    giro = [{"tipo": "testo", "delta": lungo + "a = "}, {"tipo": "testo", "delta": "="}, FINE]
    out = "".join(e["delta"] for e in GW.giro_trattenuto(iter(giro), {}) if e["tipo"] == "testo")
    assert out == lungo + "a = ="


# ═════════════════════════ 1b. rotte: /chiedi/stream e /chiedi ═════════════════════════

@pytest.fixture(scope="module")
def amb(pg_q):  # noqa: F811
    from quaderno_account_ambiente import nuovo_db
    from test_chiedi_token import prepara
    nuova, dsn = nuovo_db(pg_q)
    with pytest.MonkeyPatch.context() as mp:
        app, reg, tok = prepara(mp, nuova, dsn, "http://127.0.0.1")
        yield {"c": app.test_client(), "reg": reg, "tok": tok, "nuova": nuova}


@pytest.fixture
def a(amb, monkeypatch):
    from test_chiedi_token import azzera
    azzera(amb["nuova"], amb["reg"])
    monkeypatch.setattr("motore.esegui", lambda calcolo, parametri: {"ok": True, "idratazione_pct": 70})
    return amb


def _righe(a):
    c = a["nuova"]()
    cur = c.cursor()
    cur.execute("SELECT COUNT(*) FROM trial_chat")
    n = cur.fetchone()[0]
    c.close()
    return n


def _copione_stream(monkeypatch, giri):
    chiamate = []

    def stream(model, messages, **k):
        chiamate.append({"tools": bool(k.get("tools")), "max_tokens": k.get("max_tokens"), "model": model,
                         "messages": messages})
        g = giri[min(len(chiamate), len(giri)) - 1]
        if isinstance(g, Exception):
            raise g
        if k.get("riporta_modello"):
            yield {"tipo": "modello", "model": model}
        for ev in giri[min(len(chiamate), len(giri)) - 1]:
            yield ev
    monkeypatch.setattr(GW, "_anthropic_stream", stream)
    return chiamate


def _stream(a, lang="it", intestazioni=None, query=""):
    from test_chiedi_token import _h
    h = _h(DEV)
    h.update(intestazioni or {})
    r = a["c"].post(f"/chiedi/stream?lang={lang}{query}", headers=h, data=json.dumps({"domanda": DOMANDA}))
    return [json.loads(x[5:].strip()) for x in r.get_data(as_text=True).split("\n") if x.startswith("data:")]


def _testo(ev):
    return "".join(e.get("delta", "") for e in ev if e.get("tipo") == "token")


def test_stream_continuazione_vuota_poi_vera_secondo_tentativo(a, monkeypatch):
    chiamate = _copione_stream(monkeypatch, [CALCOLA, VUOTA, GIRO_VERO])
    ev = _stream(a)
    assert [e["widget"] for e in ev if e.get("tipo") == "widget"][:1] == ["calcolatore"]
    assert _testo(ev) == VERA and ev[-1]["tipo"] == "done"
    assert not [e for e in ev if e.get("tipo") == "error"]
    assert len(chiamate) == 3 and chiamate[1]["tools"] is False and chiamate[2]["max_tokens"] == 1400
    assert _righe(a) == 1                         # risposta vera: la domanda conta


@pytest.mark.parametrize("giro", [VUOTA, RIFIUTO, MARCATORI], ids=["vuota", "rifiuto", "marcatori"])
@pytest.mark.parametrize("lang", LINGUE)
def test_stream_calcola_continuazione_due_volte_vuota_errore_onesto(a, monkeypatch, giro, lang):
    chiamate = _copione_stream(monkeypatch, [CALCOLA, giro])
    ev = _stream(a, lang)
    assert [e for e in ev if e.get("tipo") == "widget" and e.get("widget") == "calcolatore"]  # resta visibile
    assert _testo(ev) == "" and not [e for e in ev if e.get("tipo") == "done"]
    err = [e for e in ev if e.get("tipo") == "error"]
    assert len(err) == 1 and err[0]["codice"] == "risposta_vuota" and ev[-1] is err[0]
    assert MSG_DOPO_STRUMENTO[lang] in err[0]["messaggio"] and re.search(CODICE[lang], err[0]["messaggio"])
    assert err[0]["rif"] in err[0]["messaggio"] and err[0]["quota_rimborsata"] is True
    assert "<reasoning>" not in json.dumps(ev, ensure_ascii=False)
    # revisione #877 (titolare 29/12): primo giro + catena di tre (continuazione, istruzione, altro modello)
    assert len(chiamate) == 4
    assert _righe(a) == 0                         # quota rimborsata


def test_stream_componi_menu_continuazione_vuota_nota_del_risultato(a, monkeypatch):
    """Revisione #877 (P2-2, proposta in attesa del sì del titolare): l'anteprima è la risposta e resta valida;
    dopo tutta la catena senza testo arriva la riga onesta, nessun errore, nessun rimborso (conta una volta)."""
    chiamate = _copione_stream(monkeypatch, [MENU, SENZA_TESTO])
    ev = _stream(a)
    assert [e for e in ev if e.get("tipo") == "widget" and e.get("widget") == "menu_anteprima"]
    assert not [e for e in ev if e.get("tipo") in ("error", "avviso")]
    nota = [e for e in ev if e.get("tipo") == "nota_risultato"]
    assert len(nota) == 1 and ev[-1] is nota[0] and nota[0]["codice"] == "spiegazione_mancante"
    assert nota[0]["messaggio"] == "La spiegazione non è arrivata: il menu qui sopra è valido."
    assert nota[0]["quota_rimborsata"] is False
    assert len(chiamate) == 4 and chiamate[1]["max_tokens"] == 400 and _righe(a) == 1


def test_stream_testo_prima_dello_strumento_poi_continuazione_vuota_avviso(a, monkeypatch):
    """Il primo giro fa scorrere del testo e poi chiama lo strumento; la continuazione resta vuota: il testo
    a metà resta, ma l'evento finale è un «avviso» col codice (la pagina lo mostra e non salva il testo)."""
    primo = [{"tipo": "testo", "delta": VERA}] + CALCOLA
    chiamate = _copione_stream(monkeypatch, [primo, VUOTA])
    ev = _stream(a)
    assert _testo(ev) == VERA
    av = [e for e in ev if e.get("tipo") == "avviso"]
    assert len(av) == 1 and av[0]["codice"] == "risposta_vuota" and ev[-1] is av[0]
    assert MSG_DOPO_STRUMENTO["it"] in av[0]["messaggio"] and av[0]["quota_rimborsata"] is True
    assert not [e for e in ev if e.get("tipo") in ("error", "done")]
    assert len(chiamate) == 4 and _righe(a) == 0


def test_stream_continuazione_interrotta_da_un_rifiuto_avviso(a, monkeypatch):
    chiamate = _copione_stream(monkeypatch, [CALCOLA, [{"tipo": "testo", "delta": VERA},
                                                       {"tipo": "stop", "stop_reason": "refusal"}]])
    ev = _stream(a)
    assert _testo(ev) == VERA
    av = [e for e in ev if e.get("tipo") == "avviso"]
    assert len(av) == 1 and av[0]["codice"] == "risposta_interrotta" and ev[-1] is av[0]
    assert len(chiamate) == 2


def test_stream_primo_giro_vuoto_resta_coperto(a, monkeypatch):
    """La #875 resta: primo giro senza contenuto e senza strumenti → secondo tentativo → errore generico."""
    chiamate = _copione_stream(monkeypatch, [VUOTA])
    ev = _stream(a)
    err = [e for e in ev if e.get("tipo") == "error"]
    assert len(err) == 1 and err[0]["codice"] == "risposta_vuota"
    assert "Non è arrivata una risposta utilizzabile" in err[0]["messaggio"]
    assert MSG_DOPO_STRUMENTO["it"] not in err[0]["messaggio"]
    assert len(chiamate) == 2 and _righe(a) == 0


def test_stream_collaudo_registra_gli_stop_reason_della_continuazione(a, monkeypatch):
    monkeypatch.setenv("ADMIN_SECRET", "segreto-finto-per-il-test-9876543210")
    chiamate = _copione_stream(monkeypatch, [CALCOLA, RIFIUTO])
    ev = _stream(a, intestazioni={"X-Admin-Secret": "segreto-finto-per-il-test-9876543210"}, query="&collaudo=sonnet")
    fine = [e for e in ev if e.get("tipo") == "collaudo_fine"]
    assert fine and fine[0]["esito_server"] == "risposta_vuota" and fine[0]["chiamate"] == 4
    assert fine[0]["stop_reasons"] == {"primo": ["tool_use"], "continuazione": ["refusal"] * 3}
    assert fine[0]["passi_continuazione"] == list(GW.PASSI_CONTINUAZIONE)
    assert fine[0]["modelli_effettivi"] == [GW._MODEL_SONNET] * 3 + [GW._MODEL_HAIKU]
    assert [e["codice"] for e in ev if e.get("tipo") == "error"] == ["risposta_vuota"]
    assert len(chiamate) == 4


def test_stream_collaudo_ok_registra_gli_stop_reason(a, monkeypatch):
    monkeypatch.setenv("ADMIN_SECRET", "segreto-finto-per-il-test-9876543210")
    _copione_stream(monkeypatch, [CALCOLA, VUOTA, GIRO_VERO])
    ev = _stream(a, intestazioni={"X-Admin-Secret": "segreto-finto-per-il-test-9876543210"}, query="&collaudo=haiku")
    fine = [e for e in ev if e.get("tipo") == "collaudo_fine"]
    assert fine[0]["esito_server"] == "ok"
    assert fine[0]["stop_reasons"] == {"primo": ["tool_use"], "continuazione": ["end_turn", "end_turn"]}


def _orchestratore(monkeypatch):
    """Orchestratore acceso solo per il device del test, intento «scienza», contesto finto (niente grafo)."""
    import adattatori
    import classificatore
    monkeypatch.setenv("MATTER_ORCHESTRATORE_PAGINA_DEVICE", DEV)
    monkeypatch.setattr(classificatore, "classifica", lambda *x, **k: {"intenti": [{"tipo": "scienza"}]})
    monkeypatch.setattr("db.carica_grafo", lambda: None)
    monkeypatch.setattr(adattatori, "assembla_contesto_scienza", lambda *x, **k: {
        "prompt": "REGOLE\n\nCONTESTO DAL GRAFO:\nctx", "fen_ids": [], "stato_grounding": "assente"})


def test_orchestratore_continuazione_vuota_errore_e_rimborso(a, monkeypatch):
    """Percorso dell'orchestratore della pagina (oggi spento, attivabile per un device di prova): stessa
    funzione unica in adattatori.flusso_scienza; il widget non è una risposta, quindi la quota si rimborsa."""
    _orchestratore(monkeypatch)
    chiamate = _copione_stream(monkeypatch, [CALCOLA, VUOTA])
    ev = _stream(a)
    assert [e for e in ev if e.get("tipo") == "widget" and e.get("widget") == "calcolatore"]
    err = [e for e in ev if e.get("tipo") == "error"]
    assert len(err) == 1 and err[0]["codice"] == "risposta_vuota" and MSG_DOPO_STRUMENTO["it"] in err[0]["messaggio"]
    assert not [e for e in ev if e.get("tipo") in ("token", "done")]
    assert len(chiamate) == 4 and _righe(a) == 0


def test_orchestratore_primo_giro_vuoto_errore(a, monkeypatch):
    _orchestratore(monkeypatch)
    chiamate = _copione_stream(monkeypatch, [RIFIUTO])
    ev = _stream(a)
    assert [e["codice"] for e in ev if e.get("tipo") == "error"] == ["risposta_vuota"]
    assert len(chiamate) == 2 and _righe(a) == 0


DOMANDA_CON_NUMERI = "Domanda sintetica: impasto con 500 g di farina e 350 g di acqua, che percentuale è?"
TOOL_USE_CALL = {"content": [{"type": "tool_use", "id": "t1", "name": "calcola",
                              "input": {"calcolo": "idratazione_pane", "parametri": {}}}], "stop_reason": "tool_use"}


def _call(t, stop="end_turn"):
    return {"content": [{"type": "text", "text": t}], "stop_reason": stop}


def _copione_call(monkeypatch, risposte):
    chiamate = []

    def call(model, messages, **k):
        chiamate.append(bool(k.get("tools")))
        return risposte[min(len(chiamate), len(risposte)) - 1], {}
    monkeypatch.setattr(GW, "_anthropic_call", call)
    return chiamate


def _chiedi(a, lang="it"):
    from test_chiedi_token import _h
    r = a["c"].post("/chiedi", headers=_h(DEV), data=json.dumps({"domanda": DOMANDA_CON_NUMERI, "lang": lang}))
    return r.status_code, r.get_json()


def test_chiedi_continuazione_vuota_poi_vera(a, monkeypatch):
    chiamate = _copione_call(monkeypatch, [TOOL_USE_CALL, _call(""), _call(VERA)])
    st, d = _chiedi(a)
    assert st == 200 and d["risposta"] == VERA
    assert chiamate == [True, False, False] and _righe(a) == 1


@pytest.mark.parametrize("vuota", [_call(""), _call("<reasoning>", "refusal")], ids=["vuota", "rifiuto"])
def test_chiedi_continuazione_due_volte_vuota_errore_onesto_senza_altre_chiamate(a, monkeypatch, vuota):
    chiamate = _copione_call(monkeypatch, [TOOL_USE_CALL, vuota])
    st, d = _chiedi(a)
    assert st == 503 and d["codice"] == "risposta_vuota" and "risposta" not in d
    assert re.search(CODICE["it"], d["messaggio"]) and d["quota_rimborsata"] is True
    assert chiamate == [True, False, False, False]   # la catena del gateway, niente altre chiamate da /chiedi
    assert _righe(a) == 0


# ═════════════════════════ 1c. collaudo esteso: stesso comportamento ═════════════════════════

class _Chiama:
    def __init__(self, risposte):
        self.risposte, self.n = risposte, 0

    def __call__(self, modello, messages, max_tokens, system=None, tools=None):
        self.n += 1
        r = dict(self.risposte[min(self.n, len(self.risposte)) - 1])
        r.setdefault("model", "modello-finto")
        return r


def _esegui(monkeypatch, risposte):
    monkeypatch.setattr(C, "prepara", lambda db, q, variante, estrai: {
        "sistema": "ISTRUZIONI", "messaggio": "CONTESTO DAL GRAFO:\nctx", "grounding": [], "fenomeni_grafo": [],
        "termini_estratti": []})
    monkeypatch.setattr("motore.esegui", lambda calcolo, parametri: {"ok": True})
    chiama = _Chiama(risposte)
    rec = C.esegui_domanda(None, {"id": "X1", "q": DOMANDA}, "sonnet", "attuale", chiama=chiama)
    return rec, chiama


def test_collaudo_continuazione_due_volte_vuota(monkeypatch):
    rec, chiama = _esegui(monkeypatch, [TOOL_USE_CALL, _call("", "end_turn")])
    assert rec["esito"] == "risposta_vuota" and rec["risposta"] == "" and chiama.n == 4
    assert rec["stop_reasons"] == {"primo": ["tool_use"], "continuazione": ["end_turn"] * 3}
    assert rec["passi_continuazione"] == list(GW.PASSI_CONTINUAZIONE)
    assert rec["strumenti"][0]["nome"] == "calcola" and rec["strumenti"][0]["eseguito"] is True


def test_collaudo_continuazione_vuota_poi_vera(monkeypatch):
    rec, chiama = _esegui(monkeypatch, [TOOL_USE_CALL, _call("<reasoning>", "refusal"), _call(VERA)])
    assert rec["esito"] == "ok" and rec["risposta"] == VERA and chiama.n == 3
    assert rec["stop_reasons"]["continuazione"] == ["refusal", "end_turn"]


def test_collaudo_primo_giro_vuoto_poi_vero(monkeypatch):
    rec, chiama = _esegui(monkeypatch, [_call("<reasoning></reasoning>"), _call("<reasoning>" + VERA)])
    # PR chat-seguito-877 (P2-2 della verifica finale #877): il secondo tentativo del primo giro è l'altro modello
    # (ripiego del prodotto): registrato a parte, l'esito è del modello in prova (prima «ok»)
    # revisione interna #879 (P2-1, cambiato di proposito): risposta del ripiego = esito «ripiego»
    assert rec["esito"] == "ripiego" and rec["ripiego_prodotto"]["risposta"] == VERA and chiama.n == 2
    assert rec["stop_reasons"] == {"primo": ["end_turn", "end_turn"], "continuazione": []}


def test_collaudo_primo_giro_due_volte_rifiuto(monkeypatch):
    rec, chiama = _esegui(monkeypatch, [_call("Testo con rifiuto", "refusal")])
    assert rec["esito"] == "risposta_vuota" and chiama.n == 2


# ═════════════════════════ 2. tempo × temperatura su alimento a rischio ═════════════════════════

@pytest.mark.parametrize("testo", [
    "pollo 63°C×4h", "manzo 57°C×2h", "pesce 52-55°C×30min", "uovo 63°C x 45 min", "tacchino 64 °C per 2 h",
    "chicken 63 °C for 4 h", "pollo a 63 °C durante 4 horas", "63 °C × 4 h per il pollo", "salmone 50°C 20 min",
])
def test_coppia_tempo_temperatura_su_alimento_a_rischio_e_di_sicurezza(testo):
    assert ai.frase_di_sicurezza(testo), testo


@pytest.mark.parametrize("testo", [
    "pollo 74°C", "uova 71°C", "maiale 63°C con riposo 3 min", "pane 220°C per 30 min", "sciroppo 60°C 10 min",
    "petto pollo 62-65 gradi C", "Carne a bassa temperatura", "riposo della carne 5 min",
])
def test_senza_coppia_o_senza_alimento_a_rischio_resta_come_prima(testo):
    assert not ai.frase_di_sicurezza(testo), testo


def _ctx_sottovuoto(verso="Prodotto sintetico", target="pollo 61°C×3h · manzo 55°C×1h"):
    return {"fenomeni": [{"name": "Fenomeno sintetico", "domain": "cucina", "data": {},
                          "collegamenti": [{"verso": verso, "dominio": "cucina", "relazione": "si_manifesta_in",
                                            "id": "p1", "tipo": "Prodotto", "data": {"target": target}}]}],
            "errori": [], "prodotti_fisici": []}


@pytest.mark.parametrize("lang", LINGUE)
def test_bersaglio_tempo_temperatura_nel_blocco_di_sicurezza(lang):
    p = ai.costruisci_prompt("Domanda sintetica sul bagno?", _ctx_sottovuoto(), lang=lang).split(SEP, 1)[1]
    i = p.index(ai.TITOLO_SICUREZZA.strip("\n"))
    assert p.index("pollo 61°C×3h") > i and p.index("manzo 55°C×1h") > i
    assert "  - Prodotto sintetico [cucina]: pollo" not in p


def test_nome_alimento_e_bersaglio_tempo_temperatura_nel_blocco():
    ctx = _ctx_sottovuoto(verso="Uova di prova", target="62°C × 40 min")
    p = ai.costruisci_prompt("Domanda sintetica?", ctx, lang="it").split(SEP, 1)[1]
    assert p.index("62°C × 40 min") > p.index(ai.TITOLO_SICUREZZA.strip("\n"))


def test_grounding_di_sicurezza_sotto_la_sua_intestazione():
    ori, sic = "VOCE ORIENTATIVA: zucchero 60-65%.", "VOCE DI PROVA: pollo 61°C×3h in sottovuoto."
    t = RC.blocco_grounding([ori, sic])
    assert t.index(RC.INTESTAZIONE_GROUNDING) < t.index(ori) < t.index(RC.INTESTAZIONE_GROUNDING_SICUREZZA) < t.index(sic)
    # senza voci di sicurezza il testo è quello di prima, byte per byte
    assert RC.blocco_grounding([ori]) == "\n\n" + RC.INTESTAZIONE_GROUNDING + "\n- " + ori + "\n"
    assert RC.blocco_grounding([]) == ""
    assert "riferimento di sicurezza non verificato — vale il piano HACCP del locale" in RC.INTESTAZIONE_GROUNDING_SICUREZZA
    assert "colore della carne non è un indicatore di sicurezza" in RC.INTESTAZIONE_GROUNDING_SICUREZZA


def test_voce_sottovuoto_carne_del_grounding_non_e_piu_orientativa():
    from grounding_bar_bakery import grounding_per_richiesta
    voci = grounding_per_richiesta("Quanto tengo la carne sottovuoto nel bagno termostatato?", "")
    assert any(v.startswith("SOTTOVUOTO CARNE") for v in voci)
    t = RC.blocco_grounding(voci)
    assert RC.INTESTAZIONE_GROUNDING_SICUREZZA in t
    assert t.index("SOTTOVUOTO CARNE") > t.index(RC.INTESTAZIONE_GROUNDING_SICUREZZA)


REGOLA_15 = {
    "it": ("15. TEMPO E TEMPERATURA SU UN ALIMENTO A RISCHIO", "riferimento di sicurezza non verificato — vale il piano HACCP del locale",
           "mai come valore di qualità", "stasera lavora", "non è un indicatore di sicurezza", "piano HACCP"),
    "en": ("15. TIME AND TEMPERATURE ON A HIGH-RISK FOOD", "safety reference, not verified — the venue's HACCP plan applies",
           "never as a quality", "tonight work at", "is not a safety indicator", "HACCP plan"),
    "es": ("15. TIEMPO Y TEMPERATURA EN UN ALIMENTO DE RIESGO", "referencia de seguridad no verificada — vale el plan HACCP del local",
           "nunca como valor de calidad", "esta noche trabaja", "no es un indicador de seguridad", "plan HACCP"),
}
REGOLA_MATTER = {
    "it": ("nei riferimenti di Matter", "«la tua formula»", "«il tuo riferimento»", "«il tuo materiale»", "Quaderno"),
    "en": ("in Matter's references", "«your formula»", "«your reference»", "«your material»", "Notebook"),
    "es": ("en las referencias de Matter", "«tu fórmula»", "«tu referencia»", "«tu material»", "Cuaderno"),
}


def _istruzioni(lang):
    return ai.costruisci_prompt("domanda di prova", {"fenomeni": []}, lang=lang).split(SEP, 1)[0]


@pytest.mark.parametrize("lang", LINGUE)
def test_regola_15_e_riga_matter_in_tre_lingue(lang):
    righe = _istruzioni(lang).split("\n")
    r15 = [r for r in righe if r.startswith(REGOLA_15[lang][0])]
    assert len(r15) == 1 and all(e in r15[0] for e in REGOLA_15[lang]), lang
    rm = [r for r in righe if REGOLA_MATTER[lang][0] in r]
    assert len(rm) == 1 and all(e in rm[0] for e in REGOLA_MATTER[lang]), lang
    assert REGOLA_15[lang][0] in "\n".join(ai.PARITA_REGOLE["regole_scientifiche"][lang])
    assert ai.PARITA_REGOLE["dati_di_matter"][lang][0] == rm[0]


def test_la_riga_di_786_resta_identica_per_il_collaudo():
    """La riga «nei riferimenti di Matter» è nuova e separata: la riga di #786 e le sostituzioni restano."""
    p = ai.costruisci_prompt(C.DOMANDA_IMPRONTA, {"fenomeni": []}, lang="it")
    assert C._gia_applicata(p) and C.candidata_gia_in_uso()


# ═════════════════════════ 1d. la pagina: errore dopo un widget ═════════════════════════

def test_pagina_mostra_l_errore_anche_dopo_un_file_o_un_anteprima():
    from pathlib import Path
    t = (Path(__file__).resolve().parent.parent / "templates" / "chat-nuovo.html").read_text(encoding="utf-8")
    assert "if(!acc && erroreMsg){" in t and "if(!acc && !fileFatto && erroreMsg){" not in t
