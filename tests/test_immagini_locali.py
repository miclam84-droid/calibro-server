"""PR-I1 — archivio locale delle foto e rotta /img/c/<sha256>.jpg (criterio di lancio C6).

Prima (master): la rotta /img/c/ non esiste (404 anche per un file presente) e non esiste
nessun archivio locale: il browser carica le foto da images.pexels.com, pixabay.com, ...
Dopo:
- /img/c/<64 esadecimali>.jpg legge SOLO dal disco: 200 + cache di un anno se il file c'e',
  404 per tutto il resto (nomi strani, ../, maiuscole, altre estensioni). Non scarica mai.
- localizza(url) scarica solo da un elenco chiuso di host https, rifiuta redirect verso fuori,
  file oltre 5 MB, contenuti che non sono immagini vere; riduce a 640 px, toglie l'EXIF,
  salva col nome sha256 dei byte serviti; la stessa foto due volte = un file, un download.
Nessuna rete vera: lo scaricatore e urllib.request.urlopen sono sostituiti da finti."""
import hashlib
import io
import os
import socket
import urllib.error
import urllib.request

import pytest
from PIL import Image

import immagini_locali as il

H64 = "a" * 64


def _jpeg(w=2000, h=1000, exif=True, fmt="JPEG"):
    img = Image.new("RGB", (w, h), (200, 30, 30))
    out = io.BytesIO()
    if exif and fmt == "JPEG":
        ex = Image.Exif()
        ex[0x010F] = "FotocameraSegreta"   # Make
        ex[0x0131] = "programma-segreto"   # Software
        img.save(out, format="JPEG", exif=ex.tobytes())
    else:
        img.save(out, format=fmt)
    return out.getvalue()


class _Risposta:
    def __init__(self, corpo, tipo="image/jpeg", lunghezza="auto"):
        self._corpo = corpo
        self.headers = {"Content-Type": tipo}
        if lunghezza == "auto":
            self.headers["Content-Length"] = str(len(corpo))
        elif lunghezza is not None:
            self.headers["Content-Length"] = str(lunghezza)
        self.letti = 0

    def read(self, n=-1):
        dati = self._corpo if n is None or n < 0 else self._corpo[:n]
        self.letti += len(dati)
        return dati

    def close(self):
        pass


class _Opener:
    """Finto opener: per ogni URL una risposta (o un'eccezione). Registra le chiamate."""
    def __init__(self, mappa):
        self.mappa = mappa
        self.chiamate = []

    def open(self, req, timeout=None):
        url = req.full_url
        self.chiamate.append((url, timeout))
        r = self.mappa.get(url)
        if r is None:
            raise AssertionError("richiesta non prevista: " + url)
        if isinstance(r, Exception):
            raise r
        return r


@pytest.fixture(autouse=True)
def niente_rete(monkeypatch, tmp_path):
    """Archivio in una cartella di prova; qualsiasi rete vera fa fallire il test."""
    monkeypatch.setenv("IMMAGINI_DIR", str(tmp_path / "img"))
    monkeypatch.delenv("IMMAGINI_TETTO_MB", raising=False)
    monkeypatch.setattr(il, "_SPAZIO", {"cartella": None, "byte": None})

    def vietato(*a, **k):
        raise AssertionError("rete vera vietata nei test")
    monkeypatch.setattr(urllib.request, "urlopen", vietato)
    monkeypatch.setattr(socket, "create_connection", vietato)
    monkeypatch.setattr(il, "_OPENER", _Opener({}))
    yield


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("ADMIN_SECRET", "chiave-di-prova")
    from app import app
    app.config["TESTING"] = True
    return app.test_client()


# ------------------------------------------------------------------ rotta /img/c/

def test_rotta_serve_file_presente_con_cache_di_un_anno(client, tmp_path):
    cart = tmp_path / "img"
    cart.mkdir(parents=True, exist_ok=True)
    dati = _jpeg(10, 10, exif=False)
    nome = hashlib.sha256(dati).hexdigest() + ".jpg"
    (cart / nome).write_bytes(dati)
    r = client.get("/img/c/" + nome)
    assert r.status_code == 200, "prima (master) la rotta non esiste: 404"
    assert r.mimetype == "image/jpeg"
    assert r.data == dati
    assert r.headers["Cache-Control"] == "public, max-age=31536000, immutable"
    assert r.headers.get("X-Content-Type-Options") == "nosniff"


