# -*- coding: utf-8 -*-
"""immagini_locali.py — archivio LOCALE delle foto (PR-I1, criterio di lancio C6).

Perche': il browser dell'utente non deve chiedere niente a domini esterni prima del
consenso. Quindi le foto (Pexels, Pixabay, ...) le scarica il NOSTRO server, una volta,
le riduce e le salva sul disco. Il browser chiede solo /img/c/<impronta>.jpg a noi.

Due regole di sicurezza, volute:
1. La rotta pubblica (/img/c/, routes/img_locali.py) LEGGE SOLO DAL DISCO. Non scarica
   mai niente. Nessun URL scritto da un utente arriva mai a uno scaricamento (niente SSRF).
2. Lo scaricamento avviene solo dentro il codice server (localizza), nel punto in cui
   il server ha gia' scelto la foto da un'API di stock. Elenco CHIUSO di host, solo
   https, redirect controllati uno per uno, timeout, tetto di dimensione, solo immagini
   vere (controllate con Pillow, non solo con l'header).

Nome del file = sha256 del JPEG FINALE (quello che serviamo). Motivi:
- la stessa impronta indica sempre gli stessi byte: la cache "immutable" di un anno
  e' onesta (un file non cambia mai sotto lo stesso nome);
- la stessa foto da URL diversi diventa un file solo (gli URL pixabay.com/get cambiano
  ogni 24 ore: con l'impronta dell'URL avremmo un doppione al giorno);
- servira' identico per i loghi caricati (salva_bytes, PR-I3).
Per non riscaricare una foto gia' presa, teniamo un piccolo indice su disco:
<cartella>/idx/<sha256 della chiave> contiene il nome del file. La chiave e' l'indirizzo
STABILE della foto (per Pexels/Pixabay la pagina della foto, passata dal chiamante);
senza chiave si usa l'URL dell'immagine, tranne pixabay.com/get (cambia ogni 24 ore:
indicizzarlo creerebbe un file d'indice nuovo a ogni ricerca, senza mai riusarlo).

Cartella: IMMAGINI_DIR se impostata; altrimenti <RAILWAY_VOLUME_MOUNT_PATH>/img-cache;
altrimenti (sviluppo, test, volume assente) una cartella temporanea, con un avviso nel
log una volta sola. Comportamento dichiarato senza volume: tutto funziona, ma i file si
perdono a ogni deploy e vengono riscaricati alla prima apertura (piu' lento, non rotto).

Tetto di spazio: IMMAGINI_TETTO_MB (predefinito 1024). Oltre il tetto non salva e
restituisce None: la pagina mostra "nessuna foto", come oggi quando la foto manca.
Nessuna scrittura sul database.
"""
import hashlib
import io
import logging
import os
import re
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request

log = logging.getLogger(__name__)

PREFISSO_URL = "/img/c/"
NOME_RE = re.compile(r"^[0-9a-f]{64}\.jpg$")

LATO_MAX = 640          # px, lato lungo
QUALITA_JPEG = 82
MAX_BYTE = 5 * 1024 * 1024   # 5 MB scaricati al massimo
TIMEOUT_S = 10
MAX_REDIRECT = 3
MAX_PIXEL = 40_000_000  # difesa dalle "bombe di decompressione"
TIPI_AMMESSI = ("image/jpeg", "image/png", "image/webp")
FORMATI_PIL = {"JPEG", "PNG", "WEBP"}

# Host ammessi: elenco CHIUSO, confronto esatto del nome (niente sottodomini liberi).
HOST_AMMESSI = {"images.pexels.com", "pixabay.com", "cdn.pixabay.com", "upload.wikimedia.org"}
HOST_CLOUDINARY = "res.cloudinary.com"   # ammesso solo con percorso /<nostro cloud>/

_LOCK = threading.Lock()
_AVVISO_DATO = {"temp": False}
_SPAZIO = {"cartella": None, "byte": None}


# ---------------------------------------------------------------- cartella e spazio

