"""Preparazione delle foto prima di mandarle a Claude (PR chat-seguito-877, P1 della revisione interna #879).

Prima /v1/vision (e la lettura delle schede con LETTURA_FOTO_SCHEDE=claude) mandava i byte così come arrivavano:
una foto del telefono da 8-15 MB, un HEIC o un file vuoto finivano all'API Anthropic, che rispondeva 400 a Sonnet e
a Haiku; l'utente leggeva «servizio non disponibile» e il titolare riceveva un avviso (ed un evento Sentry) a ogni
foto. Ora la foto si controlla e si prepara PRIMA della chiamata:
- il tipo si riconosce dai BYTE (Pillow), non dal Content-Type del browser: JPEG, PNG, WebP e GIF vanno bene così;
  un altro formato che Pillow apre (BMP, TIFF…) si converte; HEIC/HEIF che Pillow non apre → errore onesto
  «formato non supportato: usa JPEG o PNG»;
- l'orientamento EXIF si applica ai pixel (la foto arriva dritta) e il lato lungo si riduce a LATO_LUNGO_MAX;
- se pesa troppo si ricomprime sotto LIMITE_BYTE_FOTO (metà del limite dell'API, margine dichiarato);
- file vuoto, non immagine, danneggiato o enorme → FotoNonValida con un messaggio onesto nella lingua dell'utente.
Sono ERRORI DELL'UTENTE: chi chiama risponde 400 senza avviso al titolare e senza evento Sentry.

Fonti dei numeri (documentazione Anthropic «Vision», letta il 29/12/2026):
- formati ammessi: image/jpeg, image/png, image/gif, image/webp;
- dimensione massima per immagine sull'API Claude: 10 MB in base64 (5 MB su Amazon Bedrock);
- lato lungo 1568 px: oltre, i modelli «standard» riducono comunque l'immagine prima di leggerla.
Una foto che non ha bisogno di nulla (formato ammesso, orientamento normale, lato lungo e peso entro i limiti) passa
con i suoi byte originali, senza ricompressione."""
import io
import math
import threading
import warnings

from PIL import Image, ImageFile, ImageOps, UnidentifiedImageError

