"""Revisione interna della PR #879 (chat-seguito-877), SESTO giro: RICOSTRUZIONE (decisione del titolare del 30/12).

Verifica su dffda9e (0 P0, 1 P1, 2 P2):
P1   controlla_struttura_jpeg si fermava al primo EOI e saltava per lunghezza FFC8 e FFF0-FFFD; Pillow no: APP1/MPF/
     APP13 che il nostro conto non vedeva arrivavano a Image.open (6,5 MB → +1,3 GB; 25 MB → MemoryError, 500).
P2-1 iTXt «Raw profile type exif» da 20 MB: 4-5 copie intere in controlla_byte prima del tetto (+100 MB).
P2-2 mutante M6 (tetto dell'esadecimale tolto) sopravviveva.
Correzione per METODO: non più un elenco di ciò che si rifiuta, ma un elenco di ciò che si TIENE. ricostruisci() scorre
i byte una volta e scrive un buffer nuovo (JPEG: SOI DQT SOF0/1/2 DHT DRI SOS+dati EOI; PNG: IHDR PLTE tRNS IDAT IEND;
WebP: VP8/VP8L, VP8X+ALPH+VP8; GIF: intestazione, tavolozze, primo fotogramma, fine). Pillow apre solo quello.

Tutti i file sono generati qui (nessun file del verificatore nel repository); nessuna rete, nessuna AI."""
import io
import os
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


def _apri(b):
    return Image.open(io.BytesIO(b))


def _ck(tipo, d=b""):
    return struct.pack(">I", len(d)) + tipo + d + struct.pack(">I", zlib.crc32(tipo + d) & 0xFFFFFFFF)


def _riff(tipo, d):
    return tipo + struct.pack("<I", len(d)) + d + (b"\0" if len(d) & 1 else b"")


def _app(marcatore, contenuto):
    return bytes([0xFF, marcatore]) + struct.pack(">H", len(contenuto) + 2) + contenuto


def _tiff(voci, totale=None, e="<", orient=None):
    v = list(voci)
    if orient is not None:
        v.insert(0, (0x0112, 3, 1, orient << (16 if e == ">" else 0)))
    corpo = (b"II*\0" if e == "<" else b"MM\0*") + struct.pack(e + "IH", 8, len(v))
    corpo += b"".join(struct.pack(e + "HHII", *x) for x in v) + b"\0\0\0\0"
    return corpo.ljust(totale or len(corpo), b"\0")


def _bomba_voci(n, totale, offset=1):
    return _tiff([(0x2000 + i, 1, totale - offset - 64, offset) for i in range(n)], totale)


def _jpeg(dim=(64, 48), **k):
    return _salva(Image.new("RGB", dim, (200, 30, 30)), "JPEG", **k)


def _segmenti_app1_bomba(n_seg, n_voci=200, pezzo=65_533 - 2 - 6):
    """Gli APP1 «Exif» del verificatore: un IFD0 di n_voci BYTE sul blocco concatenato, spezzato in segmenti."""
    blocco = _bomba_voci(n_voci, n_seg * pezzo, offset=0)
    return [b"Exif\0\0" + blocco[i:i + pezzo] for i in range(0, len(blocco), pezzo)]


def _marcatori_jpeg(b):
    """La sequenza dei marcatori di un JPEG ricostruito (segmenti per lunghezza, dati dopo ogni SOS attraversati)."""
    out, pos = [], 2
    assert b[:2] == b"\xff\xd8"
    while pos < len(b):
        assert b[pos] == 0xFF, pos
        m = b[pos + 1]
        out.append(m)
        if m == 0xD9:
            assert pos + 2 == len(b), "byte dopo l'EOI"
            return out
        lun = struct.unpack(">H", b[pos + 2:pos + 4])[0]
        pos += 2 + lun
        if m == 0xDA:
            mm = PF._MARCATORE_JPEG.search(b, pos)
            pos = mm.end() - 2
            while b[pos] == 0xFF and b[pos + 1] == 0xFF:
                pos += 1
    raise AssertionError("JPEG senza EOI")


