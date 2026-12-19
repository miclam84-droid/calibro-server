"""Chiusura delle rotte pubbliche con AI (problemi trovati scrivendo la specifica del tetto di
spesa, docs/sprint3/SPEC-TETTO-SPESA-AI-30-EURO.md, «fuori perimetro»).

1) /nodo con un id che non esiste nel grafo: 404 e NESSUNA chiamata AI.
2) genera-ricetta e twist con salva=true: serve un utente autenticato (401 altrimenti), e il
   controllo è PRIMA della generazione AI. Senza salva la generazione resta com'è.
3) /v1/quality-eval: strumento interno, chiave admin SOLO nell'header X-Admin-Secret.
4) Rotte pubbliche AI senza limitatore: stesso limitatore di abbina/quiz/supporto
   (utils.entro_limite_ai_pubblico → _check_rate_limit_ai con utils.ip_client()), budget
   separato per rotta, 429 con messaggio, nessuna chiamata AI oltre il limite.

Nessun Postgres, nessuna rete, nessuna AI vera: tutto finto (mock)."""
import base64
import copy
import io
import json
import urllib.request

import flask
import pytest

import ai_gateway
import builder
import db
import routes.admin as admin
import routes.api as api
import routes.chat as chat
import routes.menu_builder as mb
import utils
import verificatore_ricette

LIMITE = 5   # per processo: 10 // 2 processi gunicorn (fissati a 2 nella fixture)
SEGRETO = "segreto-di-prova-1234567890"


def _h(ip="1.2.3.4", dev=None, xff_client=None, **extra):
    # come arriva dall'edge di Railway: X-Real-IP = IP vero; xff_client = parte scritta dal client
    h = {"X-Real-IP": ip, "X-Forwarded-For": (xff_client + ", " + ip) if xff_client else ip}
    if dev:
        h["X-Device-Id"] = dev
    h.update(extra)
    return h


@pytest.fixture(autouse=True)
def _limitatore_pulito(monkeypatch):
    monkeypatch.setattr(utils, "_rate_store_ai", {})
    monkeypatch.setattr(utils, "_worker_gunicorn", lambda: 2, raising=False)
    monkeypatch.delenv("IP_PROXY_FIDATI", raising=False)
    monkeypatch.delenv("IP_FONTE", raising=False)


# ───────────────────────── db finti ─────────────────────────
class _Ris:
    def __init__(self, uno=None, tanti=None):
        self._uno, self._tanti = uno, (tanti or [])

    def fetchone(self):
        return self._uno

    def fetchall(self):
        return list(self._tanti)


class GrafoFinto:
    """Il grafo come lo vede /nodo: solo la SELECT del nodo per id conta."""
    def __init__(self, nodi):
        self.nodi = nodi

    def execute(self, sql, params=()):
        if sql.strip().startswith("SELECT * FROM nodes WHERE id="):
            # copia nuova a ogni lettura, come una riga letta dal database
            return _Ris(copy.deepcopy(self.nodi.get(params[0])))
        return _Ris()


class CursoreFinto:
    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, params=None):
        self.conn.sql.append(sql)

    def fetchone(self):
        return None

    def fetchall(self):
        return []

    def close(self):
        pass


class ConnFinta:
    def __init__(self):
        self.sql = []

    def cursor(self):
        return CursoreFinto(self)

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass

    def scritture_ricette(self):
        return [s for s in self.sql if "INSERT INTO ricette" in s]


# ───────────────────────── 1) /nodo ─────────────────────────
NODO_CACHE = {"id": "fen-maillard", "name": "Maillard", "type": "Fenomeno",
              "data": {"risposta_cache_it": "Spiegazione già pronta."}}
NODO_SENZA_CACHE = {"id": "fen-emulsione", "name": "Emulsione", "type": "Fenomeno", "data": {}}


@pytest.fixture
def nodo(monkeypatch):
    stato = {"ai": 0}

    def ai(*a, **k):
        stato["ai"] += 1
        return "risposta AI"

    grafo = GrafoFinto({"fen-maillard": NODO_CACHE, "fen-emulsione": NODO_SENZA_CACHE})
    monkeypatch.setattr(chat, "carica_grafo", lambda: grafo)
    monkeypatch.setattr(chat, "chiedi_mistral", ai)
    monkeypatch.setattr(chat, "cerca_contesto", lambda d, t: {"fenomeni": [
        {"id": "fen-x", "name": t, "data": {}, "collegamenti": []}]})
    monkeypatch.setattr(chat, "costruisci_prompt", lambda *a, **k: "prompt")
    monkeypatch.setattr(chat, "log_evento", lambda *a, **k: None)
    app = flask.Flask(__name__)
    app.register_blueprint(chat.bp)
    stato["client"] = app.test_client()
    return stato


