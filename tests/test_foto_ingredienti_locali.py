"""PR-I2 — foto degli ingredienti dal nostro server (criterio di lancio C6).

Prima (master):
- /v1/foto-ingrediente-nuovo/<nome> e /v1/foto-ingrediente/<nome> restituiscono l'URL di
  Pexels/Pixabay/Unsplash e il browser lo carica in <img> (richiesta esterna, IP dell'utente
  ai fornitori, prima di qualunque consenso; per Pixabay e' anche contro le sue regole);
- la ricerca prova anche Unsplash, che vieta copie e proxy;
- il credito e' solo testo, senza link a Pexels/Pixabay ne' alla pagina della foto;
- /lab/<ingrediente> scarica i dati della foto e mostra «Foto: X / Pexels» senza mostrare la foto.
Dopo:
- l'URL e' /img/c/<sha256>.jpg sul nostro dominio (copia fatta dal server, PR-I1);
- Unsplash non e' piu' nella ricerca degli ingredienti;
- credito: fotografo con link alla pagina della foto + link alla fonte (solo <a>, nessun caricamento);
- /lab non chiede piu' la foto e non mostra crediti falsi.
Nessuna rete vera: le API di stock e lo scaricatore sono finti; nel browser ogni richiesta
non locale viene registrata e bloccata."""
import io
import json
import threading
import urllib.request

import flask
import pytest
from PIL import Image

import immagini

try:  # su master il modulo non esiste: i test devono FALLIRE sulle asserzioni, non saltare
    import immagini_locali
except ImportError:  # pragma: no cover
    immagini_locali = None

DOMINI_VIETATI = ("images.pexels.com", "pixabay.com", "images.unsplash.com", "cdn.pixabay.com")
URL_PEXELS = "https://images.pexels.com/photos/1/pexels-photo-1.jpeg?auto=compress&w=940"
PAGINA_PEXELS = "https://www.pexels.com/photo/pomodori-rossi-1/"


def _jpeg():
    out = io.BytesIO()
    Image.new("RGB", (1200, 800), (210, 40, 30)).save(out, format="JPEG")
    return out.getvalue()


JPEG = _jpeg()


class _Risposta:
    def __init__(self, corpo):
        self._c = corpo
        self.headers = {"Content-Type": "image/jpeg", "Content-Length": str(len(corpo))}

    def read(self, n=-1):
        return self._c if n is None or n < 0 else self._c[:n]

    def close(self):
        pass


class _Opener:
    def __init__(self):
        self.chiamate = []

    def open(self, req, timeout=None):
        self.chiamate.append(req.full_url)
        if req.full_url != URL_PEXELS:
            raise AssertionError("scaricamento non previsto: " + req.full_url)
        return _Risposta(JPEG)


def _pexels_finto(query, rank=0, no_filtro=False):
    return {"url": URL_PEXELS, "autore": "Ana Rossi", "fonte": PAGINA_PEXELS, "fonte_nome": "Pexels"}


def _unsplash_finto(query, rank=0, no_filtro=False):
    return {"url": "https://images.unsplash.com/photo-1?w=1080", "autore": "U", "fonte": "https://unsplash.com/photos/1",
            "fonte_nome": "Unsplash"}


def _vietato(*a, **k):
    raise AssertionError("rete vera vietata nei test")


def _prepara(mp, cartella, pexels=_pexels_finto):
    """Stock finto + scaricatore finto + cartella di prova + cache svuotate."""
    mp.setenv("IMMAGINI_DIR", str(cartella))
    mp.setattr(immagini, "_pexels", pexels)
    mp.setattr(immagini, "_pixabay", lambda *a, **k: None)
    mp.setattr(immagini, "_unsplash", _unsplash_finto)
    mp.setattr(urllib.request, "urlopen", _vietato)
    op = _Opener()
    if immagini_locali is not None:
        mp.setattr(immagini_locali, "_OPENER", op)
        mp.setattr(immagini_locali, "_SPAZIO", {"cartella": None, "byte": None})
    import routes.foto_nuovo as fn
    mp.setattr(fn, "_CACHE", {})
    import routes.pwa as pwa
    mp.setattr(pwa, "_FOTO_ING_CACHE", {})
    return op


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("ADMIN_SECRET", "chiave-di-prova")
    op = _prepara(monkeypatch, tmp_path / "img")
    from app import app
    app.config["TESTING"] = True
    c = app.test_client()
    c.opener = op
    return c


# ------------------------------------------------------------------ endpoint JSON