FORMATI_API = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp", "GIF": "image/gif"}
# Revisione interna #879, secondo giro (P1, classe «risorse illimitate da un input dell'utente»): Pillow apre SOLO
# questi formati (le foto e le immagini comuni; JPEG comprende l'MPO di alcuni telefoni). Gli altri decoder di Pillow (EPS con Ghostscript, PSD, ICO…) non
# girano mai su un file dell'utente.
FORMATI_APERTI = ("JPEG", "PNG", "WEBP", "GIF", "BMP", "TIFF")      # JPEG comprende MPO (foto con più immagini)
LATO_LUNGO_MAX = 1568
LIMITE_API_BASE64 = 10_000_000                 # 10 MB in base64 (documentazione Anthropic, API Claude)
# Margine: metà del limite dell'API in base64 (5 MB = anche il limite più stretto, Bedrock). In byte del file:
# base64 cresce di 4/3, quindi 5 000 000 × 3/4 = 3 750 000 byte.
LIMITE_BYTE_FOTO = (LIMITE_API_BASE64 // 2) * 3 // 4
MAX_BYTE_CARICATI = 25 * 1024 * 1024           # oltre, il file non si legge nemmeno (scelta dello sviluppo)
# Corpo massimo di una richiesta con UNA foto: il file (anche in base64 dentro un JSON, che cresce di 4/3) più 1 MiB
# per i campi e le intestazioni del multipart. Con PIÙ foto (riconosci-ingredienti fino a 6, chat multimodale fino a 4
# più l'audio) il corpo intero resta sotto MAX_CORPO_PIU_FILE. Scelte dello sviluppo, dichiarate.
MAX_CORPO_UNA_FOTO = MAX_BYTE_CARICATI * 4 // 3 + 1024 * 1024
MAX_CORPO_PIU_FILE = 50 * 1024 * 1024
# Tetti in PIXEL, controllati dall'INTESTAZIONE prima di decodificare (Image.open legge solo l'intestazione): un PNG
# di 165 KB a 6300×6300 si decodificava in ~370 MB. Scelte dello sviluppo, dichiarate:
# - JPEG (e MPO) fino a 30 Mpx: si decodifica già ridotto (draft, scala 1/2-1/8 di libjpeg), quindi costa poco; 30 Mpx
#   stanno sopra i 24 MP della foto predefinita degli iPhone recenti (pagina di supporto Apple «Models that support
#   24 MP default resolution»), con margine; i 12 MP predefiniti degli altri telefoni passano. Le modalità ad alta
#   risoluzione (48/50/108/200 MP) ricevono il 400 onesto «troppo grande». Un JPEG progressivo tiene comunque in
#   memoria i coefficienti dell'immagine intera: misurato ~95 MB a 29,6 Mpx.
# - PNG, WebP, GIF, BMP, TIFF fino a 16 Mpx: si decodificano interi (fino a 4 byte a pixel): misurato ~160 MB di picco
#   per un PNG RGBA di 16 Mpx. Le schermate dei telefoni sono 3-4 Mpx.
MAX_PIXEL_FOTO = 30_000_000
MAX_PIXEL_NON_JPEG = 16_000_000
# Al massimo PREPARAZIONI_SIMULTANEE decodifiche per processo (gunicorn: 8 thread per processo): il picco di memoria
# resta ~PREPARAZIONI_SIMULTANEE × (MAX_PIXEL_NON_JPEG × 4 byte) anche con molte foto insieme. Le altre aspettano (una
# preparazione dura meno di un secondo o due).
PREPARAZIONI_SIMULTANEE = 2
_PREPARAZIONI = threading.BoundedSemaphore(PREPARAZIONI_SIMULTANEE)

# Difesa in profondità per QUALSIASI apertura con Pillow nel processo (oggi solo qui): oltre MAX_PIXEL_FOTO Pillow
# avvisa, oltre il doppio rifiuta già all'apertura (DecompressionBombError). E un file troncato non si «completa» mai
# in silenzio: load() solleva l'errore (JPEG troncato = errore dell'utente, non un 400 dell'API).
Image.MAX_IMAGE_PIXELS = MAX_PIXEL_FOTO
ImageFile.LOAD_TRUNCATED_IMAGES = False
# L'avviso di Pillow fra MAX_IMAGE_PIXELS e il doppio non serve (qui si rifiuta prima di decodificare) e
# warnings.catch_warnings non è sicuro fra thread: filtro unico, una volta sola.
warnings.filterwarnings("ignore", category=Image.DecompressionBombWarning)
QUALITA_JPEG = (85, 75, 65, 55)

MESSAGGI = {
    "vuota": {"it": "La foto è vuota: scattala o sceglila di nuovo.",
              "en": "The photo is empty: take or choose it again.",
              "es": "La foto está vacía: hazla o elígela de nuevo."},
    "non_immagine": {"it": "Il file non è un'immagine leggibile: usa una foto JPEG o PNG.",
                     "en": "The file is not a readable image: use a JPEG or PNG photo.",
                     "es": "El archivo no es una imagen legible: usa una foto JPEG o PNG."},
    "formato": {"it": "Formato non supportato: usa JPEG o PNG.",
                "en": "Unsupported format: use JPEG or PNG.",
                "es": "Formato no compatible: usa JPEG o PNG."},
    "troppo_grande": {"it": "La foto è troppo grande: usane una più piccola, in JPEG o PNG.",
                      "en": "The photo is too large: use a smaller one, in JPEG or PNG.",
                      "es": "La foto es demasiado grande: usa una más pequeña, en JPEG o PNG."},
}


class FotoNonValida(ValueError):
    """Errore dell'UTENTE (foto vuota, non immagine, formato non supportato, troppo grande): niente avviso al
    titolare, niente Sentry. `codice` è una chiave di MESSAGGI."""

    def __init__(self, codice, peso=False):
        super().__init__(codice)
        self.codice = codice
        self.peso = peso               # True: il FILE (o il corpo della richiesta) pesa troppo → 413, non 400

    def messaggio(self, lang="it"):
        m = MESSAGGI.get(self.codice, MESSAGGI["non_immagine"])
        return m.get(lang, m["it"])


def e_heic(dati):
    """HEIC/HEIF/AVIF dei telefoni: contenitore ISO-BMFF con «ftyp» al byte 4 e un marchio della famiglia."""
    return (len(dati) >= 12 and dati[4:8] == b"ftyp"
            and dati[8:12] in (b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"mif1", b"msf1", b"avif"))


def _ha_trasparenza(img):
    return img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info)


def _salva(img, formato, **k):
    buf = io.BytesIO()
    img.save(buf, formato, **k)
    return buf.getvalue()


def controlla_byte(dati):
    """Controlli che non decodificano nulla (si fanno PRIMA del limite giornaliero): vuota o troppo pesante."""
    if not dati:
        raise FotoNonValida("vuota")
    if len(dati) > MAX_BYTE_CARICATI:
        raise FotoNonValida("troppo_grande", peso=True)


def leggi_file_limitato(file_caricato, massimo=MAX_BYTE_CARICATI):
    """I byte di un file caricato (werkzeug FileStorage), letti fino a `massimo` + 1: oltre, FotoNonValida
    («troppo_grande») senza tenere in memoria il resto."""
    dati = file_caricato.read(massimo + 1)
    if len(dati) > massimo:
        raise FotoNonValida("troppo_grande", peso=True)
    return dati


