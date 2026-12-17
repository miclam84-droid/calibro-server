"""Pagine pubbliche (direzione approvata dal revisore 16-17/12): /quiz/<nodo>.

Prima: una semplice apertura GET di un nodo senza quiz in cache chiamava l'AI
(una chiamata per nodo e per lingua, qualsiasi stringa di lingua).
Dopo: il GET serve SOLO la cache; se manca risponde pronto=False e il frontend
mostra «Genera», che fa POST sullo stesso percorso, con limite per IP e X-Device-Id.

Niente Postgres: connessione finta con quiz_cache e nodes in memoria;
la chiamata AI (_genera_quiz) e' un finto che conta le chiamate."""
import json

import flask
import pytest

import routes.lezione as lezione
import utils

# Limite AI per processo (correzione 17/12): 10 // 2 processi gunicorn = 5 per processo,
# cosi' sommando i processi non si superano 10 generazioni al minuto.
LIMITE = 5

QUIZ = {"domanda": "Quanto sale?", "opzioni": ["2%", "5%", "10%"], "corretta": 0,
        "spiegazione": "2 g ogni 100 g."}


class _CursoreFinto:
    def __init__(self, stato):
        self.stato = stato
        self._riga = None

    def execute(self, sql, params=()):
        s = " ".join(sql.split())
        if s.startswith("SELECT quiz_json FROM quiz_cache"):
            v = self.stato["cache"].get(tuple(params))
            self._riga = (v,) if v is not None else None
        elif s.startswith("SELECT id, name, data FROM nodes"):
            n = self.stato["nodi"].get(params[0])
            self._riga = (params[0], n["name"], n["data"]) if n else None
        elif s.startswith("SELECT id FROM nodes"):
            self._riga = (params[0],) if params[0] in self.stato["nodi"] else None
        elif s.startswith("INSERT INTO quiz_cache"):
            self.stato["cache"].setdefault((params[0], params[1]), params[2])

    def fetchone(self):
        return self._riga

    def close(self):
        pass


class _ConnFinta:
    def __init__(self, stato):
        self.stato = stato

    def cursor(self):
        return _CursoreFinto(self.stato)

    def commit(self):
        pass

    def rollback(self):
        pass


@pytest.fixture
def ambiente(monkeypatch):
    stato = {
        "cache": {("fen-osmosi", "it"): json.dumps(QUIZ)},
        "nodi": {"fen-osmosi": {"name": "Osmosi", "data": "{}"},
                 "fen-maillard": {"name": "Maillard", "data": "{}"}},
    }
    chiamate_ai = []

    def ai_finta(nome, target, scheda, lang="it"):
        chiamate_ai.append((nome, lang))
        return dict(QUIZ, domanda="Domanda su " + nome)

    monkeypatch.setattr(lezione, "DATABASE_URL", "postgres://finto")
    monkeypatch.setattr(lezione, "_get_conn", lambda: _ConnFinta(stato))
    monkeypatch.setattr(lezione, "_release_conn", lambda c: None)
    monkeypatch.setattr(lezione, "_genera_quiz", ai_finta)
    monkeypatch.setattr(lezione, "_scheda_lang", lambda nd, lang: "scheda di prova")
    monkeypatch.setattr(lezione, "_numero_bersaglio", lambda nd: "150 °C")
    monkeypatch.setattr(utils, "_rate_store", {})
    monkeypatch.setattr(utils, "_rate_store_ai", {})
    # 2 processi gunicorn come in gunicorn.conf.py
    monkeypatch.setattr(utils, "_worker_gunicorn", lambda: 2, raising=False)
    monkeypatch.delenv("IP_PROXY_FIDATI", raising=False)
    app = flask.Flask(__name__)
    app.register_blueprint(lezione.bp)
    return app.test_client(), stato, chiamate_ai


def test_get_senza_cache_non_chiama_ai(ambiente):
    client, stato, chiamate_ai = ambiente
    for url in ("/quiz/fen-maillard", "/quiz/fen-maillard?lang=en", "/quiz/fen-osmosi?lang=es"):
        r = client.get(url)
        assert r.status_code == 200
        d = r.get_json()
        assert d["quiz"] is None
        assert d["pronto"] is False
        assert d["generabile"] is True
    assert chiamate_ai == []
    assert ("fen-maillard", "it") not in stato["cache"]


def test_get_lingua_inventata_non_apre_nuova_voce(ambiente):
    client, stato, chiamate_ai = ambiente
    d = client.get("/quiz/fen-osmosi?lang=zz-abuso").get_json()
    assert d["quiz"]["domanda"] == QUIZ["domanda"]   # servito dalla cache 'it'
    assert chiamate_ai == []
    assert len(stato["cache"]) == 1


