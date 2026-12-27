"""Lab veloce (25/12): /v1/ingrediente/<x>/protocolli?dettagli=1.

Prima: il Lab chiedeva i protocolli e poi /v1/protocollo/<id> per ciascuno (32 per il pomodoro).
Dopo: con ?dettagli=1 le schede complete arrivano nella stessa risposta, prodotte dalla STESSA
funzione della rotta singola (_dettaglio_protocollo). Qui si controlla che ogni scheda in blocco
sia identica, campo per campo, a quella della rotta singola, e che senza il parametro la
risposta sia identica a prima. Niente Postgres: tabella nodes/edges in memoria."""
import contextlib

import flask
import pytest

import db
import routes.api as api

FEN_CAUS = {"acceleranti": [{"fattore": "calore"}], "meccanismo": "le proteine si aprono"}
NODI = {
    "ing-pomodoro": ("pomodoro", "Ingrediente", {}),
    "fen-maillard": ("Maillard", "Fenomeno", {"causalita": FEN_CAUS}),
    "fen-vuoto": ("Vuoto", "Fenomeno", {}),
    "p1": ("Sugo", "Protocollo", {
        "ipotesi": "Voglio ottenere un sugo denso", "disciplina": "cucina",
        "bersaglio": {"valore": "85", "unita": "°C"},
        "fenomeni": [{"nome": "Maillard", "slug": "fen-maillard"}, "Evaporazione"],
        "reagenti": [{"nome": "pomodoro", "quantita": 500, "unita": "g"}],
        "i18n": {"en": {"ipotesi": "I want a thick sauce"}}}),
    "p2": ("Bruschetta", "Protocollo", {
        "fenomeni": [{"nome": "Vuoto", "fenomeno_id": "fen-vuoto", "causalita": {"x": 1}},
                     {"nome": "Mancante", "slug": "fen-inesistente"}],
        "reagenti": [{"nome": "pane", "quantita": 100, "unita": "g"},
                     {"nome": "pomodoro", "quantita": 50, "unita": "g"}],
        "sensori": "colore rosso vivo"}),
    "ric-cls-pappa": ("Pappa al pomodoro", "Protocollo", {
        "il_punto": {"tipo": "segnale", "segnale": "cremosa"}, "verificato": True,
        "cosa_voglio_ottenere": "una pappa cremosa", "fenomeni": []}),
}
ARCHI = [("p1", "ing-pomodoro"), ("p2", "ing-pomodoro"), ("ric-cls-pappa", "ing-pomodoro")]


class _Cur:
    def __init__(self, conta):
        self.r = []
        self.conta = conta

    def execute(self, sql, params=()):
        s = " ".join(sql.split())
        self.conta.append(s)
        if s.startswith("SELECT id, name FROM nodes WHERE type IN") and "LOWER(name)=LOWER" in s:
            self.r = [(k, v[0]) for k, v in NODI.items()
                      if v[1] in ("Ingrediente", "Prodotto") and v[0].lower() == params[0].lower()]
        elif s.startswith("SELECT id, name FROM nodes WHERE type IN"):
            self.r = []
        elif s.startswith("SELECT DISTINCT n.id, n.name, n.data FROM edges"):
            ids = params[0]
            self.r = sorted([(p, NODI[p][0], NODI[p][2]) for p, to in ARCHI if to in ids],
                            key=lambda t: t[1])
        elif s.startswith("SELECT id, data FROM nodes WHERE id = ANY"):
            self.r = [(k, NODI[k][2]) for k in params[0] if k in NODI]
        elif s.startswith("SELECT id, name, data FROM nodes WHERE id=%s"):
            k = params[0]
            self.r = [(k, NODI[k][0], NODI[k][2])] if k in NODI else []
        elif s.startswith("SELECT data FROM nodes WHERE id=%s"):
            k = params[0]
            self.r = [(NODI[k][2],)] if k in NODI else []
        else:
            raise AssertionError("query inattesa: " + s)

    def fetchall(self):
        return list(self.r)

    def fetchone(self):
        return self.r[0] if self.r else None

    def close(self):
        pass


