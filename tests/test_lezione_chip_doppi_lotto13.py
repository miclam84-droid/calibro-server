# LOTTO 13 (giro 23/12) — /lezione: i chip «Collegato a» (scava.connessioni) non si ripetono.
# Prima: routes/lezione.py sommava gli archi «unifica» in uscita e in entrata; un ponte salvato nei
# due sensi (A→B e B→A) dava lo stesso chip due volte. Grafo sqlite in memoria, niente AI, niente DB.
import json
import sqlite3

import flask
import pytest

import ai
import ai_gateway


def _grafo():
    db = sqlite3.connect(":memory:", check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE nodes (id TEXT PRIMARY KEY, name TEXT, type TEXT, domain TEXT, data TEXT);
        CREATE TABLE edges (from_id TEXT, to_id TEXT, relation TEXT, data TEXT);
    """)
    db.execute("INSERT INTO nodes VALUES (?,?,?,?,?)",
               ("fen-osmosi", "Osmosi da banco", "Fenomeno", "cucina", json.dumps({"scheda": "testo"})))
    for nid, nome, dom in [("fen-diffusione", "Diffusione dei soluti", "trasversale"),
                           ("fen-salamoia", "Salamoia", "cucina"),
                           ("fen-crioscopia", "Crioscopia", "gelateria")]:
        db.execute("INSERT INTO nodes VALUES (?,?,?,?,?)", (nid, nome, "Fenomeno", dom, "{}"))
    archi = [
        ("fen-osmosi", "fen-diffusione", "{}"),                                  # uscita
        ("fen-diffusione", "fen-osmosi", json.dumps({"legge_condivisa": "Fick"})),  # gemello in entrata
        ("fen-osmosi", "fen-salamoia", "{}"),
        ("fen-osmosi", "fen-salamoia", "{}"),                                    # arco ripetuto
        ("fen-crioscopia", "fen-osmosi", "{}"),                                  # solo in entrata
    ]
    for a, b, d in archi:
        db.execute("INSERT INTO edges VALUES (?,?,?,?)", (a, b, "unifica", d))
    db.commit()
    return db


@pytest.fixture
def client(monkeypatch):
    import routes.lezione as lz

    def no_ai(*a, **k):
        raise AssertionError("l'AI non deve essere chiamata")
    monkeypatch.setattr(ai, "_haiku_raw", no_ai)
    for nome in ("route_fast", "route_chat", "route_quality", "route_free", "route_vision"):
        monkeypatch.setattr(ai_gateway, nome, no_ai)
    monkeypatch.setattr(lz, "DATABASE_URL", "")
    monkeypatch.setitem(lz._lezione_cache, "cucina", [{"id": "fen-osmosi", "nome": "Osmosi da banco"}])
    db = _grafo()
    monkeypatch.setattr(lz, "carica_grafo", lambda: db)
    app = flask.Flask(__name__)
    app.register_blueprint(lz.bp)
    return app.test_client()


def test_chip_collegato_a_una_volta_sola(client):
    r = client.get("/lezione/cucina/0")
    assert r.status_code == 200
    conn = r.get_json()["scava"]["connessioni"]
    nomi = [c["nome"] for c in conn]
    assert sorted(nomi) == ["Crioscopia", "Diffusione dei soluti", "Salamoia"], nomi
    # il legame del gemello in entrata non va perso
    diff = [c for c in conn if c["nome"] == "Diffusione dei soluti"][0]
    assert diff["legame"] == "Fick"


def test_funzione_pura_ordine_e_nomi():
    from routes.lezione import _connessioni_senza_doppioni as f
    out = f([{"id": "a", "nome": "Diffusione", "legame": ""},
             {"id": "b", "nome": "Salamoia", "legame": ""},
             {"id": "a", "nome": "Diffusione", "legame": "Fick"},
             {"id": "c", "nome": "  diffusione ", "legame": ""},   # stesso nome visibile, altro id
             None])
    assert [c["id"] for c in out] == ["a", "b"]
    assert out[0]["legame"] == "Fick"
    assert f(None) == []