def test_nodo_inesistente_404_senza_ai(nodo):
    r = nodo["client"].post("/nodo", json={"id": "fen-inventato-xyz"}, headers=_h())
    assert r.status_code == 404
    d = r.get_json()
    assert d["errore"] == "nodo_non_trovato"
    assert d["risposta"] is None and d["nota"]      # il frontend mostra la nota (renderNota)
    assert nodo["ai"] == 0


def test_nodo_inesistente_molte_volte_mai_ai(nodo):
    for i in range(30):
        assert nodo["client"].post("/nodo", json={"id": f"inventato-{i}"}, headers=_h()).status_code == 404
    assert nodo["ai"] == 0


def test_nodo_in_cache_nessun_limite_nessuna_ai(nodo):
    for _ in range(LIMITE * 3):
        r = nodo["client"].post("/nodo", json={"id": "fen-maillard"}, headers=_h())
        assert r.status_code == 200
        assert r.get_json()["risposta"] == "Spiegazione già pronta."
    assert nodo["ai"] == 0


def test_nodo_senza_cache_oltre_il_limite_429_senza_ai(nodo):
    for _ in range(LIMITE):
        assert nodo["client"].post("/nodo", json={"id": "fen-emulsione"}, headers=_h()).status_code == 200
    assert nodo["ai"] == LIMITE
    r = nodo["client"].post("/nodo", json={"id": "fen-emulsione"}, headers=_h())
    assert r.status_code == 429
    d = r.get_json()
    assert d["errore"] == "troppe_richieste" and "Aspetta" in d["messaggio"]
    assert d["risposta"] is None and d["nota"] == d["messaggio"]
    assert nodo["ai"] == LIMITE
    # le schede già in cache restano aperte anche a limite raggiunto
    assert nodo["client"].post("/nodo", json={"id": "fen-maillard"}, headers=_h()).status_code == 200


# ───────────────────────── 2) salva con accesso ─────────────────────────
TOKEN_OK = "tok-valido"
RIGA_MADRE = {"id": "ric-1", "nome": "Tiramisù", "disciplina": "pasticceria", "descrizione": "",
              "ingredienti": "[]", "fenomeni": "[]", "tecniche": "[]", "numeri": "{}",
              "punto_critico": ""}


class RicetteFinte:
    def execute(self, sql, params=()):
        if "FROM ricette WHERE id=" in sql:
            return _Ris(tanti=[RIGA_MADRE] if params[0] == "ric-1" else [])
        return _Ris()


@pytest.fixture
def ricette(monkeypatch):
    stato = {"ai": 0, "conn": ConnFinta()}

    def genera(*a, **k):
        stato["ai"] += 1
        return {"nome": "Torta di prova", "ingredienti": [], "procedimento": []}

    monkeypatch.setattr(builder, "genera_ricetta", genera)
    monkeypatch.setattr(builder, "genera_twist", genera)
    monkeypatch.setattr(verificatore_ricette, "verifica_ricetta", lambda *a, **k: {"ok": True})
    monkeypatch.setattr(db, "carica_grafo", lambda: RicetteFinte())
    monkeypatch.setattr(db, "_get_conn", lambda: stato["conn"])
    monkeypatch.setattr(db, "_release_conn", lambda c: None)
    monkeypatch.setattr(api, "_utente_da_token", lambda tok: 7 if tok == TOKEN_OK else None)
    app = flask.Flask(__name__)
    app.register_blueprint(api.bp)
    stato["client"] = app.test_client()
    return stato


ROTTE_SALVA = [
    ("/v1/genera-ricetta", {"richiesta": "un dolce al cioccolato"}),
    ("/v1/ricetta/ric-1/twist", {"modifica": "rendi vegano"}),
]


@pytest.mark.parametrize("path,corpo", ROTTE_SALVA)
def test_salva_senza_accesso_401_prima_dell_ai(ricette, path, corpo):
    r = ricette["client"].post(path, json=dict(corpo, salva=True), headers=_h())
    assert r.status_code == 401
    d = r.get_json()
    assert d["errore"] == "autenticazione_richiesta" and "accedere" in d["messaggio"]
    assert ricette["ai"] == 0                       # niente generazione sprecata
    assert ricette["conn"].scritture_ricette() == []