@pytest.mark.parametrize("endpoint", ["/v1/foto-ingrediente-nuovo/pomodoro", "/v1/foto-ingrediente/pomodoro"])
def test_endpoint_restituisce_foto_dal_nostro_server(client, endpoint):
    d = client.get(endpoint).get_json()
    assert d["url"] and d["url"].startswith("/img/c/"), d
    testo = json.dumps(d)
    assert "images.pexels.com" not in testo and "unsplash" not in testo
    # la foto e' davvero servita da noi
    r = client.get(d["url"])
    assert r.status_code == 200 and r.mimetype == "image/jpeg"
    with Image.open(io.BytesIO(r.data)) as im:
        assert max(im.size) == 640
    assert client.opener.chiamate == [URL_PEXELS]


def test_credito_con_link_a_fonte_e_fotografo(client):
    d = client.get("/v1/foto-ingrediente-nuovo/pomodoro").get_json()
    assert d["autore"] == "Ana Rossi"
    assert d["fonte"] == "Pexels"
    assert d["fonte_url"] == PAGINA_PEXELS
    assert d["fonte_home"] == "https://www.pexels.com"


def test_seconda_apertura_non_riscarica(client):
    import routes.foto_nuovo as fn
    a = client.get("/v1/foto-ingrediente-nuovo/pomodoro").get_json()
    fn._CACHE.clear()
    b = client.get("/v1/foto-ingrediente-nuovo/pomodoro").get_json()
    assert a["url"] == b["url"]
    assert client.opener.chiamate == [URL_PEXELS]


def test_copia_non_riuscita_nessuna_foto(client, monkeypatch):
    if immagini_locali is not None:
        monkeypatch.setattr(immagini_locali, "localizza", lambda url: None)
    d = client.get("/v1/foto-ingrediente-nuovo/pomodoro").get_json()
    assert d == {"url": None}


def test_link_pagina_foto_solo_host_della_fonte(client, monkeypatch):
    def pexels_sporco(*a, **k):
        r = _pexels_finto("x")
        r["fonte"] = "javascript:alert(1)"
        return r
    monkeypatch.setattr(immagini, "_pexels", pexels_sporco)
    d = client.get("/v1/foto-ingrediente-nuovo/pomodoro").get_json()
    assert d.get("fonte_url") == ""


def test_unsplash_tolto_dalla_ricerca_ingredienti(monkeypatch):
    monkeypatch.setattr(immagini, "_pexels", lambda *a, **k: None)
    monkeypatch.setattr(immagini, "_pixabay", lambda *a, **k: None)
    chiamate = []
    monkeypatch.setattr(immagini, "_unsplash", lambda *a, **k: chiamate.append(a) or _unsplash_finto("x"))
    assert immagini.cerca_immagine_ingrediente("pomodoro") is None
    assert chiamate == []


def test_foto_unsplash_mai_esposta(client, monkeypatch):
    monkeypatch.setattr(immagini, "_pexels", _unsplash_finto)   # anche se arrivasse, non passa
    d = client.get("/v1/foto-ingrediente-nuovo/pomodoro").get_json()
    assert d == {"url": None}


def test_html_servito_senza_domini_di_stock(client):
    """Scansione dell'HTML e del JSON serviti con dati finti: nessun dominio di stock."""
    pezzi = []
    for p in ("/scopri-nuovo/pomodoro", "/scopri-nuovo", "/v1/foto-ingrediente-nuovo/pomodoro",
              "/v1/foto-ingrediente/pomodoro"):
        r = client.get(p)
        assert r.status_code == 200, p
        pezzi.append(r.get_data(as_text=True))
    testo = "\n".join(pezzi)
    for dom in DOMINI_VIETATI:
        assert dom not in testo, dom


def test_lab_non_chiede_la_foto_e_niente_credito_finto():
    from js_funzioni import leggi
    html = leggi("templates/lab-esperimento.html")
    assert "/v1/foto-ingrediente" not in html
    assert "FOTO.credito" not in html


# ------------------------------------------------------------------ browser vero

sync_api = pytest.importorskip("playwright.sync_api")

CRITERI = {"ingrediente": "pomodoro", "relazioni": [
    {"ingrediente": "basilico", "criterio": "base_aromatica", "evidenza": {"composti_condivisi": 12}},
    {"ingrediente": "aglio", "criterio": "base_aromatica", "evidenza": {"composti_condivisi": 7}},
    {"ingrediente": "mozzarella", "criterio": "tradizione", "evidenza": {}},
], "fonte": {"composti": "FlavorDB"}}
PROT = [{"id": "prot-1", "nome": "Sugo", "ipotesi": "Voglio un sugo denso",
         "bersaglio": {"valore": "15", "unita": "min"}, "fenomeni": [{"nome": "Riduzione"}],
         "reagenti": [{"nome": "pomodoro", "quantita": 500, "unita": "g"}]}]
