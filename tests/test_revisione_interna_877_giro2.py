"""Revisione interna #877 (chat-mai-vuote), SECONDO E ULTIMO giro di correzione, per CLASSE.

1. Decisione del titolare (29/12 14:40) «togli GPT da tutto ciò che parla all'utente»: ordine UNICO della chat —
   modello del piano (Pro → Sonnet, altrimenti Haiku) → l'altro modello Anthropic collaudato → errore onesto con
   rimborso + avviso al titolare. Vale per lo stream (primo giro compreso), /chiedi, /nodo, multimodale, foto,
   orchestratore e assistente generale; route_fast/route_quality/route_free: Haiku ↔ Sonnet, mai GPT; niente
   «domanda semplice → GPT prima». (Il test-guardia sul codice è tests/test_nessun_gpt_per_l_utente.py.)
4. P2 della verifica di chiusura: caso peggiore dichiarato (5 chiamate), limite dei 100 s anche in route_chat e
   nel collaudo esteso, catena del collaudo che non si ferma all'eccezione, orchestratore che dichiara il
   passaggio all'altro modello, falsi positivi e negativi della regola tempo × temperatura, filtro «=».
5. Collaudo comparativo (solo strumento admin): «opus» e «fable», stessa catena, prezzi nel registro costi.

Frasi e domande sintetiche, scritte apposta, diverse da ogni domanda di collaudo. AI SIMULATA, nessuna rete.
Le prove sulle rotte usano il Postgres usa-e-getta dei test della chat; senza PostgreSQL vengono saltate."""
import json
import re
import urllib.error
from pathlib import Path

import pytest

import ai
import ai_gateway as GW
import collaudo_esteso as C

from quaderno_account_ambiente import pg_q  # noqa: F401
from test_chat_mai_vuote import (  # noqa: F401
    CALCOLA, CODICE, FINE, GIRO_VERO, RIFIUTO, TOOL_USE_CALL, VERA, VUOTA, _call, _chiedi, _copione_stream,
    _orchestratore, _righe, _stream, _testo, a, amb)

RADICE = Path(__file__).resolve().parent.parent
RETE = urllib.error.URLError("rete finta giù")
ERRORE_5XX = ValueError("Anthropic API 529: sovraccarico finto")
H, S = GW._MODEL_HAIKU, GW._MODEL_SONNET
PROMPT = "REGOLE\n\nCONTESTO DAL GRAFO:\nctx\n\nDOMANDA: 500 g e 350 g?"


@pytest.fixture
def gpt(monkeypatch):
    """GPT-4o-mini, Mistral e Gemini pronti a rispondere: registrano ogni chiamata (deve restare vuoto)."""
    chiamate = []

    def finto(nome):
        def f(prompt, *x, **k):
            chiamate.append(nome)
            return ("RISPOSTA DI " + nome) if nome == "gpt" else ("RISPOSTA DI " + nome, 0)
        return f
    monkeypatch.setattr(GW, "_gpt_chat", finto("gpt"))
    monkeypatch.setattr(GW, "_mistral_call", finto("mistral"))
    monkeypatch.setattr(GW, "_gemini_call", finto("gemini"))
    return chiamate


@pytest.fixture
def avvisi(monkeypatch):
    """Le righe che l'avviso al titolare scrive in ai_usage_log (route «avviso:<codice>»)."""
    righe = []
    vero = GW._log_db

    def log_db(provider, model, route, *x):
        if str(route).startswith(GW.ROUTE_AVVISO):
            righe.append(route[len(GW.ROUTE_AVVISO):])
        else:
            vero(provider, model, route, *x)
    monkeypatch.setattr(GW, "_log_db", log_db)
    return righe


def _claude(monkeypatch, risposte):
    """_anthropic_call finto: una risposta (o un'eccezione) per chiamata; registra i modelli."""
    chiamate = []

    def call(model, messages, **k):
        chiamate.append(model)
        r = risposte[min(len(chiamate), len(risposte)) - 1]
        if isinstance(r, Exception):
            raise r
        return r, {}
    monkeypatch.setattr(GW, "_anthropic_call", call)
    return chiamate


# ═══════════════════ 1. ordine unico della chat, mai GPT: gateway non stream (route_chat) ═══════════════════

