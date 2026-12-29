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
import zlib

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
# Quinto giro (P1 della verifica, classe «metadati che costano senza tetto»): Pillow copia count × size byte per ogni
# voce del primo IFD dell'EXIF (TiffImagePlugin.ImageFileDirectory_v2.load) e il JPEG lo fa già DENTRO Image.open
# (_read_dpi_from_exif), concatenando tutti gli APP1 Exif; lo stesso per il blocco MPF (APP2) delle foto MPO (_getmp).
# Misurato su a0bf2eb: PNG da 9 KB con zTXt «Raw profile type exif» 863 MB, PNG da 1 MB con eXIf di 2000 voci 2,0 GB,
# JPEG da 66 KB (un APP1) 679 MB, WebP con EXIF 668 MB. Tetti, scelte dello sviluppo dichiarate, controllati in
# controlla_byte SENZA analizzare nulla con Pillow:
# - al più UN blocco EXIF per file (JPEG: un APP1 Exif; PNG: un eXIf e un testo «exif»/«Raw profile type exif»;
#   WebP: un chunk EXIF), lungo al più MAX_BYTE_EXIF (il massimo di un APP1 JPEG: lo stesso tetto per tutti);
# - nel primo IFD al più MAX_VOCI_IFD_EXIF voci (una foto vera ne ha 10-20) e dati delle voci che, sommati, non
#   superano il blocco (in un EXIF vero i dati delle voci non si sovrappongono): così Pillow copia al più ~64 KiB;
# - lo stesso per il blocco MPF del JPEG (al più uno), e al più MAX_SEGMENTI_PHOTOSHOP_JPEG segmenti APP13
#   «Photoshop 3.0» (Pillow scorre in Python ogni risorsa 8BIM: 380 segmenti da 64 KB = ~1 s a ogni apertura).
# In più _prepara non chiama mai getexif né exif_transpose: legge a mano solo l'orientamento (tag 0x0112 del primo
# IFD) e toglie da img.info l'EXIF, i «Raw profile type …» e l'XMP prima di qualsiasi altro passo.
MAX_BYTE_EXIF = 65_535
MAX_VOCI_IFD_EXIF = 256
MAX_SEGMENTI_PHOTOSHOP_JPEG = 4
# Testi e profili compressi del PNG (iCCP, zTXt, iTXt compresso): oltre al numero (MAX_CHUNK_COMPRESSI_PNG) si conta
# la dimensione DECOMPRESSA di tutti insieme, decomprimendo al più MAX_DECOMPRESSI_PNG + 1 byte (zlib con max_length:
# una bomba da 1 GB costa 4 MiB, non 1 GB). Un profilo ICC vero pesa 0,5-600 KB, un XMP qualche decina di KB.
MAX_DECOMPRESSI_PNG = 4 * 1024 * 1024
# Profilo ICC conservato nell'uscita solo fino a MAX_BYTE_ICC (lo stesso tetto che Pillow dà a un iCCP del PNG); oltre
# si toglie (il JPEG ne concatena i segmenti APP2 senza tetto).
MAX_BYTE_ICC = 1024 * 1024
# Intestazioni TIFF che Pillow accetta per l'EXIF (TiffImagePlugin.PREFIXES senza BigTIFF, che con l'intestazione da
# 8 byte dell'EXIF Pillow rifiuta subito): l'ordine dei byte viene dai primi due.
_TIFF_EXIF = (b"MM\x00\x2a", b"II\x2a\x00", b"MM\x2a\x00", b"II\x00\x2a")
# byte per elemento dei tipi TIFF che Pillow carica (_load_dispatch); un tipo sconosciuto Pillow lo salta.
_BYTE_TIPO_TIFF = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 13: 4, 16: 8, 17: 8, 18: 8}
_CHIAVI_EXIF_PNG = (b"exif", b"Raw profile type exif")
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


