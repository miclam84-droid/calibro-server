"""Seguito della PR #879 (unita, 1e28cba): i tre P2 della verifica indipendente di chiusura (ver879f).

P2-1 Mutanti sopravvissuti sul parser di ricostruzione (10 su 18): il codice era giusto, mancava il test che lo tiene
     fermo. Un test per ciascuno: tetto del tRNS (V3) e del PLTE (V2), flag di trasparenza del GCE (V5) e GCE letto
     solo nel primo sottoblocco (V6), APP14 limitato a 0-2 (V4), lunghezza del SOF legata alle componenti (V10),
     ALPH dopo il flusso ignorato (V7), VP8X solo primo (V8), orientamento EXIF solo SHORT × 1 (V11) e 1-8 (V17).
P2-2 _prepara: `return _ricomprimi(img, scadenza)` stava fuori da ogni try. Un'eccezione lì (convert/paste/save)
     diventava un 500 con la foto consumata e NON rimborsata. Ora è ErroreInternoFoto (errore NOSTRO, non
     dell'utente) e /v1/vision risponde 503 onesto col codice di riferimento, foto rimborsata, avviso al titolare.
P2-3 Costi dentro i limiti, dichiarati nei commenti (nessun test: nessun comportamento cambiato).

Tutti i file sono generati qui (nessun file del verificatore nel repository); nessuna rete, AI simulata."""
import io
import json
import struct
import zlib

import pytest
from PIL import Image

import ai_gateway as GW
import preparazione_foto as PF

from test_chat_mai_vuote import VERA, _call  # noqa: F401
from test_revisione_interna_877_giro2 import api_client, avvisi  # noqa: F401
from test_revisione_interna_879 import _ConnPiano, _claude_pieno, manda_con_db, registri  # noqa: F401

LINGUE = ["it", "en", "es"]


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


def _webp(*chunk):
    corpo = b"".join(chunk)
    return b"RIFF" + struct.pack("<I", 4 + len(corpo)) + b"WEBP" + corpo


def _chunk_webp(b):
    """[(tipo, contenuto)] dei chunk di primo livello di un WebP."""
    out, pos = [], 12
    while pos < len(b):
        t, n = b[pos:pos + 4], struct.unpack("<I", b[pos + 4:pos + 8])[0]
        out.append((t, b[pos + 8:pos + 8 + n]))
        pos += 8 + n + (n & 1)
    return out


def _app(marcatore, contenuto):
    return bytes([0xFF, marcatore]) + struct.pack(">H", len(contenuto) + 2) + contenuto


def _rifiutata(dati):
    """Il codice di FotoNonValida dai controlli SENZA decodifica (controlla_byte: prima del limite e di Pillow)."""
    with pytest.raises(PF.FotoNonValida) as e:
        PF.controlla_byte(dati)
    return e.value.codice


def _png_p(larg, alt, colori, trns=None, plte=None):
    """PNG a tavolozza scritto a mano (CRC giusti): `colori` voci nel PLTE (o `plte` grezzo), tRNS facoltativo."""
    righe = b"".join(b"\x00" + bytes([i % max(1, colori) for i in range(larg)]) for _ in range(alt))
    return (b"\x89PNG\r\n\x1a\n" + _ck(b"IHDR", struct.pack(">IIBBBBB", larg, alt, 8, 3, 0, 0, 0))
            + _ck(b"PLTE", plte if plte is not None else bytes(i % 256 for i in range(3 * colori)))
            + (_ck(b"tRNS", trns) if trns is not None else b"") + _ck(b"IDAT", zlib.compress(righe))
            + _ck(b"IEND"))


def _tiff_orientamento(tipo, quanti, valore, e="<"):
    """Blocco EXIF con un solo tag 0x0112 di `tipo` e `quanti` (il valore nei primi byte del campo)."""
    campo = struct.pack(e + "H", valore) + b"\0\0" if tipo == 3 else struct.pack(e + "I", valore)
    return ((b"II*\0" if e == "<" else b"MM\0*") + struct.pack(e + "IH", 8, 1)
            + struct.pack(e + "HHI", 0x0112, tipo, quanti) + campo + b"\0\0\0\0")


