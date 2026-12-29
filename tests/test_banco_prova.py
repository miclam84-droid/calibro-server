"""Banco di prova dei modelli (29/12/2026).

Cosa garantiscono questi test (nessuna chiamata di rete: l'API è sempre finta):
- permessi: senza chiave, con chiave sbagliata, con la chiave nell'indirizzo o con la sola sessione
  del browser → 403; con un Origin di un altro sito → 403; nessun database, nessun modello toccato;
- richieste fuori schema → 400 (modello fuori elenco, compito sconosciuto, troppi casi, campi mancanti);
- nessuna scrittura: database solo in SELECT, nessuna connessione dal pool, nessun registro costi,
  nessun ripiego su altri fornitori; connessione dedicata in sola lettura;
- ogni compito usa il codice del prodotto e cambia SOLO il modello (estrazione termini su Haiku);
- errori riportati (codice HTTP e tipo del fornitore), tempo per caso rispettato;
- fuori dalla sessione il gateway è identico, anche in un altro thread mentre una sessione è aperta;
- nessun segreto (chiave admin, chiave API) nei log o nella risposta.
"""
import ast
import io
import json
import threading
import urllib.error
from pathlib import Path

import flask
import pytest

import ai_gateway as GW
import banco_prova as B
import routes.banco_prova as R

RADICE = Path(__file__).resolve().parent.parent
SEGRETO = "segreto-banco-XYZ-123"
CHIAVE_API = "sk-ant-finta-CHIAVE-987"
H = {"X-Admin-Secret": SEGRETO}

RICETTA = {"nome": "Spritz al bergamotto", "disciplina": "bar",
           "ingredienti": [{"nome": "bitter", "quantita": "40", "unita": "ml"},
                           {"nome": "prosecco", "quantita": "60", "unita": "ml"}],
           "procedimento": [{"n": 1, "testo": "Riempi il calice di ghiaccio."},
                            {"n": 2, "testo": "Versa il bitter e poi il prosecco."}],
           "numeri": {"temperatura servizio": "4-6°C"}, "punto_critico": "Il prosecco va versato per ultimo.",
           "applicazioni": ["aperitivo"], "fenomeni": ["Carbonatazione"]}

CASI = {
    "diagnosi": {"id": "D1", "compito": "diagnosi", "domanda": "Il risotto mi diventa colloso a fine mantecatura, perché?"},
    "domanda_lunga": {"id": "L1", "compito": "domanda_lunga",
                      "domanda": "Ho una crema al limone che faccio da anni: riscrivimela per 40 porzioni tenendo la struttura."},
    "carta": {"id": "C1", "compito": "carta", "domanda": "Componi una carta di 3 piatti per un bistrot di mare."},
    "ricetta": {"id": "R1", "compito": "ricetta", "richiesta": "polpo arrosto con crema di patate", "disciplina": "cucina"},
    "variante": {"id": "V1", "compito": "variante", "ricetta_madre": RICETTA, "modifica": "versione analcolica"},
    "traduzione": {"id": "T1", "compito": "traduzione", "ricetta": RICETTA, "lingua": "en"},
}


# ───────────────────────── API finta ─────────────────────────

class _Risposta:
    status = 200

    def __init__(self, data):
        self._b = json.dumps(data).encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self._b


