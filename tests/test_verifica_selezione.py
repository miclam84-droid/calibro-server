"""Strumento di verifica della selezione (Q1, 17/12): solo lettura, elenco chiuso, controllo finale indipendente."""
import json

import flask
import pytest

import verifica_selezione as V
import routes.verifica_selezione as R


def _fen(id_, nome, dom, aliases=(), scheda="Prima riga. Resto.", fonte=None):
    return {"id": id_, "nome": nome, "nn": V.normalizza(nome), "dom": dom,
            "tx": json.dumps({"aliases": list(aliases), "scheda": {"it": scheda}}, ensure_ascii=False).lower(),
            "al": [V.normalizza(a) for a in aliases], "prima_riga": "Prima riga.", "fonte": fonte}


FEN = [
    _fen("fen-tadka", "Tadka (tempering delle spezie)", "cucina", ["tadka", "curry"]),
    _fen("fen-riposo-carne", "Il riposo della carne", "cucina", ["riposo carne"]),
    _fen("fen-meringa", "Meringa (schiuma proteica stabile)", "pasticceria", [], fonte="Fonte meringa"),
    _fen("fen-temperatura-impasto", "La temperatura dell'impasto (DDT)", "panificazione"),
    _fen("fen-rosolatura", "Rosolatura della carne", "cucina"),
]


def test_parole_vuote_e_inizio_parola():
    _, ind = V.indizi(FEN, "Lo tolgo dal fuoco per farlo riposare?")
    assert "fen-tadka" not in ind                      # «dal» è una parola vuota
    assert "fen-temperatura-impasto" not in ind        # «per» non si cerca dentro «temperatura»
    _, ind = V.indizi(FEN, "Perché la carne non rosola?")
    assert ind["fen-rosolatura"]["n_spec"] == 1         # «rosola» trova «rosolatura» a inizio parola


def test_candidati_possono_essere_meno_di_otto_o_zero():
    _, c = V.candidati(FEN, "Che orari faccio la domenica?")
    assert c == []
    _, c = V.candidati(FEN, "La mia meringa piange")
    assert 1 <= len(c) <= V.K_CANDIDATI


def test_il_modello_non_puo_uscire_dall_elenco():
    _, c = V.candidati(FEN, "La mia meringa piange")
    s = V.scelta_modello("q", c, chiama=lambda p: '{"scelta": "fen-inventato", "motivo": "x"}')
    assert s["scelta"] == "nessuno" and s["fuori_elenco"] is True
    s = V.scelta_modello("q", c, chiama=lambda p: "testo non json")
    assert s["scelta"] == "nessuno"
    s = V.scelta_modello("q", [], chiama=lambda p: pytest.fail("senza candidati il modello non si chiama"))
    assert s["scelta"] == "nessuno"


def test_controllo_finale_indipendente():
    ind = {"a": dict(a_multi=0, a_spec=0, a_gen=0, n_exact=0, n_multi=0, n_spec=0, n_gen=0, t_multi=2, t_single=3, settore=1),
           "b": dict(a_multi=0, a_spec=1, a_gen=0, n_exact=0, n_multi=0, n_spec=0, n_gen=0, t_multi=0, t_single=0, settore=-1),
           "c": dict(a_multi=0, a_spec=0, a_gen=0, n_exact=0, n_multi=0, n_spec=1, n_gen=0, t_multi=0, t_single=0, settore=0)}
    assert V.controllo_finale("a", ind)[0] is False     # solo testo
    assert V.controllo_finale("b", ind)[0] is False     # altro settore
    assert V.controllo_finale("c", ind)[0] is True
    assert V.controllo_finale("nessuno", ind)[0] is False
    assert V.controllo_finale("zzz", ind)[0] is False