@pytest.mark.parametrize("path,corpo", ROTTE_SALVA)
def test_salva_con_token_non_valido_401(ricette, path, corpo):
    r = ricette["client"].post(path, json=dict(corpo, salva=True), headers=_h(**{"X-Token": "falso"}))
    assert r.status_code == 401
    assert ricette["conn"].scritture_ricette() == []


@pytest.mark.parametrize("path,corpo", ROTTE_SALVA)
def test_salva_con_accesso_scrive(ricette, path, corpo):
    r = ricette["client"].post(path, json=dict(corpo, salva=True), headers=_h(**{"X-Token": TOKEN_OK}))
    assert r.status_code == 200
    assert r.get_json()["_salvata"] is True
    assert len(ricette["conn"].scritture_ricette()) == 1


@pytest.mark.parametrize("path,corpo", ROTTE_SALVA)
def test_salva_con_token_nel_corpo_scrive(ricette, path, corpo):
    r = ricette["client"].post(path, json=dict(corpo, salva=True, token=TOKEN_OK), headers=_h())
    assert r.status_code == 200
    assert len(ricette["conn"].scritture_ricette()) == 1


@pytest.mark.parametrize("path,corpo", ROTTE_SALVA)
def test_senza_salva_generazione_invariata(ricette, path, corpo):
    r = ricette["client"].post(path, json=corpo, headers=_h())
    assert r.status_code == 200
    assert r.get_json()["nome"] == "Torta di prova"
    assert ricette["ai"] == 1
    assert ricette["conn"].scritture_ricette() == []


# ───────────────────────── 3) quality-eval ─────────────────────────
@pytest.fixture
def qeval(monkeypatch):
    stato = {"ai": 0}

    def giudice(*a, **k):
        stato["ai"] += 1
        return '{"voto_globale": 8}'

    monkeypatch.setenv("ADMIN_SECRET", SEGRETO)
    monkeypatch.setattr(ai_gateway, "route_chat", giudice)
    app = flask.Flask(__name__)
    app.register_blueprint(admin.bp)
    stato["client"] = app.test_client()
    return stato


QE = {"domanda": "d", "risposta": "r", "attesa": "a"}


def test_quality_eval_senza_chiave_403_senza_ai(qeval):
    r = qeval["client"].post("/v1/quality-eval", json=QE, headers=_h())
    assert r.status_code == 403
    assert qeval["ai"] == 0


def test_quality_eval_chiave_nell_url_non_vale(qeval):
    r = qeval["client"].post("/v1/quality-eval?s=" + SEGRETO, json=QE, headers=_h())
    assert r.status_code == 403
    assert qeval["ai"] == 0


def test_quality_eval_chiave_sbagliata_403(qeval):
    r = qeval["client"].post("/v1/quality-eval", json=QE, headers=_h(**{"X-Admin-Secret": "no"}))
    assert r.status_code == 403
    assert qeval["ai"] == 0


def test_quality_eval_senza_admin_secret_configurato_403(qeval, monkeypatch):
    monkeypatch.delenv("ADMIN_SECRET", raising=False)
    r = qeval["client"].post("/v1/quality-eval", json=QE, headers=_h(**{"X-Admin-Secret": ""}))
    assert r.status_code == 403
    assert qeval["ai"] == 0


def test_quality_eval_chiave_nell_header_funziona(qeval):
    r = qeval["client"].post("/v1/quality-eval", json=QE, headers=_h(**{"X-Admin-Secret": SEGRETO}))
    assert r.status_code == 200
    assert r.get_json()["voto_globale"] == 8
    assert qeval["ai"] == 1


# ───────────────────────── 4) limitatore sulle rotte pubbliche AI ─────────────────────────
class _RispostaOpenAI:
    def __init__(self, corpo):
        self._b = json.dumps(corpo).encode()

    def read(self):
        return self._b


@pytest.fixture
def pubbliche(monkeypatch):
    stato = {"ai": 0}

    def conta(valore):
        def f(*a, **k):
            stato["ai"] += 1
            return valore
        return f

    def urlopen(*a, **k):
        stato["ai"] += 1
        return _RispostaOpenAI({"choices": [{"message": {"content": "{}"}}], "usage": {}})

    monkeypatch.setenv("OPENAI_API_KEY", "chiave-finta")
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(ai_gateway, "route_quality", conta('{"filosofia_riassunto": "x"}'))
    monkeypatch.setattr(ai_gateway, "route_fast", conta("Rosso Giardino"))
    monkeypatch.setattr(ai_gateway, "route_vision", conta('{"ingredienti": [{"nome": "limone", "confidenza": 0.9}]}'))
    monkeypatch.setattr(ai_gateway, "_log", lambda *a, **k: None)
    monkeypatch.setattr(builder, "genera_twist", conta({"nome": "Variante"}))
    monkeypatch.setattr(db, "carica_grafo", lambda: RicetteFinte())
    monkeypatch.setattr(db, "_get_conn", lambda: ConnFinta())
    monkeypatch.setattr(db, "_release_conn", lambda c: None)
    app = flask.Flask(__name__)
    app.register_blueprint(api.bp)
    app.register_blueprint(mb.bp_menu)
    stato["client"] = app.test_client()
    return stato