@pytest.mark.parametrize("errore", [RETE, TimeoutError("timeout finto"), ERRORE_5XX], ids=["rete", "timeout", "5xx"])
def test_route_chat_errore_del_modello_del_piano_risponde_l_altro_modello(monkeypatch, gpt, errore):
    claude = _claude(monkeypatch, [errore, _call(VERA)])
    esito = {}
    assert GW.route_chat(PROMPT, modello=H, esito=esito) == VERA
    assert gpt == [] and claude == [H, S] and esito["modelli_effettivi"] == [H, S]


def test_route_chat_tutti_e_due_giu_none_ai_non_disponibile_e_avviso(monkeypatch, gpt, avvisi):
    claude = _claude(monkeypatch, [RETE, ERRORE_5XX])
    esito = {}
    assert GW.route_chat(PROMPT, modello=S, esito=esito) is None
    assert gpt == [] and claude == [S, H]
    assert esito["ai_non_disponibile"] is True and "senza_contenuto" not in esito
    assert avvisi == [GW.AVVISO_MODELLI_NON_RAGGIUNGIBILI]


def test_route_chat_risposta_vuota_poi_altro_modello_poi_avviso(monkeypatch, gpt, avvisi):
    claude = _claude(monkeypatch, [_call("<reasoning>", "refusal"), _call("")])
    esito = {}
    assert GW.route_chat(PROMPT, modello=H, esito=esito) is None
    assert gpt == [] and claude == [H, S] and esito["senza_contenuto"] is True
    assert avvisi == [GW.AVVISO_SENZA_RISPOSTA]


def test_route_chat_domanda_semplice_niente_gpt_prima(monkeypatch, gpt):
    """Prima: una domanda senza unità di misura andava PRIMA a GPT-4o-mini (ai_gateway.py ~840)."""
    claude = _claude(monkeypatch, [_call(VERA)])
    assert GW.route_chat("chi ha inventato lo spritz?", modello=H) == VERA
    assert gpt == [] and claude == [H]


def test_route_chat_strumento_che_solleva_niente_gpt(monkeypatch, gpt, avvisi):
    """Prima: Motore.esegui che solleva = eccezione = GPT (verifica, ai_gateway.py:874 vs 895)."""
    def rotto(*x, **k):
        raise RuntimeError("motore finto rotto")
    monkeypatch.setattr("motore.esegui", rotto)
    claude = _claude(monkeypatch, [TOOL_USE_CALL])
    esito = {}
    assert GW.route_chat(PROMPT, modello=H, esito=esito) is None
    assert gpt == [] and claude == [H] and esito["senza_contenuto"] is True and avvisi


def test_route_chat_continuazione_parte_dal_modello_che_ha_chiesto_lo_strumento(monkeypatch, gpt):
    monkeypatch.setattr("motore.esegui", lambda *x, **k: {"ok": True})
    claude = _claude(monkeypatch, [RETE, TOOL_USE_CALL, _call(""), _call(""), _call(VERA)])
    esito = {}
    assert GW.route_chat(PROMPT, modello=H, esito=esito) == VERA
    assert gpt == [] and claude == [H, S, S, S, H] and esito["modelli_effettivi"] == claude


def test_route_chat_caso_peggiore_cinque_chiamate_dichiarate(monkeypatch, gpt):
    """P2-1 della verifica: il caso peggiore è 5 chiamate, non 4 (primo giro 2 + continuazione 3): dichiarato."""
    monkeypatch.setattr("motore.esegui", lambda *x, **k: {"ok": True})
    claude = _claude(monkeypatch, [_call(""), TOOL_USE_CALL, _call(""), RETE, _call("")])
    assert GW.route_chat(PROMPT, modello=H) is None
    assert GW.CHIAMATE_MASSIME_PER_DOMANDA == 5 == len(claude) and gpt == []


def test_route_chat_limite_dei_100_secondi_nella_continuazione(monkeypatch, gpt):
    """Mutante V3 della verifica: il limite dei 100 s di route_chat spento sopravviveva. Orologio finto: dopo il
    primo tentativo della continuazione sono passati 100 s → nessun tentativo nuovo."""
    monkeypatch.setattr("motore.esegui", lambda *x, **k: {"ok": True})
    # revisione interna #879 (P2-5, cambiato di proposito): sotto i 150 s la continuazione ha una riprova garantita;
    # il limite si prova al tetto TETTO_RIPROVA_CONTINUAZIONE
    tempi = iter([0.0, GW.TETTO_RIPROVA_CONTINUAZIONE] + [500.0] * 10)
    monkeypatch.setattr(GW, "_orologio", lambda: next(tempi))
    claude = _claude(monkeypatch, [TOOL_USE_CALL, _call(""), _call(VERA)])
    esito = {}
    assert GW.route_chat(PROMPT, modello=H, esito=esito) is None
    assert claude == [H, H] and esito["senza_contenuto"] is True