def cartella():
    """Cartella dell'archivio (creata se manca)."""
    base = (os.environ.get("IMMAGINI_DIR") or "").strip()
    if not base:
        vol = (os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or "").strip()
        if vol:
            base = os.path.join(vol, "img-cache")
    if not base:
        base = os.path.join(tempfile.gettempdir(), "matter-img-cache")
        if not _AVVISO_DATO["temp"]:
            _AVVISO_DATO["temp"] = True
            log.warning("immagini_locali: nessun volume (RAILWAY_VOLUME_MOUNT_PATH/IMMAGINI_DIR). "
                        "Uso %s: le foto si perdono al deploy e vengono riscaricate.", base)
    os.makedirs(os.path.join(base, "idx"), exist_ok=True)
    return base


def _tetto_byte():
    try:
        mb = int((os.environ.get("IMMAGINI_TETTO_MB") or "1024").strip())
    except ValueError:
        mb = 1024
    return max(0, mb) * 1024 * 1024


def _spazio_usato(d):
    """Byte occupati dai .jpg dell'archivio (contati una volta, poi aggiornati a ogni salvataggio)."""
    if _SPAZIO["cartella"] != d or _SPAZIO["byte"] is None:
        tot = 0
        try:
            with os.scandir(d) as it:
                for e in it:
                    if e.is_file() and NOME_RE.match(e.name):
                        tot += e.stat().st_size
        except OSError:
            pass
        _SPAZIO["cartella"], _SPAZIO["byte"] = d, tot
    return _SPAZIO["byte"]


def percorso_file(nome):
    """Percorso su disco per un nome valido (64 esadecimali + .jpg), altrimenti None.
    Il nome e' controllato con un'espressione chiusa: niente '/', niente '..'."""
    if not isinstance(nome, str) or not NOME_RE.match(nome):
        return None
    return os.path.join(cartella(), nome)


# ---------------------------------------------------------------- controllo URL

def url_ammesso(url):
    """True solo per https, host nell'elenco chiuso, porta standard, senza utente/password.
    Cloudinary solo con il percorso del NOSTRO cloud (CLOUDINARY_CLOUD_NAME)."""
    if not isinstance(url, str) or len(url) > 2048:
        return False
    try:
        p = urllib.parse.urlsplit(url.strip())
        porta = p.port
    except ValueError:
        return False
    if p.scheme != "https" or p.username or p.password or porta not in (None, 443):
        return False
    host = (p.hostname or "").lower()
    if host in HOST_AMMESSI:
        return True
    if host == HOST_CLOUDINARY:
        cloud = (os.environ.get("CLOUDINARY_CLOUD_NAME") or "").strip()
        return bool(cloud) and p.path.startswith("/" + cloud + "/")
    return False


# ---------------------------------------------------------------- scaricamento

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Non seguire i redirect da soli: li controlliamo noi, uno per uno, con url_ammesso."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect())


def _scarica(url):
    """Scarica un'immagine da un URL GIA' scelto dal server. Restituisce i byte o None.
    Controlli: host ammesso (anche dopo ogni redirect), timeout, tetto 5 MB, tipo immagine."""
    for _ in range(MAX_REDIRECT + 1):
        if not url_ammesso(url):
            return None
        req = urllib.request.Request(url, headers={"User-Agent": "MatterLab/1.0",
                                                   "Accept": "image/jpeg,image/png,image/webp"})
        try:
            resp = _OPENER.open(req, timeout=TIMEOUT_S)
        except urllib.error.HTTPError as e:
            if e.code in (301, 302, 303, 307, 308):
                dove = e.headers.get("Location") if e.headers else None
                if not dove:
                    return None
                url = urllib.parse.urljoin(url, dove)
                continue
            return None
        except Exception:
            return None
        try:
            tipo = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if tipo not in TIPI_AMMESSI:
                return None
            lung = resp.headers.get("Content-Length")
            if lung is not None:
                try:
                    if int(lung) > MAX_BYTE:
                        return None
                except ValueError:
                    return None
            dati = resp.read(MAX_BYTE + 1)
            if not dati or len(dati) > MAX_BYTE:
                return None
            return dati
        except Exception:
            return None
        finally:
            try:
                resp.close()
            except Exception:
                pass
    return None  # troppi redirect


# ---------------------------------------------------------------- riduzione e salvataggio

