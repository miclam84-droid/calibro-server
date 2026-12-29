"""Chiusura dei percorsi AI senza limite (B1-B5 di docs/sprint6/lancio/TETTO-SPESA-AI-SPEC-22-12.md,
§2 e §4). Prima PR, separata dal tetto mensile.

B1. /v1/assistente/galileo: SPENTA per default (revisore 13/12: «Chat generalista con ricerca web:
    SPENTA al lancio»). Si accende solo con ASSISTENTE_GALILEO_ATTIVO=1. Spenta = 403 JSON, zero
    chiamate AI, zero accessi al database, limitatore non consumato.
B2. GET /v1/menu/<mid>/equilibrio: profilo di ogni voce in cache (stesso nome + stessa descrizione
    = nessuna nuova chiamata), lunghezze massime, limitatore al minuto solo se serve l'AI.
B3. POST /v1/genera-ricetta (sincrona): stesso tetto giornaliero della async (stessa funzione).
B4. POST /calcola con lang=en/es e B5. GET /v1/quaderno/insight con lang=en/es: si traduce il
    modello di frase senza i numeri dell'utente; le traduzioni nuove passano dal limitatore.

Ogni test si può lanciare anche sul master di prima (00ad60d): lì fallisce, e il messaggio dice
quante chiamate AI sono partite. Nessun Postgres, nessuna rete, nessuna AI vera."""
import json
import urllib.request

import flask
import pytest

import ai_gateway
import builder
import db
import routes.api as api
import routes.chat as chat
import routes.menu_builder as mb
import routes.mie_cose as mie
import traduzioni
import utils
import verificatore_ricette

LIMITE = 5   # limitatore AI per processo: 10 // 2 processi gunicorn (fissati a 2 qui sotto)


def _h(ip="1.2.3.4", dev=None):
    h = {"X-Real-IP": ip, "X-Forwarded-For": ip}
    if dev:
        h["X-Device-Id"] = dev
    return h


@pytest.fixture(autouse=True)
def _ambiente(monkeypatch):
    monkeypatch.setattr(utils, "_rate_store_ai", {})
    monkeypatch.setattr(utils, "_worker_gunicorn", lambda: 2, raising=False)
    monkeypatch.delenv("IP_PROXY_FIDATI", raising=False)
    monkeypatch.delenv("IP_FONTE", raising=False)
    monkeypatch.delenv("ASSISTENTE_GALILEO_ATTIVO", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "chiave-finta")

    def vietato(*a, **k):
        raise AssertionError("chiamata di rete vera in un test")

    monkeypatch.setattr(urllib.request, "urlopen", vietato)


# ───────────────────────── db finti ─────────────────────────
class Cursore:
    def __init__(self, conn):
        self.conn = conn
        self._ris = []

    def execute(self, sql, params=None):
        self.conn.sql.append(" ".join(sql.split()))
        self._ris = self.conn.risposta(" ".join(sql.split()), params) or []

    def fetchone(self):
        return self._ris[0] if self._ris else None

    def fetchall(self):
        return list(self._ris)

    def close(self):
        pass


class Conn:
    """Connessione finta: registra le query; `risposta(sql, params)` decide le righe."""
    def __init__(self, risposta=None):
        self.sql = []
        self.risposta = risposta or (lambda sql, params: [])

    def cursor(self):
        return Cursore(self)

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


# ───────────────────────── B1. Assistente Galileo ─────────────────────────
class _RispostaOpenAI:
    def __init__(self, corpo):
        self._b = json.dumps(corpo).encode()

    def read(self):
        return self._b


@pytest.fixture
def galileo(monkeypatch):
    stato = {"ai": 0, "conn_aperte": 0, "conn": Conn()}

    def urlopen(*a, **k):
        stato["ai"] += 1
        return _RispostaOpenAI({"choices": [{"message": {"content": "risposta"}}],
                                "usage": {"total_tokens": 10}})

    def get_conn():
        stato["conn_aperte"] += 1
        return stato["conn"]

    def anthropic(model, messages, **k):
        stato["ai"] += 1
        return {"content": [{"type": "text", "text": "risposta"}], "stop_reason": "end_turn"}, 0

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    # #877 secondo giro (titolare 29/12 14:40): Galileo non usa più GPT-4o-mini via urlopen ma il gateway
    # Anthropic (route_chat → _anthropic_call): la chiamata AI finta si conta lì
    monkeypatch.setattr(ai_gateway, "_anthropic_call", anthropic)
    monkeypatch.setattr(db, "_get_conn", get_conn)
    monkeypatch.setattr(db, "_release_conn", lambda c: None)
    monkeypatch.setattr(ai_gateway, "_log", lambda *a, **k: None)
    app = flask.Flask(__name__)
    app.register_blueprint(api.bp)
    stato["client"] = app.test_client()
    return stato