def test_get_nodo_inesistente_non_generabile(ambiente):
    client, _, chiamate_ai = ambiente
    d = client.get("/quiz/fen-che-non-esiste").get_json()
    assert d["quiz"] is None and d["generabile"] is False
    assert chiamate_ai == []


def test_get_dalla_cache_utente_legittimo(ambiente):
    # non regressione: passa anche su master (stesso contratto per l'utente legittimo)
    client, _, chiamate_ai = ambiente
    d = client.get("/quiz/fen-osmosi?lang=it").get_json()
    q = d["quiz"]
    assert q["domanda"] == QUIZ["domanda"]
    assert sorted(q["opzioni"]) == sorted(QUIZ["opzioni"])
    assert q["opzioni"][q["corretta"]] == "2%"
    assert chiamate_ai == []


def test_post_esplicito_genera_una_volta_e_poi_cache(ambiente):
    client, stato, chiamate_ai = ambiente
    h = {"X-Device-Id": "dev-1"}
    r = client.post("/quiz/fen-maillard?lang=en", headers=h)
    assert r.status_code == 200
    assert r.get_json()["quiz"]["domanda"] == "Domanda su Maillard"
    assert chiamate_ai == [("Maillard", "en")]
    assert ("fen-maillard", "en") in stato["cache"]
    # secondo POST e GET equivalenti: dalla cache, nessuna nuova chiamata
    assert client.post("/quiz/fen-maillard?lang=en", headers=h).status_code == 200
    d = client.get("/quiz/fen-maillard?lang=en").get_json()
    assert d["quiz"]["domanda"] == "Domanda su Maillard"
    assert chiamate_ai == [("Maillard", "en")]


def test_post_nodo_inesistente_404_senza_ai(ambiente):
    client, _, chiamate_ai = ambiente
    r = client.post("/quiz/fen-che-non-esiste")
    assert r.status_code == 404
    assert chiamate_ai == []


def test_oltre_il_limite_429_senza_ai_stesso_device(ambiente):
    client, _, chiamate_ai = ambiente
    h = {"X-Device-Id": "dev-1"}
    for _ in range(LIMITE):
        assert client.post("/quiz/fen-osmosi", headers=h).status_code == 200  # dalla cache
    r = client.post("/quiz/fen-maillard", headers=h)
    assert r.status_code == 429
    assert r.get_json()["errore"] == "rate_limit"
    assert chiamate_ai == []


def test_oltre_il_limite_429_cambiando_device_stesso_ip(ambiente):
    client, _, chiamate_ai = ambiente
    for i in range(LIMITE):
        assert client.post("/quiz/fen-osmosi", headers={"X-Device-Id": "dev-%d" % i}).status_code == 200
    r = client.post("/quiz/fen-maillard", headers={"X-Device-Id": "dev-nuovo"})
    assert r.status_code == 429
    assert chiamate_ai == []


def test_get_non_consuma_il_limite(ambiente):
    client, _, _ = ambiente
    for _ in range(LIMITE + 5):
        assert client.get("/quiz/fen-osmosi").status_code == 200
    assert client.post("/quiz/fen-maillard").status_code == 200


def test_x_forwarded_for_falsificato_non_aggira_il_limite(ambiente):
    # correzione 17/12: l'IP contato e' quello messo dall'edge (X-Real-IP), non la parte
    # sinistra di X-Forwarded-For che il client scrive a mano (qui cambia a ogni richiesta,
    # insieme a X-Device-Id)
    client, _, chiamate_ai = ambiente
    for i in range(LIMITE):
        h = {"X-Real-IP": "93.40.1.2", "X-Forwarded-For": "10.9.9.%d, 93.40.1.2" % i,
             "X-Device-Id": "dev-%d" % i}
        assert client.post("/quiz/fen-osmosi", headers=h).status_code == 200
    h = {"X-Real-IP": "93.40.1.2", "X-Forwarded-For": "10.9.9.250, 93.40.1.2", "X-Device-Id": "dev-x"}
    r = client.post("/quiz/fen-maillard", headers=h)
    assert r.status_code == 429
    assert chiamate_ai == []


def test_limite_per_processo_con_due_processi(ambiente):
    # correzione 17/12: con 2 processi ognuno concede 5, non 10 (altrimenti 20 in tutto)
    client, _, _ = ambiente
    h = {"X-Device-Id": "dev-1"}
    for _ in range(5):
        assert client.post("/quiz/fen-osmosi", headers=h).status_code == 200
    assert client.post("/quiz/fen-osmosi", headers=h).status_code == 429
