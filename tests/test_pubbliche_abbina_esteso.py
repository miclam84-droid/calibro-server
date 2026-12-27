"""Pagine pubbliche (direzione approvata dal revisore 16-17/12): /v1/abbina-esteso/<testo>.

Prima: una semplice apertura GET con un testo nuovo generava gli esplorativi con l'AI
(una chiamata per ogni stringa mai vista) -> abuso illimitato.
Dopo: il GET restituisce solo grafo (verificati) e cache, MAI genera; la generazione
avviene solo con POST esplicito sullo stesso percorso, con limite per IP e X-Device-Id.

Niente Postgres: connessione finta con una tabella abbinamenti_ai in memoria;
la chiamata AI e' un finto che conta le chiamate."""
import contextlib

import flask
import pytest

import arricchisci_abbinamenti
import db
import routes.criteri as criteri
import routes.misc as misc
import utils

# Limite AI per processo (correzione 17/12): 10 // 2 processi gunicorn = 5 per processo,
# cosi' sommando i processi non si superano 10 generazioni al minuto.
LIMITE = 5


class _CursoreFinto:
    def __init__(self, tabella):
        self.tabella = tabella
        self._righe = []

    def execute(self, sql, params=()):
        if sql.startswith("SELECT abbinato"):
            self._righe = list(self.tabella.get(params[0], []))
        elif sql.startswith("INSERT INTO abbinamenti_ai"):
            ing, abb, forza = params
            riga = (abb, forza)
            if riga not in self.tabella.setdefault(ing, []):
                self.tabella[ing].append(riga)

    def fetchall(self):
        return self._righe

    def close(self):
        pass


class _ConnFinta:
    def __init__(self, tabella):
        self.tabella = tabella

    def cursor(self):
        return _CursoreFinto(self.tabella)

    def commit(self):
        pass

    def rollback(self):
        pass


@pytest.fixture
def ambiente(monkeypatch):
    tabella = {"basilico": [("pomodoro", "forte"), ("mozzarella", "media")]}
    chiamate_ai = []

    def ai_finta(ingrediente, categoria=None):
        chiamate_ai.append(ingrediente)
        return [{"ingrediente": "limone", "forza": "media", "provenienza": "C_stima_ai"}]

    monkeypatch.setattr(arricchisci_abbinamenti, "genera_abbinamenti_ai", ai_finta)
    monkeypatch.setattr(db, "_get_conn", lambda: _ConnFinta(tabella))
    monkeypatch.setattr(db, "_release_conn", lambda c: None)

    @contextlib.contextmanager
    def connessione_finta():
        yield _ConnFinta(tabella)

    # VERIFICATI dal grafo: risolutore e motore IDF finti, deterministici
    monkeypatch.setattr(db, "connessione", connessione_finta)
    monkeypatch.setattr(criteri, "_risolvi_nodo",
                        lambda cur, nome: ("ing-" + nome, nome) if nome == "basilico" else None)
    monkeypatch.setattr(criteri, "_base_aromatica",
                        lambda cur, i, n, limit=12: [{"ingrediente": "menta", "robustezza": "marcato",
                                                      "perche": "linalolo condiviso"}])
    # limitatore pulito a ogni test; 2 processi gunicorn come in gunicorn.conf.py
    monkeypatch.setattr(utils, "_rate_store", {})
    monkeypatch.setattr(utils, "_rate_store_ai", {})
    monkeypatch.setattr(utils, "_worker_gunicorn", lambda: 2, raising=False)
    monkeypatch.delenv("IP_PROXY_FIDATI", raising=False)

    app = flask.Flask(__name__)
    app.register_blueprint(misc.bp)
    return app.test_client(), tabella, chiamate_ai


def test_get_testo_nuovo_non_chiama_ai(ambiente):
    client, tabella, chiamate_ai = ambiente
    for testo in ("zzz-inventato-1", "zzz-inventato-2", "zenzero"):
        r = client.get("/v1/abbina-esteso/" + testo)
        assert r.status_code == 200
        d = r.get_json()
        assert d["esplorativi"] == []
        assert d["esplorativi_generabili"] is True
    assert chiamate_ai == []
    assert "zzz-inventato-1" not in tabella   # il GET non scrive cache generate