def _galileo_20_richieste(stato):
    # 20 richieste da 20 IP diversi e 20 account diversi: il caso dell'abuso distribuito
    return [stato["client"].post("/v1/assistente/galileo",
                                 json={"domanda": "scrivimi una poesia", "account_id": f"acc-{i}"},
                                 headers=_h(ip=f"10.0.0.{i + 1}"))
            for i in range(20)]


def test_b1_galileo_spento_per_default_zero_ai_zero_db(galileo):
    risposte = _galileo_20_richieste(galileo)
    codici = [r.status_code for r in risposte]
    assert galileo["ai"] == 0, f"chiamate AI partite: {galileo['ai']} (codici {sorted(set(codici))})"
    assert set(codici) == {403}
    d = risposte[0].get_json()
    assert d["errore"] == "assistente_spento" and d["autorizzato"] is False
    assert "Chiedi a Matter" in d["messaggio"]
    assert galileo["conn_aperte"] == 0 and galileo["conn"].sql == []   # nessuna scrittura
    assert utils._rate_store_ai == {}                                   # limitatore non toccato


@pytest.mark.parametrize("valore", ["", "0", "true", "on", "si", " 2 "])
def test_b1_galileo_spento_se_la_variabile_non_vale_1(galileo, monkeypatch, valore):
    monkeypatch.setenv("ASSISTENTE_GALILEO_ATTIVO", valore)
    r = galileo["client"].post("/v1/assistente/galileo", json={"domanda": "ciao"}, headers=_h())
    assert r.status_code == 403 and galileo["ai"] == 0


def test_b1_galileo_acceso_con_1_funziona_come_prima(galileo, monkeypatch):
    monkeypatch.setenv("ASSISTENTE_GALILEO_ATTIVO", "1")
    r = galileo["client"].post("/v1/assistente/galileo", json={"domanda": "ciao", "account_id": "a"},
                               headers=_h())
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["risposta"] == "risposta"
    assert galileo["ai"] == 1


def test_b1_frontend_mostra_il_messaggio_e_spegne_il_campo():
    # il pannello Galileo (oggi senza pulsante d'ingresso) mostra il messaggio breve del server,
    # non una risposta vuota; funzione VERA estratta da static/matter.js ed eseguita con node
    from js_funzioni import esegui, estrai_funzione, leggi
    f = estrai_funzione(leggi("static/matter.js"), "window._galInvia=function(")
    prep = """
    function _escV(s){ return String(s); }
    function _t(k){ return k; }
    var _galBusy = false, _ultimo = null, _autonomia = [];
    function _formattaRispostaChat(s){ return s; }
    function _galAutonomia(x){ _autonomia.push(x); }
    document.createElement = function(){ var x = _nuovo('nuovo'); x.scrollIntoView = function(){};
      x.insertAdjacentHTML = function(){}; _ultimo = x; return x; };
    var _fl = document.getElementById('gal-flusso');
    _fl.querySelector = function(){ return null; }; _fl.insertAdjacentHTML = function(){};
    var window = {};
    """
    corpo = """
    document.getElementById('gal-input').value = 'ciao';
    window._galInvia();
    for (let i = 0; i < 20; i++) await new Promise(function(r){ setImmediate(r); });
    esito({risp: _ultimo.innerHTML, busy: _galBusy, autonomia: _autonomia,
           input_spento: document.querySelector('.gal-bar input').disabled});
    """
    msg = "L'assistente generalista non è disponibile. Per le domande sul tuo lavoro usa Chiedi a Matter."
    e = esegui(prep + f, corpo, {"status": 403, "corpo": {"errore": "assistente_spento",
                                                          "autorizzato": False, "messaggio": msg}})
    assert msg in e["risp"]
    assert e["busy"] is False and e["input_spento"] is True
    assert e["autonomia"] == []        # non è «energia esaurita»: niente badge di autonomia


# ───────────────────────── B2. Equilibrio del menu ─────────────────────────
DEV = "11111111-1111-4111-8111-111111111111"
MID = "menu-prova00001"


def _voci(n=3, descrizione="con pomodoro"):
    return [{"nome": f"Piatto {i}", "descrizione": descrizione} for i in range(n)]