@pytest.mark.parametrize("percorso", [
    "/img/c/" + H64 + ".jpg",                 # nome valido ma file assente
    "/img/c/abc.jpg",
    "/img/c/" + "A" * 64 + ".jpg",            # maiuscole
    "/img/c/" + H64 + ".png",
    "/img/c/" + H64 + ".jpg.exe",
    "/img/c/" + "a" * 63 + ".jpg",
    "/img/c/../app.py",
    "/img/c/..%2fapp.py",
    "/img/c/%2e%2e%2f%2e%2e%2fapp.py",
    "/img/c/" + H64 + ".jpg/../../app.py",
    "/img/c/idx",
    "/img/c/",
])
def test_rotta_rifiuta_nomi_strani(client, tmp_path, percorso):
    cart = tmp_path / "img"
    (cart / "idx").mkdir(parents=True, exist_ok=True)
    r = client.get(percorso)
    assert r.status_code == 404
    assert b"import" not in r.data   # mai il contenuto di un file del server


def test_rotta_non_scarica_mai(client, monkeypatch):
    chiamate = []
    monkeypatch.setattr(il, "_scarica", lambda *a, **k: chiamate.append(a) or b"")
    monkeypatch.setattr(il, "localizza", lambda *a, **k: chiamate.append(a) or None)
    for p in ("/img/c/" + H64 + ".jpg",
              "/img/c/https%3A%2F%2Fimages.pexels.com%2Fx.jpg",
              "/img/c/" + H64 + ".jpg?url=https://images.pexels.com/x.jpg"):
        assert client.get(p).status_code == 404
    assert chiamate == []
    assert il._OPENER.chiamate == []


def test_percorso_file_solo_nomi_chiusi():
    assert il.percorso_file(H64 + ".jpg").endswith(H64 + ".jpg")
    for cattivo in ("../" + H64 + ".jpg", H64 + ".jpg/..", "x" * 64 + ".jpg", None, 5, ""):
        assert il.percorso_file(cattivo) is None


# ------------------------------------------------------------------ elenco chiuso di host

@pytest.mark.parametrize("url", [
    "http://images.pexels.com/photos/1/a.jpeg",            # niente https
    "https://evil.example/a.jpg",
    "https://images.pexels.com.evil.example/a.jpg",
    "https://evil.example/?images.pexels.com",
    "https://images.pexels.com@evil.example/a.jpg",
    "https://user:pw@images.pexels.com/a.jpg",
    "https://images.pexels.com:8443/a.jpg",
    "https://images.unsplash.com/photo-1",                 # Unsplash: non copiabile
    "https://res.cloudinary.com/altro-cloud/image/upload/a.jpg",
    "file:///etc/passwd",
    "https://127.0.0.1/a.jpg",
    "https://169.254.169.254/latest/meta-data/",
    "/img/c/" + H64 + ".jpg",
    "",
    None,
])
def test_localizza_rifiuta_host_fuori_elenco_senza_scaricare(url, monkeypatch):
    monkeypatch.setenv("CLOUDINARY_CLOUD_NAME", "nostro-cloud")
    assert il.localizza(url) is None
    assert il._OPENER.chiamate == []


def test_cloudinary_solo_nostro_cloud(monkeypatch):
    monkeypatch.delenv("CLOUDINARY_CLOUD_NAME", raising=False)
    assert not il.url_ammesso("https://res.cloudinary.com/nostro-cloud/image/upload/a.jpg")
    monkeypatch.setenv("CLOUDINARY_CLOUD_NAME", "nostro-cloud")
    assert il.url_ammesso("https://res.cloudinary.com/nostro-cloud/image/upload/a.jpg")
    assert not il.url_ammesso("https://res.cloudinary.com/nostro-cloudX/a.jpg")


# ------------------------------------------------------------------ scaricamento

URL_OK = "https://images.pexels.com/photos/1/pexels-photo-1.jpeg?w=940"