def _chunk_png(b):
    out, pos = [], 8
    while pos < len(b):
        n, t = struct.unpack(">I4s", b[pos:pos + 8])
        out.append(t)
        pos += 12 + n
    return out


def _chunk_webp(b):
    out, pos = [], 12
    assert b[:4] == b"RIFF" and struct.unpack("<I", b[4:8])[0] == len(b) - 8
    while pos < len(b):
        t, n = b[pos:pos + 4], struct.unpack("<I", b[pos + 4:pos + 8])[0]
        out.append(t)
        pos += 8 + n + (n & 1)
    return out


def _rifiutata(dati):
    with pytest.raises(PF.FotoNonValida) as e:
        PF.controlla_byte(dati)
    return e.value.codice


# Tetti scritti come numeri (un mutante che ne alza uno deve dare FAILED, non esaurire la RAM).
def test_tetti_dichiarati():
    assert (PF.MAX_SEGMENTI_JPEG, PF.MAX_SCANSIONI_JPEG, PF.MAX_CHUNK_PNG, PF.MAX_CHUNK_WEBP, PF.MAX_BLOCCHI_GIF,
            PF.MAX_SOTTOBLOCCHI_DATI_GIF, PF.MAX_BYTE_EXIF, PF.MAX_VOCI_IFD_EXIF) == \
        (1000, 64, 10_000, 10_000, 4096, 131_072, 65_535, 256)


# ═══════════════════════════════ P1: i disallineamenti del verificatore ═══════════════════════════════

def test_eoi_prima_della_prima_scansione_rifiutato():
    """SOI EOI + APP1 + un JPEG vero: il nostro conto si fermava all'EOI, Pillow andava avanti."""
    j = _jpeg()
    assert _rifiutata(b"\xff\xd8\xff\xd9" + b"".join(_app(0xE1, s) for s in _segmenti_app1_bomba(3)) + j[2:]) \
        == "non_supportata"
    assert _rifiutata(j[:2] + _app(0xFE, b"x") + b"\xff\xd9" + j[2:]) == "non_supportata"


@pytest.mark.parametrize("marcatore", [0xC8] + list(range(0xF0, 0xFE)))
def test_jpg_e_jpgn_rifiutati(marcatore):
    """FFC8 (JPG) e FFF0-FFFD (JPGn) con una lunghezza che copre un APP1: per Pillow non hanno lunghezza."""
    j = _jpeg()
    seg = _app(0xE1, _segmenti_app1_bomba(1, pezzo=65_500)[0])
    assert _rifiutata(j[:2] + bytes([0xFF, marcatore]) + struct.pack(">H", len(seg) + 2) + seg + j[2:]) \
        == "non_supportata"


@pytest.mark.parametrize("marcatore", [0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCC, 0xCD, 0xCE, 0xCF, 0xDC, 0xDE,
                                       0xDF, 0x01, 0x02, 0xD8])
def test_marcatori_non_tenuti_rifiutati(marcatore):
    """SOF lossless/gerarchici/aritmetici, DAC, DNL, DHP, EXP, TEM, riservati, un secondo SOI."""
    j = _jpeg()
    assert _rifiutata(j[:2] + bytes([0xFF, marcatore]) + b"\x00\x04\x00\x00" + j[2:]) == "non_supportata"


def test_dopo_l_eoi_niente_arriva_a_pillow():
    """Il verificatore metteva 100 APP1 dopo l'EOI di un JPEG vero: ora si scartano (e così le altre immagini di un
    MPO), il buffer finisce all'EOI."""
    j = _jpeg()
    dati = j + b"".join(_app(0xE1, s) for s in _segmenti_app1_bomba(20))
    r = PF.ricostruisci(dati)
    assert r.dati.endswith(b"\xff\xd9") and len(r.dati) <= len(j) and b"Exif" not in r.dati