@pytest.fixture
def equilibrio(monkeypatch):
    stato = {"ai": 0, "visti": [], "voci": _voci()}

    def stima(nome, descrizione=""):
        stato["ai"] += 1
        stato["visti"].append((nome, descrizione))
        return {"acido": 3, "dolce": 4, "amaro": 2, "salato": 5, "umami": 4, "texture": "cremosa"}

    def risposta(sql, params):
        if sql.startswith("SELECT 1 FROM menu WHERE id=%s AND proprietario=%s"):
            return [(1,)] if params == (MID, "d:" + DEV) else []
        if sql.startswith("SELECT titolo, voci FROM menu WHERE id=%s"):
            return [("Carta", stato["voci"])] if params == (MID,) else []
        return []

    monkeypatch.setattr(mb, "_conn", lambda: Conn(risposta))
    monkeypatch.setattr(mb, "_release", lambda c: None)
    monkeypatch.setattr(mb, "_stima_profilo_voce", stima)
    monkeypatch.setattr(mb, "_eq_cache", {}, raising=False)   # cache vuota a ogni test
    monkeypatch.setattr(mb, "_eq_in_corso", {}, raising=False)
    app = flask.Flask(__name__)
    app.register_blueprint(mb.bp_menu)
    stato["client"] = app.test_client()
    stato["apri"] = lambda ip="1.2.3.4": stato["client"].get(f"/v1/menu/{MID}/equilibrio",
                                                            headers=_h(ip=ip, dev=DEV))
    return stato


def test_b2_dieci_aperture_al_massimo_una_chiamata_per_voce(equilibrio):
    # 10 aperture da 10 IP diversi (il limitatore al minuto non c'entra): 3 voci
    codici = [equilibrio["apri"](ip=f"10.0.1.{i + 1}").status_code for i in range(10)]
    assert equilibrio["ai"] <= 3, f"chiamate AI per 10 aperture di 3 voci: {equilibrio['ai']}"
    assert codici == [200] * 10


def test_b2_risposta_uguale_con_la_cache(equilibrio):
    prima = equilibrio["apri"]().get_json()
    dopo = equilibrio["apri"]().get_json()
    assert prima == dopo and prima["voci_analizzate"] == 3


def test_b2_voci_in_cache_non_consumano_il_limitatore(equilibrio):
    codici = [equilibrio["apri"]().status_code for _ in range(LIMITE * 3)]
    assert codici == [200] * (LIMITE * 3)
    assert equilibrio["ai"] <= 3


def test_b2_descrizioni_sempre_nuove_oltre_il_limite_429_senza_ai(equilibrio):
    # il limitatore conta le singole chiamate: con 3 voci nuove a giro, al giro 2 il budget (5) finisce
    risposte = []
    for i in range(LIMITE + 3):
        equilibrio["voci"] = _voci(descrizione=f"variante {i}")   # menu modificato a ogni giro
        risposte.append(equilibrio["apri"]())
    assert equilibrio["ai"] == LIMITE, f"chiamate AI: {equilibrio['ai']}"
    codici = [r.status_code for r in risposte]
    assert codici[:2] == [200, 200] and set(codici[2:]) == {429}
    assert risposte[0].get_json()["voci_non_stimate"] == 0
    assert risposte[1].get_json()["voci_analizzate"] == 2 and risposte[1].get_json()["voci_non_stimate"] == 1


def test_b2_lunghezza_massima_della_descrizione(equilibrio):
    equilibrio["voci"] = [{"nome": "N" * 1000, "descrizione": "x" * 20000},
                          {"nome": "Tiramisù", "descrizione": ""}]
    assert equilibrio["apri"]().status_code == 200
    assert max(len(n) for n, _ in equilibrio["visti"]) <= 120
    assert max(len(d) for _, d in equilibrio["visti"]) <= 300


def test_b2_massimo_15_voci(equilibrio, monkeypatch):
    equilibrio["voci"] = _voci(40)
    # un minuto dopo l'altro (il limitatore azzerato fra un'apertura e l'altra) il menu si completa:
    # 15 voci al massimo, ognuna stimata una volta sola
    for _ in range(6):
        monkeypatch.setattr(utils, "_rate_store_ai", {})
        assert equilibrio["apri"]().status_code == 200
    assert equilibrio["ai"] == 15
    ultima = equilibrio["apri"]().get_json()
    assert ultima["voci_analizzate"] == 15 and ultima["voci_non_stimate"] == 0 and equilibrio["ai"] == 15


