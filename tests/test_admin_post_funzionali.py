"""C7, terzo giro: le rotte admin convertite a POST FANNO DAVVERO quello che facevano in GET.

Non solo il controllo d'accesso: su un Postgres di PROVA usa e getta (mai la produzione) e con AI
e servizi esterni finti, per sei casi rappresentativi:
  1. importazione   POST /admin/importa-ingredienti-cucina?esegui=1   (crea i nodi dal seed)
  2. traduzione     POST /admin/traduci-ingredienti?offset=0&limit=2  (AI finta, scrive names)
  3. cancellazione  POST /admin/cancella-nodo?id=...                  (nodo + archi spariti)
  4. worker         POST /admin/riempitore/avvia?ondate=3 e POST /admin/riempitore/stop
  5. servizio esterno POST /admin/ingerisci-tassonomia-wikidata?...   (Wikidata finto)
  6. link salvato con parametri: GET col cookie -> pagina di conferma -> il suo modulo POST ->
     stessi parametri, stessa risposta della GET fatta con l'header (che resta come prima).

Gira solo con MATTER_TEST_PG_URL che punta a un database LOCALE (localhost/127.0.0.1): il test
si rifiuta di partire su qualunque altro host.
"""
import contextlib
import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request

import pytest

GIUSTA = "chiave-di-prova-C7-funzionali-41b7"
URL = os.environ.get("MATTER_TEST_PG_URL", "")

pytestmark = pytest.mark.skipif(not URL, reason="MATTER_TEST_PG_URL non impostato (Postgres di prova)")

_SCHEMA = """
DROP TABLE IF EXISTS edges, nodes, _backup_tassonomia, admin_accesso_tentativi;
CREATE TABLE nodes (id TEXT PRIMARY KEY, type TEXT, name TEXT, domain TEXT, data JSONB);
CREATE TABLE edges (from_id TEXT, to_id TEXT, relation TEXT, data JSONB);
"""


def _sql(query, params=None, uno=False):
    import psycopg2
    conn = psycopg2.connect(URL)
    try:
        cur = conn.cursor()
        cur.execute(query, params)
        out = (cur.fetchone() if uno else cur.fetchall()) if cur.description else None
        conn.commit()
        return out
    finally:
        conn.close()


@pytest.fixture
def pg(monkeypatch):
    host = urllib.parse.urlparse(URL).hostname
    assert host in ("localhost", "127.0.0.1"), "solo un Postgres LOCALE di prova"
    _sql(_SCHEMA)
    import admin_auth
    import config
    import db
    import routes.admin as A
    monkeypatch.setenv("ADMIN_SECRET", GIUSTA)
    monkeypatch.setenv("DATABASE_URL", URL)
    for mod in (config, db, A):
        monkeypatch.setattr(mod, "DATABASE_URL", URL, raising=False)
    monkeypatch.setattr(db, "_pg_pool", None)
    monkeypatch.setattr(admin_auth, "_TABELLA_TENTATIVI_PRONTA", False)

    def vietato(*a, **k):
        raise AssertionError("chiamata di rete vera in un test")
    monkeypatch.setattr(urllib.request, "urlopen", vietato)
    yield
    if db._pg_pool is not None:
        db._pg_pool.closeall()


def _app():
    import app as A
    return A.app


def _sessione():
    c = _app().test_client()
    r = c.post("/admin/accesso", data={"chiave": GIUSTA, "prossima": "/admin/accesso"})
    assert r.status_code == 303
    return c, c.get_cookie("matter_admin_csrf").value


def _nodo(nid, nome, tipo="Ingrediente", data=None):
    _sql("INSERT INTO nodes (id,type,name,domain,data) VALUES (%s,%s,%s,'cucina',%s)",
         (nid, tipo, nome, json.dumps(data or {})))


# 1. importazione