def controlla_blocco_exif(blocco):
    """Quinto giro: un blocco EXIF (TIFF dentro APP1, eXIf, EXIF del WebP, MPF) come lo legge Pillow, contato SENZA
    analizzarlo: oltre MAX_BYTE_EXIF byte, oltre MAX_VOCI_IFD_EXIF voci nel primo IFD o con dati delle voci che sommati
    superano il blocco (Pillow ne copierebbe count × size per voce) → FotoNonValida("non_supportata"). Le voci si
    scorrono come in ImageFileDirectory_v2.load: tipo sconosciuto saltato, prima voce con i dati oltre la fine del
    blocco = fine (lì Pillow si ferma). Costo: al più MAX_VOCI_IFD_EXIF passi."""
    if len(blocco) > MAX_BYTE_EXIF + 6:
        raise FotoNonValida("non_supportata")
    while blocco.startswith(b"Exif\x00\x00"):
        blocco = blocco[6:]
    if len(blocco) > MAX_BYTE_EXIF:
        raise FotoNonValida("non_supportata")
    if len(blocco) < 8 or blocco[:4] not in _TIFF_EXIF:
        return                                  # Pillow non lo legge (intestazione rifiutata subito)
    e = "<" if blocco[:2] == b"II" else ">"
    inizio = struct.unpack_from(e + "I", blocco, 4)[0]
    if inizio + 2 > len(blocco):
        return
    voci = struct.unpack_from(e + "H", blocco, inizio)[0]
    if voci > MAX_VOCI_IFD_EXIF:
        raise FotoNonValida("non_supportata")
    copiati = 0
    for i in range(voci):
        q = inizio + 2 + 12 * i
        if q + 12 > len(blocco):
            return
        _, tipo, quanti, dove = struct.unpack_from(e + "HHII", blocco, q)
        dimensione = quanti * _BYTE_TIPO_TIFF.get(tipo, 0)
        if dimensione <= 4:
            continue
        if dove + dimensione > len(blocco):
            return                              # Pillow: lettura troncata, si ferma
        copiati += dimensione
        if copiati > len(blocco):
            raise FotoNonValida("non_supportata")


def _decomprimi_al_massimo(compressi, massimo):
    """I primi `massimo` + 1 byte decompressi (al più): zlib con max_length, mai la bomba intera. Dati zlib rotti → b""
    (Pillow li ignora o rifiuta l'immagine da sé)."""
    try:
        return zlib.decompressobj().decompress(compressi, massimo + 1)
    except zlib.error:
        return b""


def _controlla_testo_exif_png(chiave, valore):
    """Un testo PNG che Pillow (getexif) tratterebbe come EXIF: «exif» (byte grezzi) o «Raw profile type exif» (righe
    di intestazione, poi esadecimale) → stessi tetti di controlla_blocco_exif."""
    if chiave == b"exif":
        controlla_blocco_exif(valore)
        return
    esa = b"".join(valore.split(b"\n", 3)[3:]).translate(None, b" \t\r\n")
    if len(esa) > 2 * (MAX_BYTE_EXIF + 6):
        raise FotoNonValida("non_supportata")
    try:
        blocco = bytes.fromhex(esa.decode("ascii"))
    except ValueError:                          # non esadecimale (UnicodeDecodeError compreso): Pillow non ne ricava nulla
        return
    controlla_blocco_exif(blocco)


