"""Revisione interna della PR #879 (chat-seguito-877), QUINTO giro (verifica formati su a0bf2eb).

P1-1 (classe «metadati e ricompressione che costano senza tetto»): Pillow copia count × size byte per voce del primo
    IFD dell'EXIF (il JPEG già in Image.open, concatenando gli APP1 Exif). In controlla_byte: un solo blocco EXIF per
    file (APP1, eXIf, testo «exif»/«Raw profile type exif», EXIF del WebP), ≤ 64 KiB, ≤ 256 voci, dati delle voci
    non sovrapposti; lo stesso per l'MPF; al più 4 APP13 Photoshop; testi e profili compressi del PNG contati per
    numero E per dimensione decompressa (decompressi solo fino al tetto). In _prepara: orientamento letto a mano (solo
    0x0112), EXIF/XMP/«Raw profile type …» tolti da img.info, transpose; nessun EXIF all'uscita. Memoria misurata
    in un processo figlio (VmHWM).
P1-2 foto dell'iPhone: due azioni, «Scatta» (capture) e «Dalla galleria», accept="image/jpeg,image/png,image/webp"
    (JPEG per primo: Safari converte l'HEIC); un HEIC che arriva lo stesso si ferma prima dell'invio con un messaggio.
P2  PNG ricompresso senza optimize e dentro il tetto di tempo; WebP lossless con 65 536 gruppi dichiarato limitato;
    mutanti D1 (riempimento WebP ignorato) e D2 (zTXt/iTXt non contati) uccisi.

Immagini e file generati in memoria; nessuna rete, nessuna AI."""
import html.parser
import io
import os
import re
import shutil
import struct
import subprocess
import sys
import zlib

import pytest
from PIL import Image

import preparazione_foto as PF

RADICE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ═══════════════════════════════ costruttori ═══════════════════════════════

def _salva(img, fmt, **k):
    b = io.BytesIO()
    img.save(b, fmt, **k)
    return b.getvalue()


def _ck(tipo, d=b""):
    return struct.pack(">I", len(d)) + tipo + d + struct.pack(">I", zlib.crc32(tipo + d) & 0xFFFFFFFF)


def _tiff(voci, totale=None, e="<", orient=None):
    """Blocco EXIF (TIFF): `voci` = lista di (tag, tipo, count, valore_o_offset). Riempito di zeri fino a `totale`."""
    v = list(voci)
    if orient is not None:
        v.insert(0, (0x0112, 3, 1, orient << (16 if e == ">" else 0)))
    corpo = (b"II*\0" if e == "<" else b"MM\0*") + struct.pack(e + "IH", 8, len(v))
    corpo += b"".join(struct.pack(e + "HHII", *x) for x in v) + b"\0\0\0\0"
    return corpo.ljust(totale or len(corpo), b"\0")


def _bomba_voci(n, totale, offset=1):
    """Il blocco del verificatore: n voci BYTE che puntano tutte allo stesso tratto lungo quasi tutto il blocco."""
    return _tiff([(0x2000 + i, 1, totale - offset - 64, offset) for i in range(n)], totale)


def _jpeg_base(dim=(64, 48)):
    return _salva(Image.new("RGB", dim, (200, 30, 30)), "JPEG")


def _jpeg_con_app(*segmenti, base=None):
    j = base or _jpeg_base()
    return j[:2] + b"".join(segmenti) + j[2:]


def _app(marcatore, contenuto):
    return bytes([0xFF, marcatore]) + struct.pack(">H", len(contenuto) + 2) + contenuto


def _png_base(img=None):
    return _salva(img or Image.new("RGB", (64, 48), (200, 30, 30)), "PNG")


def _png_con(*chunk, dopo=False, base=None):
    p = base or _png_base()
    i = p.rfind(b"IEND") - 4 if dopo else 33
    return p[:i] + b"".join(chunk) + p[i:]


def _webp_con(*chunk, base_img=None):
    """WebP con VP8X (bit EXIF acceso) e i chunk dati dopo l'immagine."""
    w = _salva(base_img or Image.new("RGB", (64, 48), (200, 30, 30)), "WEBP")
    larg, alt = (base_img.size if base_img else (64, 48))
    vp8x = b"VP8X" + struct.pack("<I", 10) + bytes([0x08, 0, 0, 0]) + (larg - 1).to_bytes(3, "little") \
        + (alt - 1).to_bytes(3, "little")
    corpo = b"WEBP" + vp8x + w[12:] + b"".join(chunk)
    return b"RIFF" + struct.pack("<I", len(corpo)) + corpo


def _riff(tipo, d):
    return tipo + struct.pack("<I", len(d)) + d + (b"\0" if len(d) & 1 else b"")