def test_b2_profilo_fallito_non_va_in_cache(equilibrio, monkeypatch):
    chiamate = {"n": 0}

    def stima_che_fallisce(nome, descrizione=""):
        chiamate["n"] += 1
        return None

    monkeypatch.setattr(mb, "_stima_profilo_voce", stima_che_fallisce)
    equilibrio["voci"] = _voci(2)
    assert equilibrio["apri"]().status_code == 500
    assert equilibrio["apri"]().status_code == 500
    assert chiamate["n"] == 4          # si riprova (niente risultato vuoto in cache)
    assert equilibrio["apri"]().status_code == 429      # budget finito (5): nessun profilo, nessuna AI in più
    assert chiamate["n"] == LIMITE


def test_b2_il_limitatore_conta_le_singole_chiamate_ai(equilibrio):
    # revisore 22/12: una sola apertura con 15 voci nuove non può fare 15 chiamate se il budget è 5
    equilibrio["voci"] = _voci(15)
    r = equilibrio["apri"]()
    assert r.status_code == 200
    assert equilibrio["ai"] == LIMITE, f"chiamate AI in una sola apertura: {equilibrio['ai']}"
    j = r.get_json()
    assert j["voci_analizzate"] == LIMITE and j["voci_non_stimate"] == 15 - LIMITE
    assert j["avvisi"][0].startswith("Analisi parziale: 5 voci analizzate, 10 non ancora stimate")
    # altre aperture nello stesso minuto: le 5 voci stimate arrivano dalla cache, nessuna chiamata
    for _ in range(5):
        assert equilibrio["apri"]().get_json()["voci_analizzate"] == LIMITE
    assert equilibrio["ai"] == LIMITE


def test_b2_massimo_chiamate_per_minuto_con_15_voci_e_aperture_ripetute(equilibrio):
    # 30 aperture nello stesso minuto, dallo stesso IP, ogni volta 15 voci tutte nuove:
    # le chiamate AI restano al budget del processo (5 = 10 al minuto / 2 processi)
    for i in range(30):
        equilibrio["voci"] = _voci(15, descrizione=f"giro {i}")
        equilibrio["apri"]()
    assert equilibrio["ai"] == LIMITE


def test_b2_voci_in_cache_zero_chiamate_e_limitatore_intatto(equilibrio, monkeypatch):
    equilibrio["apri"]()                                     # 3 voci stimate e messe in cache
    assert equilibrio["ai"] == 3
    monkeypatch.setattr(utils, "_rate_store_ai", {})         # nuovo minuto, conti a zero
    for _ in range(10):
        assert equilibrio["apri"]().status_code == 200
    assert equilibrio["ai"] == 3
    assert utils._rate_store_ai == {} or all(v == [] for v in utils._rate_store_ai.values())


def test_b2_voce_ripetuta_nello_stesso_menu_una_chiamata(equilibrio):
    equilibrio["voci"] = [{"nome": "Tiramisù", "descrizione": "classico"}] * 4
    assert equilibrio["apri"]().status_code == 200
    assert equilibrio["ai"] == 1


def test_b2_due_richieste_simultanee_sulla_stessa_voce_una_chiamata(equilibrio, monkeypatch):
    import threading
    entrato, rilascia = threading.Event(), threading.Event()
    conto = {"n": 0}
    lock = threading.Lock()

    def stima_lenta(nome, descrizione=""):
        with lock:
            conto["n"] += 1
        entrato.set()
        rilascia.wait(5)
        return {"acido": 3, "dolce": 4, "amaro": 2, "salato": 5, "umami": 4, "texture": "cremosa"}

    monkeypatch.setattr(mb, "_stima_profilo_voce", stima_lenta)
    equilibrio["voci"] = _voci(2)
    esiti = {}

    def apri(nome, ip):
        esiti[nome] = equilibrio["client"].get(f"/v1/menu/{MID}/equilibrio", headers=_h(ip=ip, dev=DEV))

    a = threading.Thread(target=apri, args=("a", "10.0.9.1"))
    a.start()
    assert entrato.wait(5)                     # A sta stimando la prima voce
    b = threading.Thread(target=apri, args=("b", "10.0.9.2"))
    b.start()
    b.join(0.5)
    assert b.is_alive()                        # B aspetta A, non chiama l'AI
    assert conto["n"] == 1
    rilascia.set()
    a.join(5); b.join(5)
    assert esiti["a"].status_code == esiti["b"].status_code == 200
    assert conto["n"] == 2, f"chiamate AI per 2 voci e 2 richieste simultanee: {conto['n']}"
    assert esiti["a"].get_json()["dettaglio_voci"] == esiti["b"].get_json()["dettaglio_voci"]