@pytest.fixture
def client(monkeypatch):
    conta = []

    class _Conn:
        def cursor(self):
            return _Cur(conta)

    @contextlib.contextmanager
    def conn_finta():
        yield _Conn()

    monkeypatch.setattr(db, "connessione", conn_finta)
    app = flask.Flask("t")
    app.register_blueprint(api.bp)
    c = app.test_client()
    c.conta = conta
    return c


def test_senza_parametro_risposta_identica_a_prima(client):
    j = client.get("/v1/ingrediente/pomodoro/protocolli").get_json()
    assert "dettagli" not in j
    assert [e["id"] for e in j["esperimenti"]] == ["p1", "p2", "ric-cls-pappa"]  # protagonisti prima
    assert set(j["esperimenti"][0]) == {"id", "nome", "disciplina", "ipotesi", "bersaglio",
                                         "fenomeni", "protagonista"}


def test_dettagli_in_blocco_identici_alla_rotta_singola(client):
    j = client.get("/v1/ingrediente/pomodoro/protocolli?dettagli=1").get_json()
    ids = [e["id"] for e in j["esperimenti"]]
    assert sorted(j["dettagli"]) == sorted(ids)
    for pid in ids:
        singolo = client.get("/v1/protocollo/" + pid).get_json()
        assert j["dettagli"][pid] == singolo, pid
    # la causalita' del nodo-fenomeno arriva anche in blocco
    assert j["dettagli"]["p1"]["fenomeni"][0]["causalita"] == FEN_CAUS
    assert j["dettagli"]["p2"]["fenomeni"][0]["causalita"] == {"x": 1}  # quella del protocollo vince
    assert j["dettagli"]["ric-cls-pappa"]["origine"] == "canonica"


def test_blocco_in_due_query_non_una_per_protocollo(client):
    client.get("/v1/ingrediente/pomodoro/protocolli?dettagli=1")
    assert len([q for q in client.conta if "WHERE id = ANY" in q]) == 1
    assert not [q for q in client.conta if q.startswith("SELECT data FROM nodes WHERE id=%s")]


def test_lingua_come_la_rotta_singola(client):
    it = client.get("/v1/ingrediente/pomodoro/protocolli?dettagli=1").get_json()["dettagli"]["p1"]
    assert it["ipotesi"] == "Voglio ottenere un sugo denso"   # il Lab non passa lang: italiano
    en = client.get("/v1/ingrediente/pomodoro/protocolli?dettagli=1&lang=en").get_json()["dettagli"]["p1"]
    assert en == client.get("/v1/protocollo/p1?lang=en").get_json()


def test_protocollo_illeggibile_resta_fuori_e_il_client_ripiega(client, monkeypatch):
    NODI["p-rotto"] = ("Rotto", "Protocollo", None)
    ARCHI.append(("p-rotto", "ing-pomodoro"))
    try:
        j = client.get("/v1/ingrediente/pomodoro/protocolli?dettagli=1").get_json()
        assert "p-rotto" in [e["id"] for e in j["esperimenti"]]
        assert "p-rotto" not in j["dettagli"]          # il Lab lo chiede a /v1/protocollo/p-rotto
        assert "p1" in j["dettagli"]
    finally:
        NODI.pop("p-rotto")
        ARCHI.remove(("p-rotto", "ing-pomodoro"))


def test_il_lab_usa_il_blocco_e_parte_in_parallelo():
    from js_funzioni import RADICE
    import os
    s = open(os.path.join(RADICE, "templates", "lab-esperimento.html"), encoding="utf-8").read()
    avvio = s[s.index("// ---------- AVVIO ----------"):]
    assert "/protocolli?dettagli=1" in avvio
    assert "Promise.all([_pFoto, _pIngr, _pComp, _pGusto, _pEsps])" in avvio
    # ripiego sulla rotta singola per i dettagli mancanti nel blocco
    assert 'getJSON("/v1/protocollo/"+encodeURIComponent(e.id))' in avvio
