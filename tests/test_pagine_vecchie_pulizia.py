"""Audit design 19/12 — pulizia delle pagine vecchie e di servizio (correzione 10, punti 16-17).

Prima:
- /static/build.html era pubblica: pulsanti «Migrate DB modello», «Build server»… (le chiamate
  chiedono la chiave admin, ma la pagina la vedeva chiunque);
- la 404 era fuori dal design dell'app (Georgia, logo a pillola, niente intestazione né piè di pagina);
- /lab/<ingrediente-inesistente> e /scienza/<scheda-inesistente> rispondevano HTTP 200;
- «Scheda non trovata.» era una riga sola, senza ricerca né link utili;
- /famiglie (vuota) era indicizzabile dai motori di ricerca.
Dopo: build.html fuori da static/ (resta solo dietro /admin/build con la chiave), 404 col design
dell'app, 404 vero per ingredienti e schede che non esistono (se il DB non risponde resta 200:
meglio una pagina vera in più che un 404 sbagliato), «Scheda non trovata» con ricerca e link,
/famiglie con noindex e nessun link che la apra.
Niente Postgres: grafo finto in memoria."""
import os
import re

import pytest

import db
from js_funzioni import RADICE, esegui, estrai_funzione, leggi


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("ADMIN_SECRET", "chiave-di-prova")
    from app import app
    app.config["TESTING"] = True
    return app.test_client()


# ── build.html ──────────────────────────────────────────────────────────────────

def test_build_html_non_e_piu_pubblica(client):
    assert not os.path.exists(os.path.join(RADICE, "static", "build.html"))
    r = client.get("/static/build.html")
    assert r.status_code == 404
    assert b"Migrate DB" not in r.data


def test_build_resta_solo_per_admin(client):
    r = client.get("/admin/build")   # C7: senza sessione rimanda al modulo di accesso
    assert r.status_code == 302 and r.headers["Location"].startswith("/admin/accesso?prossima=")
    r = client.get("/admin/build", headers={"X-Admin-Secret": "chiave-di-prova"})
    assert r.status_code == 200
    assert b"Build Dataset Ingredienti" in r.data


def test_nessuna_pagina_viva_linka_build_html():
    for cartella in ("templates", "static"):
        for nome in os.listdir(os.path.join(RADICE, cartella)):
            if nome.endswith((".html", ".js")) and nome != "admin-build.html":
                assert "build.html" not in leggi(os.path.join(cartella, nome)), nome


# ── 404 ────────────────────────────────────────────────────────────────────────

def test_404_col_design_dell_app(client):
    r = client.get("/pagina-che-non-esiste")
    assert r.status_code == 404
    html = r.get_data(as_text=True)
    assert "/static/matter-v5.css" in html
    assert 'class="m-wm"' in html and 'class="b">Bench<' in html
    assert '<footer class="mt-footer-legale"' in html
    assert "Georgia" not in html
    assert "Cerca un ingrediente o torna alla home." in html   # testo neutro (rifiniture 22/12)
    assert "Non invento" not in html
    assert 'href="/nuovo"' in html and 'href="/scienza"' in html
    assert "/lab/" in html               # cerca un ingrediente


def test_404_api_resta_json(client):
    r = client.get("/v1/rotta-che-non-esiste")
    assert r.status_code == 404 and r.get_json() == {"errore": "Risorsa non trovata."}


# ── 404 vero per ingredienti e schede inesistenti ───────────────────────────────

class _R:
    def __init__(self, righe):
        self.righe = righe

    def fetchall(self):
        return self.righe

    def fetchone(self):
        return self.righe[0] if self.righe else None