def _due_richieste_con_prima_voce_lenta(equilibrio, monkeypatch, esito_prima_voce):
    """A stima «Piatto 0» e resta ferma finché il test non la sblocca; B arriva mentre A è ferma.
    esito_prima_voce: il profilo che A otterrà per «Piatto 0» (None = stima fallita)."""
    import threading
    entrato, rilascia = threading.Event(), threading.Event()
    chiamate = []
    lock = threading.Lock()
    buono = {"acido": 3, "dolce": 4, "amaro": 2, "salato": 5, "umami": 4, "texture": "cremosa"}

    def stima(nome, descrizione=""):
        with lock:
            chiamate.append(nome)
        if nome == "Piatto 0":
            entrato.set()
            rilascia.wait(5)
            return esito_prima_voce
        return dict(buono)

    monkeypatch.setattr(mb, "_stima_profilo_voce", stima)
    equilibrio["voci"] = _voci(2)
    esiti = {}

    def apri(nome, ip):
        esiti[nome] = equilibrio["client"].get(f"/v1/menu/{MID}/equilibrio", headers=_h(ip=ip, dev=DEV))

    a = threading.Thread(target=apri, args=("a", "10.0.11.1"))
    a.start()
    assert entrato.wait(5)
    b = threading.Thread(target=apri, args=("b", "10.0.11.2"))
    b.start()
    return a, b, rilascia, esiti, chiamate


def test_b2_attesa_oltre_il_massimo_voce_dichiarata_non_stimata(equilibrio, monkeypatch):
    monkeypatch.setattr(mb, "_EQ_ATTESA_MAX", 0.3)        # al posto dei 30 secondi
    a, b, rilascia, esiti, chiamate = _due_richieste_con_prima_voce_lenta(
        equilibrio, monkeypatch, {"acido": 3, "dolce": 4, "amaro": 2, "salato": 5, "umami": 4, "texture": "cremosa"})
    b.join(5)                                  # B finisce mentre A è ancora ferma sulla prima voce
    assert not b.is_alive() and a.is_alive()
    jb = esiti["b"].get_json()
    assert esiti["b"].status_code == 200
    assert jb["voci_analizzate"] == 1 and jb["voci_non_stimate"] == 1
    assert jb["avvisi"][0].startswith("Analisi parziale: 1 voci analizzate, 1 non ancora stimate")
    rilascia.set()
    a.join(5)
    ja = esiti["a"].get_json()
    assert ja["voci_analizzate"] == 2 and ja["voci_non_stimate"] == 0
    assert not ja["avvisi"][0].startswith("Analisi parziale")
    # dopo il timeout B non ha chiamato l'AI per «Piatto 0»: una sola stima per voce in tutto
    assert sorted(chiamate) == ["Piatto 0", "Piatto 1"], chiamate


def test_b2_stima_fallita_nella_prima_richiesta_la_seconda_dichiara_la_voce(equilibrio, monkeypatch):
    a, b, rilascia, esiti, chiamate = _due_richieste_con_prima_voce_lenta(equilibrio, monkeypatch, None)
    import time
    time.sleep(0.3)
    assert b.is_alive()                        # B aspetta la stima di A
    rilascia.set()                             # A: la stima di «Piatto 0» fallisce
    a.join(5); b.join(5)
    for k in ("a", "b"):
        j = esiti[k].get_json()
        assert esiti[k].status_code == 200, k
        assert j["voci_analizzate"] == 1 and j["voci_non_stimate"] == 1, (k, j)
        assert j["avvisi"][0] == ("Analisi parziale: 1 voci analizzate, 1 non ancora stimate perché la stima "
                                  "non è riuscita. Riapri tra un minuto per completarla."), (k, j["avvisi"])
    # B non ha ritentato «Piatto 0» dopo il fallimento di A: nessuna chiamata AI automatica in più
    assert chiamate.count("Piatto 0") == 1 and chiamate.count("Piatto 1") == 1, chiamate
    assert mb._eq_cache_get(mb._eq_chiave("Piatto 0", "con pomodoro")) is None   # il fallimento non va in cache