API_FINTE = {
    "/v1/criteri/pomodoro": CRITERI,
    "/v1/ingrediente/pomodoro": {"nome": "pomodoro", "categoria": "ortaggio"},
    "/v1/ingrediente/pomodoro/protocolli": {"esperimenti": PROT, "n_esperimenti": 1},
    "/v1/protocollo/prot-1": PROT[0],
}


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    from werkzeug.serving import make_server
    from js_funzioni import RADICE
    from routes.foto_nuovo import bp_foto_nuovo
    from routes.lab_esperimento import bp_lab
    from routes.scopri_nuovo import bp_scopri_nuovo
    mp = pytest.MonkeyPatch()
    op = _prepara(mp, tmp_path_factory.mktemp("img"))
    app = flask.Flask("foto_prova", root_path=RADICE, template_folder="templates", static_folder="static")
    app.register_blueprint(bp_scopri_nuovo)
    app.register_blueprint(bp_foto_nuovo)
    app.register_blueprint(bp_lab)
    try:
        from routes.img_locali import bp_img_locali
        app.register_blueprint(bp_img_locali)
    except ImportError:  # master
        pass
    srv = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield "http://127.0.0.1:%d" % srv.server_port, op
    srv.shutdown()
    mp.undo()


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:  # Chromium non installato (in CI non c'e')
            pytest.skip("Chromium non disponibile: %s" % e)
        yield b
        b.close()


def _apri(browser, base, percorso):
    ctx = browser.new_context(viewport={"width": 420, "height": 900}, locale="it-IT")
    pg = ctx.new_page()
    pg.set_default_timeout(8000)
    esterne, locali = [], []

    def instrada(route):
        req = route.request
        url = req.url
        if not url.startswith(base):
            esterne.append((req.resource_type, url))
            return route.abort()          # niente rete esterna, ma la registriamo
        locali.append(url[len(base):])
        chiave = url[len(base):].split("?")[0]
        if chiave in API_FINTE:
            return route.fulfill(status=200, content_type="application/json", body=json.dumps(API_FINTE[chiave]))
        if chiave.startswith("/v1/") and not chiave.startswith("/v1/foto-ingrediente"):
            return route.fulfill(status=404, content_type="application/json", body="{}")
        return route.continue_()           # pagina, static, foto-ingrediente vero, /img/c/

    pg.route("**/*", instrada)
    pg.goto(base + percorso)
    return ctx, pg, esterne, locali


def test_scopri_foto_dal_nostro_server_e_credito_con_link(browser, server):
    base, _op = server
    ctx, pg, esterne, locali = _apri(browser, base, "/scopri-nuovo/pomodoro")
    try:
        pg.wait_for_function("document.getElementById('centro-foto').getAttribute('src')")
        pg.wait_for_function("document.getElementById('centro-foto').complete")
        immagini_esterne = [u for t, u in esterne if t == "image" or any(d in u for d in DOMINI_VIETATI)]
        assert immagini_esterne == [], immagini_esterne   # master: images.pexels.com
        src = pg.get_attribute("#centro-foto", "src")
        assert src.startswith("/img/c/"), src
        assert pg.evaluate("document.getElementById('centro-foto').naturalWidth") == 640
        assert pg.is_visible("#centro-foto-wrap")
        assert any(u.startswith("/img/c/") for u in locali)
        # credito visibile: fotografo -> pagina della foto, fonte -> pexels.com
        assert pg.is_visible("#centro-foto-cred")
        link = pg.eval_on_selector_all("#centro-foto-cred a", "els => els.map(a => [a.textContent, a.href, a.rel])")
        assert ["Ana Rossi", PAGINA_PEXELS, "noopener noreferrer"] in link, link
        assert ["Pexels", "https://www.pexels.com/", "noopener noreferrer"] in link, link
        dom = pg.content()
        for d in ("images.pexels.com", "images.unsplash.com", "pixabay.com"):
            assert d not in dom, d
    finally:
        ctx.close()


def test_lab_nessuna_immagine_esterna_e_nessun_credito_finto(browser, server):
    base, _op = server
    ctx, pg, esterne, locali = _apri(browser, base, "/lab/pomodoro")
    try:
        pg.wait_for_selector(".lab-h1")
        pg.wait_for_timeout(300)
        assert pg.query_selector(".lab-credit") is None   # master: «Foto: Ana Rossi / Pexels» senza foto
        assert not any(u.startswith("/v1/foto-ingrediente") for u in locali), locali
        assert "Pexels" not in pg.inner_text("body")
        immagini_esterne = [u for t, u in esterne if t == "image" or any(d in u for d in DOMINI_VIETATI)]
        assert immagini_esterne == [], immagini_esterne
    finally:
        ctx.close()
