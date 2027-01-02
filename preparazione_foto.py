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
Un'eccezione nella ricompressione di una foto già accettata è invece un errore NOSTRO (ErroreInternoFoto, seguito #879
P2-2): messaggio onesto col codice di riferimento, foto rimborsata, avviso al titolare.
Sesto giro (decisione del titolare del 30/12): prima di Pillow la foto si RICOSTRUISCE (ricostruisci) tenendo SOLO gli
elementi che disegnano l'immagine; Pillow apre solo il buffer ricostruito e nessun metadato arriva all'uscita.

Fonti dei numeri (documentazione Anthropic «Vision», letta il 29/12/2026):
- formati ammessi: image/jpeg, image/png, image/gif, image/webp;
- dimensione massima per immagine sull'API Claude: 10 MB in base64 (5 MB su Amazon Bedrock);
- lato lungo 1568 px: oltre, i modelli «standard» riducono comunque l'immagine prima di leggerla.
Una foto che non ha bisogno di nulla (formato ammesso, orientamento normale, lato lungo e peso entro i limiti) passa
senza ricompressione: i suoi dati compressi, nel buffer ricostruito (senza EXIF, XMP, ICC, testi)."""
import io
import math
import re
import struct
import threading
import time
import warnings
from typing import NamedTuple

from PIL import Image, ImageFile, UnidentifiedImageError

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
# Quinto giro (P2 della verifica, dichiarato): un WebP lossless (VP8L) può dichiarare fino a 65 536 gruppi di codici
# prefisso (l'indice del gruppo è a 16 bit) e libwebp costruisce le tavole di tutti: misurato 375 MB per un file da
# 295 KB a 1 Mpx, 490 MB a 16 Mpx (contro ~31 MB con un gruppo). È LIMITATO (il formato non permette più gruppi; il tetto
# in pixel e il semaforo valgono anche qui: al più ~1 GB per processo con due decodifiche, dentro la misura qui sotto)
# ma non si abbassa con un tetto in pixel (1 Mpx basta a 65 536 gruppi) e contare i gruppi vorrebbe dire decodificare
# in Python l'immagine dell'entropia: si dichiara, non si rifiuta (i WebP lossless delle app e delle schermate restano).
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
# Seguito #879 (P2-3 della verifica ver879f), COSTO DENTRO I LIMITI, dichiarato: le tavole di quantizzazione (DQT) si
# tengono e Pillow le legge in Python (una fetta della stringa per tavola): 380 segmenti DQT da 64 KB prima del SOF (il
# massimo che sta in MAX_BYTE_CARICATI) costano ~1 s di CPU (misurato: 1,03-1,07 s, picco +73 MB; sull'endpoint
# risposta 200 in 1,06 s, +76 MB); 55 DQT da 64 KB in una foto che passa così com'è (3,6 MB, tre aperture)
# ~0,5-0,6 s. Limitato da MAX_BYTE_CARICATI, MAX_SEGMENTI_JPEG e TEMPO_MAX_DECODIFICA (controllato a ogni lettura);
# una foto vera ha 1-4 DQT.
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
# - MAX_CHUNK_WEBP: chunk di primo livello; un WebP fermo ne ha 1-6 (dal sesto giro il WebP animato si rifiuta).
# Sesto giro: gli stessi tetti valgono nella ricostruzione (ricostruisci), che copia solo IHDR/PLTE/tRNS/IDAT/IEND,
# VP8/VP8L (+ VP8X e ALPH), il primo fotogramma del GIF. MAX_SOTTOBLOCCHI_DATI_GIF: sottoblocchi dei dati del primo
# fotogramma, scorsi in Python per trovarne la fine (con blocchi pieni da 255 byte un GIF di 25 MiB ne ha ~103 000;
# 2 byte a sottoblocco sarebbero 13 M passi).
MAX_CHUNK_PNG = 10_000
MAX_BLOCCHI_GIF = 4096
MAX_SOTTOBLOCCHI_DATI_GIF = 131_072
MAX_CHUNK_WEBP = 10_000
# Quinto giro (P1 della verifica, classe «metadati che costano senza tetto»): Pillow copia count × size byte per ogni
# voce del primo IFD dell'EXIF e il JPEG lo fa già DENTRO Image.open, concatenando tutti gli APP1 Exif (lo stesso per
# l'MPF e l'APP13 Photoshop). Il quinto giro metteva un tetto a ciascuno di questi elementi; la verifica ha trovato che
# il nostro conto dei marcatori e quello di Pillow si potevano DISALLINEARE (EOI prima dei dati, FFC8 e FFF0-FFFD che
# Pillow non salta per lunghezza: 6,5 MB → +1,3 GB dentro Image.open).
# Sesto giro (decisione del titolare del 30/12): si cambia metodo. Non più un elenco di ciò che si rifiuta, ma un elenco
# di ciò che si TIENE: ricostruisci() scorre i byte una volta e scrive un buffer nuovo con i soli elementi che
# disegnano l'immagine; Pillow apre solo quello. EXIF, MPF, Photoshop, XMP, ICC, testi del PNG non arrivano mai a
# Pillow (né si decomprimono). Dell'EXIF si legge a mano SOLO l'orientamento (tag 0x0112 del primo IFD del primo
# blocco), con due tetti, scelte dello sviluppo dichiarate: blocco ≤ MAX_BYTE_EXIF (il massimo di un APP1 JPEG, lo
# stesso per eXIf del PNG ed EXIF del WebP) e primo IFD ≤ MAX_VOCI_IFD_EXIF voci (una foto vera ne ha 10-20).
MAX_BYTE_EXIF = 65_535
MAX_VOCI_IFD_EXIF = 256
# Profilo ICC: dal sesto giro non arriva più (non si copia); _togli_metadati lo toglie comunque oltre questo tetto.
MAX_BYTE_ICC = 1024 * 1024
# Intestazioni TIFF dell'EXIF (TiffImagePlugin.PREFIXES senza BigTIFF): l'ordine dei byte viene dai primi due.
_TIFF_EXIF = (b"MM\x00\x2a", b"II\x2a\x00", b"MM\x2a\x00", b"II\x00\x2a")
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


class ErroreInternoFoto(RuntimeError):
    """Seguito della PR #879 (P2-2 della verifica ver879f): errore NOSTRO, non dell'utente, nella preparazione di una
    foto che la ricostruzione e Pillow avevano già accettato e decodificato (oggi: qualsiasi eccezione dentro
    _ricomprimi, cioè convert/paste/save su un'immagine già in memoria). Non è una FotoNonValida apposta: un difetto del
    parser o di Pillow non deve tacere come «foto non leggibile». Chi chiama: messaggio onesto col codice di
    riferimento, foto rimborsata, avviso al titolare (in /v1/vision: 503 «foto_errore_interno»). `tipo` = nome della
    classe dell'eccezione originale (in __cause__); mai il suo testo verso l'utente."""

    def __init__(self, tipo):
        super().__init__(tipo)
        self.tipo = tipo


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


class Ricostruita(NamedTuple):
    """Sesto giro: la foto ricostruita da ricostruisci(). `dati` = il nuovo buffer (solo gli elementi tenuti),
    `formato` = "JPEG" | "PNG" | "WEBP" | "GIF", `orientamento` = tag EXIF 0x0112 (1-8, 1 se manca)."""
    dati: bytes
    formato: str
    orientamento: int


def controlla_byte(dati):
    """Controlli che non decodificano nulla (si fanno PRIMA del limite giornaliero): vuota, troppo pesante, formato
    dalla firma (solo JPEG, PNG, GIF, WebP; un altro formato d'immagine → «formato», il resto → «non_immagine») e,
    dal sesto giro, la RICOSTRUZIONE completa (ricostruisci): se la foto non si ricostruisce, l'errore arriva qui,
    prima del limite e di Pillow."""
    ricostruisci(dati)


def ricostruisci(dati):
    """Sesto giro (decisione del titolare del 30/12: non più un elenco di ciò che si rifiuta, ma un elenco di ciò che
    si TIENE). Un parser nostro per formato, a passo singolo, con un tetto sul numero degli elementi e sulla dimensione
    di ciascuno, scorre i byte UNA volta e costruisce un buffer NUOVO con i soli elementi che servono a disegnare
    l'immagine:
    - JPEG: SOI, DQT, SOF0/SOF1/SOF2, DHT, DRI, SOS con i dati compressi fino all'EOI, EOI (_ricostruisci_jpeg);
    - PNG: IHDR, PLTE, tRNS, IDAT contigui, IEND (_ricostruisci_png);
    - WebP: VP8 o VP8L (con VP8X + ALPH se il VP8 ha la trasparenza), animazione rifiutata (_ricostruisci_webp);
    - GIF: intestazione, tavolozze, primo fotogramma, fine; la trasparenza in un GCE rifatto da noi (_ricostruisci_gif).
    Tutto il resto (EXIF, XMP, ICC, MPF, Photoshop, commenti, testi, chunk sconosciuti, dati dopo la fine) NON viene
    copiato né analizzato: si salta per la sua lunghezza. L'orientamento si legge a mano dal primo blocco EXIF
    (_orientamento_tiff, con tetti) durante lo stesso passo, poi il blocco si scarta. Pillow apre SOLO il buffer
    ricostruito: quello che vede è esattamente quello che il parser ha capito (niente più disallineamenti fra il nostro
    conto e quello di Pillow, quinto giro P1). Errori → FotoNonValida: «non_immagine» se la struttura è rotta o
    troncata, «non_supportata» se supera un tetto o usa un elemento che non teniamo (JPEG aritmetico o lossless, WebP
    animato, …). Costo: lineare nei byte, al più MAX_SEGMENTI_JPEG / MAX_CHUNK_PNG / MAX_CHUNK_WEBP / MAX_BLOCCHI_GIF
    + MAX_SOTTOBLOCCHI_DATI_GIF passi Python, e una copia del buffer."""
    if not dati:
        raise FotoNonValida("vuota")
    if len(dati) > MAX_BYTE_CARICATI:
        raise FotoNonValida("troppo_grande", peso=True)
    formato = formato_dai_byte(dati)
    if formato is None:
        raise FotoNonValida("formato" if e_altro_formato_immagine(dati) else "non_immagine")
    dati = bytes(dati)
    buffer, orientamento = {"JPEG": _ricostruisci_jpeg, "PNG": _ricostruisci_png, "GIF": _ricostruisci_gif,
                            "WEBP": _ricostruisci_webp}[formato](dati)
    return Ricostruita(buffer, formato, orientamento)


def _orientamento_tiff(blocco):
    """Il tag 0x0112 (Orientation) del primo IFD di un blocco EXIF (TIFF, con o senza «Exif\\0\\0» davanti), letto a
    mano SENZA copiarlo (`blocco` può essere un memoryview). Tetti: blocco ≤ MAX_BYTE_EXIF byte (il massimo di un APP1
    JPEG) e primo IFD ≤ MAX_VOCI_IFD_EXIF voci (una foto vera ne ha 10-20), oltre → FotoNonValida("non_supportata").
    Nient'altro del blocco si legge: 1 se il tag manca o non è valido (SHORT, un valore, 1-8)."""
    if bytes(blocco[:6]) == b"Exif\x00\x00":
        blocco = blocco[6:]
    if len(blocco) > MAX_BYTE_EXIF:
        raise FotoNonValida("non_supportata")
    if len(blocco) < 8 or bytes(blocco[:4]) not in _TIFF_EXIF:
        return 1
    e = "<" if bytes(blocco[:2]) == b"II" else ">"
    inizio = struct.unpack_from(e + "I", blocco, 4)[0]
    if inizio + 2 > len(blocco):
        return 1
    voci = struct.unpack_from(e + "H", blocco, inizio)[0]
    if voci > MAX_VOCI_IFD_EXIF:
        raise FotoNonValida("non_supportata")
    for i in range(voci):
        q = inizio + 2 + 12 * i
        if q + 12 > len(blocco):
            break
        tag, tipo, quanti = struct.unpack_from(e + "HHI", blocco, q)
        if tag == 0x0112:
            if tipo != 3 or quanti != 1:
                return 1
            v = struct.unpack_from(e + "H", blocco, q + 8)[0]
            return v if 1 <= v <= 8 else 1
    return 1


# Marcatori JPEG TENUTI (il resto è scartato o rifiutato): DQT, SOF0 (baseline), SOF1 (sequenziale esteso), SOF2
# (progressivo), DHT, DRI, SOS. APPn (E0-EF) e COM (FE) si saltano per la loro lunghezza e non si copiano. Ogni altro
# marcatore (SOF3/5-7/9-15 lossless, gerarchici o aritmetici, DAC, JPG FFC8, JPGn FFF0-FFFD, DNL, DHP, EXP, TEM, un
# secondo SOI, i riservati) → «non_supportata»: le foto dei telefoni non li usano e Pillow/libjpeg li tratterebbero a
# modo loro (quinto giro: FFC8 e FFF0-FFFD Pillow non li salta per lunghezza).
_JPEG_TENUTI = {0xDB, 0xC0, 0xC1, 0xC2, 0xC4, 0xDD, 0xDA}
_JPEG_SALTATI = set(range(0xE0, 0xF0)) | {0xFE}


def _ricostruisci_jpeg(dati):
    """Un passo sui marcatori (ricerca in C del prossimo 0xFF + marcatore, come next_marker di libjpeg: 0xFF00,
    RST0-7 e i riempimenti 0xFF non sono marcatori). Tiene SOI, DQT, un solo SOF0/1/2, DHT, DRI, gli SOS con i loro
    dati compressi copiati così come sono, EOI; i dati dopo l'EOI (le altre immagini di un MPO, coda) si scartano.
    Tetti: al più MAX_SEGMENTI_JPEG marcatori; scansioni al più MAX_SCANSIONI_JPEG in un progressivo e al più il numero
    delle componenti in un sequenziale (ogni componente sta in una sola scansione: di norma una scansione per tutte).
    EOI prima della prima scansione → «non_supportata»; segmento troncato, SOS senza SOF, nessun EOI → «non_immagine».
    L'orientamento viene SOLO dal primo APP1 «Exif» (_orientamento_tiff). Di un APP14 «Adobe» si conserva solo il
    byte della trasformazione dei colori (RGB/YCbCr/YCCK), in un segmento rifatto da noi di lunghezza fissa."""
    n, pos = len(dati), 2
    parti, segmenti, scansioni = [], 0, 0
    componenti = progressivo = None
    orientamento, exif_letto, adobe = 1, False, None
    vista = memoryview(dati)
    while True:
        m = _MARCATORE_JPEG.search(dati, pos)
        if m is None:
            raise FotoNonValida("non_immagine")              # niente EOI: troncato o senza immagine
        segmenti += 1
        if segmenti > MAX_SEGMENTI_JPEG:
            raise FotoNonValida("non_supportata")
        marcatore, p = dati[m.end() - 1], m.end()
        if marcatore == 0xD9:                                  # EOI
            if scansioni == 0:
                raise FotoNonValida("non_supportata")
            parti.append(b"\xff\xd9")
            break
        if marcatore not in _JPEG_TENUTI and marcatore not in _JPEG_SALTATI:
            raise FotoNonValida("non_supportata")
        if p + 2 > n:
            raise FotoNonValida("non_immagine")
        lunghezza = struct.unpack_from(">H", dati, p)[0]
        if lunghezza < 2 or p + lunghezza > n:               # lunghezza controllata PRIMA di ogni copia
            raise FotoNonValida("non_immagine")
        fine = p + lunghezza
        if marcatore in _JPEG_SALTATI:
            if marcatore == 0xE1 and not exif_letto and dati[p + 2:p + 8] == b"Exif\x00\x00":
                exif_letto = True
                orientamento = _orientamento_tiff(vista[p + 8:fine])
            elif marcatore == 0xEE and adobe is None and lunghezza >= 14 and dati[p + 2:p + 7] == b"Adobe":
                adobe = min(dati[p + 13], 2)
            pos = fine
            continue
        if marcatore in (0xC0, 0xC1, 0xC2):
            if componenti is not None or lunghezza < 8:
                raise FotoNonValida("non_supportata" if componenti is not None else "non_immagine")
            alt, larg, componenti = struct.unpack_from(">HHB", dati, p + 3)
            if not 1 <= componenti <= 4 or lunghezza != 8 + 3 * componenti or not alt or not larg:
                raise FotoNonValida("non_immagine")
            progressivo = marcatore == 0xC2
        parti.append(b"\xff" + bytes([marcatore]))
        parti.append(vista[p:fine])
        pos = fine
        if marcatore == 0xDA:                                  # SOS: poi i dati compressi fino al prossimo marcatore
            if componenti is None:
                raise FotoNonValida("non_immagine")
            scansioni += 1
            if scansioni > (MAX_SCANSIONI_JPEG if progressivo else componenti):
                raise FotoNonValida("non_supportata")
            m = _MARCATORE_JPEG.search(dati, pos)
            if m is None:
                raise FotoNonValida("non_immagine")
            parti.append(vista[pos:m.start()])
            pos = m.start()
    if adobe is not None:                                      # APP14 rifatto: 12 byte fissi, solo la trasformazione
        parti.insert(0, b"\xff\xee\x00\x0eAdobe\x00\x64\x00\x00\x00\x00" + bytes([adobe]))
    return b"\xff\xd8" + b"".join(parti), orientamento


def _ricostruisci_png(dati):
    """Un passo sui chunk: la lunghezza di ciascuno si controlla PRIMA di qualsiasi copia (entro i byte, < 2^31).
    Tiene IHDR (il primo chunk, 13 byte), un PLTE (≤ 256 colori) e un tRNS (≤ 256 byte) prima dei dati, gli IDAT
    (contigui: un IDAT dopo un altro chunk che li segue → «non_supportata»), IEND; ogni chunk tenuto si copia così com'è
    (CRC compreso: lo controlla Pillow). Tutto il resto si salta per la lunghezza senza leggerlo: testi (tEXt, zTXt,
    iTXt: mai decompressi), iCCP, eXIf, i chunk dell'APNG (resta l'immagine predefinita), i chunk privati. L'orientamento
    viene SOLO dal primo eXIf, ovunque stia (_orientamento_tiff). Al più MAX_CHUNK_PNG chunk."""
    n, pos, chunk = len(dati), 8, 0
    parti = [dati[:8]]
    vista = memoryview(dati)
    orientamento, exif_letto = 1, False
    visti, dati_immagine = set(), 0                          # 0 = prima degli IDAT, 1 = negli IDAT, 2 = dopo
    while pos + 8 <= n:
        lunghezza, tipo = struct.unpack_from(">I4s", dati, pos)
        chunk += 1
        if chunk > MAX_CHUNK_PNG:
            raise FotoNonValida("non_supportata")
        if lunghezza > 0x7FFFFFFF or pos + 12 + lunghezza > n:
            raise FotoNonValida("non_immagine")
        fine = pos + 12 + lunghezza
        if chunk == 1 and (tipo != b"IHDR" or lunghezza != 13):
            raise FotoNonValida("non_immagine")
        if tipo == b"IDAT":
            if dati_immagine == 2:
                raise FotoNonValida("non_supportata")
            dati_immagine = 1
            parti.append(vista[pos:fine])
        else:
            if dati_immagine == 1:
                dati_immagine = 2
            if tipo == b"IEND":
                parti.append(vista[pos:fine])
                break
            if tipo == b"IHDR" and chunk > 1:
                raise FotoNonValida("non_immagine")
            if tipo in (b"IHDR", b"PLTE", b"tRNS") and dati_immagine == 0 and tipo not in visti:
                if (tipo == b"PLTE" and (lunghezza > 768 or lunghezza % 3)) or (tipo == b"tRNS" and lunghezza > 256):
                    raise FotoNonValida("non_immagine")
                visti.add(tipo)
                parti.append(vista[pos:fine])
            elif tipo == b"eXIf" and not exif_letto:
                exif_letto = True
                orientamento = _orientamento_tiff(vista[pos + 8:pos + 8 + lunghezza])
        pos = fine
    if dati_immagine == 0:
        raise FotoNonValida("non_immagine")
    return b"".join(parti), orientamento


def _ricostruisci_webp(dati):
    """Un passo sui chunk di primo livello del RIFF (lunghezza controllata prima di ogni copia; riempimento dei chunk
    dispari). Tiene UN flusso VP8 o VP8L e, se è un VP8 con la trasparenza, VP8X + ALPH; WebP animato (flag del VP8X,
    ANIM, ANMF) o con due flussi → «non_supportata». EXIF letto solo per l'orientamento (_orientamento_tiff) e scartato;
    ICCP, XMP e i chunk sconosciuti saltati. Il VP8X si rifà con il solo flag della trasparenza e la tela originale;
    senza ALPH si scrive il formato semplice (il flusso porta le sue dimensioni). Al più MAX_CHUNK_WEBP chunk.
    Seguito #879 (P2-3 della verifica ver879f), COSTO DENTRO I LIMITI, dichiarato: ALPH e flusso si copiano interi,
    senza un tetto proprio oltre MAX_BYTE_CARICATI. Un WebP con un ALPH da 24 MB (tela 64×48) costa +97 MB nel processo,
    +101 MB all'endpoint (200, 0,11 s): il file sta tre volte in memoria (corpo della richiesta, buffer ricostruito,
    lettura intera di Pillow per libwebp). Il tetto dell'ALPH NON si abbassa: un VP8 da 24 MB costa uguale (+97 MB
    misurato), quindi non toglierebbe il caso peggiore; gli ALPH delle foto vere misurate pesano 0,7-5 KB.
    Con Pillow 13.0 (PR sicurezza-dipendenze, 02/01/2027) lo stesso file costa una copia in più dentro Pillow: +120 MB
    nel processo, +123 MB all'endpoint (200, 0,15 s). Limitato come prima da MAX_BYTE_CARICATI e PREPARAZIONI_SIMULTANEE."""
    n = len(dati)
    fine_riff = 8 + struct.unpack_from("<I", dati, 4)[0]
    if fine_riff > n:
        raise FotoNonValida("non_immagine")
    vista = memoryview(dati)
    pos, chunk = 12, 0
    vp8x = alph = flusso = None
    orientamento, exif_letto = 1, False
    while pos + 8 <= fine_riff:
        chunk += 1
        if chunk > MAX_CHUNK_WEBP:
            raise FotoNonValida("non_supportata")
        tipo = dati[pos:pos + 4]
        dimensione = struct.unpack_from("<I", dati, pos + 4)[0]
        fine = pos + 8 + dimensione
        if fine > fine_riff:
            raise FotoNonValida("non_immagine")
        if tipo == b"VP8X":
            if chunk != 1 or dimensione != 10:
                raise FotoNonValida("non_immagine")
            if dati[pos + 8] & 0x02:                             # animazione
                raise FotoNonValida("non_supportata")
            vp8x = dati[pos + 12:pos + 18]                       # tela: larghezza-1 e altezza-1, 24 bit ciascuna
        elif tipo in (b"ANIM", b"ANMF"):
            raise FotoNonValida("non_supportata")
        elif tipo in (b"VP8 ", b"VP8L"):
            if flusso is not None:
                raise FotoNonValida("non_supportata")
            flusso = (tipo, vista[pos:fine])
        elif tipo == b"ALPH":
            if alph is None and flusso is None:
                alph = vista[pos:fine]
        elif tipo == b"EXIF" and not exif_letto:
            exif_letto = True
            orientamento = _orientamento_tiff(vista[pos + 8:fine])
        pos = fine + (dimensione & 1)
    if flusso is None:
        raise FotoNonValida("non_immagine")

    def con_riempimento(pezzo):
        return [pezzo, b"\x00"] if len(pezzo) & 1 else [pezzo]
    corpo = []
    if flusso[0] == b"VP8 " and alph is not None and vp8x is not None:
        corpo += [b"VP8X\x0a\x00\x00\x00\x10\x00\x00\x00" + vp8x] + con_riempimento(alph)
    corpo += con_riempimento(flusso[1])
    corpo = b"".join(corpo)
    return b"RIFF" + struct.pack("<I", 4 + len(corpo)) + b"WEBP" + corpo, orientamento


def _ricostruisci_gif(dati):
    """Un passo: intestazione e descrittore dello schermo (13 byte), tavolozza globale, poi fino al primo fotogramma
    (l'unico che si legge: l'API legge solo quello) le estensioni si saltano per sottoblocchi senza copiarle (commenti,
    applicazione, testo); byte estranei saltati uno per uno. Del primo fotogramma si tengono descrittore, tavolozza
    locale, dimensione minima del codice LZW e sottoblocchi dei dati fino al terminatore; poi la fine (0x3B). Dell'ultimo
    GCE prima del fotogramma si tiene solo l'indice trasparente, in un GCE rifatto da noi (niente ritardo né
    smaltimento). Tetti: al più MAX_BLOCCHI_GIF sottoblocchi di estensione e byte estranei, al più
    MAX_SOTTOBLOCCHI_DATI_GIF sottoblocchi di dati (con blocchi pieni da 255 byte un file di 25 MiB ne ha ~103 000)."""
    n = len(dati)
    if n < 13:
        raise FotoNonValida("non_immagine")
    pos = testa = 13 + ((3 << ((dati[10] & 7) + 1)) if dati[10] & 0x80 else 0)
    if pos > n:
        raise FotoNonValida("non_immagine")
    vista = memoryview(dati)
    blocchi, trasparente = 0, None
    while pos < n:
        s = dati[pos]
        pos += 1
        if s == 0x2C:                                          # primo fotogramma
            if pos + 9 > n:
                raise FotoNonValida("non_immagine")
            locale = dati[pos + 8]
            p = pos + 9 + ((3 << ((locale & 7) + 1)) if locale & 0x80 else 0) + 1     # + byte del codice LZW
            sottoblocchi = 0
            while True:
                if p > n - 1:
                    raise FotoNonValida("non_immagine")
                sottoblocchi += 1
                if sottoblocchi > MAX_SOTTOBLOCCHI_DATI_GIF:
                    raise FotoNonValida("non_supportata")
                k = dati[p]
                p += 1 + k
                if k == 0:
                    break
            if p > n:
                raise FotoNonValida("non_immagine")
            gce = b"" if trasparente is None else b"\x21\xf9\x04\x01\x00\x00" + bytes([trasparente]) + b"\x00"
            return b"".join([vista[:testa], gce, vista[pos - 1:p], b"\x3b"]), 1
        if s == 0x3B:                                          # fine prima di un fotogramma
            break
        if s != 0x21:                                          # byte estraneo: saltato, contato
            blocchi += 1
            if blocchi > MAX_BLOCCHI_GIF:
                raise FotoNonValida("non_supportata")
            continue
        if pos >= n:
            break
        etichetta = dati[pos]
        pos += 1
        primo = True
        while True:                                            # sottoblocchi fino a quello vuoto
            if pos >= n:
                raise FotoNonValida("non_immagine")
            blocchi += 1
            if blocchi > MAX_BLOCCHI_GIF:
                raise FotoNonValida("non_supportata")
            k = dati[pos]
            if k == 0:
                pos += 1
                break
            if etichetta == 0xF9 and primo and k == 4 and pos + 5 <= n:
                trasparente = dati[pos + 4] if dati[pos + 1] & 0x01 else None
            primo = False
            pos += 1 + k
    raise FotoNonValida("non_immagine")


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
    """(byte, media_type) pronti per il blocco «image» dell'API Anthropic, o FotoNonValida (errore dell'utente), o
    ErroreInternoFoto (errore nostro nella ricompressione, seguito #879 P2-2: chi chiama avvisa il titolare).
    Revisione interna #879, secondo giro (P1): dimensioni lette dall'INTESTAZIONE e controllate prima di decodificare
    (MAX_PIXEL_FOTO, MAX_PIXEL_NON_JPEG); JPEG decodificato già ridotto (draft); riduzione prima della rotazione EXIF; al massimo
    PREPARAZIONI_SIMULTANEE decodifiche per processo.
    Terzo giro (P1, tempo di CPU): struttura del JPEG controllata prima (controlla_byte); attesa del semaforo al
    massimo ATTESA_MAX_PREPARAZIONE secondi (poi FotoNonValida(CODICE_OCCUPATO, stato=503)); decodifica interrotta
    oltre TEMPO_MAX_DECODIFICA (FotoNonValida("non_supportata")).
    Sesto giro: la foto si RICOSTRUISCE prima (ricostruisci: solo gli elementi che disegnano l'immagine, orientamento
    letto a mano) e Pillow apre solo il buffer ricostruito."""
    ricostruita = ricostruisci(dati)
    if not _PREPARAZIONI.acquire(timeout=ATTESA_MAX_PREPARAZIONE):
        _segna_occupato()
        raise FotoNonValida(CODICE_OCCUPATO, stato=503)
    try:
        return _prepara(dati, ricostruita)
    finally:
        _PREPARAZIONI.release()


# Quinto giro: l'orientamento si applica con transpose (le stesse trasformazioni di ImageOps.exif_transpose), letto
# a mano; exif_transpose non si usa più (chiamava getexif e, per l'immagine nuova, Exif.tobytes: EXIF analizzato senza tetto).
_TRASPOSTE = {2: Image.Transpose.FLIP_LEFT_RIGHT, 3: Image.Transpose.ROTATE_180, 4: Image.Transpose.FLIP_TOP_BOTTOM,
              5: Image.Transpose.TRANSPOSE, 6: Image.Transpose.ROTATE_270, 7: Image.Transpose.TRANSVERSE,
              8: Image.Transpose.ROTATE_90}


def _togli_metadati(img):
    """Quinto giro (P1): da img.info via l'EXIF, i profili grezzi «Raw profile type …» e l'XMP, e il profilo ICC se
    supera MAX_BYTE_ICC. Sesto giro: dal buffer ricostruito non arrivano più (ricostruisci non li copia); resta come
    difesa in profondità, a costo zero."""
    for chiave in list(img.info):
        if chiave in ("exif", "xmp", "XML:com.adobe.xmp") or (isinstance(chiave, str)
                                                                 and chiave.startswith("Raw profile type")):
            del img.info[chiave]
    icc = img.info.get("icc_profile")
    if icc is not None and (not isinstance(icc, (bytes, bytearray)) or len(icc) > MAX_BYTE_ICC):
        del img.info["icc_profile"]


def _prepara(dati, ricostruita=None):
    """Sesto giro: Pillow apre SOLO il buffer ricostruito (ricostruisci, se chi chiama non lo passa: anche _prepara da
    sola non apre mai i byte dell'utente); l'orientamento è quello letto dal parser (primo blocco EXIF, ovunque stia:
    anche un eXIf del PNG dopo i dati); nessun metadato arriva all'uscita, nemmeno quando la foto «passa così com'è»
    (passano i suoi dati compressi, senza ricomprimerli, nel buffer ricostruito)."""
    if ricostruita is None:
        ricostruita = ricostruisci(dati)
    buffer, orientamento = ricostruita.dati, ricostruita.orientamento
    scadenza = time.monotonic() + TEMPO_MAX_DECODIFICA

    def apri():
        return Image.open(_LettoreATempo(buffer, scadenza), formats=FORMATI_APERTI)
    try:
        img = apri()    # solo l'intestazione, niente pixel
        formato = img.format
        larg, alt = img.size
    except _TempoScaduto:
        raise FotoNonValida("non_supportata")
    except Image.DecompressionBombError:
        raise FotoNonValida("troppo_grande")
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError):
        raise FotoNonValida("non_immagine")
    if larg * alt > (MAX_PIXEL_FOTO if formato in ("JPEG", "MPO") else MAX_PIXEL_NON_JPEG):
        raise FotoNonValida("troppo_grande")
    _togli_metadati(img)
    if (formato in FORMATI_API and orientamento == 1 and max(larg, alt) <= LATO_LUNGO_MAX
            and len(buffer) <= LIMITE_BYTE_FOTO):
        # passa senza ricomprimere: prima si controlla che sia INTERA. verify() guarda la struttura (CRC del PNG) ma
        # non i dati di un JPEG; load() completo (LOAD_TRUNCATED_IMAGES=False) trova il file troncato o danneggiato.
        # Piccola per costruzione (lato ≤ LATO_LUNGO_MAX): la decodifica intera costa al massimo ~10 MB.
        try:
            apri().verify()   # verify() vuole un'immagine nuova
            apri().load()
        except _TempoScaduto:
            raise FotoNonValida("non_supportata")
        except Exception:
            raise FotoNonValida("non_immagine")
        return buffer, FORMATI_API[formato]
    try:
        if formato in ("JPEG", "MPO") and max(larg, alt) > LATO_LUNGO_MAX:
            # decodifica già ridotta (scala 1/2, 1/4 o 1/8 di libjpeg) al più piccolo formato ≥ LATO_LUNGO_MAX
            f = LATO_LUNGO_MAX / max(larg, alt)
            img.draft("RGB", (max(1, math.ceil(larg * f)), max(1, math.ceil(alt * f))))
        img.seek(0)                            # GIF: il primo fotogramma (l'unico che ricostruisci tiene)
        img.load()
        _togli_metadati(img)
        img.thumbnail((LATO_LUNGO_MAX, LATO_LUNGO_MAX), Image.LANCZOS)       # riduci PRIMA di ruotare
        if orientamento in _TRASPOSTE:
            img = img.transpose(_TRASPOSTE[orientamento])
    except _TempoScaduto:
        raise FotoNonValida("non_supportata")
    except Image.DecompressionBombError:
        raise FotoNonValida("troppo_grande")
    except Exception:
        raise FotoNonValida("non_immagine")
    # Seguito #879 (P2-2 della verifica ver879f): prima la ricompressione stava fuori da ogni try e un'eccezione qui
    # (es. ValueError «palette index out of range» di un tRNS oltre la tavolozza, se il parser lo lasciasse passare)
    # diventava un 500 con la foto consumata e non rimborsata. Le FotoNonValida di _ricomprimi (tempo scaduto, troppo
    # grande) restano errori dell'utente; ogni altra eccezione è un errore nostro: ErroreInternoFoto.
    try:
        return _ricomprimi(img, scadenza)
    except FotoNonValida:
        raise
    except Exception as e:
        raise ErroreInternoFoto(type(e).__name__) from e


def _ricomprimi(img, scadenza=None):
    """Quinto giro (P2): ogni salvataggio controlla prima il tetto di tempo della preparazione (oltre →
    «non_supportata»), e il PNG si salva SENZA optimize=True (livello zlib predefinito, 6): con optimize un RGBA
    rumoroso da 16 Mpx costava 4,9-5,3 s di CPU fuori dal tetto, senza ~0,45 s. Il JPEG tiene optimize (tabelle di
    Huffman: un passaggio in più, poco). Nessun EXIF passa all'uscita (_togli_metadati; Pillow lo scrive solo se
    glielo si passa)."""
    def salva(im, formato, **k):
        if scadenza is not None and time.monotonic() > scadenza:
            raise FotoNonValida("non_supportata")
        return _salva(im, formato, **k)
    img.thumbnail((LATO_LUNGO_MAX, LATO_LUNGO_MAX), Image.LANCZOS)
    if _ha_trasparenza(img):
        png = salva(img.convert("RGBA"), "PNG")
        if len(png) <= LIMITE_BYTE_FOTO:
            return png, "image/png"
        sfondo = Image.new("RGB", img.size, (255, 255, 255))           # trasparenza su bianco, poi JPEG
        sfondo.paste(img.convert("RGBA"), mask=img.convert("RGBA").split()[-1])
        img = sfondo
    img = img.convert("RGB")
    while True:
        for q in QUALITA_JPEG:
            jpg = salva(img, "JPEG", quality=q, optimize=True)
            if len(jpg) <= LIMITE_BYTE_FOTO:
                return jpg, "image/jpeg"
        if max(img.size) < 200:
            raise FotoNonValida("troppo_grande")
        img = img.resize((max(1, img.width * 3 // 4), max(1, img.height * 3 // 4)), Image.LANCZOS)