def test_route_chat_sotto_i_100_secondi_la_catena_continua(monkeypatch, gpt):
    monkeypatch.setattr("motore.esegui", lambda *x, **k: {"ok": True})
    tempi = iter([0.0, GW.TEMPO_MASSIMO_NUOVO_TENTATIVO - 1, GW.TEMPO_MASSIMO_NUOVO_TENTATIVO - 0.5])
    monkeypatch.setattr(GW, "_orologio", lambda: next(tempi))
    claude = _claude(monkeypatch, [TOOL_USE_CALL, _call(""), _call(""), _call(VERA)])
    assert GW.route_chat(PROMPT, modello=H) == VERA and claude == [H, H, H, S]


# ═══════════════════ 1. route_fast / route_quality / route_free: Haiku ↔ Sonnet, mai GPT ═══════════════════

@pytest.mark.parametrize("route, ordine", [("route_fast", [H, S]), ("route_quality", [S, H]),
                                           ("route_free", [H, S])])
def test_route_dei_testi_solo_anthropic(monkeypatch, gpt, route, ordine):
    claude = _claude(monkeypatch, [RETE, _call("Testo tradotto.")])
    assert getattr(GW, route)("Traduci: farina") == "Testo tradotto." and claude == ordine and gpt == []


@pytest.mark.parametrize("route", ["route_fast", "route_quality", "route_free", "compat_mistral_raw"])
def test_route_dei_testi_tutti_giu_none_come_oggi(monkeypatch, gpt, route):
    claude = _claude(monkeypatch, [RETE])
    assert getattr(GW, route)("Traduci: farina") is None and len(claude) == 2 and gpt == []


def test_traduzione_dal_vivo_mai_gpt(monkeypatch, gpt):
    import traduzioni
    claude = _claude(monkeypatch, [RETE, _call("Flour")])
    monkeypatch.setattr(traduzioni, "_ensure_cache", lambda cur: None, raising=False)
    out = GW.route_fast("Translate to en: farina", max_tokens=300)
    assert out == "Flour" and gpt == [] and claude == [H, S]


# ═══════════════════ 1. stream (/chiedi/stream), primo giro compreso ═══════════════════

@pytest.mark.parametrize("errore", [RETE, ERRORE_5XX], ids=["rete", "5xx"])
def test_stream_primo_giro_errore_risponde_l_altro_modello(a, monkeypatch, gpt, errore):
    chiamate = _copione_stream(monkeypatch, [errore, GIRO_VERO])
    ev = _stream(a)
    assert _testo(ev) == VERA and [c["model"] for c in chiamate] == [H, S] and gpt == []
    meta = [e for e in ev if e.get("tipo") == "meta" and e.get("modello_di_riserva")]
    assert meta and meta[0]["modello_di_riserva"] == S and meta[0]["passi_primo_giro"] == ["primo", "altro_modello"]
    assert not [e for e in ev if e.get("tipo") == "error"]


def test_stream_primo_giro_vuoto_va_all_altro_modello(a, monkeypatch, gpt):
    chiamate = _copione_stream(monkeypatch, [VUOTA, GIRO_VERO])
    ev = _stream(a)
    assert _testo(ev) == VERA and [c["model"] for c in chiamate] == [H, S]


def test_stream_tutti_e_due_giu_errore_onesto_rimborso_e_avviso(a, monkeypatch, gpt, avvisi):
    chiamate = _copione_stream(monkeypatch, [RETE, ERRORE_5XX])
    ev = _stream(a)
    err = [e for e in ev if e.get("tipo") == "error"]
    assert [c["model"] for c in chiamate] == [H, S] and gpt == []
    assert len(err) == 1 and err[0]["codice"] == "ai_non_disponibile" and err[0]["quota_rimborsata"] is True
    assert re.search(CODICE["it"], err[0]["messaggio"]) and "rete finta" not in err[0]["messaggio"]
    assert _righe(a) == 0 and avvisi == [GW.AVVISO_MODELLI_NON_RAGGIUNGIBILI]