def _jpeg_con_exif(blocco):
    j = _salva(Image.new("RGB", (64, 48), (200, 30, 30)), "JPEG")
    return j[:2] + _app(0xE1, b"Exif\0\0" + blocco) + j[2:]


# ═══════════════════════════════ P2-1: PNG (V2, V3) ═══════════════════════════════

def test_trns_al_piu_256_byte_prima_di_pillow():
    """V3: un tRNS di 257 byte (più voci di una tavolozza) è un PNG rotto: 400 «non_immagine» dalla ricostruzione,
    prima del limite e di Pillow. 256 byte passano e il tRNS si tiene."""
    ok = _png_p(40, 30, 4, trns=b"\x80" * 256)
    r = PF.ricostruisci(ok)
    assert b"tRNS" in r.dati and _apri(r.dati).info.get("transparency") is not None
    assert _rifiutata(_png_p(40, 30, 4, trns=b"\x80" * 257)) == "non_immagine"


def test_trns_da_24_mb_400_pulito_senza_conteggio(manda_con_db, monkeypatch, avvisi, registri):
    """V3 (sonda del verificatore, f/v3_trns_24MB.png): PNG P largo 2000 px (va ricompresso) con tRNS da 24 MB.
    Col tetto: 400 «non_immagine» PRIMA del limite (la foto non si conta), nessun avviso, nessun registro, nessuna
    chiamata. Senza il tetto arrivava a Pillow e _ricomprimi sollevava ValueError «palette index out of range»: 500
    con la foto consumata (dal P2-2: 503 rimborsato con avviso, comunque mai questo 400 pulito)."""
    import routes.api as API
    eventi = []
    monkeypatch.setattr(API, "consuma_foto_del_giorno", lambda cur, uid: eventi.append("conta") or (True, "FIN"))
    monkeypatch.setattr(API, "rimborsa_foto_del_giorno", lambda uid, fin: eventi.append("rimborso") or True)
    ch = _claude_pieno(monkeypatch, [_call(VERA)])
    dati = _png_p(2000, 4, 4, trns=b"\x80" * 24_000_000)
    assert len(dati) < PF.MAX_BYTE_CARICATI
    st, d = manda_con_db(dati)
    assert st == 400 and d["codice"] == "foto_non_immagine" and d["foto_rimborsata"] is False
    assert eventi == [] and ch == [] and avvisi == [] and registri == []


def test_plte_al_piu_768_byte_e_multiplo_di_3():
    """V2: PLTE oltre 256 colori, non multiplo di 3 o da 24 MB → «non_immagine» dalla ricostruzione (prima: 24 MB
    arrivavano a Pillow, +93 MB, poi 400). 256 colori esatti passano."""
    r = PF.ricostruisci(_png_p(40, 30, 256))
    assert b"PLTE" in r.dati and len(_apri(r.dati).getpalette()) == 768
    assert _rifiutata(_png_p(40, 30, 4, plte=bytes(769))) == "non_immagine"
    assert _rifiutata(_png_p(40, 30, 4, plte=bytes(771))) == "non_immagine"            # 257 colori
    assert _rifiutata(_png_p(40, 30, 4, plte=bytes(13))) == "non_immagine"             # non multiplo di 3
    assert _rifiutata(_png_p(40, 30, 4, plte=bytes(24_000_000))) == "non_immagine"


# ═══════════════════════════════ P2-1: GIF (V5, V6) ═══════════════════════════════