class _GrafoFinto:
    """Nodi: 'pomodoro' (Ingrediente), 'fen-crioscopia' (Fenomeno). Ricette: 'negroni'."""
    def __init__(self):
        self.query = []

    def execute(self, sql, params=()):
        s = " ".join(sql.split())
        self.query.append(s)
        assert s.upper().startswith("SELECT"), "solo letture"
        p = [str(x).lower() for x in params]
        if "FROM ricette" in s:
            return _R([("ric-iba-negroni",)] if "negroni" in p else [])
        if "'Fenomeno','Tecnica'" in s:
            return _R([("fen-crioscopia", "Abbassamento crioscopico", {})]
                      if "fen-crioscopia" in p or "%crioscop%" in p else [])
        if "'Ingrediente','Prodotto'" in s:
            return _R([("ing-pomodoro", "pomodoro", {})] if "pomodoro" in p else [])
        return _R([])


class _GrafoGuasto:
    def execute(self, *a, **k):
        raise RuntimeError("DB giù")


@pytest.fixture
def grafo(monkeypatch):
    g = _GrafoFinto()
    monkeypatch.setattr(db, "carica_grafo", lambda: g)
    return g


@pytest.mark.parametrize("rotta,atteso", [
    ("/lab/pomodoro", 200),            # ingrediente vero
    ("/lab/negroni", 200),             # preparazione vera (cocktail aperto per nome)
    ("/lab/zzqqxx", 404),
    ("/scienza/fen-crioscopia", 200),
    ("/scienza/crioscop", 200),        # stessa ricerca larga dell'API
    ("/scienza/zzqqxx", 404),
    ("/scienza", 200),
])
def test_stato_http_giusto(client, grafo, rotta, atteso):
    r = client.get(rotta)
    assert r.status_code == atteso, (rotta, r.status_code)


def test_inesistente_mostra_comunque_la_pagina_con_lo_stato_vuoto(client, grafo):
    r = client.get("/lab/zzqqxx")
    assert r.status_code == 404
    html = r.get_data(as_text=True)
    assert "Laboratorio — Matter Bench" in html          # la pagina del Lab, col suo stato vuoto
    assert r.headers.get("Cache-Control", "").startswith("no-cache")
    r = client.get("/scienza/zzqqxx")
    assert r.status_code == 404 and "Scienza · Matter Bench" in r.get_data(as_text=True)


def test_db_giu_resta_200(client, monkeypatch):
    monkeypatch.setattr(db, "carica_grafo", lambda: _GrafoGuasto())
    assert client.get("/lab/zzqqxx").status_code == 200
    assert client.get("/scienza/zzqqxx").status_code == 200


# ── «Scheda non trovata» ───────────────────────────────────────────────────────

def test_scheda_non_trovata_con_ricerca_e_link():
    t = leggi("templates/scienza.html")
    js = ("var window = {_lang:'it'}; var _L = function(o){ return o.it; };\n"
          "function esc(s){ return String(s); }\n"
          + estrai_funzione(t, "function schedaNonTrovata(") + ";\n")
    e = esegui(js, "esito({h: schedaNonTrovata('fen-zz-qq')});", {})
    h = e["h"]
    assert "Questa scheda non c" in h
    assert 'action="/scienza"' in h and 'name="q"' in h and 'value="zz qq"' in h
    assert 'href="/scienza"' in h and 'href="/impara"' in h
    assert "schedaNonTrovata(slug)" in t


def test_elenco_scienza_legge_q_dall_indirizzo():
    t = leggi("templates/scienza.html")
    assert re.search(r"URLSearchParams\(location\.search\)\.get\('q'\)", t)


# ── /famiglie ───────────────────────────────────────────────────────────────────

def test_famiglie_linkata_solo_dalla_home():
    # PR famiglie-cucina (22-12): la pagina ora ha contenuto vero (categorie di cucina),
    # quindi niente più noindex. Giro 23/12 (PR home-ingressi): l'ingresso è nella home,
    # porta «Ingrediente»; nessun'altra pagina la linka.
    assert 'name="robots"' not in leggi("templates/famiglie.html")
    assert 'href="/famiglie"' in leggi("templates/home-nuova.html")
    for cartella in ("templates", "static"):
        for nome in os.listdir(os.path.join(RADICE, cartella)):
            if nome.endswith((".html", ".js")) and nome not in ("famiglie.html", "home-nuova.html"):
                assert not re.search(r"""["'(]/famiglie\b""", leggi(os.path.join(cartella, nome))), nome