def test_localizza_scarica_riduce_toglie_exif_e_salva(monkeypatch, tmp_path):
    op = _Opener({URL_OK: _Risposta(_jpeg())})
    monkeypatch.setattr(il, "_OPENER", op)
    u = il.localizza(URL_OK)
    assert u and u.startswith("/img/c/") and u.endswith(".jpg")
    nome = u[len("/img/c/"):]
    f = tmp_path / "img" / nome
    dati = f.read_bytes()
    assert hashlib.sha256(dati).hexdigest() + ".jpg" == nome    # nome = impronta dei byte serviti
    with Image.open(io.BytesIO(dati)) as im:
        assert im.format == "JPEG"
        assert max(im.size) == 640 and im.size == (640, 320)
        assert not im.getexif()                                  # EXIF tolto
    assert b"FotocameraSegreta" not in dati and b"programma-segreto" not in dati
    assert op.chiamate == [(URL_OK, il.TIMEOUT_S)]


def test_stessa_foto_due_volte_un_file_un_download(monkeypatch, tmp_path):
    op = _Opener({URL_OK: _Risposta(_jpeg())})
    monkeypatch.setattr(il, "_OPENER", op)
    a = il.localizza(URL_OK)
    b = il.localizza(URL_OK)
    assert a == b
    assert len(op.chiamate) == 1
    jpg = [n for n in os.listdir(tmp_path / "img") if n.endswith(".jpg")]
    assert len(jpg) == 1


def test_stessi_byte_da_url_diversi_un_file(monkeypatch, tmp_path):
    corpo = _jpeg(800, 600, exif=False)
    u2 = "https://pixabay.com/get/token-diverso.jpg"
    monkeypatch.setattr(il, "_OPENER", _Opener({URL_OK: _Risposta(corpo), u2: _Risposta(corpo)}))
    assert il.localizza(URL_OK) == il.localizza(u2)
    assert len([n for n in os.listdir(tmp_path / "img") if n.endswith(".jpg")]) == 1


def test_png_con_trasparenza_diventa_jpeg(monkeypatch):
    img = Image.new("RGBA", (300, 300), (0, 0, 0, 0))
    out = io.BytesIO()
    img.save(out, format="PNG")
    monkeypatch.setattr(il, "_OPENER", _Opener({URL_OK: _Risposta(out.getvalue(), "image/png")}))
    assert il.localizza(URL_OK).startswith("/img/c/")


def test_redirect_verso_fuori_rifiutato(monkeypatch):
    err = urllib.error.HTTPError(URL_OK, 302, "Found", {"Location": "https://evil.example/x.jpg"}, None)
    op = _Opener({URL_OK: err})
    monkeypatch.setattr(il, "_OPENER", op)
    assert il.localizza(URL_OK) is None
    assert [c[0] for c in op.chiamate] == [URL_OK]   # evil.example mai contattato


def test_redirect_dentro_elenco_seguito(monkeypatch):
    dest = "https://cdn.pixabay.com/photo/a.jpg"
    err = urllib.error.HTTPError(URL_OK, 301, "Moved", {"Location": dest}, None)
    monkeypatch.setattr(il, "_OPENER", _Opener({URL_OK: err, dest: _Risposta(_jpeg(100, 100))}))
    assert il.localizza(URL_OK).startswith("/img/c/")


def test_troppi_redirect_rifiutati(monkeypatch):
    mappa = {}
    for i in range(6):
        a = "https://cdn.pixabay.com/r%d.jpg" % i
        b = "https://cdn.pixabay.com/r%d.jpg" % (i + 1)
        mappa[a] = urllib.error.HTTPError(a, 302, "Found", {"Location": b}, None)
    monkeypatch.setattr(il, "_OPENER", _Opener(mappa))
    assert il.localizza("https://cdn.pixabay.com/r0.jpg") is None


def test_redirect_reale_non_seguito_da_urllib():
    """L'opener vero non segue i redirect da solo (li controlliamo noi)."""
    h = il._NoRedirect()
    req = urllib.request.Request(URL_OK)
    assert h.redirect_request(req, None, 302, "Found", {}, "https://evil.example/") is None


def test_rifiuta_file_troppo_grande_dichiarato(monkeypatch):
    r = _Risposta(b"x", lunghezza=il.MAX_BYTE + 1)
    monkeypatch.setattr(il, "_OPENER", _Opener({URL_OK: r}))
    assert il.localizza(URL_OK) is None
    assert r.letti == 0   # non legge nemmeno il corpo


def test_rifiuta_file_troppo_grande_senza_lunghezza(monkeypatch):
    r = _Risposta(b"\xff\xd8" + b"0" * (il.MAX_BYTE + 10), lunghezza=None)
    monkeypatch.setattr(il, "_OPENER", _Opener({URL_OK: r}))
    assert il.localizza(URL_OK) is None
    assert r.letti <= il.MAX_BYTE + 1   # si ferma al tetto