def test_fonte_solo_dopo_il_controllo():
    r = V.verifica_domanda(FEN, "La mia meringa piange", chiama=lambda p: '{"scelta": "fen-meringa", "motivo": "ok"}')
    assert r["decisione"] == "fen-meringa" and r["fonte"] == "Fonte meringa"
    r = V.verifica_domanda(FEN, "La mia meringa piange", chiama=lambda p: '{"scelta": "nessuno", "motivo": "ok"}')
    assert r["decisione"] == "NESSUNA" and r["fonte"] is None


class _Cur:
    def __init__(self, log): self.log = log
    def execute(self, sql, *a):
        self.log.append(sql)
        assert sql.lstrip().upper().startswith("SELECT"), "lo strumento deve solo leggere"
    def fetchall(self): return [("fen-meringa", "Meringa (schiuma proteica stabile)", "pasticceria", {"aliases": [], "scheda": {"it": "La meringa."}})]
    def close(self): pass


class _Conn:
    def __init__(self, log): self.log = log
    def set_session(self, **kw): self.log.append(("sessione", kw))
    def cursor(self): return _Cur(self.log)
    def close(self): pass


@pytest.fixture
def client(monkeypatch):
    log = []
    monkeypatch.setenv("ADMIN_SECRET", "segreto-test")
    monkeypatch.setenv("DATABASE_URL", "postgresql://finto")
    monkeypatch.setattr(R.psycopg2, "connect", lambda url: _Conn(log))
    monkeypatch.setattr(V, "_chiama_modello", lambda p, timeout=40: '{"scelta": "fen-meringa", "motivo": "x"}')
    import ai_gateway
    monkeypatch.setattr(ai_gateway, "_log_db", lambda *a, **k: pytest.fail("nessuna scrittura nel registro costi"))
    app = flask.Flask(__name__, template_folder="../templates")
    app.register_blueprint(R.bp_verifica)
    return app.test_client(), log


def test_senza_chiave_403(client):
    c, _ = client
    assert c.post("/admin/verifica-selezione/esegui", json={"domande": [{"id": "x", "q": "meringa"}]}).status_code == 403


def test_esegue_in_sola_lettura(client):
    c, log = client
    r = c.post("/admin/verifica-selezione/esegui", headers={"X-Admin-Secret": "segreto-test"},
               json={"domande": [{"id": "N1", "q": "La meringa piange"}], "ripetizioni": 2})
    assert r.status_code == 200
    js = r.get_json()
    assert js["config"]["modello"] == V.MODELLO and js["config"]["ripetizioni"] == 2
    giri = js["risultati"][0]["giri"]
    assert len(giri) == 2 and all(g["decisione"] == "fen-meringa" for g in giri)
    assert ("sessione", {"readonly": True, "autocommit": True}) in log


def test_troppe_domande_400(client):
    c, _ = client
    r = c.post("/admin/verifica-selezione/esegui", headers={"X-Admin-Secret": "segreto-test"},
               json={"domande": [{"id": str(i), "q": "x"} for i in range(5)]})
    assert r.status_code == 400


def test_pagina_senza_dati_del_database(client):
    c, log = client
    r = c.get("/admin/verifica-selezione")
    assert r.status_code == 200 and "noindex" in r.headers.get("X-Robots-Tag", "")
    assert log == []                                   # la pagina non apre il database


def test_richieste_lente_dello_strumento_non_si_registrano(monkeypatch):
    import app as A
    scritte = []
    monkeypatch.setattr(A.oss, "log_write", lambda *a, **k: scritte.append(a))
    orologio = {"t": 1000.0}

    def avanza():
        orologio["t"] += 5.0          # ogni lettura dell'orologio avanza di 5 secondi: la richiesta risulta lenta
        return orologio["t"]
    monkeypatch.setattr(A._time, "time", avanza)
    c = A.app.test_client()
    c.get("/admin/verifica-selezione")
    assert not any(a[0] == "WARN" for a in scritte)
    c.get("/health")                  # controprova: le altre richieste lente si registrano ancora
    assert any(a[0] == "WARN" for a in scritte)
