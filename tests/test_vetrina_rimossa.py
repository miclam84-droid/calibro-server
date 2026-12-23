"""Vetrina del Banco rimossa (decisione di Michele, 22/12).

Prima: /vetrina mostrava il feed pubblico delle ricette pubblicate dagli utenti, con «Clona»
e un profilo pubblico (telefono WhatsApp o handle social). Il Quaderno aveva il pulsante
«Pubblica nella Vetrina». Le API /v1/community/* leggevano e scrivevano il database
(e a ogni chiamata facevano anche CREATE TABLE IF NOT EXISTS).
Dopo:
- /vetrina (e /vetrina/...) rimanda con 302 alla home /nuovo;
- le API /v1/community/pubblica, /feed, /profilo, /clona e /admin/popola-feed rispondono
  410 con un JSON chiaro («funzione rimossa»), SENZA toccare il database;
- nessun template servito (né i suoi script) porta alla Vetrina;
- il Quaderno non mostra più «Pubblica nella Vetrina» (verificato anche nel browser vero).
I dati già scritti restano nel database: qui non si cancella nulla.
Db finto che fallisce se interrogato: nessun Postgres, nessuna rete, nessuna AI."""
import os
import re
import threading

import flask
import pytest

import db
from js_funzioni import RADICE, leggi

API = [("POST", "/v1/community/pubblica"), ("GET", "/v1/community/pubblica"),
       ("GET", "/v1/community/feed"), ("GET", "/v1/community/feed?lingua=it&offset=0"),
       ("GET", "/v1/community/profilo?id_pubblica=1"), ("GET", "/v1/community/profilo?device_id=x"),
       ("POST", "/v1/community/profilo"), ("POST", "/v1/community/clona"),
       ("GET", "/admin/popola-feed"), ("GET", "/admin/popola-feed?s=qualcosa&reset=1")]

UUID_OK = "3f2b8c1e-9a4d-4e7b-8c2a-1d5e6f7a8b9c"


class _DbVietato(AssertionError):
    pass


def _vietato(*a, **k):
    raise _DbVietato("la Vetrina rimossa non deve interrogare il database")


@pytest.fixture
def db_vietato(monkeypatch):
    """Ogni via verso il database fallisce: se una rotta lo tocca, il test lo vede."""
    import psycopg2
    for nome in ("_get_conn", "_connetti_postgres", "carica_grafo"):
        if hasattr(db, nome):
            monkeypatch.setattr(db, nome, _vietato)
    monkeypatch.setattr(psycopg2, "connect", _vietato)


@pytest.fixture
def client_bp(db_vietato):
    import routes.community as com
    import routes.pagina_community as pag
    app = flask.Flask("vetrina_prova")
    app.register_blueprint(com.bp_community)
    app.register_blueprint(pag.bp_pag_community)
    return app.test_client()


@pytest.fixture
def client_app(db_vietato, monkeypatch):
    monkeypatch.setenv("ADMIN_SECRET", "chiave-di-prova")
    from app import app
    app.config["TESTING"] = True
    return app.test_client()


# ── pagine: 302 alla home ────────────────────────────────────────────────────────

@pytest.mark.parametrize("percorso", ["/vetrina", "/vetrina/", "/vetrina/qualcosa", "/vetrina?x=1"])
def test_vetrina_rimanda_alla_home(client_bp, percorso):
    r = client_bp.get(percorso)
    assert r.status_code == 302, percorso
    assert r.headers["Location"].endswith("/nuovo"), r.headers["Location"]


def test_vetrina_rimanda_alla_home_nell_app_completa(client_app):
    r = client_app.get("/vetrina")
    assert r.status_code == 302
    assert r.headers["Location"].endswith("/nuovo")


# ── API: 410 senza database ────────────────────────────────────────────────────

@pytest.mark.parametrize("metodo,percorso", API, ids=[m + " " + p for m, p in API])
def test_api_vetrina_410_senza_db(client_bp, metodo, percorso):
    kw = {"headers": {"X-Device-Id": UUID_OK}}
    if metodo == "POST":
        kw["json"] = {"nome": "Focaccia", "dati": {"x": 1}, "id_pubblica": 1,
                      "contatto_tipo": "whatsapp", "contatto_valore": "+39 333 0000000"}
    r = client_bp.open(percorso, method=metodo, **kw)
    assert r.status_code == 410, (percorso, r.status_code)
    j = r.get_json()
    assert j["ok"] is False and j["errore"] == "funzione rimossa" and j["funzione"] == "vetrina"
    assert "rimossa" in j["messaggio"]


@pytest.mark.parametrize("metodo,percorso", API[:3] + API[8:9], ids=lambda x: str(x))
def test_api_vetrina_410_nell_app_completa(client_app, metodo, percorso):
    r = client_app.open(percorso, method=metodo, json={"nome": "x"} if metodo == "POST" else None)
    assert r.status_code == 410, (percorso, r.status_code)
    assert r.get_json()["errore"] == "funzione rimossa"


def test_il_modulo_community_non_importa_piu_il_database():
    import routes.community as com
    for nome in ("_get_conn", "_release_conn", "_ensure_tabelle", "_device"):
        assert not hasattr(com, nome), nome
    import ast
    albero = ast.parse(leggi("routes/community.py"))
    importati = set()
    for n in ast.walk(albero):
        if isinstance(n, ast.Import):
            importati.update(a.name for a in n.names)
        elif isinstance(n, ast.ImportFrom):
            importati.add(n.module)
    assert importati == {"flask"}, importati
    albero.body = albero.body[1:]                         # senza la docstring del modulo
    sorgente = ast.unparse(albero)
    for vietato in ("import db", "from db", "psycopg2", "cur.execute", "INSERT", "DELETE ", "CREATE TABLE"):
        assert vietato not in sorgente, vietato