def test_stream_continuazione_parte_dal_modello_del_primo_giro(a, monkeypatch, gpt):
    chiamate = _copione_stream(monkeypatch, [RETE, CALCOLA, VUOTA, VUOTA, GIRO_VERO])
    ev = _stream(a)
    assert _testo(ev) == VERA and [c["model"] for c in chiamate] == [H, S, S, S, H]
    meta = [e for e in ev if e.get("tipo") == "meta" and e.get("passi_continuazione")]
    assert meta and meta[0]["modello_di_riserva"] == H


def test_stream_caso_peggiore_cinque_chiamate(a, monkeypatch, gpt, avvisi):
    chiamate = _copione_stream(monkeypatch, [VUOTA, CALCOLA, VUOTA, RIFIUTO, VUOTA])
    ev = _stream(a)
    assert len(chiamate) == GW.CHIAMATE_MASSIME_PER_DOMANDA == 5
    assert [e["codice"] for e in ev if e.get("tipo") == "error"] == ["risposta_vuota"]
    assert avvisi == [GW.AVVISO_SENZA_RISPOSTA]


# ═══════════════════ 1. /chiedi, multimodale, assistente generale, orchestratore ═══════════════════

def test_chiedi_rete_giu_risponde_l_altro_modello(a, monkeypatch, gpt):
    claude = _claude(monkeypatch, [RETE, _call(VERA)])
    st, d = _chiedi(a)
    assert st == 200 and d["risposta"] == VERA and gpt == [] and claude == [H, S]
    assert d["modelli_effettivi"] == [H, S]                    # il passaggio si dichiara


def test_chiedi_nessuna_seconda_chiamata_oltre_al_gateway(a, monkeypatch, gpt, avvisi):
    claude = _claude(monkeypatch, [_call(""), _call("<reasoning>", "refusal")])
    st, d = _chiedi(a)
    assert st == 503 and d["codice"] == "risposta_vuota" and d["quota_rimborsata"] is True
    assert claude == [H, S] and gpt == [] and avvisi == [GW.AVVISO_SENZA_RISPOSTA]


def test_multimodale_rete_giu_altro_modello_mai_gpt(monkeypatch, gpt):
    import flask
    import routes.api as API
    claude = _claude(monkeypatch, [RETE, _call(VERA)])
    app = flask.Flask(__name__)
    app.register_blueprint(API.bp)
    r = app.test_client().post("/v1/chat-multimodale", data={"testo": "Domanda sintetica di prova?"})
    assert r.status_code == 200 and r.get_json()["risposta"] == VERA
    assert claude == [H, S] and gpt == []                      # senza piano: Haiku, poi Sonnet


@pytest.mark.parametrize("piano, ordine", [("pro", [S, H]), ("free", [H, S])])
def test_assistente_generale_orchestratore_modello_del_piano_mai_gpt(monkeypatch, gpt, piano, ordine):
    import adattatori
    claude = _claude(monkeypatch, [RETE, _call(VERA)])
    out = adattatori.ad_generale({"domanda": "chi ha inventato lo spritz?", "lingua": "it",
                                  "identita": {"piano": piano}})
    assert out["testo"] == VERA and claude == ordine and gpt == []


def test_ricerca_web_dell_orchestratore_non_chiama_openai(monkeypatch):
    import adattatori
    import routes.admin as ADM
    monkeypatch.setattr(ADM, "_ricerca_web_openai", lambda *x, **k: pytest.fail("ricerca web OpenAI chiamata"))
    out = adattatori.ad_web({"domanda": "che tempo fa oggi?", "lingua": "it"})
    assert out["testo"] == "" and out["errore"] == adattatori.RICERCA_WEB_SPENTA


def test_orchestratore_dichiara_il_passaggio_all_altro_modello(a, monkeypatch, gpt):
    """P2-3 della verifica: l'orchestratore (spento) non dichiarava il passaggio all'altro modello."""
    _orchestratore(monkeypatch)
    chiamate = _copione_stream(monkeypatch, [CALCOLA, VUOTA, VUOTA, GIRO_VERO])
    ev = _stream(a)
    assert _testo(ev) == VERA and [c["model"] for c in chiamate] == [H, H, H, S]
    meta = [e for e in ev if e.get("tipo") == "meta" and e.get("modello_di_riserva")]
    assert meta == [{"tipo": "meta", "passi_continuazione": list(GW.PASSI_CONTINUAZIONE), "modello_di_riserva": S}]