# Tetti scritti come numeri (non letti da PF): un mutante che alza un tetto a 10**9 deve dare FAILED, non costruire
# 10**9 voci o chunk ed esaurire la RAM. I valori di PF si controllano a parte (test_tetti_dichiarati).
VOCI, BYTE_EXIF, PHOTOSHOP, COMPRESSI, CHUNK_WEBP = 256, 65_535, 4, 64, 10_000


def test_tetti_dichiarati():
    """Cambiato di proposito (sesto giro): i tetti su Photoshop, sul numero dei testi compressi e sulla loro somma
    decompressa non esistono più (quegli elementi non si copiano né si decomprimono: ricostruisci)."""
    assert (PF.MAX_VOCI_IFD_EXIF, PF.MAX_BYTE_EXIF, PF.MAX_CHUNK_WEBP) == (VOCI, BYTE_EXIF, CHUNK_WEBP)
    for tolto in ("MAX_SEGMENTI_PHOTOSHOP_JPEG", "MAX_CHUNK_COMPRESSI_PNG", "MAX_DECOMPRESSI_PNG"):
        assert not hasattr(PF, tolto), tolto


def _senza_metadati(dati):
    """Il buffer ricostruito e quello che ne vede Pillow: nessun EXIF, MPF, Photoshop, XMP, ICC, testo."""
    r = PF.ricostruisci(dati)
    for firma in (b"Exif\0\0", b"MPF\0", b"Photoshop", b"eXIf", b"EXIF", b"iCCP", b"ICCP", b"zTXt", b"iTXt", b"tEXt",
                  b"XMP", b"http://ns.adobe.com"):
        assert firma not in r.dati, firma
    im = _apri(r.dati)
    assert not set(im.info) & {"exif", "icc_profile", "xmp", "mp", "photoshop", "Raw profile type exif"}, im.info
    return r


def _rifiutata(dati):
    with pytest.raises(PF.FotoNonValida) as e:
        PF.controlla_byte(dati)
    return e.value.codice


def _apri(b):
    return Image.open(io.BytesIO(b))


# ═══════════════════════════════ P1-1: tetti in controlla_byte ═══════════════════════════════

def test_jpeg_solo_il_primo_app1_exif_letto_nessuno_copiato():
    """Cambiato di proposito (sesto giro): due APP1 Exif non si rifiutano più; l'orientamento viene dal primo, nessuno
    dei due arriva a Pillow."""
    sei = _app(0xE1, b"Exif\0\0" + _tiff([], orient=6))
    tre = _app(0xE1, b"Exif\0\0" + _tiff([], orient=3))
    assert _senza_metadati(_jpeg_con_app(sei, tre)).orientamento == 6


@pytest.mark.parametrize("contenitore", ["jpeg", "png", "webp"])
def test_al_massimo_256_voci_nel_primo_ifd(contenitore):
    def con(n):
        t = _tiff([(0x2000 + i, 3, 1, 7) for i in range(n)])            # voci corte: nessun dato fuori riga
        return {"jpeg": lambda: _jpeg_con_app(_app(0xE1, b"Exif\0\0" + t)),
                "png": lambda: _png_con(_ck(b"eXIf", t)),
                "webp": lambda: _webp_con(_riff(b"EXIF", t))}[contenitore]()
    PF.controlla_byte(con(VOCI))
    assert _rifiutata(con(VOCI + 1)) == "non_supportata"


@pytest.mark.parametrize("contenitore", ["jpeg", "png", "webp"])
def test_dati_delle_voci_sovrapposti_scartati_senza_analizzarli(contenitore):
    """200 voci (sotto il tetto) che puntano tutte allo stesso tratto da ~60 KB: Pillow ne copierebbe 12 MB.
    Cambiato di proposito (sesto giro): non si rifiuta più; il blocco non arriva mai a Pillow (si legge solo 0x0112)."""
    t = _bomba_voci(200, 60_000)
    dati = {"jpeg": lambda: _jpeg_con_app(_app(0xE1, b"Exif\0\0" + t)),
            "png": lambda: _png_con(_ck(b"eXIf", t)),
            "webp": lambda: _webp_con(_riff(b"EXIF", t))}[contenitore]()
    assert _senza_metadati(dati).orientamento == 1
    # controprova: le stesse voci ma ciascuna col suo tratto (EXIF vero: dati non sovrapposti) passano
    voci = [(0x2000 + i, 1, 200, 4096 + 200 * i) for i in range(200)]
    PF.controlla_byte({"jpeg": lambda: _jpeg_con_app(_app(0xE1, b"Exif\0\0" + _tiff(voci, 4096 + 200 * 200))),
                       "png": lambda: _png_con(_ck(b"eXIf", _tiff(voci, 4096 + 200 * 200))),
                       "webp": lambda: _webp_con(_riff(b"EXIF", _tiff(voci, 4096 + 200 * 200)))}[contenitore]())