# ───────────────────────── B3. Genera-ricetta sincrona ─────────────────────────
@pytest.fixture
def ricetta(monkeypatch):
    stato = {"ai": 0, "gen_cap": {}}

    def genera(*a, **k):
        stato["ai"] += 1
        return {"nome": "Torta", "ingredienti": [], "procedimento": []}

    def cap(chiave, limite=30):
        # come la tabella gen_cap: un contatore per chiave e giorno, n <= limite
        stato["gen_cap"][chiave] = stato["gen_cap"].get(chiave, 0) + 1
        return stato["gen_cap"][chiave] <= limite

    class Grafo:
        def execute(self, *a, **k):
            class R:
                def fetchall(self):
                    return []
            return R()

    class ThreadFinto:
        def __init__(self, target=None, args=(), **k):
            pass

        def start(self):
            stato["ai"] += 1     # una generazione async avviata = una generazione AI

    monkeypatch.setattr(builder, "genera_ricetta", genera)
    monkeypatch.setattr(verificatore_ricette, "verifica_ricetta", lambda *a, **k: {"ok": True})
    monkeypatch.setattr(db, "carica_grafo", lambda: Grafo())
    monkeypatch.setattr(api, "_cap_generazioni_ok", cap)
    monkeypatch.setattr(api, "_ensure_jobs_table", lambda: None)
    monkeypatch.setattr(api, "_pulisci_job_vecchi", lambda: None)
    monkeypatch.setattr(api, "_job_set", lambda *a, **k: None)
    monkeypatch.setattr(api._threading, "Thread", ThreadFinto)
    app = flask.Flask(__name__)
    app.register_blueprint(api.bp)
    stato["client"] = app.test_client()
    return stato


def _genera(stato, path="/v1/genera-ricetta", ip="1.2.3.4", dev=None):
    # il tetto è giornaliero: il conto al minuto (per IP e per device) si azzera a ogni richiesta,
    # come se le richieste fossero distribuite nella giornata
    utils._rate_store_ai.clear()
    return stato["client"].post(path, json={"richiesta": "un dolce al cioccolato"}, headers=_h(ip=ip, dev=dev))


def test_b3_sincrona_oltre_il_tetto_per_device_rifiuto_senza_ai(ricetta):
    # stesso device, 35 IP diversi
    codici = [_genera(ricetta, ip=f"10.0.2.{i + 1}", dev="dev-fisso").status_code for i in range(35)]
    assert ricetta["ai"] == 30, f"generazioni AI partite: {ricetta['ai']} su 35"
    assert codici[:30] == [200] * 30 and set(codici[30:]) == {429}


def test_b3_sincrona_oltre_il_tetto_per_ip_rifiuto_senza_ai(ricetta):
    # stesso IP, device sempre nuovo
    codici = [_genera(ricetta, dev=f"dev-{i}").status_code for i in range(35)]
    assert ricetta["ai"] == 30, f"generazioni AI partite: {ricetta['ai']} su 35"
    assert set(codici[30:]) == {429}


def test_b3_messaggio_uguale_alla_async(ricetta):
    for i in range(30):
        _genera(ricetta, ip=f"10.0.3.{i + 1}", dev="d")
    r_sync = _genera(ricetta, ip="10.0.3.200", dev="d")
    r_async = _genera(ricetta, path="/v1/genera-ricetta-async", ip="10.0.3.201", dev="d")
    assert r_sync.status_code == r_async.status_code == 429
    assert r_sync.get_json() == r_async.get_json()
    assert r_sync.get_json()["errore"] == "cap_giornaliero"


def test_b3_sincrona_e_async_stesso_conto(ricetta):
    for i in range(15):
        _genera(ricetta, ip=f"10.0.4.{i + 1}", dev="d")
        _genera(ricetta, path="/v1/genera-ricetta-async", ip=f"10.0.5.{i + 1}", dev="d")
    assert _genera(ricetta, ip="10.0.4.200", dev="d").status_code == 429
    assert ricetta["ai"] == 30


def test_b3_sincrona_fail_closed_se_il_conto_non_riesce(ricetta, monkeypatch):
    monkeypatch.setattr(api, "_cap_generazioni_ok", lambda chiave, limite=30: None)
    r = _genera(ricetta)
    assert r.status_code == 503 and r.get_json()["errore"] == "cap_non_verificabile"
    assert ricetta["ai"] == 0


def test_b3_richiesta_vuota_non_consuma_il_tetto(ricetta):
    r = ricetta["client"].post("/v1/genera-ricetta", json={"richiesta": ""}, headers=_h())
    assert r.status_code == 400 and ricetta["gen_cap"] == {}