_IMG = base64.b64encode(b"\xff\xd8\xff finta").decode()
ROTTE_LIMITATE = [
    ("filosofia", "/v1/menu/filosofia", {"vibe": "trattoria"}),
    ("naming", "/v1/menu/naming", {"ingredienti": ["fragola", "basilico"], "disciplina": "bar"}),
    ("riconosci", "/v1/menu/riconosci-ingredienti", {"immagini_b64": [_IMG]}),
    ("diagnosi", "/v1/diagnosi", {"sintomo": "la maionese impazzisce"}),
    ("composer", "/v1/composer/simula", {"variabile": "idratazione", "da_valore": "60", "a_valore": "70"}),
    ("galileo", "/v1/assistente/galileo", {"domanda": "ciao", "account_id": "acc-1"}),
    ("twist", "/v1/ricetta/ric-1/twist", {"modifica": "rendi vegano"}),
]
IDS = [r[0] for r in ROTTE_LIMITATE]


@pytest.mark.parametrize("nome,path,corpo", ROTTE_LIMITATE, ids=IDS)
def test_oltre_il_limite_429_senza_ai(pubbliche, nome, path, corpo):
    c = pubbliche["client"]
    for _ in range(LIMITE):
        r = c.post(path, json=corpo, headers=_h())
        assert r.status_code != 429
    ai_prima = pubbliche["ai"]
    assert ai_prima >= LIMITE                      # l'AI (finta) è stata chiamata davvero
    r = c.post(path, json=corpo, headers=_h())
    assert r.status_code == 429
    d = r.get_json()
    assert d["errore"] == "troppe_richieste" and "Aspetta" in d["messaggio"]
    assert pubbliche["ai"] == ai_prima             # nessuna chiamata AI in più


@pytest.mark.parametrize("nome,path,corpo", ROTTE_LIMITATE, ids=IDS)
def test_x_forwarded_for_scritto_dal_client_non_aggira(pubbliche, nome, path, corpo):
    c = pubbliche["client"]
    for i in range(LIMITE):
        c.post(path, json=corpo, headers=_h(xff_client=f"6.6.6.{i}", dev=f"d{i}"))
    r = c.post(path, json=corpo, headers=_h(xff_client="6.6.6.99", dev="nuovo"))
    assert r.status_code == 429


def test_budget_separato_per_rotta_e_da_chiedi(pubbliche):
    c = pubbliche["client"]
    for _ in range(LIMITE):
        c.post("/v1/menu/naming", json={"ingredienti": ["a", "b"]}, headers=_h())
    assert c.post("/v1/menu/naming", json={"ingredienti": ["a", "b"]}, headers=_h()).status_code == 429
    # un'altra rotta ha il suo budget
    assert c.post("/v1/menu/filosofia", json={"vibe": "x"}, headers=_h()).status_code == 200
    # il budget di /chiedi (chiavi "ip:..."/"dev:..." senza prefisso) non è stato toccato
    assert not any(k.startswith(("ip:", "dev:")) for k in utils._rate_store_ai)
    assert any(k.startswith("naming:ip:") for k in utils._rate_store_ai)


def test_riconosci_multipart_conta_anche_lui(pubbliche):
    c = pubbliche["client"]
    for _ in range(LIMITE):
        c.post("/v1/menu/riconosci-ingredienti", headers=_h(),
               data={"immagini": (io.BytesIO(b"\xff\xd8\xff"), "f.jpg", "image/jpeg")},
               content_type="multipart/form-data")
    r = c.post("/v1/menu/riconosci-ingredienti", headers=_h(),
               data={"immagini": (io.BytesIO(b"\xff\xd8\xff"), "f.jpg", "image/jpeg")},
               content_type="multipart/form-data")
    assert r.status_code == 429
    assert r.get_json()["messaggio"]   # foto-nuovo.html e matter.js mostrano «messaggio»