@pytest.mark.parametrize("contenitore", ["png", "webp"])
def test_blocco_exif_oltre_64_kib_rifiutato(contenitore):
    t = _tiff([], BYTE_EXIF + 1)
    dati = _png_con(_ck(b"eXIf", t)) if contenitore == "png" else _webp_con(_riff(b"EXIF", t))
    assert _rifiutata(dati) == "non_supportata"
    t = _tiff([], BYTE_EXIF)
    PF.controlla_byte(_png_con(_ck(b"eXIf", t)) if contenitore == "png" else _webp_con(_riff(b"EXIF", t)))


def test_solo_il_primo_exif_nel_png_e_nel_webp():
    """Cambiato di proposito (sesto giro): il secondo blocco non si rifiuta, si ignora (e nessuno si copia)."""
    sei, tre = _tiff([], orient=6), _tiff([], orient=3)
    assert _senza_metadati(_png_con(_ck(b"eXIf", sei), _ck(b"eXIf", tre))).orientamento == 6
    assert _senza_metadati(_webp_con(_riff(b"EXIF", sei), _riff(b"EXIF", tre))).orientamento == 6


def test_mpf_e_photoshop_del_jpeg_mai_copiati():
    """Cambiato di proposito (sesto giro): MPF e APP13 Photoshop non arrivano più a Pillow, quindi non hanno tetti
    propri (resta quello dei segmenti, MAX_SEGMENTI_JPEG)."""
    mpf = _app(0xE2, b"MPF\0" + _bomba_voci(300, 60_000))
    piccolo = _app(0xE2, b"MPF\0" + _tiff([], orient=1))
    ps = _app(0xED, b"Photoshop 3.0\0" + b"8BIM\x04\x04\0\0\0\0\0\0" * 5000)
    _senza_metadati(_jpeg_con_app(mpf, piccolo, piccolo, *[ps] * (PHOTOSHOP * 100)))


def test_foto_vere_coi_loro_metadati_passano():
    """EXIF vero di Pillow (orientamento, data, GPS…), MPO a due immagini, PNG con iCCP e XMP, WebP con EXIF e ICC."""
    ex = Image.Exif()
    ex[0x0112], ex[0x010F], ex[0x0110], ex[0x0132] = 6, "Apple", "iPhone 15", "2026:12:29 12:00:00"
    ex.get_ifd(0x8769)[0x9003] = "2026:12:29 12:00:00"
    im = Image.new("RGB", (640, 480), (200, 30, 30))
    PF.controlla_byte(_salva(im, "JPEG", exif=ex.tobytes()))
    PF.controlla_byte(_salva(im, "MPO", save_all=True, append_images=[im], exif=ex.tobytes()))
    icc = b"\0" * 3000
    PF.controlla_byte(_salva(im, "PNG", icc_profile=icc, exif=ex.tobytes()))
    PF.controlla_byte(_salva(im, "WEBP", icc_profile=icc, exif=ex.tobytes()))


# ── testi e profili compressi del PNG (D2) ──

def _ztxt(chiave, testo):
    return _ck(b"zTXt", chiave + b"\0\0" + zlib.compress(testo, 9))


def _itxt(chiave, testo, compresso=True):
    return _ck(b"iTXt", chiave + b"\0" + (b"\x01\x00" if compresso else b"\x00\x00") + b"\0\0"
               + (zlib.compress(testo, 9) if compresso else testo))


@pytest.mark.parametrize("fa", [lambda i: _ztxt(b"k%d" % i, b"x"), lambda i: _itxt(b"k%d" % i, b"x")],
                         ids=["zTXt", "iTXt"])
def test_png_testi_compressi_mai_copiati(fa):
    """D2: zTXt e iTXt contavano come l'iCCP (tetto MAX_CHUNK_COMPRESSI_PNG). Cambiato di proposito (sesto giro): non
    si copiano più; contano solo nel tetto dei chunk (MAX_CHUNK_PNG)."""
    _senza_metadati(_png_con(*[fa(i) for i in range(COMPRESSI * 10)]))


@pytest.mark.parametrize("tipo", [b"zTXt", b"iTXt", b"iCCP"])
def test_png_bomba_compressa_mai_decompressa(tipo, monkeypatch):
    """1 GB decompresso in un chunk da ~1 MB: si decomprimeva al più fino al tetto (4 MiB + 1 byte). Cambiato di
    proposito (sesto giro): non si decomprime PIÙ nulla (zlib mai chiamato) e il chunk non arriva a Pillow."""
    bomba = zlib.compress(b"\0" * (1 << 30), 9)
    contenuto = {b"zTXt": b"k\0\0" + bomba, b"iCCP": b"p\0\0" + bomba,
                 b"iTXt": b"k\0\x01\x00\0\0" + bomba}[tipo]
    viste = []
    vera = zlib.decompressobj

    class Spia:
        def __init__(self):
            self._d = vera()

        def decompress(self, d, massimo=0):
            out = self._d.decompress(d, massimo)
            viste.append(len(out))
            return out
    monkeypatch.setattr(zlib, "decompressobj", Spia)
    monkeypatch.setattr(zlib, "decompress", lambda *a, **k: pytest.fail("decompress chiamato"))
    dati = _png_con(_ck(tipo, contenuto))
    PF.controlla_byte(dati)
    monkeypatch.undo()
    _senza_metadati(dati)
    assert viste == []