def test_orchestratore_primo_giro_rete_giu_altro_modello(a, monkeypatch, gpt):
    _orchestratore(monkeypatch)
    chiamate = _copione_stream(monkeypatch, [RETE, GIRO_VERO])
    ev = _stream(a)
    assert _testo(ev) == VERA and [c["model"] for c in chiamate] == [H, S] and gpt == []
    assert [e["modello_di_riserva"] for e in ev if e.get("tipo") == "meta" and e.get("modello_di_riserva")] == [S]


class _CursoreFinto:
    def __init__(self):
        self.sql = []

    def execute(self, sql, params=None):
        self.sql.append(sql)

    def fetchone(self):
        return None

    def fetchall(self):
        return []

    def close(self):
        pass


class _ConnFinta:
    def __init__(self):
        self.cur = _CursoreFinto()

    def cursor(self):
        return self.cur

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


@pytest.fixture
def api_client(monkeypatch):
    import flask
    import db
    import utils
    import routes.api as API
    monkeypatch.setattr(utils, "limite_ai_rotta", lambda *x, **k: None)
    monkeypatch.setattr(db, "_get_conn", lambda: _ConnFinta())
    monkeypatch.setattr(db, "_release_conn", lambda c: None)
    import urllib.request

    def urlopen_vietata(req, *x, **k):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        raise AssertionError("chiamata di rete vietata nel test: " + url)
    monkeypatch.setattr(urllib.request, "urlopen", urlopen_vietata)
    app = flask.Flask(__name__)
    app.register_blueprint(API.bp)
    return app.test_client()


def test_assistente_galileo_solo_anthropic_niente_openai(api_client, monkeypatch, gpt):
    monkeypatch.setenv("ASSISTENTE_GALILEO_ATTIVO", "1")
    claude = _claude(monkeypatch, [RETE, _call(VERA)])
    r = api_client.post("/v1/assistente/galileo", json={"domanda": "Quanto costa oggi il burro?"})
    d = r.get_json()
    assert r.status_code == 200 and d["risposta"] == VERA and d["web"] is False
    assert claude == [H, S] and gpt == []


def test_assistente_galileo_senza_risposta_errore_onesto(api_client, monkeypatch, gpt):
    monkeypatch.setenv("ASSISTENTE_GALILEO_ATTIVO", "1")
    _claude(monkeypatch, [RETE])
    r = api_client.post("/v1/assistente/galileo", json={"domanda": "Domanda sintetica di prova?"})
    d = r.get_json()
    assert r.status_code == 503 and d["codice"] == "ai_non_disponibile" and re.search(CODICE["it"], d["messaggio"])
    assert "risposta" not in d and gpt == []


def test_composer_simula_solo_anthropic(api_client, monkeypatch, gpt):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "chiave-finta-di-test")
    claude = _claude(monkeypatch, [RETE, _call('{"profilo_risultante": "più croccante (simulato)"}')])
    r = api_client.post("/v1/composer/simula", json={"variabile": "idratazione", "da_valore": "60", "a_valore": "70"})
    assert r.get_json()["profilo_risultante"] == "più croccante (simulato)" and claude == [H, S] and gpt == []


# ═══════════════════ avviso al titolare: registro errori + contatore leggibile da /admin ═══════════════════

def test_avviso_al_titolare_scrive_log_registro_e_contatore(monkeypatch, capsys):
    import errori_interni
    visti, righe = [], []
    monkeypatch.setattr(errori_interni, "registra", lambda e, rif, contesto="": visti.append((e, rif, contesto)))
    monkeypatch.setattr(GW, "_log_db", lambda *x: righe.append(x))
    rif = GW.avvisa_titolare(GW.AVVISO_MODELLI_NON_RAGGIUNGIBILI, "modelli=claude-haiku-5-5 email mario@x.it")
    assert re.fullmatch(r"[0-9A-F]{8}", rif)
    assert f"[AVVISO-TITOLARE] codice={GW.AVVISO_MODELLI_NON_RAGGIUNGIBILI} rif={rif}" in capsys.readouterr().out
    assert visti and isinstance(visti[0][0], RuntimeError) and visti[0][1] == rif
    assert righe and righe[0][2] == "avviso:" + GW.AVVISO_MODELLI_NON_RAGGIUNGIBILI
    assert "mario@x.it" not in json.dumps([str(x) for x in righe[0]]) + str(visti[0][0])   # ripulito


def test_avviso_al_titolare_non_solleva_mai(monkeypatch):
    import errori_interni
    monkeypatch.setattr(errori_interni, "registra", lambda *x, **k: 1 / 0)
    assert GW.avvisa_titolare("codice_finto", "x") is None