def _riduci(dati):
    """JPEG <= 640 px di lato lungo, qualita' 82, senza metadati (EXIF tolto).
    None se non e' un'immagine vera JPEG/PNG/WEBP o se Pillow manca."""
    try:
        from PIL import Image, ImageOps
    except Exception:
        log.warning("immagini_locali: Pillow assente, non salvo foto non ridotte.")
        return None
    try:
        with Image.open(io.BytesIO(dati)) as prova:
            if prova.format not in FORMATI_PIL:
                return None
            w, h = prova.size
            if w <= 0 or h <= 0 or w * h > MAX_PIXEL:
                return None
            prova.verify()
        with Image.open(io.BytesIO(dati)) as img:
            img = ImageOps.exif_transpose(img)  # gira la foto come la vede l'occhio, poi l'EXIF sparisce
            if img.mode in ("RGBA", "LA", "P"):
                img = img.convert("RGBA")
                fondo = Image.new("RGB", img.size, (255, 255, 255))
                fondo.paste(img, mask=img.split()[-1])
                img = fondo
            elif img.mode != "RGB":
                img = img.convert("RGB")
            img.thumbnail((LATO_MAX, LATO_MAX))
            out = io.BytesIO()
            img.save(out, format="JPEG", quality=QUALITA_JPEG, optimize=True, progressive=True)
            return out.getvalue()
    except Exception:
        return None


def _scrivi_atomico(percorso, dati):
    d = os.path.dirname(percorso)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(dati)
        os.replace(tmp, percorso)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _salva_jpeg(jpeg):
    """Salva il JPEG finale col nome sha256 dei suoi byte. Restituisce il nome o None."""
    nome = hashlib.sha256(jpeg).hexdigest() + ".jpg"
    d = cartella()
    percorso = os.path.join(d, nome)
    with _LOCK:
        if os.path.isfile(percorso):
            return nome  # stessa foto = stesso file
        if _spazio_usato(d) + len(jpeg) > _tetto_byte():
            log.warning("immagini_locali: tetto di spazio raggiunto, foto non salvata.")
            return None
        try:
            _scrivi_atomico(percorso, jpeg)
        except OSError:
            return None
        _SPAZIO["byte"] = _spazio_usato(d) + len(jpeg)
    return nome


def _chiave_url(url):
    return hashlib.sha256(url.strip().encode("utf-8")).hexdigest()


def _da_indice(url):
    try:
        with open(os.path.join(cartella(), "idx", _chiave_url(url)), "r", encoding="ascii") as f:
            nome = f.read().strip()
    except (OSError, UnicodeDecodeError):
        return None
    if NOME_RE.match(nome) and os.path.isfile(os.path.join(cartella(), nome)):
        return nome
    return None


def _in_indice(url, nome):
    try:
        _scrivi_atomico(os.path.join(cartella(), "idx", _chiave_url(url)), nome.encode("ascii"))
    except OSError:
        pass


# ---------------------------------------------------------------- API pubblica (lato server)

def url_pubblico(nome):
    return PREFISSO_URL + nome


def _chiave_indice(url, chiave):
    if isinstance(chiave, str) and chiave.strip():
        return chiave.strip()
    try:
        p = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if (p.hostname or "").lower() == "pixabay.com" and p.path.startswith("/get/"):
        return None  # URL temporaneo: non si indicizza
    return url


def localizza(url, chiave=None):
    """Da un URL di stock GIA' scelto dal server a "/img/c/<sha256>.jpg", oppure None.
    chiave: indirizzo stabile della foto (es. la pagina su Pexels/Pixabay) per l'indice.
    Mai chiamare con un URL che arriva dall'utente senza filtro: url_ammesso e' comunque
    il primo controllo e respinge tutto cio' che non e' nell'elenco chiuso."""
    if not url_ammesso(url):
        return None
    k = _chiave_indice(url, chiave)
    nome = _da_indice(k) if k else None
    if nome:
        return url_pubblico(nome)
    dati = _scarica(url)
    if not dati:
        return None
    jpeg = _riduci(dati)
    if not jpeg:
        return None
    nome = _salva_jpeg(jpeg)
    if not nome:
        return None
    if k:
        _in_indice(k, nome)
    return url_pubblico(nome)


def salva_bytes(dati):
    """Per i file caricati dagli utenti (loghi, PR-I3): stessa riduzione e stesso nome.
    Nessuno scaricamento."""
    if not dati or len(dati) > MAX_BYTE:
        return None
    jpeg = _riduci(dati)
    if not jpeg:
        return None
    nome = _salva_jpeg(jpeg)
    return url_pubblico(nome) if nome else None