def test_importazione_in_post_scrive_i_nodi(pg):
    c, token = _sessione()
    seed = json.load(open(os.path.join(os.path.dirname(__file__), "..", "data", "ingredienti_cucina_seed.json")))
    attesi = len({(v.get("nome") or "").strip().lower() for v in seed if (v.get("nome") or "").strip()})
    assert c.get("/admin/importa-ingredienti-cucina?esegui=1").status_code == 405   # GET col cookie: no
    assert _sql("SELECT count(*) FROM nodes", uno=True)[0] == 0                       # e non ha scritto
    r = c.post("/admin/importa-ingredienti-cucina?esegui=1", headers={"X-CSRF-Token": token})
    assert r.status_code == 200, r.get_data(as_text=True)[:300]
    d = r.get_json()
    assert d["modo"] == "SCRITTO" and d["creati_nuovi"] == attesi
    assert _sql("SELECT count(*) FROM nodes WHERE data->>'origine'='ingredienti_cucina_seed'", uno=True)[0] == attesi


# 2. traduzione / generazione con AI finta

def test_traduzione_in_post_con_ai_finta(pg, monkeypatch):
    import ai
    _nodo("ahn_apple", "apple")
    _nodo("ahn_basil", "basil")
    _nodo("ahn_carrot", "carrot")
    chiamate = []

    def haiku_finto(prompt, max_tokens=0):
        chiamate.append(prompt)
        return json.dumps({"t": [{"n": 1, "it": "mela", "es": "manzana"},
                                 {"n": 2, "it": "basilico", "es": "albahaca"}]})
    monkeypatch.setattr(ai, "_haiku_raw", haiku_finto)
    c, token = _sessione()
    r = c.post("/admin/traduci-ingredienti?offset=0&limit=2", headers={"X-CSRF-Token": token})
    assert r.status_code == 200, r.get_data(as_text=True)[:300]
    assert len(chiamate) == 1 and "apple" in chiamate[0] and "carrot" not in chiamate[0]   # limit=2 rispettato
    names = dict(_sql("SELECT id, data->'names' FROM nodes ORDER BY id"))
    assert names["ahn_apple"]["it"] == "mela" and names["ahn_basil"]["es"] == "albahaca"
    assert names["ahn_carrot"] is None


# 3. cancellazione

def test_cancellazione_in_post_toglie_nodo_e_archi(pg):
    _nodo("fen-prova", "Fenomeno di prova", "Fenomeno")
    _nodo("ing-x", "x")
    _sql("INSERT INTO edges VALUES ('fen-prova','ing-x','si_manifesta_in','{}'), ('ing-x','fen-prova','r','{}')")
    c, token = _sessione()
    assert c.get("/admin/cancella-nodo?id=fen-prova").status_code == 405
    assert _sql("SELECT count(*) FROM nodes WHERE id='fen-prova'", uno=True)[0] == 1
    r = c.post("/admin/cancella-nodo?id=fen-prova", headers={"X-CSRF-Token": token})
    assert r.status_code == 200 and r.get_json() == {"cancellato": "fen-prova", "nome": "Fenomeno di prova"}
    assert _sql("SELECT count(*) FROM nodes WHERE id='fen-prova'", uno=True)[0] == 0
    assert _sql("SELECT count(*) FROM edges", uno=True)[0] == 0
    assert _sql("SELECT count(*) FROM nodes WHERE id='ing-x'", uno=True)[0] == 1


# 4. avvio e arresto di un worker

def test_worker_avvio_e_arresto_in_post(pg, monkeypatch):
    import routes.admin as A
    monkeypatch.setattr(A, "_RIEMPITORE_STATO", {"attivo": False})
    ricevuti, partito, finito = [], threading.Event(), threading.Event()

    def worker_finto(max_ondate):
        A._RIEMPITORE_STATO.update(attivo=True, fase="finto")
        ricevuti.append(max_ondate)
        partito.set()
        while A._RIEMPITORE_STATO.get("attivo"):
            time.sleep(0.01)
        finito.set()
    monkeypatch.setattr(A, "_riempitore_worker", worker_finto)
    c, token = _sessione()
    assert c.get("/admin/riempitore/avvia?ondate=3").status_code == 405
    time.sleep(0.05)
    assert not partito.is_set()                                   # la GET non ha avviato niente
    r = c.post("/admin/riempitore/avvia?ondate=3", headers={"X-CSRF-Token": token})
    assert r.status_code == 200 and r.get_json()["avviato"] is True
    assert partito.wait(2) and ricevuti == [3]                    # il parametro della query arriva
    assert c.get("/admin/riempitore/stato").get_json()["attivo"] is True   # stato: GET di sola lettura
    assert c.get("/admin/riempitore/stop").status_code == 405     # fermare è un effetto: POST
    assert not finito.is_set()
    r = c.post("/admin/riempitore/stop", headers={"X-CSRF-Token": token})
    assert r.get_json() == {"fermato": True}
    assert finito.wait(2)