def test_contatore_degli_avvisi_in_admin_costi_ai():
    src = (RADICE / "routes" / "admin.py").read_text(encoding="utf-8")
    corpo = src[src.index("def admin_costi_ai"):src.index("@bp.route", src.index("def admin_costi_ai"))]
    assert '"avvisi_titolare"' in corpo and "route LIKE ?" in corpo and '"avviso:%"' in corpo
    assert GW.ROUTE_AVVISO == "avviso:"


# ═══════════════════ 4. collaudo esteso: catena, eccezioni, limite dei 100 s ═══════════════════

class _Chiama:
    """chiama() finto del collaudo: una risposta o un'eccezione per chiamata; registra i modelli."""

    def __init__(self, risposte):
        self.risposte, self.modelli = risposte, []

    def __call__(self, modello, messages, max_tokens, system=None, tools=None):
        self.modelli.append(modello)
        r = self.risposte[min(len(self.modelli), len(self.risposte)) - 1]
        if isinstance(r, Exception):
            raise r
        r = dict(r)
        r.setdefault("model", modello)
        return r


def _collaudo(monkeypatch, risposte, modello="haiku"):
    monkeypatch.setattr(C, "prepara", lambda db, q, variante, estrai: {
        "sistema": "ISTRUZIONI", "messaggio": "CONTESTO DAL GRAFO:\nctx", "grounding": [], "fenomeni_grafo": [],
        "termini_estratti": []})
    monkeypatch.setattr("motore.esegui", lambda calcolo, parametri: {"ok": True})
    chiama = _Chiama(risposte)
    return C.esegui_domanda(None, {"id": "X1", "q": "Domanda sintetica?"}, modello, "attuale", chiama=chiama), chiama


def test_collaudo_catena_non_si_ferma_all_eccezione(monkeypatch):
    """Mutante V11 della verifica: la catena del collaudo esteso che si fermava all'eccezione sopravviveva."""
    rec, chiama = _collaudo(monkeypatch, [TOOL_USE_CALL, RETE, _call(VERA)])
    assert rec["esito"] == "ok" and rec["risposta"] == VERA and chiama.modelli == [H, H, H]
    assert rec["stop_reasons"]["continuazione"] == ["errore:URLError", "end_turn"]
    assert rec["passi_continuazione"] == ["continuazione", "istruzione"]


def test_collaudo_limite_dei_100_secondi(monkeypatch):
    # revisione interna #879 (P2-5, cambiato di proposito): il limite della riprova garantita è il tetto (150 s)
    tempi = iter([0.0, GW.TETTO_RIPROVA_CONTINUAZIONE] + [500.0] * 10)
    monkeypatch.setattr(GW, "_orologio", lambda: next(tempi))
    rec, chiama = _collaudo(monkeypatch, [TOOL_USE_CALL, _call(""), _call(VERA)])
    assert rec["esito"] == "risposta_vuota" and chiama.modelli == [H, H]
    assert rec["passi_continuazione"] == ["continuazione"] and rec["tempo_massimo_superato"] is True


def test_collaudo_primo_giro_errore_risponde_l_altro_modello(monkeypatch):
    # PR chat-seguito-877 (P2-2 della verifica finale #877): la catena del prodotto gira ancora (l'altro modello
    # risponde, registrato in «ripiego_prodotto»), ma l'esito è quello del modello in prova: «errore» col suo codice.
    # Prima: esito «ok» con la risposta dell'altro modello, e il confronto fra modelli si contaminava.
    rec, chiama = _collaudo(monkeypatch, [ERRORE_5XX, _call(VERA)])
    # revisione interna #879 (P2-1, cambiato di proposito): risposta del ripiego = esito «ripiego»
    assert rec["esito"] == "ripiego" and rec["codice"] == "HTTP 529" and rec["risposta"] == ""
    assert rec["ripiego_prodotto"]["modello"] == S and rec["ripiego_prodotto"]["risposta"] == VERA
    assert chiama.modelli == [H, S]
    assert rec["passi_primo_giro"] == ["primo", "altro_modello"]
    assert rec["modelli_effettivi"] == [f"errore:{H}", S]


def test_collaudo_primo_giro_tutti_e_due_giu_esito_errore(monkeypatch):
    rec, chiama = _collaudo(monkeypatch, [ERRORE_5XX, ERRORE_5XX])
    assert rec["esito"] == "errore" and "[HTTP 529]" in rec["errore"] and chiama.modelli == [H, S]