def test_jpeg_tiene_solo_i_marcatori_dell_immagine():
    """APP0, APP1 (EXIF con miniatura JPEG dentro: SOI/EOI da non vedere), APP2 ICC e MPF, APP13, COM, XMP, un APP
    fra SOF e SOS: nel buffer ricostruito restano solo SOI DQT SOF DHT (DRI) SOS EOI."""
    miniatura = _jpeg((16, 12))
    exif = b"Exif\0\0" + _tiff([], orient=6) + miniatura
    j = _salva(Image.new("RGB", (300, 200), (10, 200, 10)), "JPEG", icc_profile=b"\0" * 3000,
               exif=exif)
    i_sos = j.index(b"\xff\xda", j.index(b"ICC_PROFILE"))           # la SOS vera, non quella della miniatura
    dati = (j[:2] + _app(0xFE, b"commento") + _app(0xED, b"Photoshop 3.0\0" + b"8BIM" * 100)
            + _app(0xE2, b"MPF\0" + _tiff([], orient=1)) + _app(0xE1, b"http://ns.adobe.com/xap/1.0/\0<x/>")
            + j[2:i_sos] + _app(0xEB, b"in mezzo") + j[i_sos:] + b"coda")
    r = PF.ricostruisci(dati)
    assert r.orientamento == 6
    assert set(_marcatori_jpeg(r.dati)) <= {0xDB, 0xC0, 0xC1, 0xC2, 0xC4, 0xDD, 0xDA, 0xD9}
    assert _apri(r.dati).tobytes() == _apri(j).tobytes()


def test_orientamento_solo_dal_primo_app1_exif():
    j = _jpeg()
    dati = j[:2] + _app(0xE1, b"http://ns.adobe.com/xap/1.0/\0") + _app(0xE1, b"Exif\0\0" + _tiff([], orient=8)) \
        + _app(0xE1, b"Exif\0\0" + _tiff([], orient=3)) + j[2:]
    assert PF.ricostruisci(dati).orientamento == 8
    # tetti della lettura: > 256 voci o blocco > 64 KiB (in un PNG/WebP, dove la lunghezza non ha il limite dell'APP1)
    assert _rifiutata(j[:2] + _app(0xE1, b"Exif\0\0" + _tiff([(0x2000 + i, 3, 1, 0) for i in range(257)])) + j[2:]) \
        == "non_supportata"


