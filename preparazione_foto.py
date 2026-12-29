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
import warnings

FORMATI_API = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp", "GIF": "image/gif"}
LATO_LUNGO_MAX = 1568
LIMITE_API_BASE64 = 10_000_000                 # 10 MB in base64 (documentazione Anthropic, API Claude)
# Margine: metà del limite dell'API in base64 (5 MB = anche il limite più stretto, Bedrock). In byte del file:
# base64 cresce di 4/3, quindi 5 000 000 × 3/4 = 3 750 000 byte.
LIMITE_BYTE_FOTO = (LIMITE_API_BASE64 // 2) * 3 // 4
MAX_BYTE_CARICATI = 25 * 1024 * 1024           # oltre, il file non si apre nemmeno (scelta dello sviluppo)
MAX_PIXEL_NON_JPEG = 40_000_000                # PNG/WebP/GIF si decodificano interi: tetto di memoria (sviluppo)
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

    def __init__(self, codice):
        super().__init__(codice)
        self.codice = codice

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


def prepara_foto(dati):
    """(byte, media_type) pronti per il blocco «image» dell'API Anthropic, o FotoNonValida."""
    from PIL import Image, ImageOps, UnidentifiedImageError
    if not dati:
        raise FotoNonValida("vuota")
    if len(dati) > MAX_BYTE_CARICATI:
        raise FotoNonValida("troppo_grande")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            img = Image.open(io.BytesIO(dati))
            formato = img.format
            larg, alt = img.size
    except Image.DecompressionBombError:
        raise FotoNonValida("troppo_grande")
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError):
        raise FotoNonValida("formato" if e_heic(dati) else "non_immagine")
    if formato != "JPEG" and larg * alt > MAX_PIXEL_NON_JPEG:
        raise FotoNonValida("troppo_grande")
    try:
        orientamento = img.getexif().get(0x0112, 1)
    except Exception:
        orientamento = 1
    if (formato in FORMATI_API and orientamento in (1, None) and max(larg, alt) <= LATO_LUNGO_MAX
            and len(dati) <= LIMITE_BYTE_FOTO):
        try:
            with warnings.catch_warnings():    # file troncato o danneggiato: errore onesto, non 400 dell'API
                warnings.simplefilter("ignore", Image.DecompressionBombWarning)
                Image.open(io.BytesIO(dati)).verify()     # verify() vuole un'immagine appena aperta
        except Exception:
            raise FotoNonValida("non_immagine")
        return dati, FORMATI_API[formato]
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            if formato == "JPEG":
                img.draft("RGB", (LATO_LUNGO_MAX * 2, LATO_LUNGO_MAX * 2))   # decodifica ridotta: meno memoria
            img.seek(0)                        # GIF animata: il primo fotogramma (l'API legge solo quello)
            img.load()
            img = ImageOps.exif_transpose(img)
    except Image.DecompressionBombError:
        raise FotoNonValida("troppo_grande")
    except Exception:
        raise FotoNonValida("non_immagine")
    return _ricomprimi(img)


def _ricomprimi(img):
    from PIL import Image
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