@pytest.mark.parametrize("tipo,corpo", [
    ("text/html", b"<html>non sono una foto</html>"),
    ("image/svg+xml", b"<svg xmlns='http://www.w3.org/2000/svg'/>"),
    ("application/octet-stream", None),
    ("image/jpeg", b"<html>finge di essere un jpeg</html>"),   # header bugiardo
    ("image/jpeg", None),                                       # GIF vero con header jpeg
])
def test_rifiuta_non_immagini(monkeypatch, tmp_path, tipo, corpo):
    if corpo is None:
        out = io.BytesIO()
        Image.new("RGB", (20, 20)).save(out, format="GIF")
        corpo = out.getvalue()
    monkeypatch.setattr(il, "_OPENER", _Opener({URL_OK: _Risposta(corpo, tipo)}))
    assert il.localizza(URL_OK) is None
    assert not [n for n in os.listdir(tmp_path / "img") if n.endswith(".jpg")]


def test_errore_di_rete_restituisce_none(monkeypatch):
    monkeypatch.setattr(il, "_OPENER", _Opener({URL_OK: OSError("timeout")}))
    assert il.localizza(URL_OK) is None


def test_tetto_di_spazio(monkeypatch, tmp_path):
    monkeypatch.setenv("IMMAGINI_TETTO_MB", "0")
    monkeypatch.setattr(il, "_OPENER", _Opener({URL_OK: _Risposta(_jpeg())}))
    assert il.localizza(URL_OK) is None
    assert not [n for n in os.listdir(tmp_path / "img") if n.endswith(".jpg")]


# ------------------------------------------------------------------ cartella

def test_cartella_dal_volume_railway(monkeypatch, tmp_path):
    monkeypatch.delenv("IMMAGINI_DIR", raising=False)
    monkeypatch.setenv("RAILWAY_VOLUME_MOUNT_PATH", str(tmp_path / "vol"))
    assert il.cartella() == str(tmp_path / "vol" / "img-cache")


def test_senza_volume_ripiego_temporaneo_dichiarato(monkeypatch, tmp_path, caplog):
    import tempfile
    monkeypatch.delenv("IMMAGINI_DIR", raising=False)
    monkeypatch.delenv("RAILWAY_VOLUME_MOUNT_PATH", raising=False)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "t"))
    os.makedirs(tmp_path / "t", exist_ok=True)
    monkeypatch.setattr(il, "_AVVISO_DATO", {"temp": False})
    with caplog.at_level("WARNING"):
        d = il.cartella()
    assert d == str(tmp_path / "t" / "matter-img-cache")
    assert "nessun volume" in caplog.text


def test_salva_bytes_stesso_formato():
    u = il.salva_bytes(_jpeg(50, 50))
    assert u.startswith("/img/c/") and len(u) == len("/img/c/") + 64 + 4
    assert il.salva_bytes(b"non immagine") is None


def test_pixabay_get_non_indicizzato_senza_chiave(monkeypatch, tmp_path):
    """Gli URL pixabay.com/get cambiano ogni 24 ore: niente file d'indice inutili."""
    u = "https://pixabay.com/get/token-1.jpg"
    monkeypatch.setattr(il, "_OPENER", _Opener({u: _Risposta(_jpeg(100, 100))}))
    assert il.localizza(u).startswith("/img/c/")
    assert os.listdir(tmp_path / "img" / "idx") == []


def test_chiave_stabile_evita_di_riscaricare_url_che_cambiano(monkeypatch, tmp_path):
    pagina = "https://pixabay.com/photos/pomodoro-123/"
    u1, u2 = "https://pixabay.com/get/token-1.jpg", "https://pixabay.com/get/token-2.jpg"
    op = _Opener({u1: _Risposta(_jpeg(100, 100)), u2: _Risposta(_jpeg(100, 100))})
    monkeypatch.setattr(il, "_OPENER", op)
    a = il.localizza(u1, chiave=pagina)
    b = il.localizza(u2, chiave=pagina)
    assert a == b
    assert [c[0] for c in op.chiamate] == [u1]
    assert len(os.listdir(tmp_path / "img" / "idx")) == 1