def corpo_troppo_grande(massimo):
    """Per la richiesta Flask in corso, PRIMA di leggerne il corpo (request.files, request.json): True se il
    Content-Length dichiarato supera `massimo`. Imposta anche request.max_content_length: un corpo senza
    Content-Length (chunked) che supera il tetto si ferma durante la lettura con 413 (gestore in app.py)."""
    from flask import request
    request.max_content_length = massimo
    n = request.content_length
    return n is not None and n > massimo


def prepara_foto(dati):
    """(byte, media_type) pronti per il blocco «image» dell'API Anthropic, o FotoNonValida.
    Revisione interna #879, secondo giro (P1): dimensioni lette dall'INTESTAZIONE e controllate prima di decodificare
    (MAX_PIXEL_FOTO, MAX_PIXEL_NON_JPEG); JPEG decodificato già ridotto (draft); riduzione prima della rotazione EXIF; al massimo
    PREPARAZIONI_SIMULTANEE decodifiche per processo."""
    controlla_byte(dati)
    with _PREPARAZIONI:
        return _prepara(dati)


def _prepara(dati):
    try:
        img = Image.open(io.BytesIO(dati), formats=FORMATI_APERTI)    # solo l'intestazione, niente pixel
        formato = img.format
        larg, alt = img.size
    except Image.DecompressionBombError:
        raise FotoNonValida("troppo_grande")
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError):
        raise FotoNonValida("formato" if e_heic(dati) else "non_immagine")
    if larg * alt > (MAX_PIXEL_FOTO if formato in ("JPEG", "MPO") else MAX_PIXEL_NON_JPEG):
        raise FotoNonValida("troppo_grande")
    try:
        orientamento = img.getexif().get(0x0112, 1)
    except Exception:
        orientamento = 1
    if (formato in FORMATI_API and orientamento in (1, None) and max(larg, alt) <= LATO_LUNGO_MAX
            and len(dati) <= LIMITE_BYTE_FOTO):
        # passa coi suoi byte: prima si controlla che sia INTERA. verify() guarda la struttura (CRC del PNG) ma non i
        # dati di un JPEG; load() completo (LOAD_TRUNCATED_IMAGES=False) trova il file troncato o danneggiato.
        # Piccola per costruzione (lato ≤ LATO_LUNGO_MAX): la decodifica intera costa al massimo ~10 MB.
        try:
            Image.open(io.BytesIO(dati), formats=FORMATI_APERTI).verify()   # verify() vuole un'immagine nuova
            Image.open(io.BytesIO(dati), formats=FORMATI_APERTI).load()
        except Exception:
            raise FotoNonValida("non_immagine")
        return dati, FORMATI_API[formato]
    try:
        if formato in ("JPEG", "MPO") and max(larg, alt) > LATO_LUNGO_MAX:
            # decodifica già ridotta (scala 1/2, 1/4 o 1/8 di libjpeg) al più piccolo formato ≥ LATO_LUNGO_MAX
            f = LATO_LUNGO_MAX / max(larg, alt)
            img.draft("RGB", (max(1, math.ceil(larg * f)), max(1, math.ceil(alt * f))))
        img.seek(0)                            # GIF animata: il primo fotogramma (l'API legge solo quello)
        img.load()
        img.thumbnail((LATO_LUNGO_MAX, LATO_LUNGO_MAX), Image.LANCZOS)       # riduci PRIMA di ruotare
        img = ImageOps.exif_transpose(img)
    except Image.DecompressionBombError:
        raise FotoNonValida("troppo_grande")
    except Exception:
        raise FotoNonValida("non_immagine")
    return _ricomprimi(img)


def _ricomprimi(img):
    img.thumbnail((LATO_LUNGO_MAX, LATO_LUNGO_MAX), Image.LANCZOS)
    if _ha_trasparenza(img):
        png = _salva(img.convert("RGBA"), "PNG", optimize=True)
        if len(png) <= LIMITE_BYTE_FOTO:
            return png, "image/png"
        sfondo = Image.new("RGB", img.size, (255, 255, 255))           # trasparenza su bianco, poi JPEG
        sfondo.paste(img.convert("RGBA"), mask=img.convert("RGBA").split()[-1])
        img = sfondo
    img = img.convert("RGB")
    while True:
        for q in QUALITA_JPEG:
            jpg = _salva(img, "JPEG", quality=q, optimize=True)
            if len(jpg) <= LIMITE_BYTE_FOTO:
                return jpg, "image/jpeg"
        if max(img.size) < 200:
            raise FotoNonValida("troppo_grande")
        img = img.resize((max(1, img.width * 3 // 4), max(1, img.height * 3 // 4)), Image.LANCZOS)