def test_get_restituisce_grafo_e_cache_utente_legittimo(ambiente):
    # non regressione: passa anche su master (stesso contratto per l'utente legittimo)
    client, _, chiamate_ai = ambiente
    d = client.get("/v1/abbina-esteso/basilico").get_json()
    # dal 25/12 ogni affinita' porta anche l'origine dei suoi composti (abbinamenti-origine)
    assert d["verificati"] == [{"ingrediente": "menta", "robustezza": "marcato", "perche": "linalolo condiviso",
                                "origine_composti": {}, "composti_centro_ai": False}]
    assert {e["ingrediente"] for e in d["esplorativi"]} == {"pomodoro", "mozzarella"}
    assert "_avviso" in d
    assert chiamate_ai == []


def test_post_esplicito_genera_una_volta_e_poi_cache(ambiente):
    client, tabella, chiamate_ai = ambiente
    h = {"X-Device-Id": "dev-1"}
    r = client.post("/v1/abbina-esteso/zenzero", headers=h)
    assert r.status_code == 200
    assert r.get_json()["esplorativi"] == [{"ingrediente": "limone", "forza": "media"}]
    assert chiamate_ai == ["zenzero"]
    assert tabella["zenzero"] == [("limone", "media")]
    # secondo POST equivalente: dalla cache, nessuna nuova chiamata
    r2 = client.post("/v1/abbina-esteso/zenzero", headers=h)
    assert r2.get_json()["esplorativi"] == [{"ingrediente": "limone", "forza": "media"}]
    # e il GET ora la serve, senza AI
    d = client.get("/v1/abbina-esteso/zenzero").get_json()
    assert d["esplorativi"] == [{"ingrediente": "limone", "forza": "media"}]
    assert d["esplorativi_generabili"] is False
    assert chiamate_ai == ["zenzero"]


def test_oltre_il_limite_429_senza_ai_stesso_device(ambiente):
    client, _, chiamate_ai = ambiente
    h = {"X-Device-Id": "dev-1"}
    for _ in range(LIMITE):
        assert client.post("/v1/abbina-esteso/basilico", headers=h).status_code == 200  # dalla cache
    r = client.post("/v1/abbina-esteso/nuovo-testo", headers=h)
    assert r.status_code == 429
    assert r.get_json()["errore"] == "rate_limit"
    assert chiamate_ai == []


def test_oltre_il_limite_429_cambiando_device_stesso_ip(ambiente):
    client, _, chiamate_ai = ambiente
    for i in range(LIMITE):
        r = client.post("/v1/abbina-esteso/basilico", headers={"X-Device-Id": "dev-%d" % i})
        assert r.status_code == 200
    r = client.post("/v1/abbina-esteso/nuovo-testo", headers={"X-Device-Id": "dev-nuovo"})
    assert r.status_code == 429
    assert chiamate_ai == []


def test_get_non_consuma_il_limite(ambiente):
    client, _, _ = ambiente
    for _ in range(LIMITE + 5):
        assert client.get("/v1/abbina-esteso/basilico").status_code == 200
    assert client.post("/v1/abbina-esteso/zenzero").status_code == 200


def test_x_forwarded_for_falsificato_non_aggira_il_limite(ambiente):
    # correzione 17/12: l'IP contato e' quello messo dall'edge (X-Real-IP), non la parte
    # sinistra di X-Forwarded-For che il client scrive a mano (qui cambia a ogni richiesta,
    # insieme a X-Device-Id)
    client, _, chiamate_ai = ambiente
    for i in range(LIMITE):
        h = {"X-Real-IP": "93.40.1.2", "X-Forwarded-For": "10.9.9.%d, 93.40.1.2" % i,
             "X-Device-Id": "dev-%d" % i}
        assert client.post("/v1/abbina-esteso/basilico", headers=h).status_code == 200
    h = {"X-Real-IP": "93.40.1.2", "X-Forwarded-For": "10.9.9.250, 93.40.1.2", "X-Device-Id": "dev-x"}
    r = client.post("/v1/abbina-esteso/nuovo-testo", headers=h)
    assert r.status_code == 429
    assert chiamate_ai == []


def test_limite_per_processo_con_due_processi(ambiente):
    # correzione 17/12: con 2 processi ognuno concede 5, non 10 (altrimenti 20 in tutto)
    client, _, _ = ambiente
    h = {"X-Device-Id": "dev-1"}
    for _ in range(5):
        assert client.post("/v1/abbina-esteso/basilico", headers=h).status_code == 200
    assert client.post("/v1/abbina-esteso/basilico", headers=h).status_code == 429
