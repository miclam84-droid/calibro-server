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
        self.coda_chat = []

    def __call__(self, req, timeout=None):
        assert req.full_url == B.URL_ANTHROPIC
        p = json.loads(req.data)
        self.richieste.append({"payload": p, "timeout": timeout, "headers": dict(req.header_items())})
        primo = p["messages"][0]["content"]
        primo = primo if isinstance(primo, str) else ""
        if primo.startswith("Sei un estrattore di concetti"):
            return _Risposta(_msg("risotto, amido", model=p["model"] + "-eff"))
        if self.errore:
            codice, corpo = self.errore
            raise urllib.error.HTTPError(B.URL_ANTHROPIC, codice, "x", {}, io.BytesIO(corpo))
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
    """Il prompt della variante contiene «ricalcola»: route_chat lo manda a Claude (mai a GPT-4o-mini)."""
    c, _, api = banco
    madre = {"nome": "Panino semplice", "ingredienti": [{"nome": "pane"}], "punto_critico": "freschezza"}
    caso = {"id": "V2", "compito": "variante", "ricetta_madre": madre, "modifica": "rendilo vegano"}
    res = _esegui(c, [caso], modello="fable").get_json()["risultati"][0]
    assert res["esito"] == "ok" and res["ripieghi_bloccati"] == []
    assert api.richieste[-1]["payload"]["model"] == B.MODELLO_FABLE


def test_ripiego_su_gpt_bloccato_e_registrato(monkeypatch):
    """route_chat manda a GPT-4o-mini i prompt senza unità di misura: nella sessione il ripiego è
    bloccato e registrato, e la chiamata va al modello in prova."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    monkeypatch.setattr(GW, "_openai_call", lambda *a, **k: pytest.fail("nessuna chiamata a OpenAI"))
    monkeypatch.setattr(B, "_urlopen", lambda req, timeout=None: _Risposta(_msg("da Claude", model=json.loads(req.data)["model"])))
    with B.Sessione("sonnet") as s:
        out = GW.route_chat("Dimmi una curiosità sul pane.")
    assert out == "da Claude"
    assert s.ripieghi_bloccati == [{"funzione": "_gpt_chat", "nota": "il prodotto qui avrebbe chiamato GPT-4o-mini"}]
    assert s.chiamate[0]["modello_richiesto"] == GW._MODEL_SONNET


# ───────────────────────── errori e tempi ─────────────────────────

def test_errore_del_fornitore_riportato_nella_chat(banco):
    c, _, api = banco
    api.errore = (404, json.dumps({"type": "error", "error": {"type": "not_found_error", "message": "model: x"}}).encode())
    res = _esegui(c, [CASI["diagnosi"]], modello="fable").get_json()["risultati"][0]
    assert res["esito"] == "errore"
    assert res["errore"]["http"] == 404 and res["errore"]["tipo_fornitore"] == "not_found_error"
    assert "message" not in json.dumps(res["errore"])            # solo il tipo, mai il corpo


def test_errore_del_fornitore_visibile_anche_se_il_prodotto_lo_nasconde(banco, monkeypatch):
    """Nel percorso del gateway il prodotto risponde con un errore generico: il banco mostra comunque
    l'errore di ogni chiamata."""
    c, _, api = banco
    import time as T
    monkeypatch.setattr(T, "sleep", lambda s: None)              # il nuovo tentativo del gateway
    api.errore = (529, json.dumps({"error": {"type": "overloaded_error"}}).encode())
    res = _esegui(c, [CASI["ricetta"]]).get_json()["risultati"][0]
    assert res["esito"] == "errore_prodotto"
    assert res["errori_chiamate"] and all(e["http"] == 529 for e in res["errori_chiamate"])


def test_tempo_per_caso_rispettato(banco, monkeypatch):
    _, _, api = banco
    import time as T
    monkeypatch.setattr(T, "sleep", lambda s: None)              # il nuovo tentativo del gateway
    res = B.esegui_caso(None, B.valida_caso(CASI["traduzione"]), "opus", tempo=0)   # la traduzione non legge il db
    assert res["errori_chiamate"] and {e["tipo"] for e in res["errori_chiamate"]} == {"TempoEsaurito"}
    assert api.richieste == []                                    # nessuna chiamata partita
    c = banco[0]
    monkeypatch.setattr(B, "TEMPO_PER_CASO", 0)                   # dalla rotta, col valore del modulo
    res = _esegui(c, [CASI["diagnosi"]]).get_json()["risultati"][0]
    assert res["esito"] == "errore" and res["errore"]["tipo"] == "TempoEsaurito" and api.richieste == []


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
    with B.Sessione("haiku") as s:
        assert B.installato() and GW._gpt_chat("x") is None       # bloccato e registrato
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