def controlla_struttura_png(dati):
    """Quarto giro: scorre i chunk di un PNG (lunghezza, tipo; si salta il contenuto) fino a IEND o alla fine dei
    byte, come li legge Pillow (all'apertura fino al primo IDAT, poi gli IDAT nella decodifica, poi gli altri fino a
    IEND). Oltre MAX_CHUNK_PNG chunk o MAX_CHUNK_COMPRESSI_PNG chunk compressi (iCCP, zTXt, iTXt) →
    FotoNonValida("non_supportata"). Costo: al più MAX_CHUNK_PNG passi.
    Quinto giro: dei compressi si conta anche la dimensione DECOMPRESSA di tutti insieme (al più MAX_DECOMPRESSI_PNG,
    decompressi al più fino al tetto + 1 byte); al più un eXIf e un testo EXIF («exif», «Raw profile type exif»),
    ciascuno con i tetti di controlla_blocco_exif."""
    pos, chunk, compressi, n = 8, 0, 0, len(dati)
    decompressi, blocchi_exif, testi_exif = 0, 0, 0
    while pos + 8 <= n:
        lunghezza, tipo = struct.unpack_from(">I4s", dati, pos)
        chunk += 1
        if chunk > MAX_CHUNK_PNG:
            raise FotoNonValida("non_supportata")
        if tipo in (b"iCCP", b"zTXt", b"iTXt"):
            compressi += 1
            if compressi > MAX_CHUNK_COMPRESSI_PNG:
                raise FotoNonValida("non_supportata")
            contenuto = dati[pos + 8:pos + 8 + lunghezza]
            chiave, _, resto = contenuto.partition(b"\x00")
            if tipo == b"iTXt":                 # parola chiave, flag, metodo, lingua, parola tradotta, testo
                testo = resto[2:].split(b"\x00", 2)[-1]
                compresso = resto[:1] not in (b"", b"\x00") and resto[1:2] == b"\x00"   # come Pillow: cf != 0, cm == 0
            else:                               # iCCP, zTXt: parola chiave, un byte di metodo, dati zlib
                testo, compresso = resto[1:], True
            if compresso:
                testo = _decomprimi_al_massimo(testo, MAX_DECOMPRESSI_PNG - decompressi)
                decompressi += len(testo)
                if decompressi > MAX_DECOMPRESSI_PNG:
                    raise FotoNonValida("non_supportata")
            if tipo != b"iCCP" and chiave in _CHIAVI_EXIF_PNG:
                testi_exif += 1
                if testi_exif > 1:
                    raise FotoNonValida("non_supportata")
                _controlla_testo_exif_png(chiave, testo)
        elif tipo == b"tEXt" and dati[pos + 8:pos + 8 + min(lunghezza, 22)].partition(b"\x00")[0] in _CHIAVI_EXIF_PNG:
            testi_exif += 1
            if testi_exif > 1:
                raise FotoNonValida("non_supportata")
            chiave, _, valore = dati[pos + 8:pos + 8 + lunghezza].partition(b"\x00")
            _controlla_testo_exif_png(chiave, valore)
        elif tipo == b"eXIf":
            blocchi_exif += 1
            if blocchi_exif > 1:
                raise FotoNonValida("non_supportata")
            controlla_blocco_exif(dati[pos + 8:pos + 8 + min(lunghezza, MAX_BYTE_EXIF + 7)])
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
    WebPAnimDecoder). Oltre MAX_CHUNK_WEBP → FotoNonValida("non_supportata"). I chunk di lunghezza dispari hanno un
    byte di riempimento (RIFF): saltarlo tiene il conto allineato a quello di libwebp. Quinto giro: al più un chunk
    EXIF, con i tetti di controlla_blocco_exif."""
    pos, chunk, n, exif = 12, 0, len(dati), 0
    while pos + 8 <= n:
        chunk += 1
        if chunk > MAX_CHUNK_WEBP:
            raise FotoNonValida("non_supportata")
        dimensione = struct.unpack_from("<I", dati, pos + 4)[0]
        if dati[pos:pos + 4] == b"EXIF":        # quinto giro: un solo EXIF, con i tetti di controlla_blocco_exif
            exif += 1
            if exif > 1:
                raise FotoNonValida("non_supportata")
            controlla_blocco_exif(dati[pos + 8:pos + 8 + min(dimensione, MAX_BYTE_EXIF + 7)])
        pos += 8 + dimensione + (dimensione & 1)


def controlla_struttura_jpeg(dati):
    """Terzo giro (P1, tempo di CPU): scorre i marcatori di un JPEG (SOI … EOI) SENZA decodificare e conta le
    scansioni (SOS) e i segmenti. Ogni scansione di un JPEG progressivo ripassa i coefficienti dell'immagine intera:
    oltre MAX_SCANSIONI_JPEG scansioni o MAX_SEGMENTI_JPEG segmenti → FotoNonValida("non_supportata") (400).
    Come libjpeg: i byte estranei fra un segmento e l'altro si saltano fino al prossimo marcatore, i dati compressi
    dopo un SOS si attraversano con una ricerca sola (0xFF00 e RST0-7 non sono marcatori), un segmento con lunghezza
    si salta per la sua lunghezza. Ci si ferma al primo EOI (l'immagine che si decodifica; in un MPO le altre stanno
    dopo) o alla fine dei byte. Costo: al più MAX_SEGMENTI_JPEG ricerche in C sui byte, nessun pixel.
    Quinto giro: al più un APP1 Exif e un APP2 MPF (con i tetti di controlla_blocco_exif) e al più
    MAX_SEGMENTI_PHOTOSHOP_JPEG APP13 «Photoshop 3.0»."""
    pos, scansioni, segmenti, n = 2, 0, 0, len(dati)
    metadati = {"exif": 0, "mpf": 0, "photoshop": 0}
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
        elif marcatore in (0xE1, 0xE2, 0xED):                  # quinto giro: metadati che Pillow analizza all'apertura
            contenuto = dati[m.end() + 2:m.end() + max(lunghezza, 2)]
            if marcatore == 0xE1 and contenuto.startswith(b"Exif\x00\x00"):
                metadati["exif"] += 1
                if metadati["exif"] > 1:                       # Pillow concatena gli APP1 Exif
                    raise FotoNonValida("non_supportata")
                controlla_blocco_exif(contenuto)
            elif marcatore == 0xE2 and contenuto.startswith(b"MPF\x00"):
                metadati["mpf"] += 1
                if metadati["mpf"] > 1:
                    raise FotoNonValida("non_supportata")
                controlla_blocco_exif(contenuto[4:])
            elif marcatore == 0xED and contenuto.startswith(b"Photoshop 3.0\x00"):
                metadati["photoshop"] += 1
                if metadati["photoshop"] > MAX_SEGMENTI_PHOTOSHOP_JPEG:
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


# Quinto giro: l'orientamento si applica con transpose (le stesse trasformazioni di ImageOps.exif_transpose), letto
# a mano; exif_transpose non si usa più (chiamava getexif e, per l'immagine nuova, Exif.tobytes: EXIF analizzato senza tetto).
_TRASPOSTE = {2: Image.Transpose.FLIP_LEFT_RIGHT, 3: Image.Transpose.ROTATE_180, 4: Image.Transpose.FLIP_TOP_BOTTOM,
              5: Image.Transpose.TRANSPOSE, 6: Image.Transpose.ROTATE_270, 7: Image.Transpose.TRANSVERSE,
              8: Image.Transpose.ROTATE_90}


def _orientamento(img):
    """Quinto giro (P1): il tag 0x0112 (Orientation) del primo IFD dell'EXIF, letto a mano SENZA Pillow (getexif copia
    count × size byte per voce): al più MAX_VOCI_IFD_EXIF voci, nessuna copia. Fonte: img.info["exif"] (APP1 del JPEG,
    eXIf o testo «exif» del PNG, EXIF del WebP) o, in mancanza, il testo «Raw profile type exif» del PNG (esadecimale,
    come lo legge Pillow). 1 se manca o non è valido."""
    blocco = img.info.get("exif")
    if not blocco and isinstance(img.info.get("Raw profile type exif"), str):
        esa = "".join(img.info["Raw profile type exif"].split("\n")[3:])
        if len(esa) > 4 * (MAX_BYTE_EXIF + 6):
            return 1
        try:
            blocco = bytes.fromhex(esa)
        except ValueError:
            return 1
    if not isinstance(blocco, (bytes, bytearray)):
        return 1
    blocco = bytes(blocco[:MAX_BYTE_EXIF + 64])
    while blocco.startswith(b"Exif\x00\x00"):
        blocco = blocco[6:]
    if len(blocco) < 8 or blocco[:4] not in _TIFF_EXIF:
        return 1
    e = "<" if blocco[:2] == b"II" else ">"
    inizio = struct.unpack_from(e + "I", blocco, 4)[0]
    if inizio + 2 > len(blocco):
        return 1
    for i in range(min(struct.unpack_from(e + "H", blocco, inizio)[0], MAX_VOCI_IFD_EXIF)):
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


def _togli_metadati(img):
    """Quinto giro (P1): da img.info via l'EXIF, i profili grezzi «Raw profile type …» e l'XMP (nessun passo dopo li
    analizza e nessuno arriva all'uscita), e il profilo ICC se supera MAX_BYTE_ICC. Restano transparency e il
    profilo ICC normale (i colori della foto)."""
    for chiave in list(img.info):
        if chiave in ("exif", "xmp", "XML:com.adobe.xmp") or (isinstance(chiave, str)
                                                                 and chiave.startswith("Raw profile type")):
            del img.info[chiave]
    icc = img.info.get("icc_profile")
    if icc is not None and (not isinstance(icc, (bytes, bytearray)) or len(icc) > MAX_BYTE_ICC):
        del img.info["icc_profile"]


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
    orientamento = _orientamento(img)
    _togli_metadati(img)
    if (formato in FORMATI_API and orientamento == 1 and max(larg, alt) <= LATO_LUNGO_MAX
            and len(dati) <= LIMITE_BYTE_FOTO):
        # passa coi suoi byte: prima si controlla che sia INTERA. verify() guarda la struttura (CRC del PNG) ma non i
        # dati di un JPEG; load() completo (LOAD_TRUNCATED_IMAGES=False) trova il file troncato o danneggiato.
        # Piccola per costruzione (lato ≤ LATO_LUNGO_MAX): la decodifica intera costa al massimo ~10 MB.
        # Quinto giro: dopo load() un PNG può avere l'eXIf che stava DOPO i dati: se ruota, non passa così com'è.
        # I byte originali conservano il loro EXIF, già entro i tetti di controlla_byte (un blocco, ≤ 64 KiB).
        try:
            apri().verify()   # verify() vuole un'immagine nuova
            intera = apri()
            intera.load()
        except _TempoScaduto:
            raise FotoNonValida("non_supportata")
        except Exception:
            raise FotoNonValida("non_immagine")
        orientamento = _orientamento(intera)
        if orientamento == 1:
            return dati, FORMATI_API[formato]
    try:
        if formato in ("JPEG", "MPO") and max(larg, alt) > LATO_LUNGO_MAX:
            # decodifica già ridotta (scala 1/2, 1/4 o 1/8 di libjpeg) al più piccolo formato ≥ LATO_LUNGO_MAX
            f = LATO_LUNGO_MAX / max(larg, alt)
            img.draft("RGB", (max(1, math.ceil(larg * f)), max(1, math.ceil(alt * f))))
        img.seek(0)                            # GIF animata: il primo fotogramma (l'API legge solo quello)
        img.load()
        if orientamento == 1:                  # PNG: l'eXIf dopo i dati arriva in info solo con load()
            orientamento = _orientamento(img)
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
    return _ricomprimi(img, scadenza)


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