# ── nessun ingresso alla Vetrina nei template serviti ──────────────────────────

_SEGNI = ("/vetrina", "/v1/community", "Vetrina del Banco", "Pubblica nella Vetrina",
          "btn-pubblica", "btn_pubblica", "apriVetrina", "pubblicaInVetrina", "community-nuova")


def _template_serviti():
    """I template che una rotta può davvero servire: i nomi in render_template("...")."""
    nomi = set()
    re_rt = re.compile(r"""render_template\(\s*["']([^"']+\.html)["']""")
    for cartella in ("routes", "."):
        base = os.path.join(RADICE, cartella)
        for f in os.listdir(base):
            if f.endswith(".py"):
                nomi.update(re_rt.findall(leggi(os.path.join(cartella, f))))
    return sorted(n for n in nomi if os.path.exists(os.path.join(RADICE, "templates", n)))


def _script_locali(html):
    return sorted(set(re.findall(r"""<script[^>]+src=["']/static/([^"'?]+\.js)""", html)))


def test_censimento_template_serviti_ragionevole():
    serviti = _template_serviti()
    assert "quaderno-nuovo.html" in serviti and "home-nuova.html" in serviti
    assert "index.html" not in serviti and "index2.html" not in serviti   # /app e /app2 rimandano a /nuovo
    assert "community-nuova.html" not in serviti
    assert not os.path.exists(os.path.join(RADICE, "templates", "community-nuova.html"))


def test_nessun_template_servito_porta_alla_vetrina():
    trovati = []
    for nome in _template_serviti():
        html = leggi(os.path.join("templates", nome))
        file_da_guardare = [("templates/" + nome, html)]
        for js in _script_locali(html):
            p = os.path.join("static", js)
            if os.path.exists(os.path.join(RADICE, p)):
                file_da_guardare.append((p, leggi(p)))
        for percorso, testo in file_da_guardare:
            for segno in _SEGNI:
                if segno in testo:
                    trovati.append(f"{percorso}: {segno}")
    for p in ("static/sw.js", "static/manifest.json"):
        for segno in _SEGNI:
            if segno in leggi(p):
                trovati.append(f"{p}: {segno}")
    assert not trovati, sorted(set(trovati))


def test_home_e_quaderno_serviti_senza_vetrina(client_app):
    for percorso in ("/nuovo", "/quaderno"):
        r = client_app.get(percorso)
        assert r.status_code == 200, percorso
        html = r.get_data(as_text=True)
        for segno in _SEGNI + ("Vetrina", "Showcase", "Vitrina"):
            assert segno not in html, (percorso, segno)


# ── nel browser vero: il Quaderno non mostra «Pubblica nella Vetrina» ───────────

@pytest.fixture(scope="module")
def server():
    from werkzeug.serving import make_server
    from routes.pagina_quaderno import bp_pag_quaderno
    app = flask.Flask("quaderno_prova", root_path=RADICE, template_folder="templates", static_folder="static")
    app.register_blueprint(bp_pag_quaderno)
    srv = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield "http://127.0.0.1:%d" % srv.server_port
    srv.shutdown()


REC = {"id": "r1", "titolo": "Focaccia 72 ore", "funzione": "appunto", "tipo": "appunto",
       "stato_output": {"testo": "idratazione 75%"}, "creato_at": "2026-12-20T10:00:00"}


def test_quaderno_nel_browser_senza_pulsante_vetrina(server):
    import json
    sync_api = pytest.importorskip("playwright.sync_api")
    chiamate = []
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:  # Chromium non installato
            pytest.skip("Chromium non disponibile: %s" % e)
        pg = b.new_page(viewport={"width": 412, "height": 915}, locale="it-IT")
        pg.set_default_timeout(8000)

        def instrada(route):
            u = route.request.url
            chiamate.append(u)
            if u.startswith(server + "/quaderno") or u.startswith(server + "/static/"):
                return route.continue_()
            if u.startswith(server + "/v1/quaderno2/lista"):
                return route.fulfill(status=200, content_type="application/json",
                                     body=json.dumps({"ok": True, "record": [REC]}))
            if u.startswith(server + "/v1/quaderno2/r1"):
                return route.fulfill(status=200, content_type="application/json",
                                     body=json.dumps({"ok": True, "trovato": True, "record": REC}))
            if u.startswith(server):
                return route.fulfill(status=404, content_type="application/json", body="{}")
            return route.abort()   # niente rete esterna
        pg.route("**/*", instrada)
        pg.goto(server + "/quaderno")
        pg.locator(".qd-item").first.click()
        pg.locator("#btn-modifica").wait_for(state="visible")
        pg.wait_for_timeout(200)
        testo = pg.inner_text("body")
        n_pubblica = pg.locator("#btn-pubblica").count()
        pulsanti = pg.locator("#vista-dettaglio .qd-actions button").all_inner_texts()
        b.close()
    assert "Focaccia 72 ore" in testo                     # il dettaglio è davvero aperto
    assert n_pubblica == 0
    assert "Pubblica" not in testo and "Vetrina" not in testo
    assert [t.strip() for t in pulsanti] == ["Modifica", "Archivia"], pulsanti
    assert not any("/v1/community" in u for u in chiamate)