def test_collaudo_caso_peggiore_cinque_chiamate(monkeypatch):
    rec, chiama = _collaudo(monkeypatch, [_call(""), TOOL_USE_CALL, _call(""), _call(""), _call("")])
    assert rec["esito"] == "risposta_vuota" and len(chiama.modelli) == GW.CHIAMATE_MASSIME_PER_DOMANDA
    assert chiama.modelli == [H, S, S, S, H]


# ═══════════════════ 5. collaudo comparativo: opus e fable (solo strumento admin) ═══════════════════

def test_collaudo_comparativo_opus_e_fable_stessa_catena_e_prezzi():
    assert C.MODELLI == ("haiku", "sonnet", "opus", "fable")
    assert C.modello_id("opus") == "claude-opus-5-5" and C.modello_id("fable") == "claude-fable-5-2"
    assert GW._COSTS["claude-opus-5-5"] == {"in": 4.00, "out": 20.00}
    assert GW._COSTS["claude-fable-5-2"] == {"in": 8.00, "out": 40.00}
    html = (RADICE / "templates" / "admin-collaudo-esteso.html").read_text(encoding="utf-8")
    sel = re.search(r'<select id="mod">(.*?)</select>', html).group(1)
    assert re.findall(r'value="(\w+)"', sel) == list(C.MODELLI)


@pytest.mark.parametrize("modello, mid", [("opus", "claude-opus-5-5"), ("fable", "claude-fable-5-2")])
def test_collaudo_comparativo_stessa_catena_e_stesse_istruzioni(monkeypatch, modello, mid):
    rec, chiama = _collaudo(monkeypatch, [TOOL_USE_CALL, _call(""), _call(""), _call(VERA)], modello=modello)
    # PR chat-seguito-877: il testo finale è di Sonnet (ripiego del prodotto), non del modello in prova: esito
    # «senza_contenuto» col suo stop_reason (prima «ok», la verifica finale #877 P2-2)
    # revisione interna #879 (P2-1, cambiato di proposito): risposta del ripiego = esito «ripiego»
    assert rec["modello_richiesto"] == mid and rec["esito"] == "ripiego"
    assert rec["codice"] == "stop_reason=end_turn" and rec["ripiego_prodotto"]["modello"] == S
    assert chiama.modelli == [mid, mid, mid, S]                # stessa catena: l'altro modello collaudato è Sonnet
    assert rec["passi_continuazione"] == list(GW.PASSI_CONTINUAZIONE) and rec["sistema_testo"] == "ISTRUZIONI"


@pytest.fixture
def admin_collaudo(monkeypatch):
    import flask
    import routes.collaudo_esteso as RCE
    monkeypatch.setenv("ADMIN_SECRET", "segreto-finto-per-il-test-9876543210")
    visti = []
    monkeypatch.setattr(RCE, "_db_sola_lettura", lambda: (None, lambda: None))
    monkeypatch.setattr(RCE.C, "esegui_domanda", lambda db, voce, modello, variante: visti.append(modello) or
                        {"id": voce["id"], "esito": "ok", "modello_in_prova": modello})
    app = flask.Flask(__name__, template_folder=str(RADICE / "templates"))
    app.register_blueprint(RCE.bp_collaudo_esteso)
    return app.test_client(), visti, RCE


@pytest.mark.parametrize("modello", ["opus", "fable"])
def test_collaudo_comparativo_rotta_protetta_e_accetta_opus_fable(admin_collaudo, modello):
    c, visti, RCE = admin_collaudo
    dati, _ = RCE._domande()
    qid = dati["domande"][0]["id"]
    body = {"ids": [qid], "modello": modello, "variante": "candidata"}
    assert c.post("/admin/collaudo-esteso/esegui", json=body).status_code == 403            # senza chiave
    assert c.post("/admin/collaudo-esteso/esegui", json=body,
                  headers={"X-Admin-Secret": "sbagliato"}).status_code == 403
    assert visti == []
    r = c.post("/admin/collaudo-esteso/esegui", json=body,
               headers={"X-Admin-Secret": "segreto-finto-per-il-test-9876543210"})
    assert r.status_code == 200 and r.get_json()["config"]["modello"] == modello and visti == [modello]
    assert c.post(f"/admin/collaudo-esteso/esegui?admin_secret=segreto-finto-per-il-test-9876543210",
                  json=body).status_code == 403                                                # solo header