def test_png_compressi_mai_copiati_nemmeno_tanti():
    """Ogni iCCP da 1 MB decompresso era ammesso da Pillow, 5 insieme superavano MAX_DECOMPRESSI_PNG. Cambiato di
    proposito (sesto giro): nessuno arriva a Pillow."""
    un_mb = _ck(b"iCCP", b"p\0\0" + zlib.compress(b"\0" * 1_000_000, 9))
    _senza_metadati(_png_con(*[un_mb] * 50))


def _profilo_grezzo(blocco):
    esa = blocco.hex()
    return b"\nexif\n" + str(len(blocco)).rjust(8).encode() + b"\n" + \
        b"\n".join(esa[i:i + 72].encode() for i in range(0, len(esa), 72)) + b"\n"


@pytest.mark.parametrize("fa", [lambda t: _ck(b"tEXt", b"Raw profile type exif\0" + _profilo_grezzo(t)),
                                lambda t: _ztxt(b"Raw profile type exif", _profilo_grezzo(t)),
                                lambda t: _itxt(b"Raw profile type exif", _profilo_grezzo(t)),
                                lambda t: _ck(b"tEXt", b"exif\0" + t)],
                         ids=["tEXt_raw", "zTXt_raw", "iTXt_raw", "tEXt_exif"])
def test_png_exif_nei_testi_mai_letto(fa):
    """Cambiato di proposito (sesto giro): i testi del PNG non si leggono più (né si decomprimono): anche l'EXIF nei
    testi «exif»/«Raw profile type exif» non arriva a Pillow e non dà l'orientamento (limite dichiarato: vale solo
    l'eXIf)."""
    assert _senza_metadati(_png_con(fa(_bomba_voci(2000, 60_000)))).orientamento == 1
    assert _senza_metadati(_png_con(fa(_tiff([], orient=6)), fa(_tiff([], orient=6)))).orientamento == 1


def test_raw_profile_del_verificatore_9_kb_mai_letto():
    """Il file del verificatore: zTXt «Raw profile type exif» da 9 KB che vale 1 MB di esadecimale (863 MB a0bf2eb).
    Cambiato di proposito (sesto giro): passa senza il testo (memoria nel test qui sotto)."""
    dati = _png_con(_ztxt(b"Raw profile type exif", _profilo_grezzo(_bomba_voci(2000, 500_000))))
    assert len(dati) < 20_000
    _senza_metadati(dati)


# ── WebP: riempimento dei chunk dispari (D1) ──

def test_webp_riempimento_dei_chunk_dispari_contato():
    """D1: dopo un chunk di lunghezza dispari c'è un byte di riempimento. Ignorarlo disallinea il conto e nasconde
    sia il troppo di chunk sia un EXIF ostile che li segue."""
    dispari = _riff(b"ZZZZ", b"x")                                  # 8 + 1 + 1 di riempimento
    assert _rifiutata(_webp_con(*[dispari] * CHUNK_WEBP)) == "non_supportata"
    assert _rifiutata(_webp_con(dispari, _riff(b"EXIF", _bomba_voci(300, 60_000)))) == "non_supportata"
    assert PF.ricostruisci(_webp_con(dispari, _riff(b"EXIF", _tiff([], orient=8)))).orientamento == 8


# ═══════════════════════════════ P1-1: memoria in un processo figlio ═══════════════════════════════

_SONDA = r"""
import sys
sys.path.insert(0, sys.argv[1])
import preparazione_foto as P
dati = open(sys.argv[2], "rb").read()
fai = P.prepara_foto if sys.argv[3] == "tutto" else P._prepara
def kb(campo):
    return int(open("/proc/self/status").read().split(campo + ":")[1].split()[0])
open("/proc/self/clear_refs", "w").write("5")
base = kb("VmRSS")
try:
    fai(dati)
    esito = "ok"
except P.FotoNonValida as e:
    esito = e.codice
print(esito, (kb("VmHWM") - base) // 1024)
"""


def _memoria(dati, tmp_path, come="tutto"):
    if not sys.platform.startswith("linux"):
        pytest.skip("/proc/self/status solo su Linux (la CI gira su Linux)")
    f = tmp_path / "foto.bin"
    f.write_bytes(dati)
    r = subprocess.run([sys.executable, "-c", _SONDA, RADICE, str(f), come], capture_output=True, text=True,
                       timeout=120)
    assert r.returncode == 0, r.stderr[-2000:]
    esito, mb = r.stdout.split()
    return esito, int(mb)


