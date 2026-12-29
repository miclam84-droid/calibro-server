"""Preparazione delle foto prima di mandarle a Claude (PR chat-seguito-877, P1 della revisione interna #879).

Prima /v1/vision (e la lettura delle schede con LETTURA_FOTO_SCHEDE=claude) mandava i byte così come arrivavano:
una foto del telefono da 8-15 MB, un HEIC o un file vuoto finivano all'API Anthropic, che rispondeva 400 a Sonnet e
a Haiku; l'utente leggeva «servizio non disponibile» e il titolare riceveva un avviso (ed un evento Sentry) a ogni
foto. Ora la foto si controlla e si prepara PRIMA della chiamata:
- il tipo si riconosce dai BYTE, non dal Content-Type del browser: si accettano SOLO JPEG, PNG, WebP e GIF (i
  formati dell'API, quelli delle foto del telefono e delle schermate); un altro formato d'immagine (HEIC/HEIF, TIFF,
  BMP, ICO, PSD…) → errore onesto «formato non supportato: usa JPEG o PNG» PRIMA di Pillow e del limite giornaliero
  (quarto giro: il TIFF costava 28 s di CPU e 2,9 GB all'apertura);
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
import re
import struct
import threading
import time
import warnings

from PIL import Image, ImageFile, ImageOps, UnidentifiedImageError

FORMATI_API = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp", "GIF": "image/gif"}
# Revisione interna #879, secondo giro (P1, classe «risorse illimitate da un input dell'utente»): Pillow apre SOLO
# questi formati (le foto e le immagini comuni; JPEG comprende l'MPO di alcuni telefoni). Gli altri decoder di Pillow (EPS con Ghostscript, PSD, ICO…) non
# girano mai su un file dell'utente.
# Quarto giro (P1 della verifica, classe «formati che Pillow apre con costo illimitato PRIMA della decodifica»): TIFF
# e BMP tolti. Un TIFF di 24 MB con 12 M StripOffsets costava 28 s di CPU e 2,9 GB in TiffImagePlugin._setup (una
# tessera Python per offset, senza letture: il lettore a tempo non scattava); le foto del telefono sono JPEG, HEIC
# (rifiutato con messaggio onesto), PNG o WebP, e BMP/TIFF non servono. Restano i quattro formati dell'API, ciascuno con
# la sua struttura controllata in controlla_byte prima di Pillow (vedi MAX_CHUNK_PNG, MAX_BLOCCHI_GIF, MAX_CHUNK_WEBP).
FORMATI_APERTI = ("JPEG", "PNG", "WEBP", "GIF")      # JPEG comprende MPO (foto con più immagini)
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
# - PNG, WebP, GIF fino a 16 Mpx: si decodificano interi (fino a 4 byte a pixel): misurato ~160 MB di picco
#   per un PNG RGBA di 16 Mpx. Le schermate dei telefoni sono 3-4 Mpx.
MAX_PIXEL_FOTO = 30_000_000
MAX_PIXEL_NON_JPEG = 16_000_000
# Al massimo PREPARAZIONI_SIMULTANEE decodifiche per processo (gunicorn: 8 thread per processo); le altre aspettano.
# MEMORIA MISURATA (verifica finale #879, gunicorn gthread vero 2×8, 16 WebP lossless 16 Mpx RGBA inviate insieme):
# picco ~1,1 GB per processo, poi resta 0,6-0,9 GB (memoria che l'allocatore trattiene fra un thread e l'altro).
# Limitata e non cresce con il numero di richieste, ma NON è il «~2 × 64 MB» dei soli pixel: va dichiarata così.
PREPARAZIONI_SIMULTANEE = 2
_PREPARAZIONI = threading.BoundedSemaphore(PREPARAZIONI_SIMULTANEE)
# Terzo giro (P1 della verifica finale, TEMPO di CPU): la memoria era limitata, il tempo no (JPEG progressivo da
# 30 Mpx con 50 000 scansioni duplicate da 20 byte: 1 MB → 41 s di CPU, 5 MB → 168 s). Tre tetti, scelte dello
# sviluppo dichiarate:
# - ATTESA_MAX_PREPARAZIONE: chi trova le decodifiche occupate aspetta al massimo 20 s, poi 503 onesto «troppe foto in
#   elaborazione, riprova tra poco» (la foto non conta nel limite giornaliero). Prima la coda era senza fine.
# - MAX_SCANSIONI_JPEG / MAX_SEGMENTI_JPEG: i marcatori di un JPEG si contano PRIMA di decodificare (nessun pixel,
#   una ricerca per segmento). Un JPEG progressivo comune ha 6-10 scansioni (libjpeg/Pillow: 10 a colori) e una
#   ventina di segmenti; oltre 64 scansioni o 1000 segmenti → 400 onesto «foto non supportata». Misurato: 30 Mpx
#   progressivo con 64 scansioni (54 duplicate) 0,25 s; il JPEG rumoroso da 13 MB, 10 scansioni, 0,7 s.
# - TEMPO_MAX_DECODIFICA: difesa in profondità, 10 s dall'inizio della decodifica. Pillow decodifica in C senza
#   punti di interruzione: il tempo si controlla a ogni blocco che Pillow legge dal file (64 KiB alla volta per JPEG,
#   PNG, GIF), quindi lo sforamento massimo è il costo di un blocco. WebP si decodifica in una sola chiamata C: per
#   lui il tempo lo limitano il tetto in pixel, il peso del file e MAX_CHUNK_WEBP (dichiarato).
ATTESA_MAX_PREPARAZIONE = 20
MAX_SCANSIONI_JPEG = 64
MAX_SEGMENTI_JPEG = 1000
TEMPO_MAX_DECODIFICA = 10.0
# Quarto giro: la struttura di PNG, GIF e WebP si conta PRIMA di Pillow, come gli SOS del JPEG (nessun pixel, al più
# un tetto di passi Python sui byte). Pillow legge i chunk del PNG, i blocchi del GIF prima del primo fotogramma e i
# chunk del WebP uno per uno; misurato su db4fac0 con file da 25 MiB: PNG con 2,2 M chunk vuoti 7,5 s e 253 MB
# all'apertura (9,5 s se stanno dopo i dati), 2,2 M IDAT vuoti 5,6 s, 25 000 iCCP compressi 4,4 s; GIF con 3,3 M
# estensioni 7,8 s, con un commento in 13 M sottoblocchi oltre 120 s (Pillow concatena il commento: costo quadratico);
# WebP con 3,3 M chunk sconosciuti 131 MB. Scelte dello sviluppo, dichiarate:
# - MAX_CHUNK_PNG: un PNG di libpng ha IDAT da 8 KiB (25 MiB → ~3200 chunk), Pillow li scrive da 64 KiB; 10 000 chunk
#   in tutto costano a Pillow ~0,03 s. MAX_CHUNK_COMPRESSI_PNG: iCCP/zTXt/iTXt (Pillow ne decomprime fino a 1 MB
#   l'uno) al più 64; una foto ne ha 0-3.
# - MAX_BLOCCHI_GIF: sottoblocchi (e byte estranei, che Pillow salta uno per uno) prima del primo fotogramma, che è
#   l'unico che si legge (seek(0): l'API legge solo quello; i fotogrammi dopo non si leggono mai, quindi il tetto sui
#   fotogrammi letti è 1). MAX_SOTTOBLOCCHI_COMMENTO_GIF: sottoblocchi di commento (≤ 64 KB in tutto).
# - MAX_CHUNK_WEBP: chunk di primo livello (in un WebP animato uno per fotogramma); un adesivo animato ne ha decine.
MAX_CHUNK_PNG = 10_000
MAX_CHUNK_COMPRESSI_PNG = 64
MAX_BLOCCHI_GIF = 4096
MAX_SOTTOBLOCCHI_COMMENTO_GIF = 256
MAX_CHUNK_WEBP = 10_000
CODICE_OCCUPATO = "occupato"
# prossimo marcatore vero di un JPEG: 0xFF seguito da un byte che non sia 0x00 (byte di riempimento dei dati
# compressi), RST0-RST7 (dentro i dati compressi) o un altro 0xFF (riempimento fra segmenti). Come next_marker di libjpeg.
_MARCATORE_JPEG = re.compile(rb"\xff[^\x00\xd0-\xd7\xff]")
_occupato = {"n": 0, "ultimo_log": 0.0}
_occupato_lock = threading.Lock()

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
    "non_supportata": {"it": "Questa foto non è supportata: riprova con un'altra foto in JPEG o PNG.",
                       "en": "This photo is not supported: try again with another photo in JPEG or PNG.",
                       "es": "Esta foto no es compatible: inténtalo con otra foto en JPEG o PNG."},
    CODICE_OCCUPATO: {"it": "Troppe foto in elaborazione in questo momento: riprova tra poco.",
                      "en": "Too many photos are being processed right now: try again shortly.",
                      "es": "Hay demasiadas fotos en proceso en este momento: inténtalo de nuevo en un momento."},
}


class FotoNonValida(ValueError):
    """Errore dell'UTENTE (foto vuota, non immagine, formato non supportato, troppo grande): niente avviso al
    titolare, niente Sentry. `codice` è una chiave di MESSAGGI. Terzo giro: `stato` impone lo stato HTTP (503 per
    CODICE_OCCUPATO, «troppe foto in elaborazione»: non è colpa dell'utente, ma nemmeno un guasto da segnalare a ogni
    caso)."""

    def __init__(self, codice, peso=False, stato=None):
        super().__init__(codice)
        self.codice = codice
        self.peso = peso               # True: il FILE (o il corpo della richiesta) pesa troppo → 413, non 400
        self.stato = stato             # None: 400 (413 se peso)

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


def formato_dai_byte(dati):
    """Il formato ammesso riconosciuto dalla firma (le stesse prove di Pillow, _accept di ciascun plugin), o None."""
    if dati[:3] == b"\xff\xd8\xff":
        return "JPEG"
    if dati[:8] == b"\x89PNG\r\n\x1a\n":
        return "PNG"
    if dati[:6] in (b"GIF87a", b"GIF89a"):
        return "GIF"
    if dati[:4] == b"RIFF" and dati[8:12] == b"WEBP":
        return "WEBP"
    return None


def e_altro_formato_immagine(dati):
    """Un formato d'immagine riconoscibile ma non ammesso: HEIC/HEIF/AVIF, TIFF (anche BigTIFF), BMP, ICO/CUR, PSD,
    JPEG 2000, JPEG XL. Serve solo a scegliere il messaggio («formato» invece di «non_immagine»)."""
    return (e_heic(dati)
            or dati[:4] in (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+")                     # TIFF, BigTIFF
            or (dati[:2] == b"BM" and len(dati) >= 18
                and struct.unpack_from("<I", dati, 14)[0] in (12, 16, 40, 52, 56, 64, 108, 124))  # BMP
            or (dati[:4] in (b"\x00\x00\x01\x00", b"\x00\x00\x02\x00") and len(dati) >= 6
                and dati[4:6] != b"\x00\x00")                                                  # ICO, CUR
            or dati[:4] == b"8BPS"                                                               # PSD
            or dati[:12] == b"\x00\x00\x00\x0cjP  \r\n\x87\n" or dati[:4] == b"\xff\x4f\xff\x51"   # JPEG 2000
            or dati[:2] == b"\xff\x0a" or dati[:12] == b"\x00\x00\x00\x0cJXL \r\n\x87\n")         # JPEG XL


def controlla_byte(dati):
    """Controlli che non decodificano nulla (si fanno PRIMA del limite giornaliero): vuota, troppo pesante, JPEG con
    troppe scansioni o troppi segmenti (terzo giro). Quarto giro: formato dalla firma (solo JPEG, PNG, GIF, WebP; un
    altro formato d'immagine → «formato», il resto → «non_immagine») e struttura di PNG, GIF e WebP contata prima di
    Pillow."""
    if not dati:
        raise FotoNonValida("vuota")
    if len(dati) > MAX_BYTE_CARICATI:
        raise FotoNonValida("troppo_grande", peso=True)
    formato = formato_dai_byte(dati)
    if formato is None:
        raise FotoNonValida("formato" if e_altro_formato_immagine(dati) else "non_immagine")
    {"JPEG": controlla_struttura_jpeg, "PNG": controlla_struttura_png, "GIF": controlla_struttura_gif,
     "WEBP": controlla_struttura_webp}[formato](dati)


def controlla_struttura_png(dati):
    """Quarto giro: scorre i chunk di un PNG (lunghezza, tipo; si salta il contenuto) fino a IEND o alla fine dei
    byte, come li legge Pillow (all'apertura fino al primo IDAT, poi gli IDAT nella decodifica, poi gli altri fino a
    IEND). Oltre MAX_CHUNK_PNG chunk o MAX_CHUNK_COMPRESSI_PNG chunk compressi (iCCP, zTXt, iTXt) →
    FotoNonValida("non_supportata"). Costo: al più MAX_CHUNK_PNG passi, nessuna decompressione."""
    pos, chunk, compressi, n = 8, 0, 0, len(dati)
    while pos + 8 <= n:
        lunghezza, tipo = struct.unpack_from(">I4s", dati, pos)
        chunk += 1
        if chunk > MAX_CHUNK_PNG:
            raise FotoNonValida("non_supportata")
        if tipo in (b"iCCP", b"zTXt", b"iTXt"):
            compressi += 1
            if compressi > MAX_CHUNK_COMPRESSI_PNG:
                raise FotoNonValida("non_supportata")
        if tipo == b"IEND":
            return
        pos += 12 + lunghezza


def controlla_struttura_gif(dati):
    """Quarto giro: ripete il percorso di GifImageFile._seek(0) di Pillow (12.3) fino al primo fotogramma, l'unico che
    si legge: estensioni lette per sottoblocchi (data(): un byte di lunghezza, 0 = fine), commento concatenato,
    byte che non sono «!», «,» o «;» saltati uno per uno. Conta ogni sottoblocco letto e ogni byte saltato: oltre
    MAX_BLOCCHI_GIF, o oltre MAX_SOTTOBLOCCHI_COMMENTO_GIF sottoblocchi di commento → FotoNonValida("non_supportata").
    Come Pillow: dopo il primo sottoblocco di un'estensione (non commento) si leggono sottoblocchi finché uno è vuoto,
    anche se il primo era già il terminatore."""
    n = len(dati)
    if n < 13:
        return
    pos = 13 + ((3 << ((dati[10] & 7) + 1)) if dati[10] & 0x80 else 0)
    conto = {"blocchi": 0, "commento": 0}

    def passo(commento=False):
        conto["blocchi"] += 1
        conto["commento"] += commento
        if conto["blocchi"] > MAX_BLOCCHI_GIF or conto["commento"] > MAX_SOTTOBLOCCHI_COMMENTO_GIF:
            raise FotoNonValida("non_supportata")

    def sottoblocco(p, commento=False):
        """(contenuto del blocco o None se vuoto, posizione dopo): come GifImageFile.data()."""
        passo(commento)
        if p >= n or dati[p] == 0:
            return None, p + 1
        return dati[p + 1:p + 1 + dati[p]], p + 1 + dati[p]

    while pos < n:
        s = dati[pos]
        pos += 1
        if s in (0x3B, 0x2C):                  # fine, o il primo fotogramma: Pillow si ferma qui
            return
        if s != 0x21:                          # byte estraneo: Pillow lo salta e legge il successivo
            passo()
            continue
        if pos >= n:
            return
        etichetta = dati[pos]
        pos += 1
        blocco, pos = sottoblocco(pos, etichetta == 0xFE)
        if etichetta == 0xFE:                  # commento: sottoblocchi finché uno è vuoto
            while blocco:
                blocco, pos = sottoblocco(pos, True)
            continue
        if etichetta == 0xFF and blocco is not None and blocco.startswith(b"NETSCAPE2.0"):
            _, pos = sottoblocco(pos)          # Pillow legge il blocco del ciclo (loop)
        while pos < n:                         # «while self.data(): pass»
            blocco, pos = sottoblocco(pos)
            if not blocco:
                break


def controlla_struttura_webp(dati):
    """Quarto giro: conta i chunk di primo livello del contenitore RIFF (libwebp li registra tutti all'apertura,
    WebPAnimDecoder). Oltre MAX_CHUNK_WEBP → FotoNonValida("non_supportata")."""
    pos, chunk, n = 12, 0, len(dati)
    while pos + 8 <= n:
        chunk += 1
        if chunk > MAX_CHUNK_WEBP:
            raise FotoNonValida("non_supportata")
        dimensione = struct.unpack_from("<I", dati, pos + 4)[0]
        pos += 8 + dimensione + (dimensione & 1)


def controlla_struttura_jpeg(dati):
    """Terzo giro (P1, tempo di CPU): scorre i marcatori di un JPEG (SOI … EOI) SENZA decodificare e conta le
    scansioni (SOS) e i segmenti. Ogni scansione di un JPEG progressivo ripassa i coefficienti dell'immagine intera:
    oltre MAX_SCANSIONI_JPEG scansioni o MAX_SEGMENTI_JPEG segmenti → FotoNonValida("non_supportata") (400).
    Come libjpeg: i byte estranei fra un segmento e l'altro si saltano fino al prossimo marcatore, i dati compressi
    dopo un SOS si attraversano con una ricerca sola (0xFF00 e RST0-7 non sono marcatori), un segmento con lunghezza
    si salta per la sua lunghezza. Ci si ferma al primo EOI (l'immagine che si decodifica; in un MPO le altre stanno
    dopo) o alla fine dei byte. Costo: al più MAX_SEGMENTI_JPEG ricerche in C sui byte, nessun pixel."""
    pos, scansioni, segmenti, n = 2, 0, 0, len(dati)
    while True:
        m = _MARCATORE_JPEG.search(dati, pos)
        if m is None:
            return
        segmenti += 1
        if segmenti > MAX_SEGMENTI_JPEG:
            raise FotoNonValida("non_supportata")
        marcatore = dati[m.end() - 1]
        if marcatore == 0xD9:                                  # EOI
            return
        if marcatore in (0x01, 0xD8):                          # TEM, SOI: senza lunghezza
            pos = m.end()
            continue
        if m.end() + 2 > n:
            return
        lunghezza = struct.unpack(">H", dati[m.end():m.end() + 2])[0]
        if marcatore == 0xDA:                                  # SOS
            scansioni += 1
            if scansioni > MAX_SCANSIONI_JPEG:
                raise FotoNonValida("non_supportata")
        pos = m.end() + max(lunghezza, 2)


class _TempoScaduto(Exception):
    """La decodifica ha superato TEMPO_MAX_DECODIFICA (controllato a ogni blocco letto da Pillow)."""


class _LettoreATempo(io.BytesIO):
    """I byte della foto per Pillow: ogni lettura (Pillow legge il file a blocchi durante l'apertura e la
    decodifica) controlla l'orologio e oltre la scadenza interrompe con _TempoScaduto."""

    def __init__(self, dati, scadenza):
        super().__init__(dati)
        self._scadenza = scadenza

    def read(self, *a):
        if time.monotonic() > self._scadenza:
            raise _TempoScaduto()
        return super().read(*a)


def _segna_occupato():
    """Semaforo pieno oltre ATTESA_MAX_PREPARAZIONE: nessun avviso al titolare per ogni caso; nel log al più una riga
    al minuto per processo, col conteggio dall'avvio (segnale aggregato)."""
    with _occupato_lock:
        _occupato["n"] += 1
        ora = time.monotonic()
        if ora - _occupato["ultimo_log"] < 60:
            return
        _occupato["ultimo_log"] = ora
        n = _occupato["n"]
    print(f"[FOTO] decodifiche occupate oltre {ATTESA_MAX_PREPARAZIONE} s: 503 (totale dall'avvio: {n})", flush=True)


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
    PREPARAZIONI_SIMULTANEE decodifiche per processo.
    Terzo giro (P1, tempo di CPU): struttura del JPEG controllata prima (controlla_byte); attesa del semaforo al
    massimo ATTESA_MAX_PREPARAZIONE secondi (poi FotoNonValida(CODICE_OCCUPATO, stato=503)); decodifica interrotta
    oltre TEMPO_MAX_DECODIFICA (FotoNonValida("non_supportata"))."""
    controlla_byte(dati)
    if not _PREPARAZIONI.acquire(timeout=ATTESA_MAX_PREPARAZIONE):
        _segna_occupato()
        raise FotoNonValida(CODICE_OCCUPATO, stato=503)
    try:
        return _prepara(dati)
    finally:
        _PREPARAZIONI.release()


def _prepara(dati):
    scadenza = time.monotonic() + TEMPO_MAX_DECODIFICA

    def apri():
        return Image.open(_LettoreATempo(dati, scadenza), formats=FORMATI_APERTI)
    try:
        img = apri()    # solo l'intestazione, niente pixel
        formato = img.format
        larg, alt = img.size
    except _TempoScaduto:
        raise FotoNonValida("non_supportata")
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
            apri().verify()   # verify() vuole un'immagine nuova
            apri().load()
        except _TempoScaduto:
            raise FotoNonValida("non_supportata")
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
    except _TempoScaduto:
        raise FotoNonValida("non_supportata")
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