# ═══════════════════ 4. regola tempo × temperatura: falsi positivi e negativi ═══════════════════

@pytest.mark.parametrize("testo", [
    "rice vinegar 60 °C for 10 min", "Rice wine 40 °C for 2 h", "cream of tartar 120 °C for 5 min",
    "caffè latte 65 °C per 30 s", "caffe latte a 65 °C per 30 s",
    "estrazione 93 °C per 25 s, crema nocciola", "crema del caffè 70 °C per 2 min", "coconut cream 80 °C for 5 min",
])
def test_regola_tempo_temperatura_falsi_positivi_tolti(testo):
    assert not ai.coppia_tempo_temperatura_a_rischio(testo)


@pytest.mark.parametrize("testo", [
    "carne macinata 4 °C per 2 giorni", "ostriche a 4 °C per 3 giorni", "maionese fatta in casa 4 °C per 2 giorni",
    "oysters 4 °C for 3 days", "carne picada 4 °C durante 2 días", "meatballs 74 °C for 2 min",
    "polpette 75 °C per 2 min", "albóndigas 75 °C durante 2 min", "mayonnaise 4 °C for 2 days",
    "crema 82 °C per 10 min", "crema di zucca 60 °C per 3 h", "brodo con panna 5 °C per 1 settimana",
])
def test_regola_tempo_temperatura_falsi_negativi_presi(testo):
    assert ai.coppia_tempo_temperatura_a_rischio(testo)


@pytest.mark.parametrize("testo", ["latte 72 °C per 15 s", "milk 72 °C for 15 s", "cooked rice 5 °C within 2 h",
                                   "rice 60 °C for 4 hours", "panna 4 °C per 3 giorni"])
def test_regola_tempo_temperatura_latticini_e_riso_restano(testo):
    assert ai.coppia_tempo_temperatura_a_rischio(testo)


def test_classe_del_grounding_invariata():
    """Le voci del grounding che cambiano classe restano SOLO «sottovuoto carne» e «cordiale»."""
    import grounding_bar_bakery as G
    voci = [f"{k}: {v}" for n in dir(G) if not n.startswith("__") and isinstance(getattr(G, n), dict)
            for k, v in getattr(G, n).items()]
    sic = sorted(v.split(":")[0].lower() for v in voci if ai.frase_di_sicurezza(v))
    assert sic == ["cordiale", "sottovuoto carne"]


# ═══════════════════ 4. filtro «=» ═══════════════════

@pytest.mark.parametrize("testo, atteso", [("ad=====5", "ad 5"), ("vale=======3 g", "vale 3 g"),
                                           ("ad=======arrivare", "ad arrivare")])
def test_uguali_fra_lettera_e_cifra(testo, atteso):
    assert GW.togli_marcatori(testo) == atteso


def test_uguali_fra_lettera_e_cifra_nello_stream():
    lungo = "Frase lunga di apertura con abbastanza lettere da superare la soglia, poi il valore arriva ad"
    giro = [{"tipo": "testo", "delta": lungo + "==="}, {"tipo": "testo", "delta": "==5 gradi."}, FINE]
    out = "".join(e["delta"] for e in GW.giro_trattenuto(iter(giro), {}) if e["tipo"] == "testo")
    assert out == lungo + " 5 gradi."


# ═══════════════════ Causa: due modelli ma l'attesa dichiarata (40 s) resta vera ═══════════════════

def test_route_fast_tempo_totale_ogni_chiamata_ha_il_tempo_che_resta(monkeypatch, gpt):
    tempi = iter([0.0, 0.0, 12.0])
    monkeypatch.setattr(GW, "_orologio", lambda: next(tempi))
    visti = []

    def call(model, messages, **k):
        visti.append((model, k.get("timeout")))
        if len(visti) == 1:
            raise RETE
        return _call("{}"), {}
    monkeypatch.setattr(GW, "_anthropic_call", call)
    assert GW.route_fast("x", tempo_totale=40) == "{}" and visti == [(H, 40.0), (S, 28.0)] and gpt == []


def test_route_fast_tempo_totale_quasi_finito_niente_secondo_modello(monkeypatch, gpt):
    tempi = iter([0.0, 0.0, 36.0])
    monkeypatch.setattr(GW, "_orologio", lambda: next(tempi))
    claude = _claude(monkeypatch, [RETE, _call("{}")])
    assert GW.route_fast("x", tempo_totale=40) is None and claude == [H] and gpt == []