def _jpeg_app1_concatenati(n_seg, n_voci):
    pezzo = 65_533 - 2 - 6
    blocco = _bomba_voci(n_voci, n_seg * pezzo, offset=0)
    return _jpeg_con_app(*[_app(0xE1, b"Exif\0\0" + blocco[i:i + pezzo]) for i in range(0, len(blocco), pezzo)])


# (nome, generatore, esito). Cambiato di proposito (sesto giro): il Raw profile e i 100 APP1 ora PASSANO (non arrivano
# mai a Pillow); i blocchi EXIF oltre i tetti della LETTURA dell'orientamento (> 64 KiB, > 256 voci) restano rifiutati.
_OSTILI_EXIF = [
    ("png_ztxt_raw_profile_9kb", lambda: _png_con(_ztxt(b"Raw profile type exif",
                                                         _profilo_grezzo(_bomba_voci(2000, 500_000)))), "ok"),
    ("png_exif_1mb_2000_voci", lambda: _png_con(_ck(b"eXIf", _bomba_voci(2000, 1 << 20))), "non_supportata"),
    ("jpeg_100_app1_200_voci", lambda: _jpeg_app1_concatenati(100, 200), "ok"),
    ("jpeg_1_app1_5400_voci", lambda: _jpeg_con_app(_app(0xE1, b"Exif\0\0" + _bomba_voci(5400, 65_525))),
     "non_supportata"),
    ("webp_exif_20mb", lambda: _webp_con(_riff(b"EXIF", _bomba_voci(30, 20 << 20))), "non_supportata"),
]


@pytest.mark.parametrize("nome, genera, atteso", _OSTILI_EXIF, ids=[o[0] for o in _OSTILI_EXIF])
def test_exif_ostili_rifiutati_con_poca_memoria(nome, genera, atteso, tmp_path):
    """Su a0bf2eb: 863 MB, 2,0 GB, 2,5 GB, 679 MB, 668 MB. Quinto giro: 400 prima di Pillow. Sesto giro: passano o si
    rifiutano, sempre con poca memoria."""
    esito, mb = _memoria(genera(), tmp_path)
    assert (esito, mb < 60) == (atteso, True), (nome, esito, mb)


@pytest.mark.parametrize("nome, genera, atteso", _OSTILI_EXIF, ids=[o[0] for o in _OSTILI_EXIF])
def test_prepara_da_sola_non_analizza_mai_l_exif(nome, genera, atteso, tmp_path):
    """Difesa in profondità: anche SENZA controlla_byte, _prepara non chiama getexif/exif_transpose. Sesto giro:
    _prepara ricostruisce da sé, quindi vale anche per il JPEG."""
    esito, mb = _memoria(genera(), tmp_path, come="solo_prepara")
    assert mb < 100, (nome, esito, mb)


def test_getexif_ed_exif_transpose_mai_chiamati(monkeypatch):
    from PIL import ImageOps
    monkeypatch.setattr(ImageOps, "exif_transpose", lambda *a, **k: pytest.fail("exif_transpose chiamato"))
    PF.prepara_foto(_salva(Image.new("RGB", (2000, 1000), (200, 30, 30)), "JPEG",
                           exif=b"Exif\0\0" + _tiff([], orient=6)))
    monkeypatch.setattr(Image.Image, "getexif", lambda *a, **k: pytest.fail("getexif chiamato"))
    for dati in (_png_con(_ck(b"eXIf", _tiff([], orient=6))), _webp_con(_riff(b"EXIF", _tiff([], orient=6))),
                 _png_con(_ck(b"tEXt", b"Raw profile type exif\0" + _profilo_grezzo(_tiff([], orient=6))))):
        PF.prepara_foto(dati)


# ═══════════════════════════════ P1-1: orientamento letto a mano, niente EXIF all'uscita ═══════════════════════

def _rossa_in_alto_a_sinistra(img):
    """200×100 con l'angolo in alto a sinistra rosso: dice se la rotazione è giusta, non solo le dimensioni."""
    im = Image.new("RGB", img, (20, 160, 20))
    im.paste((220, 20, 20), (0, 0, 40, 40))
    return im


def _angolo_rosso(b):
    im = _apri(b).convert("RGB")
    w, h = im.size
    return [(x, y) for x, y in ((5, 5), (w - 6, 5), (5, h - 6), (w - 6, h - 6)) if im.getpixel((x, y))[0] > 180]


def _scrive_exif(b):
    return b"Exif\0\0" in b or b"eXIf" in b