def _gif_senza_trasparenza(larg=40):
    """GIF vero come lo scrive Pillow con una durata: GCE «21 f9 04 00 …» (flag di trasparenza SPENTO, indice 0)."""
    im = Image.new("P", (larg, 30), 0)
    im.putpalette([200, 10, 10, 10, 200, 10] + [0] * 762)
    im.paste(1, (0, 5, larg // 2, 10))
    g = _salva(im, "GIF", duration=100)
    i = g.index(b"\x21\xf9")
    assert g[i:i + 4] == b"\x21\xf9\x04\x00" and g[i + 6] == 0 and "transparency" not in _apri(g).info
    return g


def test_gif_con_gce_senza_flag_non_diventa_trasparente():
    """V5: il GCE senza il flag di trasparenza non rende trasparente l'indice 0 (ogni GIF vero con una durata).
    Col mutante: differenza alfa 7,65 sulla foto, nessun test la vedeva."""
    g = _gif_senza_trasparenza()
    r = PF.ricostruisci(g)
    assert b"\x21\xf9" not in r.dati and "transparency" not in _apri(r.dati).info
    out, mt = PF.prepara_foto(g)                                     # piccola: passa così com'è
    assert mt == "image/gif" and "transparency" not in _apri(out).info
    assert _apri(out).convert("RGBA").tobytes() == _apri(g).convert("RGBA").tobytes()
    out, mt = PF.prepara_foto(_gif_senza_trasparenza(2000))          # grande: ricompressa, nessuna trasparenza
    assert mt == "image/jpeg" and _apri(out).mode == "RGB"


def test_gif_gce_letto_solo_nel_primo_sottoblocco():
    """V6: un secondo sottoblocco da 4 byte nello stesso GCE non è un GCE: la trasparenza viene solo dal primo."""
    g = _gif_senza_trasparenza()
    i = g.index(b"\x21\xf9")
    doppio = b"\x21\xf9\x04\x00\x00\x00\x00" + b"\x04\x01\x00\x00\x00" + b"\x00"
    r = PF.ricostruisci(g[:i] + doppio + g[i + 8:])
    assert b"\x21\xf9" not in r.dati and "transparency" not in _apri(r.dati).info


# ═══════════════════════════════ P2-1: JPEG (V4, V10) ═══════════════════════════════

@pytest.mark.parametrize("byte, atteso", [(0, 0), (1, 1), (2, 2), (3, 2), (255, 2)])
def test_app14_trasformazione_limitata_a_0_2(byte, atteso):
    """V4: del byte di trasformazione dell'APP14 dell'utente arriva al più 2 (0 RGB/CMYK, 1 YCbCr, 2 YCCK), nel
    segmento rifatto da noi di 14 byte."""
    j = _salva(Image.new("RGB", (64, 48), (200, 30, 30)), "JPEG")
    dati = j[:2] + _app(0xEE, b"Adobe\x00\x64\x00\x00\x00\x00" + bytes([byte])) + j[2:]
    r = PF.ricostruisci(dati)
    assert r.dati[2:18] == b"\xff\xee\x00\x0eAdobe\x00\x64\x00\x00\x00\x00" + bytes([atteso])
    assert r.dati[18:20] == b"\xff\xdb" and r.dati.count(b"Adobe") == 1


def _sof(j):
    i = j.index(b"\xff\xc0")
    return i, struct.unpack(">H", j[i + 2:i + 4])[0]


def test_lunghezza_del_sof_legata_alle_componenti():
    """V10: SOF lungo 8 + 3 × componenti, né più né meno: altrimenti «non_immagine» dalla ricostruzione (prima di
    Pillow), anche quando i byte in più o in meno lasciano il segmento intero."""
    j = _salva(Image.new("RGB", (64, 48), (200, 30, 30)), "JPEG")
    i, lun = _sof(j)
    assert lun == 8 + 3 * 3 and PF.ricostruisci(j).dati.count(b"\xff\xc0") == 1
    lungo = j[:i + 2] + struct.pack(">H", lun + 3) + j[i + 4:i + 2 + lun] + b"\x01\x11\x00" + j[i + 2 + lun:]
    assert _rifiutata(lungo) == "non_immagine"
    una = j[:i + 9] + b"\x01" + j[i + 10:]                           # dichiara 1 componente, lunghezza da 3
    assert _rifiutata(una) == "non_immagine"


# ═══════════════════════════════ P2-1: WebP (V7, V8) ═══════════════════════════════

def _webp_alfa():
    im = Image.new("RGBA", (64, 48), (200, 30, 30, 90))
    im.paste((0, 0, 200, 255), (0, 0, 20, 20))
    w = _salva(im, "WEBP", quality=90)
    ch = _chunk_webp(w)
    assert [t for t, _ in ch] == [b"VP8X", b"ALPH", b"VP8 "]
    return dict(ch)


def test_webp_alph_dopo_il_flusso_ignorato():
    """V7: l'ALPH vale solo PRIMA del flusso VP8 (specifica WebP); dopo, non si copia: esce il formato semplice."""
    c = _webp_alfa()
    dopo = _webp(_riff(b"VP8X", c[b"VP8X"]), _riff(b"VP8 ", c[b"VP8 "]), _riff(b"ALPH", c[b"ALPH"]))
    r = PF.ricostruisci(dopo)
    assert [t for t, _ in _chunk_webp(r.dati)] == [b"VP8 "] and _apri(r.dati).mode == "RGB"


def test_webp_vp8x_solo_primo_chunk():
    """V8: un VP8X che non è il primo chunk è un WebP rotto: «non_immagine» dalla ricostruzione."""
    c = _webp_alfa()
    assert _rifiutata(_webp(_riff(b"XMP ", b"<x/>"), _riff(b"VP8X", c[b"VP8X"]), _riff(b"ALPH", c[b"ALPH"]),
                            _riff(b"VP8 ", c[b"VP8 "]))) == "non_immagine"
    assert _rifiutata(_webp(_riff(b"VP8 ", c[b"VP8 "]), _riff(b"VP8X", c[b"VP8X"]))) == "non_immagine"


# ═══════════════════════════════ P2-1: orientamento EXIF (V11, V17) ═══════════════════════════════

@pytest.mark.parametrize("e", ["<", ">"])
def test_orientamento_solo_short_con_un_valore(e):
    """V11: il tag 0x0112 vale solo di tipo SHORT (3) con UN valore; LONG, BYTE o due valori → 1 (foto non girata)."""
    assert PF.ricostruisci(_jpeg_con_exif(_tiff_orientamento(3, 1, 6, e))).orientamento == 6
    assert PF.ricostruisci(_jpeg_con_exif(_tiff_orientamento(4, 1, 6, e))).orientamento == 1
    assert PF.ricostruisci(_jpeg_con_exif(_tiff_orientamento(3, 2, 6, e))).orientamento == 1
    assert PF._orientamento_tiff(_tiff_orientamento(1, 1, 6, e)) == 1


@pytest.mark.parametrize("valore", [0, 9, 255, 65535])
def test_orientamento_fuori_da_1_8_vale_1(valore):
    """V17: un orientamento fuori da 1-8 vale 1; la foto piccola passa così com'è (non si ricomprime)."""
    dati = _jpeg_con_exif(_tiff_orientamento(3, 1, valore))
    r = PF.ricostruisci(dati)
    assert r.orientamento == 1
    assert PF.prepara_foto(dati) == (r.dati, "image/jpeg")


# ═══════════════════════════════ P2-2: eccezione in _ricomprimi ═══════════════════════════════

def _jpeg_da_ricomprimere():
    return _salva(Image.new("RGB", (2000, 1000), (20, 120, 200)), "JPEG")


def _guasta_ricomprimi(monkeypatch, eccezione):
    def guasto(img, scadenza=None):
        raise eccezione
    monkeypatch.setattr(PF, "_ricomprimi", guasto)


@pytest.mark.parametrize("eccezione", [RuntimeError("difetto finto"), MemoryError(), OSError("disco finto"),
                                       ValueError("palette index out of range")],
                         ids=["RuntimeError", "MemoryError", "OSError", "ValueError"])
def test_eccezione_in_ricomprimi_diventa_errore_interno(monkeypatch, eccezione):
    """P2-2: qualsiasi eccezione nella ricompressione è un errore NOSTRO (ErroreInternoFoto, col tipo), mai una
    FotoNonValida (che tacerebbe il difetto) né un'eccezione libera (500); il semaforo torna libero."""
    _guasta_ricomprimi(monkeypatch, eccezione)
    with pytest.raises(PF.ErroreInternoFoto) as e:
        PF.prepara_foto(_jpeg_da_ricomprimere())
    assert not isinstance(e.value, PF.FotoNonValida) and e.value.tipo == type(eccezione).__name__
    assert e.value.__cause__ is eccezione
    monkeypatch.undo()
    for _ in range(PF.PREPARAZIONI_SIMULTANEE + 1):
        assert PF.prepara_foto(_jpeg_da_ricomprimere())[1] == "image/jpeg"


def test_foto_non_valida_dalla_ricompressione_resta_errore_dell_utente(monkeypatch):
    """Le FotoNonValida di _ricomprimi (tempo scaduto, troppo grande anche a 200 px) restano errori dell'utente."""
    _guasta_ricomprimi(monkeypatch, PF.FotoNonValida("troppo_grande"))
    with pytest.raises(PF.FotoNonValida) as e:
        PF.prepara_foto(_jpeg_da_ricomprimere())
    assert e.value.codice == "troppo_grande" and type(e.value) is PF.FotoNonValida


def test_trns_fuori_tavolozza_oltre_il_parser_errore_interno():
    """P2-2 con un'eccezione VERA (quella del mutante V3): un buffer con tRNS di 257 byte dato a _prepara senza il
    parser. Pillow lo apre, _ricomprimi solleva ValueError «palette index out of range»: ErroreInternoFoto."""
    dati = _png_p(2000, 4, 4, trns=b"\x80" * 257)
    with pytest.raises(PF.ErroreInternoFoto) as e:
        PF._prepara(dati, PF.Ricostruita(dati, "PNG", 1))
    assert e.value.tipo == "ValueError"


@pytest.mark.parametrize("lang", LINGUE)
def test_vision_errore_interno_della_preparazione_503_rimborsato_con_avviso(manda_con_db, monkeypatch, avvisi,
                                                                             registri, capsys, lang):
    """P2-2 sull'endpoint: la foto era già contata; l'eccezione in _ricomprimi dà 503 onesto col codice di
    riferimento (quello dell'avviso al titolare), foto rimborsata, tipo nel log, mai il testo dell'eccezione, nessuna
    chiamata all'AI. Prima: eccezione libera (500) e foto consumata."""
    import routes.api as API
    eventi = []
    monkeypatch.setattr(API, "consuma_foto_del_giorno", lambda cur, uid: eventi.append("conta") or (True, "FIN"))
    monkeypatch.setattr(API, "rimborsa_foto_del_giorno", lambda uid, fin: eventi.append(("rimborso", uid, fin)) or True)
    ch = _claude_pieno(monkeypatch, [_call(VERA)])
    _guasta_ricomprimi(monkeypatch, RuntimeError("difetto finto"))
    st, d = manda_con_db(_jpeg_da_ricomprimere(), lang=lang)
    out = capsys.readouterr()
    assert st == 503 and d["codice"] == "foto_errore_interno" and d["foto_rimborsata"] is True
    assert eventi == ["conta", ("rimborso", 7, "FIN")] and ch == []
    assert avvisi == [GW.AVVISO_FOTO_ERRORE_INTERNO] and d["rif"] and d["rif"] in d["errore"] and registri
    assert d["errore"].startswith(API._FOTO_ERRORE_INTERNO[lang])
    assert d["errore"].endswith(API._FOTO_NON_CONTEGGIATA[lang])
    assert "RuntimeError" in out.out + out.err and "difetto finto" not in json.dumps(d)


def test_vision_errore_interno_rimborso_fallito_non_dice_non_conteggiata(manda_con_db, monkeypatch, avvisi):
    """Rimborso non riuscito: nessuna frase «non è stata conteggiata» (come gli altri percorsi)."""
    import routes.api as API
    monkeypatch.setattr(API, "consuma_foto_del_giorno", lambda cur, uid: (True, "FIN"))
    monkeypatch.setattr(API, "rimborsa_foto_del_giorno", lambda uid, fin: False)
    _claude_pieno(monkeypatch, [_call(VERA)])
    _guasta_ricomprimi(monkeypatch, RuntimeError("difetto finto"))
    st, d = manda_con_db(_jpeg_da_ricomprimere())
    assert st == 503 and d["foto_rimborsata"] is False and API._FOTO_NON_CONTEGGIATA["it"] not in d["errore"]
    assert avvisi == [GW.AVVISO_FOTO_ERRORE_INTERNO]


def test_messaggi_errore_interno_nelle_tre_lingue():
    import routes.api as API
    assert set(API._FOTO_ERRORE_INTERNO) == set(LINGUE) and len(set(API._FOTO_ERRORE_INTERNO.values())) == 3