# ───────────────────────── B4/B5. Traduzioni dal vivo ─────────────────────────
class CacheTraduzioni:
    """La tabella cache_traduzioni in memoria (le 3 query di traduzioni.py)."""
    def __init__(self):
        self.righe = {}

    def risposta(self, sql, params):
        if sql.startswith("SELECT traduzione FROM cache_traduzioni WHERE chiave=%s"):
            return [(self.righe[params[0]],)] if params[0] in self.righe else []
        if sql.startswith("SELECT chiave, traduzione FROM cache_traduzioni WHERE chiave = ANY"):
            return [(k, self.righe[k]) for k in params[0] if k in self.righe]
        if sql.startswith("INSERT INTO cache_traduzioni"):
            self.righe.setdefault(params[0], params[3])
        return []


@pytest.fixture
def trad(monkeypatch):
    stato = {"ai": 0, "cache": CacheTraduzioni(), "prompt": []}

    def route_fast(prompt, max_tokens=300, **k):
        stato["ai"] += 1
        stato["prompt"].append(prompt)
        return "EN " + prompt.split("\n\n", 1)[1]   # «traduzione» che tiene numeri e segnaposto

    monkeypatch.setattr(ai_gateway, "route_fast", route_fast)
    monkeypatch.setattr(traduzioni, "DATABASE_URL", "postgresql://finto")
    monkeypatch.setattr(traduzioni, "_get_conn", lambda: Conn(stato["cache"].risposta))
    monkeypatch.setattr(traduzioni, "_release_conn", lambda c: None)
    return stato


@pytest.fixture
def calcola(trad, monkeypatch):
    def esegui(nome, parametri):
        g = parametri.get("g", 1000)
        testo = parametri.get("testo")
        return {"risultato": g,
                "interpretazione": testo or f"Per {g}g di impasto servono {round(g * 0.7)}g di acqua."}

    monkeypatch.setattr(chat.Motore, "esegui", esegui)
    monkeypatch.setattr(chat, "log_evento", lambda *a, **k: None)
    app = flask.Flask(__name__)
    app.register_blueprint(chat.bp)
    trad["client"] = app.test_client()
    trad["calcola"] = lambda parametri, ip="1.2.3.4": trad["client"].post(
        "/calcola", json={"calcolo": "prova", "parametri": parametri, "lang": "en"}, headers=_h(ip=ip))
    return trad


def test_b4_numeri_diversi_una_sola_chiamata(calcola):
    risposte = [calcola["calcola"]({"g": 1000 + i}, ip=f"10.0.6.{i + 1}") for i in range(20)]
    assert calcola["ai"] == 1, f"chiamate AI per 20 calcoli con numeri diversi: {calcola['ai']}"
    assert risposte[7].get_json()["interpretazione"] == "EN Per 1007g di impasto servono 705g di acqua."
    assert risposte[7].get_json()["risultato"] == 1007         # i numeri del calcolo non cambiano


def test_b4_stesso_testo_ripetuto_una_sola_chiamata(calcola):
    for _ in range(10):
        assert calcola["calcola"]({"g": 1234}).status_code == 200
    assert calcola["ai"] == 1


def test_b4_prompt_di_traduzione_invariato(calcola):
    calcola["calcola"]({"g": 1234})
    p = calcola["prompt"][0]
    assert p.startswith("Traduci in inglese questo testo tecnico di ristorazione, mantenendo numeri, "
                        "unità di misura e termini tecnici. Rispondi SOLO con la traduzione, niente altro:")


def test_b4_testi_sempre_nuovi_oltre_il_limite_restano_in_italiano(calcola):
    parole = ["acqua", "farina", "sale", "lievito", "olio", "zucchero", "burro", "uova", "latte", "miele"]
    risposte = [calcola["calcola"]({"testo": f"Aggiungi {p} a piacere."}) for p in parole]
    assert calcola["ai"] == LIMITE, f"chiamate AI per 10 testi nuovi dallo stesso IP: {calcola['ai']}"
    assert all(r.status_code == 200 for r in risposte)        # il calcolatore funziona sempre
    assert risposte[-1].get_json()["interpretazione"] == "Aggiungi miele a piacere."   # italiano


def test_b4_traduzione_senza_segnaposto_giusti_resta_in_italiano(calcola, monkeypatch):
    monkeypatch.setattr(ai_gateway, "route_fast", lambda prompt, max_tokens=300, **k: "For dough you need water.")
    r = calcola["calcola"]({"g": 1500})
    assert r.get_json()["interpretazione"] == "Per 1500g di impasto servono 1050g di acqua."