@pytest.mark.parametrize("orient, verticale, angolo", [(3, False, "id"), (6, True, "sd"), (8, True, "is")])
@pytest.mark.parametrize("fa", [
    lambda im, t: _salva(im, "JPEG", exif=b"Exif\0\0" + t),
    lambda im, t: _salva(im, "WEBP", exif=b"Exif\0\0" + t),
    lambda im, t: _png_con(_ck(b"eXIf", t), base=_salva(im, "PNG")),
    lambda im, t: _png_con(_ck(b"eXIf", t), base=_salva(im, "PNG"), dopo=True),        # eXIf DOPO i dati
    lambda im, t: _png_con(_ck(b"eXIf", t), base=_salva(im.resize((2000, 1000)), "PNG"), dopo=True),
], ids=["jpeg", "webp", "png_eXIf", "png_eXIf_dopo_i_dati", "png_grande_eXIf_dopo_i_dati"])
def test_orientamento_applicato_e_nessun_exif_all_uscita(fa, orient, verticale, angolo):
    """L'angolo rosso (in alto a sinistra nei pixel salvati) finisce dove lo mette l'orientamento: 6 = in alto a
    destra, 8 = in basso a sinistra, 3 = in basso a destra. Little e big-endian (II, MM). Il PNG grande passa dalla
    ricompressione: l'eXIf dopo i dati si legge dopo load()."""
    im = _rossa_in_alto_a_sinistra((200, 100))
    for e in ("<", ">"):
        out, mt = PF.prepara_foto(fa(im, _tiff([(0x010F, 2, 4, 0x00707041)], e=e, orient=orient)))
        w, h = _apri(out).size
        assert (h > w) == verticale, (orient, e, w, h)
        atteso = {"sd": (w - 6, 5), "is": (5, h - 6), "id": (w - 6, h - 6)}[angolo]
        assert _angolo_rosso(out) == [atteso], (orient, e, _angolo_rosso(out))
        assert not _scrive_exif(out), mt


def test_foto_dritta_e_piccola_passa_coi_suoi_dati_compressi_senza_metadati():
    """Cambiato di proposito (sesto giro): la foto dritta e leggera non si ricomprime, ma esce dal buffer ricostruito
    (stessi dati compressi, stessi pixel) SENZA il suo EXIF (prima passava coi byte originali, EXIF compreso)."""
    dati = _salva(_rossa_in_alto_a_sinistra((200, 100)), "JPEG", exif=b"Exif\0\0" + _tiff([], orient=1))
    out, mt = PF.prepara_foto(dati)
    assert (out, mt) == (PF.ricostruisci(dati).dati, "image/jpeg") and out != dati and not _scrive_exif(out)
    assert _apri(out).tobytes() == _apri(dati).tobytes()


def test_raw_profile_non_da_l_orientamento():
    """Limite dichiarato (sesto giro): l'orientamento viene solo dall'eXIf del PNG; un «Raw profile type exif» non si
    legge più e la foto resta com'è (ImageMagick scrive anche l'eXIf)."""
    im = _rossa_in_alto_a_sinistra((200, 100))
    out, mt = PF.prepara_foto(_png_con(_ztxt(b"Raw profile type exif", _profilo_grezzo(_tiff([], orient=6))),
                                       base=_salva(im, "PNG")))
    assert _apri(out).size == (200, 100) and _angolo_rosso(out) == [(5, 5)]


def test_profilo_icc_enorme_non_arriva_all_uscita():
    im = Image.new("RGBA", (300, 200), (200, 30, 30, 128))
    img = Image.open(io.BytesIO(_salva(im, "PNG")))
    img.load()
    img.info["icc_profile"] = b"\0" * (PF.MAX_BYTE_ICC + 1)
    img.info["exif"] = _tiff([], orient=1)
    img.info["Raw profile type exif"] = "x"
    PF._togli_metadati(img)
    assert set(img.info) & {"icc_profile", "exif", "Raw profile type exif"} == set()
    img.info["icc_profile"] = b"\0" * 1000
    PF._togli_metadati(img)
    assert img.info["icc_profile"] == b"\0" * 1000                   # il profilo normale resta (i colori)


# ═══════════════════════════════ P2: ricompressione ═══════════════════════════════

def test_png_ricompresso_senza_optimize(monkeypatch):
    viste = []
    vera = PF._salva
    monkeypatch.setattr(PF, "_salva", lambda im, fmt, **k: viste.append((fmt, k)) or vera(im, fmt, **k))
    PF._ricomprimi(Image.new("RGBA", (300, 200), (200, 30, 30, 128)))
    assert viste and all(not k.get("optimize") for fmt, k in viste if fmt == "PNG"), viste


def test_ricompressione_dentro_il_tetto_di_tempo(monkeypatch):
    """Ogni salvataggio controlla la scadenza della preparazione: oltre, «non supportata» (niente lavoro in più)."""
    monkeypatch.setattr(PF, "_salva", lambda *a, **k: pytest.fail("salvataggio dopo la scadenza"))
    with pytest.raises(PF.FotoNonValida) as e:
        PF._ricomprimi(Image.new("RGB", (300, 200)), scadenza=PF.time.monotonic() - 1)
    assert e.value.codice == "non_supportata"