def test_jpeg_troncato_o_rotto_fermato_prima_di_pillow():
    j = _jpeg()
    assert _rifiutata(j[:len(j) // 2]) == "non_immagine"                          # niente EOI
    assert _rifiutata(j[:2] + b"\xff\xe1\xff\xff" + b"\0" * 10) == "non_immagine"  # segmento oltre la fine
    assert _rifiutata(j[:2] + b"\xff\xe1\x00\x01" + j[2:]) == "non_immagine"       # lunghezza < 2
    i_sof = j.index(b"\xff\xc0")
    n = struct.unpack(">H", j[i_sof + 2:i_sof + 4])[0]
    assert _rifiutata(j[:i_sof] + j[i_sof + 2 + n:]) == "non_immagine"            # SOS senza SOF
    sof = j[i_sof:i_sof + 2 + n]
    assert _rifiutata(j[:i_sof] + sof + sof + j[i_sof + 2 + n:]) == "non_supportata"   # due SOF


def test_scansioni_sequenziali_al_piu_una_per_componente_progressive_al_tetto():
    j = _jpeg()
    i = j.index(b"\xff\xda")
    n = struct.unpack(">H", j[i + 2:i + 4])[0]
    scan = j[i:i + 2 + n] + b"\x00" * 8
    assert _rifiutata(j[:i] + scan * 4 + j[i:]) == "non_supportata"               # baseline 3 componenti: 5 SOS
    PF.controlla_byte(j[:i] + scan * 2 + j[i:])                                   # 3 SOS: ammesso dal formato
    p = _salva(Image.new("RGB", (64, 48), (1, 2, 3)), "JPEG", progressive=True)
    PF.controlla_byte(p)


def test_adobe_rifatto_con_la_sola_trasformazione():
    """Un JPEG CMYK (Pillow scrive l'APP14 Adobe): i colori restano giusti, il segmento è il nostro, lungo 14 byte."""
    cmyk = _salva(Image.new("CMYK", (40, 30), (10, 200, 30, 5)), "JPEG")
    r = PF.ricostruisci(cmyk + b"\xff\xee" + b"\0" * 20)
    assert r.dati[2:17] == b"\xff\xee\x00\x0eAdobe\x00\x64\x00\x00\x00\x00" and r.dati[18:20] == b"\xff\xdb"
    assert _apri(r.dati).tobytes() == _apri(cmyk).tobytes()


# ═══════════════════════════════ PNG ═══════════════════════════════

def _png(img=None):
    return _salva(img or Image.new("RGB", (64, 48), (200, 30, 30)), "PNG")


def _png_con(*chunk, dopo=False, base=None):
    p = base or _png()
    i = p.rfind(b"IEND") - 4 if dopo else 33
    return p[:i] + b"".join(chunk) + p[i:]


def test_png_tiene_solo_ihdr_plte_trns_idat_iend():
    img = Image.new("P", (50, 40), 3)
    img.putpalette([i % 256 for i in range(768)])
    base = _salva(img, "PNG", transparency=3)
    dati = _png_con(_ck(b"iCCP", b"p\0\0" + zlib.compress(b"\0" * 1000)), _ck(b"tEXt", b"k\0v"),
                    _ck(b"zTXt", b"k\0\0" + zlib.compress(b"v")), _ck(b"eXIf", _tiff([], orient=6)),
                    _ck(b"gAMA", b"\0\0\0\1"), _ck(b"prVt", b"x" * 100), base=base)
    dati = _png_con(_ck(b"iTXt", b"XML:com.adobe.xmp\0\0\0\0\0<x/>"), dopo=True, base=dati)
    r = PF.ricostruisci(dati)
    assert set(_chunk_png(r.dati)) == {b"IHDR", b"PLTE", b"tRNS", b"IDAT", b"IEND"} and r.orientamento == 6
    a, b = _apri(r.dati), _apri(base)
    assert a.tobytes() == b.tobytes() and a.info.get("transparency") == 3 and set(a.info) <= {"transparency"}


def test_png_lunghezza_controllata_prima_di_ogni_copia():
    """P2-1: la lunghezza del chunk si controlla prima: un chunk che dichiara più byte di quelli che ci sono è un PNG
    rotto (400 «non_immagine») e nessun contenuto si copia; un chunk enorme ma intero si salta senza copiarlo."""
    p = _png()
    assert _rifiutata(p[:33] + struct.pack(">I", 0x7FFFFFF0) + b"tEXt" + b"k\0v" + p[33:]) == "non_immagine"
    assert _rifiutata(p[:33] + struct.pack(">I", 0x80000000) + b"IDAT" + p[33:]) == "non_immagine"
    assert _rifiutata(p[:20]) == "non_immagine"                                           # IHDR troncato
    # IDAT troncato a metà (file tagliato): fermato dalla ricostruzione, prima del limite, non da Pillow dopo
    grande = _png(Image.frombytes("RGB", (200, 200), os.urandom(200 * 200 * 3)))
    i = grande.index(b"IDAT")
    assert _rifiutata(grande[:i + 4 + 1000]) == "non_immagine"


def test_png_idat_non_contigui_e_ihdr_non_primo():
    p = _png()
    i = p.index(b"IDAT") - 4
    n = struct.unpack(">I", p[i:i + 4])[0]
    idat = p[i:i + 12 + n]
    assert _rifiutata(p[:i + 12 + n] + _ck(b"tEXt", b"k\0v") + idat + p[i + 12 + n:]) == "non_supportata"
    assert _rifiutata(p[:8] + _ck(b"tEXt", b"k\0v") + p[8:]) == "non_immagine"
    assert _rifiutata(p[:i] + p[i + 12 + n:]) == "non_immagine"                           # nessun IDAT


def test_apng_diventa_l_immagine_predefinita():
    a = Image.new("RGB", (40, 30), (200, 0, 0))
    b = Image.new("RGB", (40, 30), (0, 0, 200))
    apng = _salva(a, "PNG", save_all=True, append_images=[b])
    r = PF.ricostruisci(apng)
    assert set(_chunk_png(r.dati)) <= {b"IHDR", b"IDAT", b"IEND"}
    im = _apri(r.dati)
    assert not getattr(im, "is_animated", False) and im.convert("RGB").getpixel((1, 1)) == (200, 0, 0)


# ═══════════════════════════════ WebP ═══════════════════════════════

def test_webp_tiene_solo_il_flusso():
    ex = Image.Exif()
    ex[0x0112] = 8
    im = Image.new("RGB", (64, 48), (200, 30, 30))
    w = _salva(im, "WEBP", exif=ex.tobytes(), icc_profile=b"\0" * 500, xmp=b"<x/>")
    r = PF.ricostruisci(w)
    assert _chunk_webp(r.dati) == [b"VP8 "] and r.orientamento == 8
    assert _apri(r.dati).tobytes() == _apri(w).tobytes() and not set(_apri(r.dati).info) & {"exif", "icc_profile",
                                                                                          "xmp"}
    wl = _salva(im, "WEBP", lossless=True, exif=ex.tobytes())
    assert _chunk_webp(PF.ricostruisci(wl).dati) == [b"VP8L"]


def test_webp_con_trasparenza_tiene_vp8x_e_alph():
    im = Image.new("RGBA", (64, 48), (200, 30, 30, 90))
    im.paste((0, 0, 200, 255), (0, 0, 20, 20))
    w = _salva(im, "WEBP", quality=90, exif=Image.Exif().tobytes(), icc_profile=b"\0" * 100)
    r = PF.ricostruisci(w)
    assert _chunk_webp(r.dati) == [b"VP8X", b"ALPH", b"VP8 "] and r.dati[20] == 0x10
    assert _apri(r.dati).tobytes() == _apri(w).tobytes()


def test_webp_animato_rifiutato():
    a, b = Image.new("RGB", (20, 20), (1, 2, 3)), Image.new("RGB", (20, 20), (200, 2, 3))
    assert _rifiutata(_salva(a, "WEBP", save_all=True, append_images=[b])) == "non_supportata"
    w = _salva(a, "WEBP")
    doppio = w[12:] + w[12:]                                                    # due flussi VP8
    assert _rifiutata(b"RIFF" + struct.pack("<I", 4 + len(doppio)) + b"WEBP" + doppio) == "non_supportata"


def test_webp_troncato():
    w = _salva(Image.new("RGB", (20, 20), (1, 2, 3)), "WEBP")
    assert _rifiutata(w[:-10]) == "non_immagine"                                # RIFF più lungo dei byte
    solo_exif = _riff(b"EXIF", _tiff([], orient=1))
    assert _rifiutata(b"RIFF" + struct.pack("<I", 4 + len(solo_exif)) + b"WEBP" + solo_exif) == "non_immagine"


# ═══════════════════════════════ GIF ═══════════════════════════════

def test_gif_tiene_il_primo_fotogramma_e_la_trasparenza():
    a = Image.new("P", (30, 20), 1)
    a.putpalette([0, 0, 0, 255, 0, 0, 0, 0, 255] + [0] * 759)
    b = a.copy()
    b.paste(2, (0, 0, 30, 20))
    g = _salva(a, "GIF", save_all=True, append_images=[b], transparency=1, comment=b"commento" * 30, loop=0)
    r = PF.ricostruisci(g)
    assert b"commento" not in r.dati and b"NETSCAPE" not in r.dati and r.dati.endswith(b"\x3b")
    im = _apri(r.dati)
    assert getattr(im, "n_frames", 1) == 1 and im.info.get("transparency") == _apri(g).info["transparency"]
    assert im.tobytes() == _apri(g).tobytes()


def test_gif_sottoblocchi_dei_dati_al_tetto():
    g = _salva(Image.new("P", (4, 4), 1), "GIF")
    i = g.index(b"\x2c")
    testa = g[:i + 10] + b"\x02"
    dati = testa + b"\x01\x00" * 131_072 + b"\x00\x3b"                         # 131 073 sottoblocchi col terminatore
    assert _rifiutata(dati) == "non_supportata"
    assert _rifiutata(g[:i + 10]) == "non_immagine"                              # troncato nel fotogramma
    assert _rifiutata(g[:i]) == "non_immagine"                                   # nessun fotogramma


# ═══════════════════════════════ Pillow apre solo il buffer ricostruito ═══════════════════════════════

@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP", "GIF"])
def test_pillow_vede_solo_il_buffer_ricostruito(fmt, monkeypatch):
    im = Image.new("RGB", (2000, 1000), (200, 30, 30))
    dati = _salva(im if fmt != "GIF" else im.convert("P"), fmt)
    atteso = PF.ricostruisci(dati).dati
    visti, vero = [], Image.open

    def spia(fp, *a, **k):
        visti.append(fp.getvalue())
        return vero(fp, *a, **k)
    monkeypatch.setattr(PF.Image, "open", spia)
    PF.prepara_foto(dati)
    PF._prepara(dati)                                   # anche _prepara da sola ricostruisce
    assert visti and all(v == atteso for v in visti)


# ═══════════════════════════════ foto vere di telefono ═══════════════════════════════

def _scena(dim):
    """Angolo rosso in alto a sinistra e verde in alto a destra nella scena VERA (dritta)."""
    im = Image.new("RGB", dim, (120, 120, 120))
    w, h = dim
    im.paste((230, 20, 20), (0, 0, w // 10, h // 10))
    im.paste((20, 230, 20), (w - w // 10, 0, w, h // 10))
    return im


_INVERSA = {1: None, 3: Image.Transpose.ROTATE_180, 6: Image.Transpose.ROTATE_90, 8: Image.Transpose.ROTATE_270}


def _exif_telefono(orient, e="<"):
    """EXIF «da iPhone»: orientamento, marca e modello, puntatori a ExifIFD e GPS, MakerNote da 30 KB dopo l'IFD."""
    voci = [(0x010F, 2, 4, 0x00707041 if e == "<" else 0x41707000), (0x8769, 4, 1, 200), (0x8825, 4, 1, 300),
            (0x927C, 7, 30_000, 400)]
    return b"Exif\0\0" + _tiff(voci, 31_000, e=e, orient=orient)


def _angoli(b):
    im = _apri(b).convert("RGB")
    w, h = im.size

    def c(p):
        r, g, _ = im.getpixel(p)
        return "R" if r > 180 and g < 90 else "G" if g > 180 and r < 90 else "."
    return "".join(c(p) for p in ((5, 5), (w - 6, 5), (5, h - 6), (w - 6, h - 6)))


def _nessun_metadato(b):
    return not any(f in b for f in (b"Exif\0\0", b"eXIf", b"EXIF", b"iCCP", b"ICCP", b"MPF\0", b"iTXt", b"http://ns"))


@pytest.mark.parametrize("orient, e", [(1, "<"), (3, "<"), (6, "<"), (8, "<"), (3, ">"), (6, ">")])
def test_foto_12_mpx_dritte_e_senza_metadati(orient, e):
    scena = _scena((4032, 3024))
    salvata = scena.transpose(_INVERSA[orient]) if _INVERSA[orient] else scena
    dati = _salva(salvata, "JPEG", quality=80, exif=_exif_telefono(orient, e), icc_profile=b"\0" * 560)
    out, mt = PF.prepara_foto(dati)
    assert mt == "image/jpeg" and _angoli(out) == "RG.." and _nessun_metadato(out)
    assert max(_apri(out).size) == PF.LATO_LUNGO_MAX


def test_mpo_del_telefono_prima_immagine_dritta():
    scena = _scena((1600, 1200))
    salvata = scena.transpose(Image.Transpose.ROTATE_90)
    dati = _salva(salvata, "MPO", save_all=True, append_images=[salvata], exif=_exif_telefono(6))
    assert _apri(dati).format == "MPO"
    out, mt = PF.prepara_foto(dati)
    assert _angoli(out) == "RG.." and _nessun_metadato(out) and _apri(out).format == "JPEG"


def test_schermate_e_webp_passano_dritte_senza_metadati():
    scena = _scena((1170, 2532))
    iphone = _png_con(_ck(b"iCCP", b"Display P3\0\0" + zlib.compress(b"\0" * 500)),
                      _ck(b"eXIf", _tiff([], orient=1, e=">")),
                      _ck(b"iTXt", b"XML:com.adobe.xmp\0\0\0\0\0<x:xmpmeta/>"), base=_salva(scena, "PNG"))
    android = _salva(_scena((1080, 2400)).convert("RGBA"), "PNG")
    ex = Image.Exif()
    ex[0x0112] = 8
    webp_or8 = _salva(_scena((1200, 900)).transpose(Image.Transpose.ROTATE_270), "WEBP", exif=ex.tobytes(),
                      icc_profile=b"\0" * 400)
    whatsapp = _salva(_scena((1600, 1200)), "WEBP", quality=75)
    piccola = _salva(_scena((800, 600)), "WEBP", quality=80, exif=Image.Exif().tobytes())
    for dati in (iphone, android, webp_or8, whatsapp, piccola):
        out, mt = PF.prepara_foto(dati)
        assert _angoli(out) == "RG..", mt
        assert _nessun_metadato(out), mt
    out, mt = PF.prepara_foto(piccola)
    assert mt == "image/webp" and out == PF.ricostruisci(piccola).dati      # passa senza ricomprimere


# ═══════════════════════════════ memoria in un processo figlio ═══════════════════════════════

_SONDA = r"""
import sys
sys.path.insert(0, sys.argv[1])
import preparazione_foto as P
dati = open(sys.argv[2], "rb").read()
fai = {"controlla": P.controlla_byte, "tutto": P.prepara_foto, "solo_prepara": P._prepara}[sys.argv[3]]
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


def _app1_dopo_eoi(n):
    return b"\xff\xd8\xff\xd9" + b"".join(_app(0xE1, s) for s in _segmenti_app1_bomba(n)) + _jpeg()[2:]


def _avvolti(marcatore, n):
    j = _jpeg()
    return j[:2] + b"".join(bytes([0xFF, marcatore]) + struct.pack(">H", len(s) + 6) + _app(0xE1, s)
                            for s in _segmenti_app1_bomba(n, pezzo=65_500)) + j[2:]


def _profilo_grezzo(blocco):
    esa = blocco.hex()
    return b"\nexif\n" + str(len(blocco)).rjust(8).encode() + b"\n" + \
        b"\n".join(esa[i:i + 72].encode() for i in range(0, len(esa), 72)) + b"\n"


_VENTI_MB = 20 << 20

# (nome, generatore, esito): i file del verificatore ver879e e dei giri prima, rifatti qui. Su dffda9e: +1,3 GB
# (100 APP1 dopo l'EOI, FFC8, FFF0), +1,5 GB / MemoryError (380 APP1), +342 MB (MPF), +100 MB in controlla (Raw
# profile iTXt da 20 MB).
_OSTILI = [
    ("jpeg_eoi_poi_100_app1", lambda: _app1_dopo_eoi(100), "non_supportata"),
    ("jpeg_eoi_poi_380_app1_25mb", lambda: _app1_dopo_eoi(380), "non_supportata"),
    ("jpeg_ffc8_100_app1", lambda: _avvolti(0xC8, 100), "non_supportata"),
    ("jpeg_fff0_100_app1", lambda: _avvolti(0xF0, 100), "non_supportata"),
    ("jpeg_fffd_100_app1", lambda: _avvolti(0xFD, 100), "non_supportata"),
    ("jpeg_eoi_poi_mpf_5400", lambda: b"\xff\xd8\xff\xd9" + _app(0xE2, b"MPF\0" + _bomba_voci(5400, 65_000))
     + _jpeg()[2:], "non_supportata"),
    ("jpeg_eoi_poi_380_app13", lambda: b"\xff\xd8\xff\xd9" + _app(0xED, b"Photoshop 3.0\0" + b"8BIM\x04\x04\0\0\0\0"
                                                                   + b"\0" * 65_000) * 380 + _jpeg()[2:],
     "non_supportata"),
    ("jpeg_vero_poi_380_app1", lambda: _jpeg() + b"".join(_app(0xE1, s) for s in _segmenti_app1_bomba(380)), "ok"),
    ("jpeg_380_app1_prima_del_sof", lambda: _jpeg()[:2] + b"".join(_app(0xE1, s) for s in _segmenti_app1_bomba(380))
     + _jpeg()[2:], "ok"),
    ("png_itxt_raw_profile_20mb",
     lambda: _png_con(_ck(b"iTXt", b"Raw profile type exif\0\0\0\0\0" + _profilo_grezzo(b"\0" * (_VENTI_MB // 2 - 64)))),
     "ok"),
    ("png_text_exif_20mb", lambda: _png_con(_ck(b"tEXt", b"exif\0" + _bomba_voci(30, _VENTI_MB))), "ok"),
    ("png_ztxt_bomba_1gb", lambda: _png_con(_ck(b"zTXt", b"k\0\0" + zlib.compress(b"\0" * (1 << 30), 9))), "ok"),
    ("png_exif_20mb", lambda: _png_con(_ck(b"eXIf", _bomba_voci(30, _VENTI_MB))), "non_supportata"),
    ("webp_iccp_xmp_20mb", lambda: _webp_grande(), "ok"),
    ("webp_exif_20mb", lambda: _webp_exif(_bomba_voci(30, _VENTI_MB)), "non_supportata"),
]


def _webp_exif(blocco):
    w = _salva(Image.new("RGB", (64, 48), (200, 30, 30)), "WEBP")
    corpo = w[12:] + _riff(b"EXIF", blocco)
    return b"RIFF" + struct.pack("<I", 4 + len(corpo)) + b"WEBP" + corpo


def _webp_grande():
    w = _salva(Image.new("RGB", (64, 48), (200, 30, 30)), "WEBP")
    corpo = w[12:] + _riff(b"ICCP", b"\0" * (10 << 20)) + _riff(b"XMP ", b"<" * (9 << 20))
    return b"RIFF" + struct.pack("<I", 4 + len(corpo)) + b"WEBP" + corpo


@pytest.mark.parametrize("nome, genera, atteso", _OSTILI, ids=[o[0] for o in _OSTILI])
def test_ostili_con_poca_memoria(nome, genera, atteso, tmp_path):
    """controlla_byte da sola (fuori dal semaforo: P2-1) e la preparazione intera: picco < 20 MB e < 60 MB."""
    dati = genera()
    assert len(dati) <= PF.MAX_BYTE_CARICATI
    esito, mb = _memoria(dati, tmp_path, "controlla")
    assert (esito, mb < 20) == (atteso, True), (nome, esito, mb)
    esito, mb = _memoria(dati, tmp_path, "tutto")
    assert (esito, mb < 60) == (atteso, True), (nome, esito, mb)


@pytest.mark.parametrize("nome, genera, atteso", [o for o in _OSTILI if o[2] == "ok"],
                         ids=[o[0] for o in _OSTILI if o[2] == "ok"])
def test_prepara_da_sola_ricostruisce(nome, genera, atteso, tmp_path):
    esito, mb = _memoria(genera(), tmp_path, "solo_prepara")
    assert (esito, mb < 60) == ("ok", True), (nome, esito, mb)