# 5. servizio esterno (Wikidata finto)

def _wikidata_finto(monkeypatch, chiamate):
    import routes.tassonomia_wikidata as tw
    monkeypatch.setattr(tw.time, "sleep", lambda s: None)

    def cerca(nome):
        chiamate.append(nome)
        return ("Q" + str(len(nome)), {"nome_scientifico": nome.title() + " finta", "famiglia": "Fintaceae"})
    monkeypatch.setattr(tw, "_cerca_qid", cerca)


def test_servizio_esterno_in_post_scrive_la_tassonomia(pg, monkeypatch):
    for nid, nome in (("ing-a", "aglio"), ("ing-b", "basilico"), ("ing-c", "cipolla")):
        _nodo(nid, nome)
    chiamate = []
    _wikidata_finto(monkeypatch, chiamate)
    c, token = _sessione()
    r = c.post("/admin/ingerisci-tassonomia-wikidata?offset=1&limite=1&esegui=1",
               headers={"X-CSRF-Token": token})
    d = r.get_json()
    assert r.status_code == 200 and d["dry_run"] is False and d["offset"] == 1 and d["limite"] == 1
    assert chiamate == ["basilico"] and d["scritti"] == 1        # offset/limite della query rispettati
    tax = dict(_sql("SELECT id, data->'tassonomia' FROM nodes"))
    assert tax["ing-b"]["famiglia"] == "Fintaceae" and tax["ing-a"] is None and tax["ing-c"] is None
    assert _sql("SELECT count(*) FROM _backup_tassonomia", uno=True)[0] == 1


# 6. link salvato con parametri -> conferma -> POST: stessi parametri, stessa risposta

def _modulo_di_conferma(html):
    azione = re.search(r"<form method='post' action='([^']*)'>", html).group(1).replace("&amp;", "&")
    token = re.search(r"name='csrf_token' value='([^']*)'", html).group(1)
    return azione, token


def test_link_salvato_conferma_e_post_identici_alla_get_con_header(pg, monkeypatch):
    for nid, nome in (("ing-a", "aglio"), ("ing-b", "basilico"), ("ing-c", "cipolla"), ("ing-d", "dragoncello")):
        _nodo(nid, nome)
    chiamate = []
    _wikidata_finto(monkeypatch, chiamate)
    link = "/admin/ingerisci-tassonomia-wikidata?offset=1&limite=2"
    # riferimento: la stessa GET da script con l'header (comportamento di prima, invariato)
    rif = _app().test_client().get(link, headers={"X-Admin-Secret": GIUSTA}).get_json()
    assert rif["dry_run"] is True and rif["offset"] == 1 and rif["limite"] == 2
    c, token = _sessione()
    pagina = c.get(link, headers={"Accept": "text/html"})
    assert pagina.status_code == 405
    azione, token_pagina = _modulo_di_conferma(pagina.get_data(as_text=True))
    assert azione == link and token_pagina == token               # parametri conservati nel modulo
    r = c.post(azione, data={"csrf_token": token_pagina})
    assert r.status_code == 200 and r.get_json() == rif           # interpretati identici
    assert chiamate == ["basilico", "cipolla"] * 2
    # e con esegui=1 il link salvato, dopo la conferma, scrive davvero
    pagina = c.get(link + "&esegui=1", headers={"Accept": "text/html"})
    azione, token_pagina = _modulo_di_conferma(pagina.get_data(as_text=True))
    assert azione == link + "&esegui=1"
    d = c.post(azione, data={"csrf_token": token_pagina}).get_json()
    assert d["dry_run"] is False and d["scritti"] == 2
    assert _sql("SELECT count(*) FROM nodes WHERE data ? 'tassonomia'", uno=True)[0] == 2