def test_prepara_passa_la_scadenza_alla_ricompressione(monkeypatch):
    viste = []
    vera = PF._ricomprimi
    monkeypatch.setattr(PF, "_ricomprimi", lambda img, scadenza=None: viste.append(scadenza) or vera(img, scadenza))
    PF.prepara_foto(_salva(Image.new("RGB", (3000, 2000), (9, 9, 9)), "JPEG"))
    assert viste and viste[0] is not None


def _vp8l_65536_gruppi(lato=1024, gruppi=65536):
    """WebP lossless (VP8L) con 65 536 gruppi di codici prefisso (lo stesso generatore del verificatore)."""
    out = bytearray()
    stato = {"v": 0, "n": 0}

    def w(val, nb):
        stato["v"] |= (val & ((1 << nb) - 1)) << stato["n"]
        stato["n"] += nb
        while stato["n"] >= 8:
            out.append(stato["v"] & 255)
            stato["v"] >>= 8
            stato["n"] -= 8

    def rev8(x):
        return int(f"{x:08b}"[::-1], 2)

    def semplice():
        w(1, 1); w(0, 1); w(0, 1); w(0, 1)                    # noqa: E702

    def pieno(alfabeto):
        w(0, 1); w(12 - 4, 4)                                 # noqa: E702
        for i in range(12):
            w(1 if i == 11 else 0, 3)
        if alfabeto == 256:
            w(0, 1)
        else:
            w(1, 1); w(3, 3); w(254, 8)                       # noqa: E702
    w(0x2F, 8); w(lato - 1, 14); w(lato - 1, 14); w(0, 1); w(0, 3); w(0, 1); w(0, 1); w(1, 1); w(0, 3)  # noqa: E702
    ps = (lato + 3) // 4
    w(0, 1)
    pieno(280); pieno(256); semplice(); semplice(); semplice()                                       # noqa: E702
    for i in range(ps * ps):
        g = i % gruppi
        w(rev8(g & 255), 8); w(rev8((g >> 8) & 255), 8)                                               # noqa: E702
    for _ in range(gruppi * 5):
        semplice()
    if stato["n"]:
        out.append(stato["v"] & 255)
    dati = bytes(out) + b"\0" * 8
    corpo = b"WEBP" + _riff(b"VP8L", dati)
    return b"RIFF" + struct.pack("<I", len(corpo)) + corpo


def test_webp_lossless_con_65536_gruppi_limitato_come_dichiarato(tmp_path):
    """Dichiarato in preparazione_foto (P2): 65 536 gruppi è il massimo del formato; libwebp ~375 MB a 1 Mpx. Il test
    fissa il tetto dichiarato (< 600 MB): se cresce, la dichiarazione va rifatta."""
    esito, mb = _memoria(_vp8l_65536_gruppi(), tmp_path)
    assert esito in ("ok", "non_immagine") and mb < 600, (esito, mb)


# ═══════════════════════════════ P1-2: input delle foto (HEIC dell'iPhone) ═══════════════════════════════

ACCETTA = "image/jpeg,image/png,image/webp"
# (pagina, id dell'input, con capture): «Scatta» ha capture="environment", «Dalla galleria» no.
INPUT_FOTO = [
    ("causa-nuovo.html", "foto-input", True), ("causa-nuovo.html", "foto-galleria", False),
    # PR chat-foto-scatta (decisione del titolare 30/12): «Scatta» e «Galleria» nella chat nuova
    ("chat-nuovo.html", "foto-input", True), ("chat-nuovo.html", "foto-galleria", False),
    ("foto-nuovo.html", "fp-input", True), ("foto-nuovo.html", "fp-galleria", False),
    ("index.html", "foto-input", True), ("index.html", "foto-galleria", False),
    ("index.html", "mf-file", True), ("index.html", "mf-file-galleria", False),
    ("menu-nuovo.html", "vl-foto-input", False),
]
# L'unico input d'immagine che NON va a Claude: il logo del menu, caricato su Cloudinary (che legge anche l'HEIC).
FUORI = {("menu-nuovo.html", "ds-logo-input")}