def _msg(testo="", model="claude-x-20261201", tool=None, usage=(100, 20)):
    content = [{"type": "text", "text": testo}] if testo else []
    if tool:
        content.append({"type": "tool_use", "id": "tu1", "name": tool[0], "input": tool[1]})
    return {"model": model, "content": content, "stop_reason": "tool_use" if tool else "end_turn",
            "usage": {"input_tokens": usage[0], "output_tokens": usage[1],
                      "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}}


RICETTA_JSON = json.dumps({"nome": "Polpo arrosto", "descrizione": "Il polpo ti viene gommoso?",
                           "ingredienti": [{"nome": "polpo", "quantita": "1", "unita": "kg"}],
                           "procedimento": [{"n": 1, "testo": "Cuoci il polpo.", "numero_chiave": None}],
                           "fenomeni": [], "tecniche": [], "numeri": {"a": "1", "b": "2"},
                           "punto_critico": "La cottura.", "esperimento": "x", "limite": "y", "twist": "z"})


class ApiFinta:
    """Risponde secondo il contenuto della richiesta. Registra ogni richiesta (payload e timeout)."""

    def __init__(self):
        self.richieste = []
        self.errore = None          # (codice, corpo) per far fallire le chiamate «compito»
        self.errori_rimasti = None  # None = sempre; n = solo le prime n chiamate «compito» falliscono
        self.eccezione = None       # eccezione (es. tempo scaduto) per le chiamate «compito»
        self.vuoto = False          # le chiamate «compito» rispondono senza testo
        self.dopo_compito = None    # funzione chiamata dopo ogni chiamata «compito» riuscita
        self.coda_chat = []
        self.sequenza = []          # risposte, in ordine, per le chiamate «compito» (con o senza strumenti)

    def __call__(self, req, timeout=None):
        assert req.full_url == B.URL_ANTHROPIC
        p = json.loads(req.data)
        self.richieste.append({"payload": p, "timeout": timeout, "headers": dict(req.header_items())})
        primo = p["messages"][0]["content"]
        primo = primo if isinstance(primo, str) else ""
        if primo.startswith("Sei un estrattore di concetti"):
            return _Risposta(_msg("risotto, amido", model=p["model"] + "-eff"))
        if (self.errore or self.eccezione) and self.errori_rimasti != 0:
            if self.errori_rimasti:
                self.errori_rimasti -= 1
            if self.eccezione:
                raise self.eccezione
            codice, corpo = self.errore
            raise urllib.error.HTTPError(B.URL_ANTHROPIC, codice, "x", {}, io.BytesIO(corpo))
        if self.dopo_compito:
            self.dopo_compito()
        if self.vuoto:
            return _Risposta(_msg("", model=p["model"] + "-eff"))
        if self.sequenza:
            r = dict(self.sequenza.pop(0))
            r["model"] = p["model"] + "-eff"          # il modello effettivo è quello chiesto
            return _Risposta(r)
        if self.coda_chat and p.get("tools"):
            return _Risposta(self.coda_chat.pop(0))
        if "Genera UNA ricetta" in primo:
            return _Risposta(_msg(RICETTA_JSON, model=p["model"] + "-eff"))
        if "applica UNA modifica" in primo:
            return _Risposta(_msg('{"nome": "Spritz analcolico", "ingredienti": []}', model=p["model"] + "-eff"))
        if primo.startswith("Translate"):
            return _Risposta(_msg("Bergamot spritz@@@x" if "@@@" not in primo else "Fill the glass.\n@@@\nPour.",
                                  model=p["model"] + "-eff"))
        return _Risposta(_msg("Togli dal fuoco prima di mantecare.", model=p["model"] + "-eff"))


class _SoloLettura:
    def __init__(self, db, log):
        self.db, self.log = db, log

    def execute(self, sql, params=()):
        self.log.append(sql)
        assert sql.lstrip().upper().startswith(("SELECT", "WITH")), "il banco deve solo leggere: " + sql[:60]
        return self.db.execute(sql, params)


@pytest.fixture
def banco(monkeypatch):
    monkeypatch.setenv("ADMIN_SECRET", SEGRETO)
    monkeypatch.setenv("ANTHROPIC_API_KEY", CHIAVE_API)
    # Prima delle sostituzioni qui sotto: i moduli che fanno «from db import carica_grafo» all'import
    # (routes/chat.py, …) devono legarsi alla funzione vera. Se il primo import avvenisse qui dentro
    # resterebbero legati alla guardia e i test successivi di altri file fallirebbero («nessun grafo
    # dal pool»: visto unendo con il master dopo la #876).
    import app  # noqa: F401
    import db as DB
    grafo = DB.carica_grafo()                            # grafo locale dai seed, letto dietro la guardia
    log = []
    monkeypatch.setattr(R, "_db_sola_lettura", lambda: (_SoloLettura(grafo, log), lambda: log.append("chiusa")))
    api = ApiFinta()
    monkeypatch.setattr(B, "_urlopen", api)
    import urllib.request as U
    monkeypatch.setattr(U, "urlopen", lambda *a, **k: pytest.fail("nessuna chiamata di rete fuori dal banco"))
    monkeypatch.setattr(GW, "_log_db", lambda *a, **k: pytest.fail("nessun registro costi"))
    monkeypatch.setattr(GW, "_openai_call", lambda *a, **k: pytest.fail("nessun ripiego su OpenAI"))
    monkeypatch.setattr(DB, "_get_conn", lambda *a, **k: pytest.fail("nessuna connessione dal pool"))
    monkeypatch.setattr(DB, "carica_grafo", lambda *a, **k: pytest.fail("nessun grafo dal pool"))
    monkeypatch.setattr(DB, "connessione", lambda *a, **k: pytest.fail("nessuna connessione dal pool"))
    import ai
    monkeypatch.setattr(ai, "log_evento", lambda *a, **k: pytest.fail("nessun log su database"))
    app = flask.Flask(__name__, template_folder=str(RADICE / "templates"))
    app.register_blueprint(R.bp_banco_prova)
    return app.test_client(), log, api


def _esegui(c, casi, modello="opus", headers=H):
    return c.post("/admin/banco-prova/esegui", json={"modello": modello, "casi": casi}, headers=headers)


# ───────────────────────── permessi ─────────────────────────

def test_senza_chiave_chiave_sbagliata_o_nell_url_403(banco):
    c, log, api = banco
    body = {"modello": "opus", "casi": [CASI["diagnosi"]]}
    assert c.post("/admin/banco-prova/esegui", json=body).status_code == 403
    assert c.post("/admin/banco-prova/esegui", json=body, headers={"X-Admin-Secret": "no"}).status_code == 403
    assert c.post("/admin/banco-prova/esegui?s=" + SEGRETO, json=body).status_code == 403
    assert log == [] and api.richieste == []


def test_la_sessione_del_browser_non_basta_serve_l_header(banco, monkeypatch):
    """Solo header: un cookie di sessione admin (anche col token CSRF) non apre il banco, quindi un
    sito terzo non può farlo partire dal browser dell'admin."""
    c, log, api = banco
    import admin_auth
    monkeypatch.setattr(admin_auth, "leggi_sessione", lambda req: {"csrf": "t"})
    monkeypatch.setattr(admin_auth, "csrf_ok", lambda req, s: True)
    r = c.post("/admin/banco-prova/esegui", json={"modello": "opus", "casi": [CASI["diagnosi"]]},
               headers={"X-CSRF-Token": "t"})
    assert r.status_code == 403 and log == [] and api.richieste == []


def test_origine_di_un_altro_sito_403(banco):
    c, log, api = banco
    r = _esegui(c, [CASI["traduzione"]], headers={**H, "Origin": "https://altro-sito.example"})
    assert r.status_code == 403 and log == [] and api.richieste == []
    r = _esegui(c, [CASI["traduzione"]], headers={**H, "Origin": "http://localhost"})
    assert r.status_code == 200


@pytest.mark.parametrize("body", [
    {"modello": "gpt-4o", "casi": [CASI["diagnosi"]]},
    {"modello": "claude-opus-5-5", "casi": [CASI["diagnosi"]]},
    {"modello": None, "casi": [CASI["diagnosi"]]},
    {"modello": "opus", "casi": []},
    {"modello": "opus", "casi": [CASI["diagnosi"]] * 3},          # AI-7: al massimo 2 (P1-1)
    {"modello": "opus", "casi": [CASI["diagnosi"]] * 4},
    {"modello": "opus", "casi": "non un elenco"},
    {"modello": "opus", "casi": [{"id": "X", "compito": "haccp", "domanda": "x"}]},
    {"modello": "opus", "casi": [{"id": "X", "compito": "diagnosi"}]},
    {"modello": "opus", "casi": [{"id": "X", "compito": "diagnosi", "domanda": "x" * 4001}]},
    {"modello": "opus", "casi": [{"id": "X y!", "compito": "diagnosi", "domanda": "x"}]},
    {"modello": "opus", "casi": [{"id": "X", "compito": "ricetta", "richiesta": "x", "disciplina": "chimica"}]},
    {"modello": "opus", "casi": [{"id": "X", "compito": "traduzione", "ricetta": RICETTA, "lingua": "fr"}]},
    {"modello": "opus", "casi": [{"id": "X", "compito": "variante", "ricetta_madre": "testo", "modifica": "x"}]},
])
def test_richieste_fuori_schema_400(banco, body):
    c, log, api = banco
    assert c.post("/admin/banco-prova/esegui", json=body, headers=H).status_code == 400
    assert log == [] and api.richieste == []             # né database né modello


# ───────────────────────── compiti ─────────────────────────

@pytest.mark.parametrize("compito", list(CASI))
@pytest.mark.parametrize("modello", B.NOMI_MODELLI)
def test_ogni_compito_cambia_solo_il_modello(banco, compito, modello):
    c, log, api = banco
    r = _esegui(c, [CASI[compito]], modello=modello)
    assert r.status_code == 200, r.get_data(as_text=True)
    js = r.get_json()
    assert js["config"]["database"] == "sola lettura" and js["config"]["modello_id"] == B.modello_id(modello)
    res = js["risultati"][0]
    assert res["esito"] == "ok", res
    assert res["uscita"]
    compiti = [x for x in api.richieste if not x["payload"]["messages"][0]["content"].startswith("Sei un estrattore")]
    estrazioni = [x for x in api.richieste if x not in compiti]
    assert compiti and all(x["payload"]["model"] == B.modello_id(modello) for x in compiti)
    assert all(x["payload"]["model"] == GW._MODEL_HAIKU for x in estrazioni)     # come nel prodotto
    assert all("temperature" not in x["payload"] for x in api.richieste)
    assert all(x["timeout"] <= B.TEMPO_MAX_CHIAMATA for x in api.richieste)
    assert res["modelli_effettivi"] and res["token_in"] > 0 and res["token_out"] > 0
    # registro: ogni chiamata con esito e codice HTTP, per tutti i compiti (P1-2)
    assert res["registro"] and all(v["esito"] == "ok" and v["http"] == 200 and v["modello"] for v in res["registro"])
    assert res["http"] and set(res["http"]) == {200}
    assert res["costo_stimato_usd"] is not None and res["secondi"] >= 0
    for ch in res["chiamate"]:
        assert {"ruolo", "modello_richiesto", "modello_effettivo", "token_in", "token_out", "secondi"} <= set(ch)
    assert all(x == "chiusa" or x.lstrip().upper().startswith(("SELECT", "WITH")) for x in log)
    assert log[-1] == "chiusa"


def test_diagnosi_usa_il_prompt_della_chat(banco):
    """Stesso sistema e stesso messaggio di collaudo_esteso.prepara (= /chiedi/stream), stessi strumenti
    e max_tokens dello stream, strumenti in cache come lo stream."""
    c, log, api = banco
    import collaudo_esteso as C
    from ai import _TOOLS
    res = _esegui(c, [CASI["diagnosi"]], modello="sonnet").get_json()["risultati"][0]
    princ = [x["payload"] for x in api.richieste if x["payload"].get("tools")]
    assert len(princ) == 1
    p = princ[0]
    assert p["max_tokens"] == C.MAX_TOKENS and [t["name"] for t in p["tools"]] == [t["name"] for t in _TOOLS]
    assert p["tools"][-1]["cache_control"] == {"type": "ephemeral"}
    assert p["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert B._sha(p["system"][0]["text"]) == res["sistema_sha256"]
    assert B._sha(p["messages"][0]["content"]) == res["prompt_sha256"]
    assert res["termini_estratti"] == ["risotto", "amido"]


def test_carta_con_allergeni_piatto_per_piatto_senza_salvare(banco):
    c, log, api = banco
    voci = [{"nome": "Spaghetti alle vongole", "descrizione": "spaghetti di grano duro, vongole, aglio, prezzemolo",
             "prezzo": "16", "sezione": "Primi"},
            {"nome": "Frittura di paranza", "descrizione": "pesce misto fritto", "prezzo": "14", "sezione": "Secondi"},
            {"nome": "", "descrizione": "senza nome: scartata come nella chat"}]
    api.coda_chat = [_msg("Ecco la carta.", tool=("componi_menu", {"titolo": "Mare", "voci": voci}))]
    res = _esegui(c, [CASI["carta"]]).get_json()["risultati"][0]
    carta = res["carta"]
    assert [v["nome"] for v in carta["voci"]] == ["Spaghetti alle vongole", "Frittura di paranza"]
    stato = {v["nome"]: v for v in carta["allergeni_piatto_per_piatto"]}
    nomi_certi = {a["nome"] for a in stato["Spaghetti alle vongole"]["certi"]}
    assert any("lutin" in n for n in nomi_certi) and any("ollusch" in n for n in nomi_certi)
    assert stato["Frittura di paranza"]["possibili"]          # misto generico = possibili, mai assenza (ALL-6)
    assert all(v["confermata"] is False for v in stato.values())   # nessuna conferma fatta dal banco
    cont = [x["payload"] for x in api.richieste if x["payload"]["messages"][-1]["role"] == "user"
            and isinstance(x["payload"]["messages"][-1]["content"], list)]
    assert cont and cont[0]["max_tokens"] == B.MAX_TOKENS_CARTA and "tools" not in cont[0]
    assert res["uscita"].startswith("Ecco la carta.")


def test_carta_senza_strumento_lo_dice(banco):
    c, _, api = banco
    res = _esegui(c, [CASI["carta"]]).get_json()["risultati"][0]
    assert res["carta"] is None and "componi_menu" in res["nota_carta"]


def test_calcola_eseguito_altri_strumenti_no(banco, monkeypatch):
    c, _, api = banco
    import motore as M
    monkeypatch.setattr(M, "esegui", lambda nome, par: {"valore": 640, "unita": "g"})
    api.coda_chat = [_msg("Calcolo.", tool=("calcola", {"calcolo": "idratazione", "parametri": {"x": 1}}))]
    res = _esegui(c, [CASI["domanda_lunga"]]).get_json()["risultati"][0]
    assert res["strumenti"][0]["eseguito"] is True and len([x for x in api.richieste if not x["payload"]["messages"][0]["content"].startswith("Sei")]) == 2
    api.coda_chat = [_msg("Ecco il file.", tool=("genera_file", {"tipo": "pdf"}))]
    res = _esegui(c, [CASI["domanda_lunga"]]).get_json()["risultati"][0]
    assert res["strumenti"][0]["eseguito"] is False


def test_variante_va_al_modello_in_prova(banco):
    """La variante passa da route_chat (dopo la #877 solo Anthropic): la chiamata va al modello in prova."""
    c, _, api = banco
    madre = {"nome": "Panino semplice", "ingredienti": [{"nome": "pane"}], "punto_critico": "freschezza"}
    caso = {"id": "V2", "compito": "variante", "ricetta_madre": madre, "modifica": "rendilo vegano"}
    res = _esegui(c, [caso], modello="fable").get_json()["risultati"][0]
    assert res["esito"] == "ok" and res["ripieghi_bloccati"] == []
    assert api.richieste[-1]["payload"]["model"] == B.MODELLO_FABLE


def test_route_chat_va_al_modello_in_prova_e_gpt_e_bloccato(monkeypatch):
    """Riallineamento alla #877: route_chat non passa più da GPT-4o-mini (nemmeno per i prompt «semplici»):
    nella sessione la chiamata va al modello in prova, nessun ripiego. Una chiamata a _gpt_chat dentro la
    sessione non è prevista: bloccata, caso interrotto con esito «errore»."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    monkeypatch.setattr(GW, "_openai_call", lambda *a, **k: pytest.fail("nessuna chiamata a OpenAI"))
    monkeypatch.setattr(B, "_urlopen", lambda req, timeout=None: _Risposta(_msg("da Claude", model=json.loads(req.data)["model"])))
    with B.Sessione("opus") as s:
        out = GW.route_chat("Dimmi una curiosità sul pane.")
    assert out == "da Claude"
    assert s.ripieghi_bloccati == [] and s.ripieghi == []
    assert [(v["modello_richiesto"], v["esito"]) for v in s.chiamate] == [(GW._MODEL_OPUS, "ok")]
    with pytest.raises(B.CasoInterrotto) as ei:
        with B.Sessione("opus") as s2:
            GW._gpt_chat("x")
    assert ei.value.errore["tipo"] == "ChiamataBloccata"
    assert [(v["funzione"], v["esito"]) for v in s2.registro] == [("_gpt_chat", "errore")]


# ───────────────────────── errori e tempi ─────────────────────────

def test_errore_del_fornitore_riportato_nella_chat(banco):
    c, _, api = banco
    api.errore = (404, json.dumps({"type": "error", "error": {"type": "not_found_error", "message": "model: x"}}).encode())
    res = _esegui(c, [CASI["diagnosi"]], modello="fable").get_json()["risultati"][0]
    assert res["esito"] == "errore"
    assert res["errore"]["http"] == 404 and res["errore"]["tipo_fornitore"] == "not_found_error"
    assert "message" not in json.dumps(res["errore"])            # solo il tipo, mai il corpo


def test_errore_del_fornitore_visibile_anche_se_il_prodotto_lo_nasconde(banco, monkeypatch):
    """Nel percorso del gateway il prodotto risponde con un errore generico: il banco segna «errore»
    col codice HTTP, interrompe il caso alla prima chiamata fallita e non aspetta i 2 s del gateway."""
    c, _, api = banco
    import time as T
    monkeypatch.setattr(T, "sleep", lambda s: pytest.fail("nessuna attesa del gateway nel banco"))
    api.errore = (529, json.dumps({"error": {"type": "overloaded_error"}}).encode())
    res = _esegui(c, [CASI["ricetta"]]).get_json()["risultati"][0]
    assert res["esito"] == "errore" and res["errore"]["http"] == 529
    assert res["errori_chiamate"] and all(e["http"] == 529 for e in res["errori_chiamate"])
    compiti = [v for v in res["registro"] if v["funzione"] == "_anthropic_call" and v["esito"] == "errore"]
    assert len(compiti) == 1 and res["http"][-1] == 529


def test_tempo_per_caso_rispettato(banco, monkeypatch):
    _, _, api = banco
    import time as T
    monkeypatch.setattr(T, "sleep", lambda s: pytest.fail("nessuna attesa del gateway nel banco"))
    res = B.esegui_caso(None, B.valida_caso(CASI["traduzione"]), "opus", tempo=0)   # la traduzione non legge il db
    assert res["esito"] == "errore" and res["errore"]["tipo"] == "TempoEsaurito"
    assert [e["tipo"] for e in res["errori_chiamate"]] == ["TempoEsaurito"]       # una sola, poi il caso si ferma
    assert api.richieste == []                                    # nessuna chiamata partita
    c = banco[0]
    monkeypatch.setattr(B, "TEMPO_PER_CASO", 0)                   # dalla rotta, col valore del modulo
    res = _esegui(c, [CASI["diagnosi"]]).get_json()["risultati"][0]
    assert res["esito"] == "errore" and res["errore"]["tipo"] == "TempoEsaurito" and api.richieste == []


# ───────────── revisione interna #878 (primo giro): errori mai nascosti, limite vero ─────────────

_ERRORI = {
    "404": (404, "not_found_error"),
    "529": (529, "overloaded_error"),
    "500": (500, "api_error"),
    "timeout": None,
}


@pytest.mark.parametrize("quale", list(_ERRORI))
@pytest.mark.parametrize("compito", list(CASI))
def test_p1_2_errore_del_modello_mai_ok_in_nessun_compito(banco, monkeypatch, compito, quale):
    """P1-2: 404 (id inesistente), 5xx o tempo scaduto in QUALSIASI compito → esito «errore» con codice
    HTTP e messaggio, anche quando la funzione del prodotto ingoia l'errore e restituisce un ripiego
    (traduci_campi_ricetta torna il testo italiano)."""
    c, _, api = banco
    import time as T
    monkeypatch.setattr(T, "sleep", lambda s: pytest.fail("nessuna attesa del gateway nel banco"))
    if _ERRORI[quale] is None:
        api.eccezione = TimeoutError("timed out")
    else:
        codice, tipo = _ERRORI[quale]
        api.errore = (codice, json.dumps({"error": {"type": tipo, "message": "x"}}).encode())
    res = _esegui(c, [CASI[compito]], modello="fable").get_json()["risultati"][0]
    assert res["esito"] == "errore", res
    assert res["errore"]["messaggio"]
    if _ERRORI[quale] is None:
        assert res["errore"]["tipo"] == "TimeoutError" and res["errore"]["nota"] == "tempo scaduto"
    else:
        assert res["errore"]["http"] == _ERRORI[quale][0] and res["errore"]["tipo_fornitore"] == _ERRORI[quale][1]
        assert res["http"][-1] == _ERRORI[quale][0]
    assert [v["esito"] for v in res["registro"]].count("errore") == 1       # interrotto alla prima


def test_p1_2_esito_dal_registro_non_dal_valore_restituito(banco, monkeypatch):
    """Il primo tentativo fallisce, il gateway riproverebbe e il prodotto restituirebbe una traduzione:
    l'esito resta «errore» (deciso dal registro) e il caso non prosegue."""
    c, _, api = banco
    import time as T
    monkeypatch.setattr(T, "sleep", lambda s: pytest.fail("nessuna attesa del gateway nel banco"))
    api.errore = (529, json.dumps({"error": {"type": "overloaded_error"}}).encode())
    api.errori_rimasti = 1
    res = _esegui(c, [CASI["traduzione"]]).get_json()["risultati"][0]
    assert res["esito"] == "errore" and res["errore"]["http"] == 529
    assert len(api.richieste) == 1 and "nota_errori" not in res


def _prima_vuota(api):
    stato = {"n": 0}

    def prima_vuota():
        stato["n"] += 1
        api.vuoto = stato["n"] == 1
    api.dopo_compito = prima_vuota
    return stato


@pytest.mark.parametrize("modello", ["haiku", "opus", "fable"])
def test_route_fast_altro_modello_e_ripiego_col_modello_effettivo(banco, modello):
    """Riallineamento alla #877: route_fast è Haiku → Sonnet (mai GPT). Nel banco Haiku diventa il modello in
    prova; se risponde vuoto, il prodotto passa a Sonnet: il banco segue la stessa catena (la chiamata va
    DAVVERO a Sonnet) ma il caso ha esito «ripiego», mai «ok», con il modello effettivo nel registro."""
    c, _, api = banco
    _prima_vuota(api)
    res = _esegui(c, [CASI["traduzione"]], modello=modello).get_json()["risultati"][0]
    assert res["esito"] == "ripiego", res
    assert [x["payload"]["model"] for x in api.richieste][:2] == [B.modello_id(modello), GW._MODEL_SONNET]
    reg = [v for v in res["registro"] if v["funzione"] == "_anthropic_call"]
    assert [(v["esito"], v["modello"]) for v in reg[:2]] == [
        ("senza_contenuto", B.modello_id(modello) + "-eff"), ("ripiego", GW._MODEL_SONNET + "-eff")]
    assert res["ripieghi"] == [{"funzione": "_anthropic_call", "chiamante": "_testo_anthropic",
                                "modello_richiesto": GW._MODEL_SONNET, "modello_effettivo": GW._MODEL_SONNET + "-eff",
                                "esito": "ripiego"}]
    assert "nota_ripiego" in res and GW._MODEL_SONNET in res["modelli_effettivi"][1]


def test_p1_2_risposta_vuota_nel_gateway_mai_ok(banco):
    """Modello in prova = Sonnet: la prima risposta del compito è vuota, route_fast riprova su Sonnet (lo stesso
    modello in prova, quindi non è un ripiego) e il prodotto restituisce la traduzione: il registro lo vede,
    l'esito è «senza_contenuto», non «ok» (il valore restituito dal prodotto non decide l'esito)."""
    c, _, api = banco
    stato = _prima_vuota(api)
    res = _esegui(c, [CASI["traduzione"]], modello="sonnet").get_json()["risultati"][0]
    assert stato["n"] >= 2
    assert res["esito"] == "senza_contenuto" and "nota_contenuto" in res and res["ripieghi"] == []
    assert [v["esito"] for v in res["registro"] if v["funzione"] == "_anthropic_call"][:2] == ["senza_contenuto", "ok"]
    assert all(x["payload"]["model"] == GW._MODEL_SONNET for x in api.richieste)


def test_gateway_tutto_vuoto_ripiego_senza_contenuto_mai_ok(banco):
    """Tutte le risposte vuote: anche l'altro modello del prodotto (Sonnet) risponde vuoto, il prodotto
    restituisce l'italiano. Esito «ripiego» (mai «ok»), ogni ripiego col suo modello effettivo."""
    c, _, api = banco
    api.vuoto = True
    res = _esegui(c, [CASI["traduzione"]]).get_json()["risultati"][0]
    assert res["esito"] == "ripiego"
    assert res["ripieghi"] and all(r["modello_effettivo"] == GW._MODEL_SONNET + "-eff"
                                   and r["esito"] == "ripiego senza contenuto" for r in res["ripieghi"])


def test_route_chat_strumento_fallito_avviso_soppresso_ed_errore(monkeypatch, capsys, caplog):
    """Riallineamento alla #877 + P2-c: route_chat ingoia l'errore dello strumento, chiama avvisa_titolare e
    restituisce None (niente più GPT). Nel banco l'avviso NON parte (nessuna riga [AVVISO-TITOLARE], nessun
    evento errori_interni, nessuna riga in ai_usage_log, quindi niente in /admin/costi-ai) ma resta nel
    registro come «errore»: il caso non è mai «ok»."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    import motore as M
    import errori_interni as EI
    eventi, righe = [], []
    monkeypatch.setattr(EI, "registra", lambda *a, **k: eventi.append(a))
    monkeypatch.setattr(GW, "_log_db", lambda *a, **k: righe.append(a))
    monkeypatch.setattr(M, "esegui", lambda *a, **k: (_ for _ in ()).throw(ValueError("guasto")))
    monkeypatch.setattr(B, "_urlopen", lambda req, timeout=None: _Risposta(
        _msg("", model="m", tool=("calcola", {"calcolo": "x", "parametri": {}}))))
    caplog.set_level("DEBUG")
    with B.Sessione("sonnet") as s:
        out = GW.route_chat("Quanto sale per 1000 g di farina?", tools=[{"name": "calcola"}])
    assert out is None
    assert [(v["funzione"], v["esito"]) for v in s.registro] == [("_anthropic_call", "ok"), ("avvisa_titolare", "errore")]
    assert s.registro[1]["errore"]["tipo"] == "AvvisoTitolare" and s.registro[1]["codice"] == GW.AVVISO_SENZA_RISPOSTA
    assert eventi == [] and righe == []
    assert "AVVISO-TITOLARE" not in capsys.readouterr().out + caplog.text
    assert B.esito_dal_registro(s.registro, "ok", gateway=True) == "errore"
    GW.avvisa_titolare("prova_fuori")                       # fuori dalla sessione: identico, l'avviso parte
    assert len(eventi) == 1 and righe and righe[-1][2] == GW.ROUTE_AVVISO + "prova_fuori"


def test_route_chat_continuazione_dopo_un_ripiego_resta_sull_altro_modello(monkeypatch):
    """route_chat (modello del prodotto Sonnet → nel banco Opus): Opus vuoto, l'altro modello del prodotto (Haiku)
    chiede «calcola»; la continuazione (_continuazione_route_chat) parte da Haiku come nel prodotto: resta un
    ripiego su Haiku, non torna in silenzio al modello in prova."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    import motore as M
    monkeypatch.setattr(M, "esegui", lambda *a, **k: {"valore": 1})
    risposte = [_msg(""), _msg("", tool=("calcola", {"calcolo": "x", "parametri": {}})), _msg("Fatto.")]
    modelli = []

    def finta(req, timeout=None):
        modelli.append(json.loads(req.data)["model"])
        return _Risposta(risposte.pop(0))
    monkeypatch.setattr(B, "_urlopen", finta)
    with B.Sessione("opus") as s:
        out = GW.route_chat("Quanto sale per 1000 g di farina?", tools=[{"name": "calcola"}])
    assert out == "Fatto."
    assert modelli == [GW._MODEL_OPUS, GW._MODEL_HAIKU, GW._MODEL_HAIKU]
    assert [(r["chiamante"], r["modello_richiesto"]) for r in s.ripieghi] == [
        ("route_chat", GW._MODEL_HAIKU), ("_continuazione_route_chat", GW._MODEL_HAIKU)]
    assert B.esito_dal_registro(s.registro, "ok", gateway=True) == "ripiego"


def test_p2c_un_caso_del_banco_non_avvisa_mai_il_titolare(banco, monkeypatch, capsys, caplog):
    """P2-c dalla rotta: ricetta (route_chat) con risposte sempre vuote → il prodotto esaurisce la catena
    (modello in prova, altro modello Anthropic) e avviserebbe il titolare. Nel banco: nessun avviso, nessun
    evento, nessuna riga per /admin/costi-ai (la fixture fa fallire _log_db), esito «errore»."""
    c, _, api = banco
    import errori_interni as EI
    eventi = []
    monkeypatch.setattr(EI, "registra", lambda *a, **k: eventi.append(a))
    caplog.set_level("DEBUG")
    api.vuoto = True
    res = _esegui(c, [CASI["ricetta"]]).get_json()["risultati"][0]
    assert res["esito"] == "errore" and res["errore"]["tipo"] == "AvvisoTitolare", res
    assert eventi == [] and "AVVISO-TITOLARE" not in capsys.readouterr().out + caplog.text
    assert not any(v["funzione"] == "_log_db" for v in res["registro"])
    assert any(v["funzione"] == "avvisa_titolare" for v in res["registro"])
    assert res["ripieghi"] and res["ripieghi"][0]["modello_richiesto"] == GW._MODEL_HAIKU   # l'altro modello


# ───────── chat del banco: stessa catena del prodotto dopo la #877, ogni altro modello = ripiego ─────────

def test_chat_primo_giro_vuoto_altro_modello_e_ripiego(banco):
    """Primo giro come /chiedi/stream (GW.aperture_primo_giro): modello in prova vuoto → l'altro modello
    Anthropic collaudato (Sonnet per Opus). La chiamata va davvero a Sonnet, esito «ripiego», mai «ok»."""
    c, _, api = banco
    api.sequenza = [_msg(""), _msg("Risposta dell'altro modello.")]
    res = _esegui(c, [CASI["diagnosi"]], modello="opus").get_json()["risultati"][0]
    assert res["esito"] == "ripiego", res
    compiti = [x["payload"] for x in api.richieste if x["payload"].get("tools")]
    assert [p["model"] for p in compiti] == [GW._MODEL_OPUS, GW._MODEL_SONNET]
    assert res["passi_primo_giro"] == list(GW.PASSI_PRIMO_GIRO)
    assert res["uscita"] == "Risposta dell'altro modello."
    assert res["ripieghi"] == [{"funzione": "chat (chiamata diretta)", "giro": "primo", "passo": "altro_modello",
                                "modello_richiesto": GW._MODEL_SONNET, "modello_effettivo": GW._MODEL_SONNET + "-eff",
                                "esito": "ripiego"}]
    assert [v["modello"] for v in res["registro"] if v["funzione"] != "_anthropic_call"][-1] == GW._MODEL_SONNET + "-eff"


def test_chat_continuazione_vuota_poi_istruzione_esplicita_sul_modello_in_prova(banco, monkeypatch):
    """Continuazione dopo «calcola» come la #877: il turno dell'assistente tiene il testo scritto prima dello
    strumento (GW.messaggi_dopo_strumento); continuazione vuota → stessi messaggi + ISTRUZIONE_CONTINUAZIONE,
    senza strumenti, sullo STESSO modello in prova: esito «ok» (nessun altro modello)."""
    c, _, api = banco
    import motore as M
    monkeypatch.setattr(M, "esegui", lambda nome, par: {"valore": 640, "unita": "g"})
    api.sequenza = [_msg("Calcolo.", tool=("calcola", {"calcolo": "idratazione", "parametri": {"x": 1}})),
                    _msg(""), _msg("Servono 640 g d'acqua.")]
    res = _esegui(c, [CASI["domanda_lunga"]], modello="fable").get_json()["risultati"][0]
    assert res["esito"] == "ok", res
    compiti = [x["payload"] for x in api.richieste if not x["payload"]["messages"][0]["content"].startswith("Sei")]
    assert [p["model"] for p in compiti] == [B.MODELLO_FABLE] * 3
    assert all("tools" not in p for p in compiti[1:])
    assert compiti[1]["messages"][1]["content"][0] == {"type": "text", "text": "Calcolo."}
    assert compiti[2]["messages"][-1] == {"role": "user", "content": GW.ISTRUZIONE_CONTINUAZIONE["it"]}
    assert res["passi_continuazione"] == ["continuazione", "istruzione"] and res["ripieghi"] == []
    assert res["uscita"] == "Calcolo.Servono 640 g d'acqua."


def test_chat_continuazione_all_altro_modello_e_ripiego(banco, monkeypatch):
    c, _, api = banco
    import motore as M
    monkeypatch.setattr(M, "esegui", lambda nome, par: {"valore": 640, "unita": "g"})
    api.sequenza = [_msg("", tool=("calcola", {"calcolo": "idratazione", "parametri": {}})),
                    _msg(""), _msg(""), _msg("Dall'altro modello.")]
    res = _esegui(c, [CASI["domanda_lunga"]], modello="sonnet").get_json()["risultati"][0]
    assert res["esito"] == "ripiego", res
    compiti = [x["payload"] for x in api.richieste if not x["payload"]["messages"][0]["content"].startswith("Sei")]
    assert [p["model"] for p in compiti] == [GW._MODEL_SONNET] * 3 + [GW._MODEL_HAIKU]   # Sonnet → Haiku
    assert compiti[3]["messages"][-1]["content"] == GW.ISTRUZIONE_CONTINUAZIONE["it"]
    assert res["passi_continuazione"] == list(GW.PASSI_CONTINUAZIONE)
    assert [(r["giro"], r["passo"], r["modello_effettivo"]) for r in res["ripieghi"]] == [
        ("continuazione", "altro_modello", GW._MODEL_HAIKU + "-eff")]


def test_chat_tutto_vuoto_senza_contenuto_e_nessun_avviso(banco, monkeypatch, capsys):
    c, _, api = banco
    import errori_interni as EI
    eventi = []
    monkeypatch.setattr(EI, "registra", lambda *a, **k: eventi.append(a))
    api.vuoto = True
    res = _esegui(c, [CASI["diagnosi"]], modello="haiku").get_json()["risultati"][0]
    assert res["esito"] == "senza_contenuto" and res["esito"] != "ok"
    assert [r["modello_richiesto"] for r in res["ripieghi"]] == [GW._MODEL_SONNET]
    assert eventi == [] and "AVVISO-TITOLARE" not in capsys.readouterr().out


def test_p2_scadenza_interrompe_il_caso_senza_attese_cascata_ne_sentry(banco, monkeypatch):
    """P2-1: alla scadenza la sessione rifiuta subito ogni chiamata nuova: niente 2 s del gateway, niente
    cascata voce per voce, nessun evento Sentry per la scadenza."""
    c, _, api = banco
    import time as T
    import errori_interni as EI
    monkeypatch.setattr(T, "sleep", lambda s: pytest.fail("nessuna attesa del gateway nel banco"))
    eventi = []
    monkeypatch.setattr(EI, "registra", lambda *a, **k: eventi.append(a))
    ricetta = dict(RICETTA, applicazioni=[f"uso {i}" for i in range(30)])
    caso = {"id": "T9", "compito": "traduzione", "ricetta": ricetta, "lingua": "es"}

    def scade():                        # dopo la prima chiamata riuscita il tempo del caso è finito
        B._sessione().scadenza = 0
    api.dopo_compito = scade
    res = _esegui(c, [caso]).get_json()["risultati"][0]
    assert res["esito"] == "errore" and res["errore"]["tipo"] == "TempoEsaurito"
    assert len(api.richieste) == 1                                   # una chiamata, poi stop
    assert [v["esito"] for v in res["registro"]] == ["ok", "errore"]
    assert eventi == []                                              # scadenza: nessun Sentry


def test_p2_un_solo_evento_sentry_per_un_errore_del_fornitore(banco, monkeypatch):
    c, _, api = banco
    import errori_interni as EI
    eventi = []
    monkeypatch.setattr(EI, "registra", lambda *a, **k: eventi.append(a))
    api.errore = (404, json.dumps({"error": {"type": "not_found_error"}}).encode())
    res = _esegui(c, [CASI["traduzione"]], modello="fable").get_json()["risultati"][0]
    assert res["esito"] == "errore" and len(eventi) == 1


@pytest.mark.parametrize("corpo", ["[1]", '[{"modello": "opus"}]', "5", '"testo"', "non json"])
def test_p2_corpo_json_non_oggetto_400(banco, corpo):
    c, log, api = banco
    r = c.post("/admin/banco-prova/esegui", data=corpo, headers={**H, "Content-Type": "application/json"})
    assert r.status_code == 400 and log == [] and api.richieste == []


@pytest.mark.parametrize("compito", ["ricetta", "variante", "traduzione"])
def test_p2_prompt_registrato_anche_nel_percorso_del_gateway(banco, compito):
    """AI-7 «registra prompt»: ogni chiamata al modello porta il prompt inviato e la risposta."""
    c, _, api = banco
    res = _esegui(c, [CASI[compito]]).get_json()["risultati"][0]
    assert res["esito"] == "ok"
    inviati = [x["payload"]["messages"][-1]["content"] for x in api.richieste]
    registrati = [ch.get("prompt") for ch in res["chiamate"]]
    assert registrati == inviati and all(registrati)
    assert all("risposta" in ch for ch in res["chiamate"])


def test_p2_prompt_della_chat_registrato_per_intero(banco):
    c, _, api = banco
    res = _esegui(c, [CASI["diagnosi"]]).get_json()["risultati"][0]
    princ = [x["payload"] for x in api.richieste if x["payload"].get("tools")][0]
    assert res["prompt"] == princ["messages"][0]["content"] and res["sistema"] == princ["system"][0]["text"]


def test_p2_log_db_intercettato_nella_sessione(monkeypatch):
    """Difesa di riserva (P2-4): se il gateway scrive il registro costi dentro una sessione, _log_db non
    scrive. Il test fallisce se _log_db esce dalle funzioni intercettate."""
    scritti = []
    monkeypatch.setattr(GW, "_log_db", lambda *a, **k: scritti.append(a))
    B.installa()
    with B.Sessione("opus") as s:
        GW._log("anthropic", GW._MODEL_OPUS, "prova", 1.0, 10, 2)
    assert scritti == []
    assert {"funzione": "_log_db", "esito": "non scritto", "http": None, "modello": None} in s.registro
    GW._log("anthropic", GW._MODEL_OPUS, "prova", 1.0, 10, 2)          # fuori dalla sessione: identico
    assert len(scritti) == 1


class _StreamFinto:
    """Risposta in streaming finta per ai_gateway._anthropic_stream (righe SSE)."""
    def __init__(self):
        self._righe = [b'data: {"type": "message_start", "message": {"usage": {"input_tokens": 11, "output_tokens": 1}}}\n',
                       b'data: {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Ciao"}}\n',
                       b'data: {"type": "content_block_delta", "delta": {"type": "text_delta", "text": " ancora"}}\n']

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def __iter__(self):
        return iter(self._righe)


def test_p2a_stream_utente_chiuso_dal_gc_nel_thread_del_banco_non_perde_la_riga_costi(monkeypatch):
    """P2-a: lo stream di un utente (generatore di _anthropic_stream fermo a metà, in un ciclo di riferimenti)
    viene finalizzato dal GC ciclico nel thread del banco mentre la sessione è aperta. Il suo «finally» scrive la
    riga dei costi: deve arrivare a _log_db vero (la riga dell'utente non si perde) e non sporcare il registro
    del banco. Un contextvar o un controllo «esegui_caso nello stack» non bastano: il finalizzatore gira nel
    contesto e sopra lo stack del thread del banco."""
    import gc
    import urllib.request as U
    righe = []
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    monkeypatch.setattr(GW, "_log_db", lambda *a, **k: righe.append(a))
    monkeypatch.setattr(U, "urlopen", lambda req, timeout=None: _StreamFinto())
    monkeypatch.setattr(B, "_urlopen", lambda req, timeout=None: _Risposta(_msg("dal banco")))
    B.installa()

    def utente():                          # thread di una richiesta utente: lo stream resta a metà, in un ciclo
        g = GW._anthropic_stream(GW._MODEL_HAIKU, [{"role": "user", "content": "x"}])
        assert next(g) == {"tipo": "testo", "delta": "Ciao"}
        ciclo = {"g": g}
        ciclo["io"] = ciclo
    gc.collect()
    gc.disable()
    try:
        t = threading.Thread(target=utente, name="utente")
        t.start(); t.join()
        with B.Sessione("opus") as s:
            GW._anthropic_call(GW._MODEL_HAIKU, [{"role": "user", "content": "caso"}], max_tokens=5)
            gc.collect()                   # il GC ciclico gira nel thread del banco, a sessione aperta
            GW._log("anthropic", GW._MODEL_OPUS, "dal banco", 1.0, 1, 1)   # questa invece è del banco
    finally:
        gc.enable()
    assert [(r[1], r[2], r[4]) for r in righe] == [(GW._MODEL_HAIKU, "chiedi_stream", 11)]   # riga dell'utente
    assert [v["funzione"] for v in s.registro] == ["_anthropic_call", "_log_db"]          # solo il banco
    assert s.registro[1]["esito"] == "non scritto"


def _ingoia(volte):
    """Una funzione del prodotto finta che cattura BaseException (quindi anche CasoInterrotto) e restituisce
    un valore: le due difese di riserva della sessione devono reggere da sole (P2-b)."""
    def traduci(ricetta, lingua):
        for _ in range(volte):
            try:
                GW.route_fast("Translate: x")
            except BaseException:
                pass
        return {"nome": "tradotta"}
    return traduci


def test_p2b_esito_errore_dal_registro_anche_se_il_prodotto_ingoia_l_interruzione(banco, monkeypatch):
    """Difesa di riserva in esito_dal_registro: CasoInterrotto ingoiato, il prodotto restituisce un valore →
    l'esito resta «errore» perché il registro ha una chiamata fallita."""
    c, _, api = banco
    import builder
    monkeypatch.setattr(builder, "traduci_campi_ricetta", _ingoia(1))
    api.errore = (500, json.dumps({"error": {"type": "api_error"}}).encode())
    res = _esegui(c, [CASI["traduzione"]]).get_json()["risultati"][0]
    assert res["uscita"] == {"nome": "tradotta"}
    assert res["esito"] == "errore" and res["errore"]["http"] == 500


def test_p2b_dopo_l_interruzione_ogni_chiamata_e_rifiutata(banco, monkeypatch):
    """Difesa di riserva _rifiuta_se_interrotta: dopo l'interruzione (ingoiata) una chiamata nuova non parte."""
    c, _, api = banco
    import builder
    monkeypatch.setattr(builder, "traduci_campi_ricetta", _ingoia(3))
    api.errore = (529, json.dumps({"error": {"type": "overloaded_error"}}).encode())
    res = _esegui(c, [CASI["traduzione"]]).get_json()["risultati"][0]
    assert len(api.richieste) == 1
    assert [v["esito"] for v in res["registro"]] == ["errore", "rifiutata: caso già interrotto",
                                                      "rifiutata: caso già interrotto"]
    assert res["esito"] == "errore" and res["errore"]["http"] == 529


def test_p2d_risposta_200_malformata_conserva_il_codice_http(banco, monkeypatch):
    c, _, api = banco

    class _Malformata(_Risposta):
        def read(self):
            return b"<html>non json</html>"
    monkeypatch.setattr(B, "_urlopen", lambda req, timeout=None: _Malformata({}))
    res = _esegui(c, [CASI["traduzione"]]).get_json()["risultati"][0]
    assert res["esito"] == "errore" and res["errore"]["tipo"] == "JSONDecodeError"
    assert res["registro"][0]["http"] == 200 and res["http"] == [200]


def test_p1_1_pagina_al_massimo_2_casi_e_colonna_http():
    app = flask.Flask(__name__, template_folder=str(RADICE / "templates"))
    app.register_blueprint(R.bp_banco_prova)
    html = app.test_client().get("/admin/banco-prova").get_data(as_text=True)
    assert B.MAX_PER_CHIAMATA == 2
    assert '<option value="2" selected>2</option>' in html and '<option value="3"' not in html
    assert "<th>HTTP</th>" in html and "res.registro" in html


# ───────────────────────── gateway trasparente fuori dalla sessione ─────────────────────────

def test_fuori_dalla_sessione_il_gateway_e_identico(monkeypatch):
    visti = []

    def finta(model, messages, max_tokens=800, temperature=0, tools=None, system=None, timeout=45):
        visti.append((model, max_tokens, threading.current_thread().name))
        return {"content": []}, 1.0
    monkeypatch.setattr(GW, "_anthropic_call", finta)
    monkeypatch.setattr(GW, "_log_db", lambda *a, **k: visti.append("log"))
    B.installa()
    assert B.installato() and GW._anthropic_call.__wrapped__ is finta
    assert GW._anthropic_call("m", [], max_tokens=7) == ({"content": []}, 1.0)
    GW._log_db(1, 2, 3, 4, 5, 6, 7, 8)
    assert visti == [("m", 7, threading.current_thread().name), "log"]
    # un altro thread, mentre in questo è aperta una sessione: nessuna intercettazione là
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    monkeypatch.setattr(B, "_urlopen", lambda req, timeout=None: _Risposta(_msg("dal banco")))
    altro = []
    with B.Sessione("opus") as s:
        t = threading.Thread(target=lambda: altro.append(GW._anthropic_call("m2", [], max_tokens=9)), name="altro")
        t.start(); t.join()
        dentro, _ = GW._anthropic_call("m3", [{"role": "user", "content": "ciao"}], max_tokens=5)
    assert altro == [({"content": []}, 1.0)] and ("m2", 9, "altro") in visti
    assert _testo_di(dentro) == "dal banco" and s.chiamate[0]["modello_richiesto"] == B.modello_id("opus")
    assert ("m3", 5, threading.current_thread().name) not in visti


def _testo_di(data):
    return "".join(b.get("text", "") for b in data["content"])


def test_involucri_rimessi_se_qualcuno_li_toglie(monkeypatch):
    B.installa()
    monkeypatch.setattr(GW, "_gpt_chat", lambda *a, **k: "gpt")
    assert not B.installato()
    with pytest.raises(B.CasoInterrotto):
        with B.Sessione("haiku") as s:
            assert B.installato()
            GW._gpt_chat("x")                                      # bloccato e registrato
    assert s.ripieghi_bloccati and GW._gpt_chat("x") == "gpt"      # fuori: identico


def test_connessione_in_sola_lettura(monkeypatch):
    log = []

    class _Conn:
        def set_session(self, **k):
            log.append(("sessione", k))

        def close(self):
            log.append("chiusa")
    monkeypatch.setenv("DATABASE_URL", "postgresql://finto")
    monkeypatch.setattr(R.psycopg2, "connect", lambda url: _Conn())
    db, chiudi = R._db_sola_lettura()
    assert log == [("sessione", {"readonly": True, "autocommit": True})]
    chiudi()
    assert log[-1] == "chiusa"


# ───────────────────────── segreti, pagina, perimetro ─────────────────────────

def test_nessun_segreto_nei_log_ne_nella_risposta(banco, capsys, caplog):
    c, _, api = banco
    caplog.set_level("DEBUG")
    r = _esegui(c, [CASI["diagnosi"], CASI["ricetta"]])
    api.errore = (401, json.dumps({"error": {"type": "authentication_error", "message": CHIAVE_API}}).encode())
    r2 = _esegui(c, [CASI["traduzione"]])
    cattura = capsys.readouterr()
    tutto = cattura.out + cattura.err + caplog.text + r.get_data(as_text=True) + r2.get_data(as_text=True)
    assert SEGRETO not in tutto and CHIAVE_API not in tutto
    assert all(x["headers"].get("X-api-key") == CHIAVE_API for x in api.richieste)   # la chiave va solo all'API


def test_pagina_senza_dati_con_campo_chiave():
    app = flask.Flask(__name__, template_folder=str(RADICE / "templates"))
    app.register_blueprint(R.bp_banco_prova)
    r = app.test_client().get("/admin/banco-prova")
    assert r.status_code == 200 and "noindex" in r.headers["X-Robots-Tag"] and r.headers["Cache-Control"] == "no-store"
    html = r.get_data(as_text=True)
    assert 'id="sec"' in html and 'type="password"' in html and "'X-Admin-Secret':chiave" in html
    assert "localStorage" not in html and "sessionStorage" not in html and "?s=" not in html
    for m in B.NOMI_MODELLI:
        assert f'<option value="{m}">' in html
    assert ".innerHTML = '" not in html.replace("$('righe').innerHTML = ''", "")   # testo dell'API solo via textContent


def test_registrato_nell_app_e_escluso_dal_log_delle_richieste_lente():
    import app as A
    regole = {r.rule: r for r in A.app.url_map.iter_rules()}
    assert "POST" in regole["/admin/banco-prova/esegui"].methods
    assert "/admin/banco-prova" in regole
    src = (RADICE / "app.py").read_text(encoding="utf-8")
    assert "'/admin/collaudo-esteso', '/admin/banco-prova')): oss.log_write('WARN'" in src


def _sorgenti():
    for p in RADICE.rglob("*"):
        if p.is_file() and p.suffix in (".py", ".html", ".js") and not any(
                x in p.parts for x in (".git", "tests", "node_modules", ".claude")):
            yield str(p.relative_to(RADICE)), p


def test_nessun_modulo_pubblico_importa_il_banco():
    ammessi = {"app.py": {"routes.banco_prova"}, "routes/banco_prova.py": {"banco_prova"}}
    for rel, p in _sorgenti():
        if p.suffix != ".py":
            continue
        try:
            albero = ast.parse(p.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        for n in ast.walk(albero):
            nomi = []
            if isinstance(n, ast.Import):
                nomi = [a.name for a in n.names]
            elif isinstance(n, ast.ImportFrom):
                mod = n.module or ""
                nomi = [mod] if "banco_prova" in mod else [f"{mod}.{a.name}" for a in n.names]
            for nome in nomi:
                if "banco_prova" in nome:
                    assert nome in ammessi.get(rel, set()), f"{rel} importa {nome}"


def test_il_banco_non_tocca_le_domande_sigillate_ne_contiene_casi():
    for f in ("banco_prova.py", "routes/banco_prova.py", "templates/admin-banco-prova.html"):
        t = (RADICE / f).read_text(encoding="utf-8")
        assert "verifica_selezione" not in t and "giro2" not in t and "collaudo_esteso_domande" not in t, f
    assert not list(RADICE.glob("data/*banco*"))                  # i casi non stanno nel repository