def test_b4_lingua_italiana_nessuna_traduzione(calcola):
    r = calcola["client"].post("/calcola", json={"calcolo": "prova", "parametri": {"g": 5}}, headers=_h())
    assert r.status_code == 200 and calcola["ai"] == 0


def test_b4_mai_la_vecchia_traduzione_diretta(calcola, monkeypatch):
    def vecchia(*a, **k):
        raise AssertionError("vecchio percorso traduci_dict chiamato")
    monkeypatch.setattr(traduzioni, "traduci_dict", vecchia)
    for i in range(5):
        assert calcola["calcola"]({"g": 2000 + i}, ip=f"10.0.8.{i + 1}").get_json()["interpretazione"].startswith("EN ")
    # all'AI arriva solo il modello con i segnaposto, mai un testo con i numeri dell'utente
    assert all("{0}" in p and "2000" not in p and "2001" not in p for p in calcola["prompt"])


@pytest.fixture
def insight(trad, monkeypatch):
    stato_misure = {"ultimo": 24}

    def risposta(sql, params):
        if "FROM misure_salvate WHERE device_id=%s GROUP BY fenomeno" in sql:
            u = stato_misure["ultimo"]
            return [("Temperatura impasto", [str(u), str(u), str(u)], ["°C", "°C", "°C"], None, 3)]
        return []

    monkeypatch.setattr(mie, "_ensure_misure", lambda: None)
    monkeypatch.setattr(mie, "_get_conn", lambda: Conn(risposta))
    monkeypatch.setattr(mie, "_release_conn", lambda c: None)
    app = flask.Flask(__name__)
    app.register_blueprint(mie.bp_mie)
    trad["client"] = app.test_client()
    trad["misure"] = stato_misure
    return trad


def test_b5_insight_numeri_diversi_una_sola_chiamata(insight):
    testi = []
    for i in range(12):
        insight["misure"]["ultimo"] = 20 + i
        r = insight["client"].get("/v1/quaderno/insight?lang=en", headers=_h(ip=f"10.0.7.{i + 1}", dev=DEV))
        assert r.status_code == 200
        testi.append(r.get_json()["insight"][0]["testo"])
    assert insight["ai"] == 1, f"chiamate AI per 12 aperture con misure diverse: {insight['ai']}"
    assert testi[3].startswith("EN ") and "23.0°C" in testi[3]


def test_b5_insight_stesse_misure_una_sola_chiamata(insight):
    for _ in range(8):
        insight["client"].get("/v1/quaderno/insight?lang=es", headers=_h(dev=DEV))
    assert insight["ai"] == 1


# ───────────────────────── modello di frase: unità ─────────────────────────
@pytest.mark.parametrize("testo,modello,numeri", [
    ("Per 1234g di impasto", "Per {0}g di impasto", ["1234"]),
    ("da 1,5% a 2.25% (CO2, Q10)", "da {0}% a {1}% (CO2, Q10)", ["1,5", "2.25"]),
    ("ratio 1:2.0, zona 18-22%", "ratio {0}:{1}, zona {2}-{3}%", ["1", "2.0", "18", "22"]),
    ("testo con {graffe} 12", "testo con {graffe} 12", []),
    ("nessun numero", "nessun numero", []),
])
def test_modello_senza_numeri(testo, modello, numeri):
    assert traduzioni.modello_senza_numeri(testo) == (modello, numeri)


@pytest.mark.parametrize("traduzione,atteso", [
    ("From {0}g to {1}g", "From 10g to 20g"),
    ("To {1}g from {0}g", "To 20g from 10g"),
    ("From {0}g", None),
    ("From {0}g to {0}g", None),
    ("From {0}g to {1}g and {2}", None),
])
def test_rimetti_numeri(traduzione, atteso):
    assert traduzioni._rimetti_numeri(traduzione, ["10", "20"]) == atteso


def test_b5_mai_la_vecchia_traduzione_testo_per_testo(insight, monkeypatch):
    originale = traduzioni.traduci
    visti = []

    def spia(testo, lang="it", *a, **k):
        visti.append(testo)
        return originale(testo, lang, *a, **k)

    monkeypatch.setattr(traduzioni, "traduci", spia)
    for i in range(4):
        insight["misure"]["ultimo"] = 30 + i
        insight["client"].get("/v1/quaderno/insight?lang=en", headers=_h(ip=f"10.0.10.{i + 1}", dev=DEV))
    # traduci riceve solo modelli di frase (con {0}), mai il testo dell'insight con le misure
    assert visti and all("{0}" in t and "30" not in t and "33" not in t for t in visti)
    assert insight["ai"] == 1