class _Input(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.file = {}

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "input" and a.get("type") == "file":
            self.file[a.get("id")] = a


def _input_di(pagina):
    p = _Input()
    with open(os.path.join(RADICE, "templates", pagina), encoding="utf-8") as f:
        p.feed(f.read())
    return p.file


@pytest.mark.parametrize("pagina, ident, capture", INPUT_FOTO, ids=[f"{p}#{i}" for p, i, _ in INPUT_FOTO])
def test_input_foto_jpeg_per_primo_e_scatta_con_la_fotocamera(pagina, ident, capture):
    a = _input_di(pagina)[ident]
    assert a.get("accept") == ACCETTA, (pagina, ident, a.get("accept"))
    assert (a.get("capture") == "environment") if capture else ("capture" not in a), (pagina, ident, a)


def test_ogni_input_d_immagine_dei_template_e_censito():
    """Un input file d'immagine nuovo deve entrare in INPUT_FOTO (o in FUORI con il suo perché)."""
    trovati = set()
    for pagina in os.listdir(os.path.join(RADICE, "templates")):
        if pagina.endswith(".html"):
            for ident, a in _input_di(pagina).items():
                if "image" in (a.get("accept") or ""):
                    trovati.add((pagina, ident))
    assert trovati == {(p, i) for p, i, _ in INPUT_FOTO} | FUORI


@pytest.mark.parametrize("pagina", ["causa-nuovo.html", "chat-nuovo.html", "foto-nuovo.html", "menu-nuovo.html",
                                    "index.html"])
def test_pagine_con_foto_caricano_il_controllo_dell_heic(pagina):
    with open(os.path.join(RADICE, "templates", pagina), encoding="utf-8") as f:
        assert '<script src="/static/foto-formato.js?v=1"' in f.read()


@pytest.mark.parametrize("file, inizio, invio", [
    ("templates/causa-nuovo.html", "function sendFoto(", 'fetch("/v1/vision'),
    ("templates/chat-nuovo.html", "function sendFoto(", 'fetch("/v1/vision'),
    ("templates/chat-nuovo.html", "function inviaFoto(", 'fetch("/v1/vision'),   # PR chat-foto-scatta
    ("templates/foto-nuovo.html", "function scegli(", "files.push(f)"),
    ("static/menu-nuovo.js", "function riconosciFoto(", 'fetch("/v1/menu/riconosci-ingredienti"'),
    ("static/matter.js", "async function inviaFoto(", "fetch('/v1/foto-analisi"),
    ("static/matter.js", "function mfFileScelti(", "_mfFiles = _mfFiles.concat(nuovi)"),
])
def test_heic_fermato_prima_dell_invio(file, inizio, invio):
    with open(os.path.join(RADICE, file), encoding="utf-8") as f:
        testo = f.read()
    i = testo.index(inizio)
    corpo = testo[i:testo.index(invio, i)]
    assert "FotoFormato" in corpo and "messaggioHeic" in corpo, file


def test_scatta_e_galleria_cablati_nella_pagina_causa():
    with open(os.path.join(RADICE, "templates", "causa-nuovo.html"), encoding="utf-8") as f:
        testo = f.read()
    assert 'id="btn-foto"' in testo and 'id="btn-galleria"' in testo
    assert '["btn-foto", "foto-input"], ["btn-galleria", "foto-galleria"]' in testo


_NODO = r"""
const fs = require("fs");
global.window = {};
eval(fs.readFileSync(process.argv[1], "utf8"));
const F = window.FotoFormato;
const casi = [[{type: "image/heic", name: "IMG_1.HEIC"}, true], [{type: "image/heif", name: "a"}, true],
  [{type: "", name: "IMG_2.heic"}, true], [{type: "image/heic-sequence", name: "x"}, true],
  [{type: "image/jpeg", name: "image.jpg"}, false], [{type: "image/png", name: "s.png"}, false],
  [{type: "image/webp", name: "w.webp"}, false], [null, false]];
const esiti = casi.map(c => F.eHeic(c[0]) === c[1]);
console.log(JSON.stringify({esiti, ACCETTA: F.ACCETTA, it: F.messaggioHeic("it"), en: F.messaggioHeic("en"),
  es: F.messaggioHeic("es"), xx: F.messaggioHeic("xx"),
  qualcuno: [F.qualcunoHeic([{type: "image/jpeg"}, {type: "image/heic"}]), F.qualcunoHeic([{type: "image/jpeg"}])]}));
"""


def test_riconoscimento_dell_heic_e_messaggio_in_tre_lingue():
    nodo = shutil.which("node")
    if not nodo:
        pytest.skip("node non disponibile")
    import json
    r = subprocess.run([nodo, "-e", _NODO, os.path.join(RADICE, "static", "foto-formato.js")],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    j = json.loads(r.stdout)
    assert all(j["esiti"]) and j["ACCETTA"] == ACCETTA and j["qualcuno"] == [True, False]
    assert "Impostazioni › Fotocamera › Formati › Più compatibile" in j["it"] and "Galleria" in j["it"]
    assert "Settings › Camera › Formats › Most Compatible" in j["en"]
    assert "Ajustes › Cámara › Formatos › Más compatible" in j["es"]
    assert j["xx"] == j["it"]


def test_nessun_input_foto_con_image_asterisco():
    """La causa del P1-2: con accept="image/*" Safari 17+ manda l'HEIC così com'è."""
    for pagina, ident, _ in INPUT_FOTO:
        assert not re.search(r"image/\*", _input_di(pagina)[ident].get("accept", "")), (pagina, ident)
