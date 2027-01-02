"""Revisione interna della PR #879 (chat-seguito-877), SECONDO giro di correzione (verifica di chiusura su 3a8037a).

P1 (classe «risorse illimitate da un input dell'utente»): dimensioni lette dall'INTESTAZIONE prima di decodificare
    (tetto in pixel), JPEG decodificato già ridotto (draft), riduzione prima della rotazione EXIF, al massimo
    PREPARAZIONI_SIMULTANEE decodifiche per processo, corpo e file limitati PRIMA di leggerli (foto, audio, logo,
    riconosci-ingredienti, chat multimodale, foto-analisi), limite giornaliero consumato PRIMA della decodifica.
    Memoria misurata con l'RSS di un processo figlio (le immagini di Pillow non passano da tracemalloc).
P2: mutanti sopravvissuti V1 V2 V3 V6 del verificatore; JPEG troncato piccolo; «1 ore»; latte per il caffè per
    decine di minuti; lingua di riconosci-ingredienti; foto-analisi 400; rimborso del limite senza analisi.

Immagini VERE generate in memoria (o intestazioni vere con dimensioni enormi: Pillow legge solo quelle). AI SIMULATA,
nessuna rete."""
import io
import os
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import zlib

import pytest
from PIL import Image

import ai
import ai_gateway as GW
import preparazione_foto as PF

from test_chat_mai_vuote import VERA, _call  # noqa: F401
from haccp_t1_ambiente import pg_haccp  # noqa: F401
from test_revisione_interna_877_giro2 import api_client, avvisi, gpt  # noqa: F401
from test_revisione_interna_879 import (HEIC_FINTO, _ConnPiano, _claude_pieno, _img, manda,  # noqa: F401
                                        manda_con_db, registri)

RADICE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
H, S = GW._MODEL_HAIKU, GW._MODEL_SONNET
LINGUE = ["it", "en", "es"]
RETE = urllib.error.URLError("rete finta giù")


# ═══════════════════════════════ immagini ═══════════════════════════════

def _salva(img, fmt, **k):
    b = io.BytesIO()
    img.save(b, fmt, **k)
    return b.getvalue()


def _jpeg_con_dimensioni(larg, alt):
    """JPEG vero 16×16 con l'intestazione SOF0 che dichiara larg×alt: Image.open legge solo l'intestazione."""
    d = bytearray(_salva(Image.new("RGB", (16, 16), (90, 30, 10)), "JPEG"))
    i = d.index(b"\xff\xc0")
    d[i + 5:i + 9] = struct.pack(">HH", alt, larg)
    return bytes(d)


def _png_con_dimensioni(larg, alt):
    """PNG vero 16×16 con l'IHDR (CRC corretto) che dichiara larg×alt."""
    d = bytearray(_salva(Image.new("RGB", (16, 16), (90, 30, 10)), "PNG"))
    d[16:24] = struct.pack(">II", larg, alt)
    d[29:33] = struct.pack(">I", zlib.crc32(bytes(d[12:29])) & 0xFFFFFFFF)
    return bytes(d)


def _jpeg_troncato_piccolo():
    """Foto vera 600×400 (rumore, entra senza riduzione) tagliata a metà: verify() non guarda i dati di un JPEG."""
    d = _salva(Image.frombytes("RGB", (600, 400), os.urandom(600 * 400 * 3)), "JPEG", quality=90)
    return d[:len(d) // 2]


# Picco dell'RSS del processo figlio: VmHWM di /proc (della memoria del processo, che riparte da zero con exec).
# Non ru_maxrss: su Linux sopravvive a fork+exec e riporterebbe il picco di pytest. Il picco si azzera con clear_refs
# subito prima della preparazione.
_SONDA_MEMORIA = r"""
import sys
sys.path.insert(0, sys.argv[1])
import preparazione_foto as P
dati = open(sys.argv[2], "rb").read()
def kb(campo):
    return int(open("/proc/self/status").read().split(campo + ":")[1].split()[0])
open("/proc/self/clear_refs", "w").write("5")
base = kb("VmRSS")
try:
    P.prepara_foto(dati)
    esito = "ok"
except P.FotoNonValida as e:
    esito = e.codice
print(esito, (kb("VmHWM") - base) // 1024)
"""


def _memoria_di_una_preparazione(dati, tmp_path):
    """(esito, MB di picco oltre la base) della preparazione in un processo figlio (RSS massimo, Linux)."""
    if not sys.platform.startswith("linux"):
        pytest.skip("/proc/self/status solo su Linux (la CI gira su Linux)")
    f = tmp_path / "foto.bin"
    f.write_bytes(dati)
    r = subprocess.run([sys.executable, "-c", _SONDA_MEMORIA, RADICE, str(f)], capture_output=True, text=True,
                       timeout=120)
    assert r.returncode == 0, r.stderr[-2000:]
    esito, mb = r.stdout.split()
    return esito, int(mb)


# ═══════════════════════════════ P1: memoria e tetti dall'intestazione ═══════════════════════════════

def test_png_piccolo_ad_altissima_risoluzione_rifiutato_senza_decodificare(tmp_path):
    """Il caso del verificatore: PNG di ~160 KB a 6300×6300 → prima ~370 MB per richiesta. Ora 400 dall'intestazione."""
    dati = _salva(Image.new("RGBA", (6300, 6300), (1, 2, 3, 255)), "PNG")
    assert len(dati) < 400_000
    esito, mb = _memoria_di_una_preparazione(dati, tmp_path)
    assert esito == "troppo_grande" and mb < 50, (esito, mb)


def test_jpeg_del_telefono_decodificato_gia_ridotto(tmp_path):
    """Foto del telefono 4000×3000: draft al più piccolo formato ≥ 1568 px (scala 1/2), non all'intera."""
    dati = _salva(Image.frombytes("RGB", (4000, 3000), os.urandom(36_000_000)), "JPEG", quality=92)
    esito, mb = _memoria_di_una_preparazione(dati, tmp_path)
    assert esito == "ok" and mb < 60, (esito, mb)


def test_png_al_tetto_accettato_con_memoria_limitata(tmp_path):
    """Guardia: un PNG RGBA di 16 Mpx (al tetto) passa e il picco resta sotto 250 MB."""
    dati = _salva(Image.new("RGBA", (4000, 4000), (1, 2, 3, 255)), "PNG")
    esito, mb = _memoria_di_una_preparazione(dati, tmp_path)
    assert esito == "ok" and mb < 250, (esito, mb)


@pytest.mark.parametrize("dati", [_png_con_dimensioni(4100, 4000), _png_con_dimensioni(7000, 7000),
                                  _jpeg_con_dimensioni(6400, 4800), _jpeg_con_dimensioni(16000, 12500)],
                         ids=["png_16,4Mpx", "png_49Mpx", "jpeg_30,7Mpx", "jpeg_200Mpx_bomba"])
def test_tetti_in_pixel_dall_intestazione(dati):
    """Mutanti V1 (bomba non gestita all'apertura) e V2 (tetto di pixel tolto): il codice è «troppo_grande», non un
    errore di decodifica e non un 500."""
    with pytest.raises(PF.FotoNonValida) as e:
        PF.prepara_foto(dati)
    assert e.value.codice == "troppo_grande"


def test_foto_predefinita_degli_iphone_recenti_passa():
    """Guardia del tetto: 24 MP (5712×4284) sono la foto predefinita degli iPhone recenti: deve passare."""
    out, mt = PF.prepara_foto(_salva(Image.new("RGB", (5712, 4284), (120, 80, 40)), "JPEG", quality=80))
    assert mt == "image/jpeg" and max(Image.open(io.BytesIO(out)).size) == 1568


def test_pillow_difeso_anche_fuori_da_qui():
    assert Image.MAX_IMAGE_PIXELS == PF.MAX_PIXEL_FOTO
    from PIL import ImageFile
    assert ImageFile.LOAD_TRUNCATED_IMAGES is False


def test_solo_i_formati_delle_foto_si_aprono():
    """Gli altri decoder di Pillow (ICO, PSD, EPS con Ghostscript…) non girano su un file dell'utente. Quarto giro:
    l'ICO è un formato d'immagine riconosciuto e non ammesso → «formato» (prima «non_immagine»), prima di Pillow."""
    with pytest.raises(PF.FotoNonValida) as e:
        PF.prepara_foto(_salva(Image.new("RGB", (64, 64)), "ICO"))
    assert e.value.codice == "formato"


def test_al_massimo_due_decodifiche_insieme(monkeypatch):
    """Concorrenza leggera: 8 preparazioni simultanee, mai più di PREPARAZIONI_SIMULTANEE decodifiche insieme."""
    from PIL import ImageFile
    vero = ImageFile.ImageFile.load
    stato = {"ora": 0, "max": 0}
    lucchetto = threading.Lock()

    def load(self):
        with lucchetto:
            stato["ora"] += 1
            stato["max"] = max(stato["max"], stato["ora"])
        try:
            time.sleep(0.05)
            return vero(self)
        finally:
            with lucchetto:
                stato["ora"] -= 1
    monkeypatch.setattr(ImageFile.ImageFile, "load", load)
    dati = _salva(Image.new("RGB", (2400, 1800), (10, 20, 30)), "PNG")
    barriera, errori = threading.Barrier(8), []

    def una():
        barriera.wait()
        try:
            PF.prepara_foto(dati)
        except Exception as e:      # pragma: no cover
            errori.append(e)
    fili = [threading.Thread(target=una) for _ in range(8)]
    [t.start() for t in fili]
    [t.join() for t in fili]
    assert errori == [] and 1 <= stato["max"] <= PF.PREPARAZIONI_SIMULTANEE == 2, stato


def test_riduzione_prima_della_rotazione_exif(monkeypatch):
    """La rotazione lavora sull'immagine già ridotta (prima copiava l'immagine intera). Quinto giro: la rotazione è
    img.transpose (exif_transpose non si usa più: analizzava l'EXIF senza tetto)."""
    viste = []
    vero = Image.Image.transpose
    monkeypatch.setattr(Image.Image, "transpose", lambda im, m: viste.append(im.size) or vero(im, m))
    ex = Image.Exif()
    ex[0x0112] = 6
    PF.prepara_foto(_salva(Image.new("RGB", (4000, 3000), (200, 0, 0)), "JPEG", exif=ex.tobytes()))
    assert viste and max(viste[0]) <= 1568


# ═══════════════════════════════ P1: corpo e file limitati PRIMA di leggerli ═══════════════════════════════

def test_vision_corpo_oltre_il_tetto_413_senza_leggere_ne_autenticare(api_client, monkeypatch):
    import routes.api as API
    monkeypatch.setattr(API, "_utente_da_token", lambda t: pytest.fail("il corpo troppo grande va fermato prima"))
    for lang in LINGUE:
        r = api_client.post(f"/v1/vision?lang={lang}", headers={"X-Token": "t"}, data=b"x" * 10,
                            content_type="multipart/form-data; boundary=zz",
                            environ_overrides={"CONTENT_LENGTH": str(PF.MAX_CORPO_UNA_FOTO + 1)})
        d = r.get_json()
        assert r.status_code == 413 and d["codice"] == "foto_troppo_grande"
        assert d["errore"] == PF.MESSAGGI["troppo_grande"][lang]


def test_vision_file_oltre_25_mb_413_letto_solo_fino_al_tetto(manda, monkeypatch, avvisi, registri):
    ch = _claude_pieno(monkeypatch, [_call(VERA)])
    letti = []
    from werkzeug.datastructures import FileStorage
    monkeypatch.setattr(FileStorage, "read", lambda self, *a: letti.append(a) or self.stream.read(*a), raising=False)
    st, d = manda(b"\xff\xd8" + b"\x00" * PF.MAX_BYTE_CARICATI, lang="en")
    assert st == 413 and d["codice"] == "foto_troppo_grande" and ch == [] and avvisi == [] and registri == []
    assert (PF.MAX_BYTE_CARICATI + 1,) in letti and () not in letti and (-1,) not in letti     # mai «leggi tutto»


def test_corpo_chunked_oltre_il_tetto_413_json(monkeypatch):
    """Senza Content-Length (chunked) Werkzeug ferma la lettura al tetto: gestore 413 in JSON nella lingua."""
    import app as A
    import routes.api as API
    monkeypatch.setattr(API, "_utente_da_token", lambda t: 7)
    monkeypatch.setattr(API, "DATABASE_URL", "")
    corpo = (b"--zz\r\nContent-Disposition: form-data; name=\"immagine\"; filename=\"f.jpg\"\r\n"
             b"Content-Type: image/jpeg\r\n\r\n" + b"\x00" * (PF.MAX_CORPO_UNA_FOTO + 10) + b"\r\n--zz--\r\n")
    from werkzeug.test import EnvironBuilder
    from werkzeug.wrappers import Response
    env = EnvironBuilder(path="/v1/vision", query_string="lang=es", method="POST", headers={"X-Token": "t"},
                         input_stream=io.BytesIO(corpo), content_type="multipart/form-data; boundary=zz").get_environ()
    env.pop("CONTENT_LENGTH", None)                 # chunked: nessun Content-Length
    env["wsgi.input_terminated"] = True             # come gunicorn per un corpo chunked
    r = Response.from_app(A.app, env)
    import json
    d = json.loads(r.get_data())
    assert r.status_code == 413 and d["codice"] == "richiesta_troppo_grande", d
    assert d["errore"].startswith("El archivo enviado es demasiado grande")


def test_stt_audio_oltre_il_tetto_413_senza_chiamare_il_fornitore(api_client, monkeypatch):
    import routes.api as API
    monkeypatch.setattr(API, "_utente_da_token", lambda t: 7)
    monkeypatch.setattr(API, "DATABASE_URL", "")
    monkeypatch.setattr(GW, "route_stt", lambda *a, **k: pytest.fail("audio troppo grande mandato al fornitore"))
    from werkzeug.datastructures import FileStorage
    letti = []
    monkeypatch.setattr(FileStorage, "read", lambda self, *a: letti.append(a) or self.stream.read(*a), raising=False)
    r = api_client.post("/v1/stt?lang=en", headers={"X-Token": "t"},
                        data={"audio": (io.BytesIO(b"\x1a\x45" + b"\x00" * API.MAX_BYTE_AUDIO), "a.webm")},
                        content_type="multipart/form-data")
    assert r.status_code == 413 and r.get_json()["codice"] == "audio_troppo_grande"
    assert r.get_json()["errore"] == API._AUDIO_TROPPO_GRANDE["en"]
    assert (API.MAX_BYTE_AUDIO + 1,) in letti and () not in letti and (-1,) not in letti      # mai «leggi tutto»
    monkeypatch.setattr(API, "_utente_da_token", lambda t: pytest.fail("il corpo troppo grande va fermato prima"))
    r = api_client.post("/v1/stt", headers={"X-Token": "t"}, data=b"x", content_type="multipart/form-data; boundary=z",
                        environ_overrides={"CONTENT_LENGTH": str(API.MAX_CORPO_AUDIO + 1)})
    assert r.status_code == 413 and r.get_json()["codice"] == "audio_troppo_grande"


def test_stt_audio_entro_il_tetto_passa(api_client, monkeypatch):
    import routes.api as API
    monkeypatch.setattr(API, "_utente_da_token", lambda t: 7)
    monkeypatch.setattr(API, "DATABASE_URL", "")
    visti = []
    monkeypatch.setattr(GW, "route_stt", lambda a, **k: visti.append(len(a)) or "ciao")
    r = api_client.post("/v1/stt", headers={"X-Token": "t"},
                        data={"audio": (io.BytesIO(b"\x1a\x45" + b"\x00" * 1000), "a.webm")},
                        content_type="multipart/form-data")
    assert r.status_code == 200 and visti == [1002]


@pytest.fixture
def pro(monkeypatch):
    import utils
    import routes.api as API
    monkeypatch.setattr(utils, "_e_pro", lambda uid: True)
    monkeypatch.setattr(API, "_utente_da_token", lambda t: 7)
    monkeypatch.setattr(API, "_check_rate_limit", lambda *a: True)
    monkeypatch.setattr(API, "_check_rate_limit_ai", lambda *a: True)
    monkeypatch.setattr(utils, "entro_limite_ai_pubblico", lambda *a, **k: True)
    monkeypatch.setenv(GW.LETTURA_FOTO_SCHEDE_VARIABILE, "claude")


def test_foto_analisi_foto_non_valida_400_non_200(api_client, monkeypatch, pro, registri):
    """P2: la PR dichiarava 400, foto.py:275 rispondeva 200. Ora 400 onesto nella lingua, senza registro."""
    ch = _claude_pieno(monkeypatch, [_call(VERA)])
    r = api_client.post("/v1/foto-analisi?lang=es", headers={"X-Token": "t"},
                        data={"immagine": (io.BytesIO(HEIC_FINTO), "f.heic", "image/heic")},
                        content_type="multipart/form-data")
    assert r.status_code == 400 and r.get_json()["codice"] == "foto_formato" and ch == [] and registri == []
    assert r.get_json()["errore"] == PF.MESSAGGI["formato"]["es"]


def test_foto_analisi_file_e_base64_oltre_il_tetto_413(api_client, monkeypatch, pro):
    import base64
    ch = _claude_pieno(monkeypatch, [_call(VERA)])
    r = api_client.post("/v1/foto-analisi", headers={"X-Token": "t"},
                        data={"immagine": (io.BytesIO(b"\x00" * (PF.MAX_BYTE_CARICATI + 1)), "f.jpg")},
                        content_type="multipart/form-data")
    assert r.status_code == 413 and r.get_json()["codice"] == "foto_troppo_grande"
    r = api_client.post("/v1/foto-analisi", headers={"X-Token": "t"},
                        json={"immagine_b64": base64.b64encode(b"\x00" * (PF.MAX_BYTE_CARICATI + 3)).decode()})
    assert r.status_code == 413 and ch == []


@pytest.mark.parametrize("lang", LINGUE)
def test_riconosci_ingredienti_nella_lingua_della_richiesta(api_client, monkeypatch, pro, registri, lang):
    """P2: api.py:2478 rispondeva sempre in italiano."""
    ch = _claude_pieno(monkeypatch, [_call(VERA)])
    r = api_client.post(f"/v1/menu/riconosci-ingredienti?lang={lang}",
                        data={"immagini": (io.BytesIO(HEIC_FINTO), "f.heic", "image/heic")},
                        content_type="multipart/form-data")
    assert r.status_code == 400 and r.get_json()["errore"] == PF.MESSAGGI["formato"][lang] and ch == []


def test_riconosci_ingredienti_corpo_oltre_il_tetto_413(api_client, monkeypatch):
    r = api_client.post("/v1/menu/riconosci-ingredienti?lang=en", data=b"x", content_type="multipart/form-data; b=z",
                        environ_overrides={"CONTENT_LENGTH": str(PF.MAX_CORPO_PIU_FILE + 1)})
    assert r.status_code == 413 and r.get_json()["errore"] == PF.MESSAGGI["troppo_grande"]["en"]


def test_chat_multimodale_foto_non_valida_errore_onesto(api_client, monkeypatch, pro):
    """Prima la foto non valida si scartava in silenzio e la domanda partiva senza."""
    ch = _claude_pieno(monkeypatch, [_call(VERA)])
    r = api_client.post("/v1/chat-multimodale?lang=en", headers={"X-Token": "t"},
                        data={"testo": "cosa vedi?", "foto": (io.BytesIO(HEIC_FINTO), "f.heic", "image/heic")},
                        content_type="multipart/form-data")
    assert r.status_code == 400 and r.get_json()["codice"] == "foto_formato" and ch == []


def test_logo_del_menu_corpo_oltre_il_tetto_413_prima_dell_identita(monkeypatch):
    import app as A
    import routes.menu_builder as MB
    monkeypatch.setattr(MB, "_identita_menu", lambda: pytest.fail("il corpo troppo grande va fermato prima"))
    r = A.app.test_client().post("/v1/menu/upload-logo", data=b"x", content_type="multipart/form-data; boundary=z",
                                 environ_overrides={"CONTENT_LENGTH": str(MB._MAX_BYTE_LOGO + 2 * 1024 * 1024)})
    assert r.status_code == 413


# ═══════════════════════════════ P1: limite PRIMA della decodifica, rimborso (P2) ═══════════════════════════════

def _ordine(monkeypatch, consentita=True):
    import routes.api as API
    ordine = []
    monkeypatch.setattr(API, "consuma_foto_del_giorno",
                        lambda cur, uid: ordine.append("conta") or ((True, "FIN") if consentita else (False, 3600)))
    monkeypatch.setattr(API, "rimborsa_foto_del_giorno",
                        lambda uid, fin: ordine.append(("rimborso", uid, fin)) or True)
    vero = PF.prepara_foto
    monkeypatch.setattr(PF, "prepara_foto", lambda d: ordine.append("prepara") or vero(d))
    return ordine


def test_limite_consumato_prima_della_decodifica(manda_con_db, monkeypatch):
    ordine = _ordine(monkeypatch)
    _claude_pieno(monkeypatch, [_call(VERA)])
    st, d = manda_con_db(_img("PNG"))
    assert st == 200 and ordine[:2] == ["conta", "prepara"] and not any(isinstance(x, tuple) for x in ordine)


def test_oltre_il_limite_nessuna_decodifica(manda_con_db, monkeypatch):
    ordine = _ordine(monkeypatch, consentita=False)
    st, d = manda_con_db(_salva(Image.new("RGB", (3000, 2000)), "PNG"))
    assert st == 429 and ordine == ["conta"]


@pytest.mark.parametrize("lang", LINGUE)
def test_fornitore_che_fallisce_la_foto_non_conta(manda_con_db, monkeypatch, lang):
    ordine = _ordine(monkeypatch)
    _claude_pieno(monkeypatch, [RETE, RETE])
    st, d = manda_con_db(_img("PNG"), lang=lang)
    assert st == 503 and ("rimborso", 7, "FIN") in ordine and d["foto_rimborsata"] is True
    import routes.api as API
    assert d["errore"].endswith(API._FOTO_NON_CONTEGGIATA[lang])


def test_fornitore_che_rifiuta_la_foto_non_conta(manda_con_db, monkeypatch):
    ordine = _ordine(monkeypatch)
    err = urllib.error.HTTPError("u", 400, "Bad Request", {}, io.BytesIO(b"{}"))
    _claude_pieno(monkeypatch, [err, err])
    st, d = manda_con_db(_img("PNG"), lang="en")
    assert st == 422 and ("rimborso", 7, "FIN") in ordine and "was not counted" in d["errore"]


def _png_dati_rotti():
    """PNG con la struttura intera (CRC giusti) ma i dati zlib dell'IDAT rotti: si ricostruisce, non si decodifica."""
    p = _salva(Image.frombytes("RGB", (300, 200), os.urandom(300 * 200 * 3)), "PNG")
    i = p.index(b"IDAT")
    n = struct.unpack(">I", p[i - 4:i])[0]
    rotti = p[i + 4:i + 4 + 2] + bytes(b ^ 0x5A for b in p[i + 6:i + 4 + n])
    return p[:i + 4] + rotti + struct.pack(">I", zlib.crc32(b"IDAT" + rotti) & 0xFFFFFFFF) + p[i + 8 + n:]


def test_foto_non_valida_dopo_il_conteggio_rimborsata(manda_con_db, monkeypatch, avvisi, registri):
    """Cambiato di proposito (quarto giro): l'HEIC ora si rifiuta dalla firma PRIMA del conteggio; dopo il conteggio
    resta da rifiutare una foto che passa i controlli sui byte ma non si decodifica.
    Cambiato di proposito (sesto giro): il JPEG troncato (senza EOI) ora lo ferma la ricostruzione PRIMA del
    conteggio; dopo il conteggio resta il PNG con la struttura intera e i dati compressi rotti."""
    ordine = _ordine(monkeypatch)
    st, d = manda_con_db(_jpeg_troncato_piccolo())
    assert st == 400 and d["codice"] == "foto_non_immagine" and ordine == [] and avvisi == [] and registri == []
    st, d = manda_con_db(_png_dati_rotti())
    assert st == 400 and d["codice"] == "foto_non_immagine"
    assert ordine == ["conta", "prepara", ("rimborso", 7, "FIN")] and avvisi == [] and registri == []
    ordine.clear()
    st, d = manda_con_db(HEIC_FINTO)
    assert st == 400 and d["codice"] == "foto_formato" and ordine == [] and avvisi == [] and registri == []


def test_analisi_riuscita_nessun_rimborso(manda_con_db, monkeypatch):
    ordine = _ordine(monkeypatch)
    _claude_pieno(monkeypatch, [_call(VERA)])
    assert manda_con_db(_img("PNG"))[0] == 200 and not any(isinstance(x, tuple) for x in ordine)


def test_rimborso_su_postgres_vero_stessa_finestra_mai_sotto_zero(pg_haccp, monkeypatch):
    from haccp_t1_ambiente import SQL_COMANDO, esegui_file, nuovo_db, sql
    import routes.api as API
    nuova = nuovo_db(pg_haccp, "rimborso")
    esegui_file(nuova, SQL_COMANDO)
    monkeypatch.setattr(API, "DATABASE_URL", "postgres://test")
    monkeypatch.setattr(API, "_get_conn", nuova)
    monkeypatch.setattr(API, "_release_conn", lambda c: c.close())
    c = nuova()
    cur = c.cursor()
    esiti = [API.consuma_foto_del_giorno(cur, 5) for _ in range(30)]
    c.commit()
    assert API.consuma_foto_del_giorno(cur, 5)[0] is False
    c.commit()
    assert API.rimborsa_foto_del_giorno(5, esiti[-1][1]) is True        # una foto senza analisi esce dal conteggio
    assert API.consuma_foto_del_giorno(cur, 5)[0] is True               # e ne libera una
    c.commit()
    # la finestra di ieri: il rimborso tocca quella, non oggi; mai sotto zero
    cur.execute("INSERT INTO locale_limiti VALUES ('foto:5', to_timestamp(floor(extract(epoch FROM now())/86400)"
                "*86400) - interval '1 day', 0) RETURNING finestra")
    ieri = cur.fetchone()[0]
    c.commit()
    assert API.rimborsa_foto_del_giorno(5, ieri) is False
    assert sorted(x[0] for x in sql(nuova, "SELECT conteggio FROM locale_limiti WHERE chiave='foto:5'")) == [0, 30]
    c.close()


def test_limite_finestra_a_mezzanotte_utc_con_fuso_di_sessione_roma(pg_haccp):
    """Mutante V3 del verificatore (finestra dal fuso della sessione): confine 30/31, finestra di ieri non conta."""
    from haccp_t1_ambiente import SQL_COMANDO, esegui_file, nuovo_db
    import routes.api as API
    nuova = nuovo_db(pg_haccp, "vfoto")
    esegui_file(nuova, SQL_COMANDO)
    c = nuova()
    cur = c.cursor()
    cur.execute("SET TIME ZONE 'Europe/Rome'")
    cur.execute("INSERT INTO locale_limiti VALUES ('foto:9', to_timestamp(floor(extract(epoch FROM now())/86400)"
                "*86400) - interval '1 day', 30)")
    esiti = [API.consuma_foto_del_giorno(cur, 9) for _ in range(31)]
    assert [e[0] for e in esiti] == [True] * 30 + [False]
    cur.execute("SELECT finestra AT TIME ZONE 'UTC' FROM locale_limiti WHERE chiave='foto:9' ORDER BY finestra DESC")
    f = cur.fetchone()[0]
    assert (f.hour, f.minute, f.second) == (0, 0, 0)
    assert 0 < esiti[-1][1] <= 86400
    c.rollback()
    c.close()


# ═══════════════════════════════ P2 ═══════════════════════════════

def test_jpeg_troncato_piccolo_riconosciuto_in_preparazione():
    with pytest.raises(PF.FotoNonValida) as e:
        PF.prepara_foto(_jpeg_troncato_piccolo())
    assert e.value.codice == "non_immagine"


@pytest.mark.parametrize("lang", LINGUE)
def test_jpeg_troncato_piccolo_400_senza_avviso_ne_sentry_ne_chiamate(manda, monkeypatch, avvisi, registri, lang):
    ch = _claude_pieno(monkeypatch, [_call(VERA)])
    st, d = manda(_jpeg_troncato_piccolo(), lang=lang)
    assert st == 400 and d["codice"] == "foto_non_immagine" and d["errore"] == PF.MESSAGGI["non_immagine"][lang]
    assert ch == [] and avvisi == [] and registri == []


@pytest.mark.parametrize("lang", ["en", "es"])
def test_422_nella_lingua_della_richiesta(manda, monkeypatch, avvisi, lang):
    """Mutante V6 del verificatore (422 sempre in italiano)."""
    import routes.api as API
    err = urllib.error.HTTPError("u", 400, "Bad Request", {}, io.BytesIO(b"{}"))
    _claude_pieno(monkeypatch, [err, err])
    st, d = manda(_img("PNG"), lang=lang)
    assert st == 422 and d["errore"].startswith(API._FOTO_RIFIUTATA[lang])
    assert not d["errore"].startswith(API._FOTO_RIFIUTATA["it"])


@pytest.mark.parametrize("lang, uno, tre", [("it", "fra circa 1 ora.", "fra circa 3 ore."),
                                            ("en", "in about 1 hour.", "in about 3 hours."),
                                            ("es", "en aproximadamente 1 hora.", "en unas 3 horas.")])
def test_messaggio_del_limite_singolare_e_plurale(lang, uno, tre):
    import routes.api as API
    for secondi in (1, 1800, 3600):
        m = API.messaggio_limite_foto(lang, secondi)
        assert m.endswith(uno) and " 1 ore" not in m and "1 hours" not in m and "1 horas" not in m, m
    assert API.messaggio_limite_foto(lang, 7300).endswith(tre)
    assert "30" in API.messaggio_limite_foto(lang, 7300)


@pytest.mark.parametrize("frase", [
    "Latte per il caffè a 35-37 °C per 90-120 minuti.",
    "Latte per il cappuccino a 37 °C per 45 min.",
    "Milk for the cappuccino at 36 °C for 90 minutes.",
    "Leche para el café a 35 °C durante 60 minutos.",
    "Crema per il caffè a 30 °C per 20'.",
])
def test_latte_per_il_caffe_per_decine_di_minuti_e_sicurezza(frase):
    assert ai.coppia_tempo_temperatura_a_rischio(frase), frase


@pytest.mark.parametrize("frase", [
    "Caffè latte 65 °C per 30 s.", "Estrazione dell'espresso 93 °C per 25 s, crema nocciola.",
    "Crema del caffè 70 °C per 2 min.", "Latte per il cappuccino montato a 65 °C per 40 secondi.",
    "Milk for the cappuccino steamed to 60 °C for 3 min.",
])
def test_preparazione_del_caffe_resta_fuori(frase):
    assert not ai.coppia_tempo_temperatura_a_rischio(frase), frase


def test_mantenimento_guarda_la_durata_non_la_temperatura():
    assert ai.MINUTI_DI_MANTENIMENTO == 10
    for t in ("4", "37", "65"):                       # stessa durata, temperature diverse: stesso esito
        assert ai.coppia_tempo_temperatura_a_rischio(f"Latte per il cappuccino a {t} °C per 30 minuti.")
        assert not ai.coppia_tempo_temperatura_a_rischio(f"Latte per il cappuccino a {t} °C per 30 secondi.")
    assert "°" not in ai._MINUTI_NELLA_FRASE.pattern


# ═══════════════════════ TERZO GIRO — P1 della verifica finale: TEMPO di CPU di una foto ═══════════════════════
# Il caso del verificatore (tmp/ver879b/crea_ostili.py), ricreato in memoria: JPEG progressivo 6000×5000 (30 Mpx,
# al tetto) con la scansione più piccola (20 byte) duplicata migliaia di volte prima dell'EOI. Prima: 1 MB → 41 s di
# CPU, decodificato scansione per scansione; il semaforo senza timeout faceva coda.

import functools  # noqa: E402
import re  # noqa: E402

_MARCATORE = re.compile(rb"\xff[^\x00\xd0-\xd7\xff]")


def _scansioni_e_eoi(d):
    """[(inizio, fine)] delle scansioni (SOS + dati compressi) e posizione dell'EOI di un JPEG vero."""
    pos, out = 2, []
    while True:
        m = _MARCATORE.search(d, pos)
        if d[m.end() - 1] == 0xD9:
            return out, m.start()
        lung = struct.unpack(">H", d[m.end():m.end() + 2])[0]
        if d[m.end() - 1] == 0xDA:
            fine = _MARCATORE.search(d, m.end() + lung).start()
            out.append((m.start(), fine))
            pos = fine
        else:
            pos = m.end() + lung


@functools.lru_cache(maxsize=None)
def _progressivo_30mpx():
    return _salva(Image.new("RGB", (6000, 5000), (120, 130, 140)), "JPEG", progressive=True, quality=50)


def _bomba_di_scansioni(extra):
    """JPEG progressivo da 30 Mpx con `extra` copie della sua scansione più piccola (come crea_ostili.py)."""
    base = _progressivo_30mpx()
    sc, eoi = _scansioni_e_eoi(base)
    a, z = min(sc, key=lambda t: t[1] - t[0])
    return base[:eoi] + base[a:z] * extra + base[eoi:]


def _n_scansioni(d):
    return len(_scansioni_e_eoi(d)[0])


def _nessuna_decodifica(monkeypatch):
    from PIL import ImageFile
    monkeypatch.setattr(ImageFile.ImageFile, "load", lambda self: pytest.fail("decodificata: andava fermata prima"))


def test_bomba_di_scansioni_rifiutata_prima_di_decodificare(monkeypatch):
    bomba = _bomba_di_scansioni(3000)                          # ~150 KB; prima ~2,5 s di CPU (41 s a 1 MB)
    assert _n_scansioni(bomba) == 3010
    _nessuna_decodifica(monkeypatch)
    t0 = time.monotonic()
    with pytest.raises(PF.FotoNonValida) as e:
        PF.prepara_foto(bomba)
    assert e.value.codice == "non_supportata" and e.value.stato is None and time.monotonic() - t0 < 1
    with pytest.raises(PF.FotoNonValida) as e:                 # già nei controlli senza decodifica
        PF.controlla_byte(bomba)
    assert e.value.codice == "non_supportata"


def test_bomba_del_verificatore_da_1_mb_fermata_in_millisecondi(monkeypatch):
    bomba = _bomba_di_scansioni(50_000)                        # = scanbomb1m.jpg (1,18 MB, 50 010 scansioni)
    _nessuna_decodifica(monkeypatch)
    t0 = time.monotonic()
    with pytest.raises(PF.FotoNonValida) as e:
        PF.prepara_foto(bomba)
    assert e.value.codice == "non_supportata" and time.monotonic() - t0 < 1


def test_confine_64_scansioni():
    """64 scansioni passano (un progressivo comune ne ha 6-10), 65 no."""
    assert _n_scansioni(_progressivo_30mpx()) == 10
    out, mt = PF.prepara_foto(_bomba_di_scansioni(54))
    assert mt == "image/jpeg" and max(Image.open(io.BytesIO(out)).size) == 1568
    with pytest.raises(PF.FotoNonValida) as e:
        PF.prepara_foto(_bomba_di_scansioni(55))
    assert e.value.codice == "non_supportata"


def test_bomba_troncata_o_con_byte_estranei_fermata_lo_stesso(monkeypatch):
    """Senza EOI (troncata) o con byte estranei fra i segmenti (libjpeg li salta) le scansioni si contano lo stesso."""
    bomba = _bomba_di_scansioni(3000)
    _nessuna_decodifica(monkeypatch)
    sc, eoi = _scansioni_e_eoi(bomba)
    sporca = bomba[:sc[-1][0]] + b"\x00\x11garbage" + bomba[sc[-1][0]:]
    for d in (bomba[:-30], sporca):
        with pytest.raises(PF.FotoNonValida) as e:
            PF.prepara_foto(d)
        assert e.value.codice == "non_supportata"


def test_troppi_segmenti_rifiutati_prima_di_aprire(monkeypatch):
    """Migliaia di segmenti prima del primo SOS: Pillow li leggerebbe uno per uno in Python all'apertura."""
    d = _salva(Image.new("RGB", (64, 64), (1, 2, 3)), "JPEG")
    com = b"\xff\xfe\x00\x04ab"
    assert PF.prepara_foto(d[:2] + com * 900 + d[2:])[1] == "image/jpeg"           # entro il tetto: passa
    monkeypatch.setattr(Image, "open", lambda *a, **k: pytest.fail("aperta: andava fermata prima"))
    with pytest.raises(PF.FotoNonValida) as e:
        PF.prepara_foto(d[:2] + com * min(PF.MAX_SEGMENTI_JPEG + 1, 4_000_000) + d[2:])   # mutante: niente RAM finita
    assert e.value.codice == "non_supportata"


def test_foto_normale_da_12_mpx_passa_anche_con_marcatori_di_riavvio():
    """Guardia: 4000×3000 col rumore del sensore (molti 0xFF00 nei dati compressi) e un RST ogni blocco (migliaia di
    0xFFD0-D7): non sono segmenti. Baseline e progressiva passano."""
    img = Image.frombytes("RGB", (4000, 3000), os.urandom(36_000_000))
    for k in ({"restart_marker_blocks": 1}, {"progressive": True}):
        d = _salva(img, "JPEG", quality=90, **k)
        assert d.count(b"\xff\x00") > 1000
        PF.controlla_byte(d)
        out, mt = PF.prepara_foto(d)
        assert mt == "image/jpeg" and max(Image.open(io.BytesIO(out)).size) == 1568


@pytest.mark.parametrize("lang", LINGUE)
def test_vision_bomba_400_onesto_senza_consumare_il_limite(manda_con_db, monkeypatch, avvisi, registri, lang):
    ordine = _ordine(monkeypatch)
    ch = _claude_pieno(monkeypatch, [_call(VERA)])
    t0 = time.monotonic()
    st, d = manda_con_db(_bomba_di_scansioni(3000), lang=lang)
    assert st == 400 and d["codice"] == "foto_non_supportata" and d["errore"] == PF.MESSAGGI["non_supportata"][lang]
    assert ordine == [] and ch == [] and avvisi == [] and registri == [] and time.monotonic() - t0 < 2


def test_decodifica_oltre_il_tempo_interrotta(monkeypatch):
    """Difesa in profondità: il tempo si controlla a ogni blocco letto da Pillow. Scadenza già passata → nessuna
    decodifica; scadenza breve su una bomba ammessa a forza (tetto di scansioni tolto) → interrotta DURANTE load()."""
    # quinto giro: anche la ricompressione controlla la scadenza; qui il tempo va fermato PRIMA (durante le letture
    # di Pillow), quindi la ricompressione non deve mai essere raggiunta (mutante C3: lettore senza orologio).
    monkeypatch.setattr(PF, "_ricomprimi", lambda *a, **k: pytest.fail("decodifica finita: andava interrotta prima"))
    monkeypatch.setattr(PF, "TEMPO_MAX_DECODIFICA", -1.0, raising=False)
    with pytest.raises(PF.FotoNonValida) as e:
        PF.prepara_foto(_salva(Image.new("RGB", (3000, 2000), (5, 6, 7)), "JPEG"))
    assert e.value.codice == "non_supportata"
    from PIL import ImageFile
    entrate, vero = [], ImageFile.ImageFile.load
    monkeypatch.setattr(ImageFile.ImageFile, "load", lambda self: entrate.append(1) or vero(self))
    monkeypatch.setattr(PF, "MAX_SCANSIONI_JPEG", 10 ** 9, raising=False)
    monkeypatch.setattr(PF, "MAX_SEGMENTI_JPEG", 10 ** 9, raising=False)
    monkeypatch.setattr(PF, "TEMPO_MAX_DECODIFICA", 0.3, raising=False)
    with pytest.raises(PF.FotoNonValida) as e:
        PF.prepara_foto(_bomba_di_scansioni(6000))              # senza tetto: ~5 s di CPU
    assert e.value.codice == "non_supportata" and entrate


def _semaforo_pieno():
    """Occupa le PREPARAZIONI_SIMULTANEE decodifiche del processo; restituisce la funzione che le libera."""
    prese = [PF._PREPARAZIONI.acquire(timeout=5) for _ in range(PF.PREPARAZIONI_SIMULTANEE)]
    assert all(prese)
    return lambda: [PF._PREPARAZIONI.release() for _ in prese]


def _in_un_filo(f, attesa=5):
    """Esegue f in un filo e aspetta al massimo `attesa` s: [risultato] o [eccezione]; [] = ancora bloccato."""
    esito = []

    def corri():
        try:
            esito.append(f())
        except BaseException as e:        # noqa: BLE001
            esito.append(e)
    t = threading.Thread(target=corri, daemon=True)
    t.start()
    t.join(attesa)
    return esito, t


def test_semaforo_con_timeout_503_onesto(monkeypatch):
    monkeypatch.setattr(PF, "ATTESA_MAX_PREPARAZIONE", 0.2, raising=False)
    libera = _semaforo_pieno()
    try:
        t0 = time.monotonic()
        esito, t = _in_un_filo(lambda: PF.prepara_foto(_img("PNG")))
        assert esito, "la preparazione aspetta senza fine il semaforo"
        e = esito[0]
        assert isinstance(e, PF.FotoNonValida) and e.codice == PF.CODICE_OCCUPATO and e.stato == 503
        assert time.monotonic() - t0 < 2
    finally:
        libera()
        t.join(10)
    assert PF.prepara_foto(_img("PNG"))[1] == "image/png"          # il semaforo è tornato libero


@pytest.mark.parametrize("lang", LINGUE)
def test_vision_semaforo_pieno_503_rimborsata_senza_avviso(manda_con_db, monkeypatch, avvisi, registri, lang):
    import routes.api as API
    monkeypatch.setattr(PF, "ATTESA_MAX_PREPARAZIONE", 0.2, raising=False)
    ordine = _ordine(monkeypatch)
    ch = _claude_pieno(monkeypatch, [_call(VERA)])
    libera = _semaforo_pieno()
    try:
        esito, t = _in_un_filo(lambda: manda_con_db(_img("PNG"), lang=lang))
        assert esito, "la richiesta aspetta senza fine il semaforo"
    finally:
        libera()
        t.join(10)
    st, d = esito[0]
    assert st == 503 and d["codice"] == "foto_occupato" and d["foto_rimborsata"] is True
    assert d["errore"] == PF.MESSAGGI["occupato"][lang] + " " + API._FOTO_NON_CONTEGGIATA[lang]
    assert ("rimborso", 7, "FIN") in ordine and ch == [] and avvisi == [] and registri == []


def test_foto_analisi_semaforo_pieno_503(api_client, monkeypatch, pro, registri):
    monkeypatch.setattr(PF, "ATTESA_MAX_PREPARAZIONE", 0.2, raising=False)
    ch = _claude_pieno(monkeypatch, [_call(VERA)])
    libera = _semaforo_pieno()
    try:
        esito, t = _in_un_filo(lambda: api_client.post(
            "/v1/foto-analisi?lang=en", headers={"X-Token": "t"},
            data={"immagine": (io.BytesIO(_img("PNG")), "f.png", "image/png")}, content_type="multipart/form-data"))
        assert esito, "la richiesta aspetta senza fine il semaforo"
    finally:
        libera()
        t.join(10)
    r = esito[0]
    assert r.status_code == 503 and r.get_json()["codice"] == "foto_occupato" and ch == [] and registri == []
    assert r.get_json()["errore"] == PF.MESSAGGI["occupato"]["en"]


# ═══════════════════════ TERZO GIRO — P2 della verifica finale ═══════════════════════

def _chunked(path, corpo, query, headers=None):
    import app as A
    import json
    from werkzeug.test import EnvironBuilder
    from werkzeug.wrappers import Response
    env = EnvironBuilder(path=path, query_string=query, method="POST", headers=headers or {},
                         input_stream=io.BytesIO(corpo), content_type="multipart/form-data; boundary=zz").get_environ()
    env.pop("CONTENT_LENGTH", None)                 # chunked: nessun Content-Length
    env["wsgi.input_terminated"] = True             # come gunicorn per un corpo chunked
    r = Response.from_app(A.app, env)
    return r.status_code, json.loads(r.get_data())


@pytest.mark.parametrize("lang, inizio", [("it", "Il file inviato è troppo grande"),
                                          ("es", "El archivo enviado es demasiado grande")])
def test_chat_multimodale_chunked_oltre_50_mib_413_json_senza_registro(monkeypatch, pro, registri, lang, inizio):
    """P2-1: prima 500 «problema interno» + registro errori + Sentry per un errore dell'utente."""
    corpo = (b"--zz\r\nContent-Disposition: form-data; name=\"foto\"; filename=\"f.jpg\"\r\n"
             b"Content-Type: image/jpeg\r\n\r\n" + b"\x00" * (PF.MAX_CORPO_PIU_FILE + 10) + b"\r\n--zz--\r\n")
    st, d = _chunked("/v1/chat-multimodale", corpo, f"lang={lang}", {"X-Token": "t"})
    assert st == 413 and d["codice"] == "richiesta_troppo_grande" and d["errore"].startswith(inizio), d
    assert registri == []


def test_logo_letto_solo_fino_al_tetto(monkeypatch):
    """Mutante F3 (logo letto intero)."""
    import app as A
    import routes.menu_builder as MB
    from werkzeug.datastructures import FileStorage
    monkeypatch.setattr(MB, "_identita_menu", lambda: ("d:x", None))
    letti = []
    monkeypatch.setattr(FileStorage, "read", lambda self, *a: letti.append(a) or self.stream.read(*a), raising=False)
    r = A.app.test_client().post("/v1/menu/upload-logo",
                                 data={"file": (io.BytesIO(b"\x89PNG" + b"\x00" * MB._MAX_BYTE_LOGO), "l.png")},
                                 content_type="multipart/form-data")
    assert r.status_code == 400 and "troppo grande" in r.get_json()["errore"]
    assert (MB._MAX_BYTE_LOGO + 1,) in letti and () not in letti and (-1,) not in letti      # mai «leggi tutto»


def test_riconosci_ingredienti_legge_al_massimo_6_file(api_client, monkeypatch, pro):
    """Mutante F4 (più di 6 file letti)."""
    letti = []
    vero = PF.leggi_file_limitato
    monkeypatch.setattr(PF, "leggi_file_limitato", lambda f, *a: letti.append(f.filename) or vero(f, *a))
    monkeypatch.setattr(GW, "route_vision", lambda *a, **k: '{"ingredienti": []}')
    r = api_client.post("/v1/menu/riconosci-ingredienti?lang=it",
                        data={"immagini": [(io.BytesIO(_img("PNG")), f"f{i}.png", "image/png") for i in range(8)]},
                        content_type="multipart/form-data")
    assert r.status_code == 200, r.get_json()
    assert letti == [f"f{i}.png" for i in range(6)]


def test_chat_multimodale_audio_letto_solo_fino_al_tetto(api_client, monkeypatch, pro):
    """Mutante F5 (audio della multimodale letto intero)."""
    import routes.api as API
    from werkzeug.datastructures import FileStorage
    monkeypatch.setattr(GW, "route_stt", lambda *a, **k: pytest.fail("audio troppo grande mandato al fornitore"))
    letti = []
    monkeypatch.setattr(FileStorage, "read", lambda self, *a: letti.append(a) or self.stream.read(*a), raising=False)
    r = api_client.post("/v1/chat-multimodale?lang=en", headers={"X-Token": "t"},
                        data={"audio": (io.BytesIO(b"\x1a\x45" + b"\x00" * API.MAX_BYTE_AUDIO), "a.webm")},
                        content_type="multipart/form-data")
    assert r.status_code == 413 and r.get_json()["codice"] == "audio_troppo_grande"
    assert (API.MAX_BYTE_AUDIO + 1,) in letti and () not in letti and (-1,) not in letti    # mai «leggi tutto»


def test_rimborso_fallito_niente_frase_non_conteggiata(manda_con_db, monkeypatch):
    """Mutante F9: la frase «non è stata conteggiata» solo se il rimborso è riuscito."""
    import routes.api as API
    _ordine(monkeypatch)
    monkeypatch.setattr(API, "rimborsa_foto_del_giorno", lambda uid, fin: False)
    _claude_pieno(monkeypatch, [RETE, RETE])
    st, d = manda_con_db(_img("PNG"), lang="en")
    assert st == 503 and d["foto_rimborsata"] is False and API._FOTO_NON_CONTEGGIATA["en"] not in d["errore"]
    st, d = manda_con_db(HEIC_FINTO, lang="es")
    assert st == 400 and d["foto_rimborsata"] is False and d["errore"] == PF.MESSAGGI["formato"]["es"]


# ═══════════════════════ QUARTO GIRO — P1 «formati che Pillow apre con costo illimitato» ═══════════════════════
# Verifica su db4fac0: un TIFF di 24 MB con 12 M StripOffsets costava 28 s di CPU e 2,9 GB PRIMA della decodifica
# (TiffImagePlugin._setup, una tessera Python per offset). Correzione per classe: si aprono solo JPEG, PNG, WebP e GIF
# (riconosciuti dalla firma, il resto «formato» o «non_immagine» prima di Pillow e del limite), e per ciascuno la
# struttura si conta prima di Pillow. Ogni prova ostile sta al tetto dei 25 MiB caricabili; l'apertura (controlli sui
# byte + Image.open + intestazione, come _prepara) si misura in un processo figlio: CPU < 1 s, picco < 200 MB.

_LIM = PF.MAX_BYTE_CARICATI - 4096


def _al_tetto(n, byte_ciascuno):
    """n elementi, ma mai oltre i byte caricabili (un mutante che alza un tetto a 10**9 non deve esaurire la RAM)."""
    return min(n, (_LIM - 2048) // byte_ciascuno)


def _ck(tipo, d=b""):
    return struct.pack(">I", len(d)) + tipo + d + struct.pack(">I", zlib.crc32(tipo + d) & 0xFFFFFFFF)


def _tiff_strisce(n):
    """Il TIFF del verificatore: non compresso 1×2 con n StripOffsets SHORT che puntano allo stesso byte."""
    def sh(v):
        return struct.pack("<H", v)
    corti = [(256, 1, sh(1)), (257, 1, sh(2)), (258, 1, sh(8)), (259, 1, sh(1)), (262, 1, sh(1)), (277, 1, sh(1)),
             (278, 1, sh(1)), (279, 1, sh(1))]
    voci = sorted(corti + [(273, n, None)])
    fine_ifd = 8 + 2 + len(voci) * 12 + 4
    corpo = b"".join(struct.pack("<HHI", t, 3, c) + (v.ljust(4, b"\0") if v else struct.pack("<I", fine_ifd))
                     for t, c, v in voci)
    return b"II*\0" + struct.pack("<IH", 8, len(voci)) + corpo + b"\0\0\0\0" + sh(8) * n


def _png_base():
    return _salva(Image.new("RGB", (100, 100), (9, 9, 9)), "PNG")


def _png_con_chunk(chunk, n, dove="prima"):
    base = _png_base()
    i = 8 + 25 if dove == "prima" else base.rfind(b"IEND") - 4
    return base[:i] + chunk * n + base[i:]


def _png_pieno(chunk, dove="prima"):
    return _png_con_chunk(chunk, (_LIM - len(_png_base())) // len(chunk), dove)


_BOMBA_ZLIB = zlib.compress(b"\0" * 1_000_000, 9)


def _gif_base():
    return _salva(Image.new("P", (10, 10), 1), "GIF")


def _gif_prima_del_fotogramma(blocchi):
    g = _gif_base()
    i = g.index(b"\x2c")
    return g[:i] + blocchi + g[i:]


def _gif_milioni_di_fotogrammi():
    g = _gif_base()
    f1 = b"\x2c\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02\x44\x01\x00"
    return g[:-1] + f1 * ((_LIM - len(g)) // len(f1)) + b"\x3b"


def _webp_con_chunk(n):
    ex = Image.Exif()
    ex[0x0112] = 1
    vp = _salva(Image.new("RGB", (4, 4)), "WEBP", lossless=True, exif=ex.tobytes())        # VP8X
    corpo = vp[12:] + b"ZZZZ\0\0\0\0" * n
    return b"RIFF" + struct.pack("<I", len(corpo) + 4) + b"WEBP" + corpo


def _jpeg_segmenti_al_tetto():
    """JPEG con quasi MAX_SEGMENTI_JPEG segmenti APP da ~25 KB (25 MiB in tutto): Pillow li tiene in applist."""
    d = _salva(Image.new("RGB", (64, 64), (1, 2, 3)), "JPEG")
    pezzo = b"\xff\xe5" + struct.pack(">H", 25_000) + b"\0" * 24_998
    return d[:2] + pezzo * min(PF.MAX_SEGMENTI_JPEG - 20, _LIM // len(pezzo)) + d[2:]


# (nome, generatore, esito atteso: «ok» = passa i controlli e si apre; altrimenti il codice di FotoNonValida)
_PROVE_OSTILI = [
    ("tiff_12M_strisce", lambda: _tiff_strisce(12_000_000), "formato"),
    ("bmp_16mpx", lambda: _salva(Image.new("L", (4000, 4000)), "BMP"), "formato"),
    ("png_2M_chunk_vuoti_prima", lambda: _png_pieno(_ck(b"zzZz")), "non_supportata"),
    ("png_2M_chunk_vuoti_dopo", lambda: _png_pieno(_ck(b"zzZz"), "dopo"), "non_supportata"),
    ("png_2M_idat_vuoti", lambda: _png_pieno(_ck(b"IDAT"), "dopo"), "non_supportata"),
    ("png_iccp_bombe", lambda: _png_pieno(_ck(b"iCCP", b"x\0\0" + _BOMBA_ZLIB)), "non_supportata"),
    ("png_chunk_al_tetto", lambda: _png_con_chunk(_ck(b"zzZz"), _al_tetto(PF.MAX_CHUNK_PNG - 4, 12)), "ok"),
    # quinto giro: al tetto del numero (64) E della somma decompressa (MAX_DECOMPRESSI_PNG = 4 MiB): 64 × 64 000 byte
    # cambiato di proposito (sesto giro): iCCP mai copiato né decompresso (ricostruisci tiene IHDR/PLTE/tRNS/IDAT/IEND):
    # anche 5 bombe da 1 MB passano e costano zero.
    ("png_iccp_al_tetto",
     lambda: _png_con_chunk(_ck(b"iCCP", b"x\0\0" + zlib.compress(b"\0" * 64_000, 9)), 64), "ok"),
    ("png_iccp_oltre_la_somma_decompressa",
     lambda: _png_con_chunk(_ck(b"iCCP", b"x\0\0" + _BOMBA_ZLIB), 5), "ok"),
    ("gif_commento_13M_sottoblocchi",
     lambda: _gif_prima_del_fotogramma(b"\x21\xfe" + b"\x01x" * (_LIM // 2 - 400) + b"\x00"), "non_supportata"),
    ("gif_5M_estensioni", lambda: _gif_prima_del_fotogramma(b"\x21\xfe\x01x\x00" * (_LIM // 5 - 100)),
     "non_supportata"),
    ("gif_3M_gce", lambda: _gif_prima_del_fotogramma(b"\x21\xf9\x04\x00\x00\x00\x00\x00" * (_LIM // 8 - 100)),
     "non_supportata"),
    ("gif_25M_byte_estranei", lambda: _gif_prima_del_fotogramma(b"\x00" * (_LIM - 400)), "non_supportata"),
    ("gif_commento_al_tetto",
     lambda: _gif_prima_del_fotogramma(b"\x21\xfe" + (b"\xff" + b"c" * 255)
                                       * _al_tetto(255, 256) + b"\x00"), "ok"),
    ("gif_blocchi_al_tetto",
     lambda: _gif_prima_del_fotogramma(b"\x21\xff" + (b"\xff" + b"a" * 255) * _al_tetto(PF.MAX_BLOCCHI_GIF - 1, 256)
                                       + b"\x00"), "ok"),
    ("gif_1M_fotogrammi_si_legge_solo_il_primo", _gif_milioni_di_fotogrammi, "ok"),
    ("webp_3M_chunk", lambda: _webp_con_chunk(_LIM // 8 - 100), "non_supportata"),
    ("webp_chunk_al_tetto", lambda: _webp_con_chunk(_al_tetto(PF.MAX_CHUNK_WEBP - 10, 8)), "ok"),
    ("jpeg_segmenti_al_tetto", _jpeg_segmenti_al_tetto, "ok"),
]

_SONDA_APERTURA = r"""
import sys, time
sys.path.insert(0, sys.argv[1])
import preparazione_foto as P
from PIL import Image
dati = open(sys.argv[2], "rb").read()
def kb(campo):
    return int(open("/proc/self/status").read().split(campo + ":")[1].split()[0])
open("/proc/self/clear_refs", "w").write("5")
base = kb("VmRSS")
t0 = time.process_time()
try:
    r = P.ricostruisci(dati)        # sesto giro: Pillow apre solo il buffer ricostruito (come _prepara)
    im = Image.open(P._LettoreATempo(r.dati, time.monotonic() + P.TEMPO_MAX_DECODIFICA), formats=P.FORMATI_APERTI)
    im.size, im.format
    esito = "ok"
except P.FotoNonValida as e:
    esito = e.codice
except Exception as e:
    esito = type(e).__name__
print(esito, round(time.process_time() - t0, 3), (kb("VmHWM") - base) // 1024)
"""


@pytest.mark.parametrize("nome, genera, atteso", _PROVE_OSTILI, ids=[p[0] for p in _PROVE_OSTILI])
def test_apertura_di_ogni_formato_ammesso_limitata(nome, genera, atteso, tmp_path):
    if not sys.platform.startswith("linux"):
        pytest.skip("/proc/self/status solo su Linux (la CI gira su Linux)")
    dati = genera()
    assert len(dati) <= PF.MAX_BYTE_CARICATI
    f = tmp_path / "ostile.bin"
    f.write_bytes(dati)
    try:
        r = subprocess.run([sys.executable, "-c", _SONDA_APERTURA, RADICE, str(f)], capture_output=True, text=True,
                           timeout=60)
    except subprocess.TimeoutExpired:
        pytest.fail(f"{nome}: apertura oltre 60 s")
    assert r.returncode == 0, r.stderr[-2000:]
    esito, cpu, mb = r.stdout.split()
    assert (esito, float(cpu) < 1.0, int(mb) < 200) == (atteso, True, True), (nome, esito, cpu, mb)


@pytest.mark.parametrize("nome, genera, atteso", [p for p in _PROVE_OSTILI if p[2] == "ok"],
                         ids=[p[0] for p in _PROVE_OSTILI if p[2] == "ok"])
def test_prove_ostili_ammesse_si_preparano_in_poco(nome, genera, atteso):
    """Le prove al tetto che passano i controlli si preparano (o si rifiutano onestamente) in meno di 3 s."""
    dati = genera()
    t0 = time.process_time()
    try:
        PF.prepara_foto(dati)
    except PF.FotoNonValida as e:
        assert e.codice in ("non_immagine", "troppo_grande"), (nome, e.codice)
    assert time.process_time() - t0 < 3, nome


@pytest.mark.parametrize("dati", [_tiff_strisce(5), _salva(Image.new("RGB", (64, 48)), "TIFF"),
                                  _salva(Image.new("RGB", (64, 48)), "TIFF", compression="tiff_deflate"),
                                  _salva(Image.new("RGB", (64, 48)), "BMP"), _salva(Image.new("RGB", (64, 64)), "ICO"),
                                  HEIC_FINTO],
                         ids=["tiff_strisce", "tiff", "tiff_deflate", "bmp", "ico", "heic"])
def test_formati_non_ammessi_rifiutati_prima_di_pillow(dati, monkeypatch):
    monkeypatch.setattr(Image, "open", lambda *a, **k: pytest.fail("aperta da Pillow: andava fermata prima"))
    for f in (PF.controlla_byte, PF.prepara_foto):
        with pytest.raises(PF.FotoNonValida) as e:
            f(dati)
        assert e.value.codice == "formato" and e.value.stato is None and not e.value.peso


def test_solo_i_quattro_formati_dell_api_si_aprono():
    assert PF.FORMATI_APERTI == ("JPEG", "PNG", "WEBP", "GIF")
    for fmt, mt in (("JPEG", "image/jpeg"), ("PNG", "image/png"), ("WEBP", "image/webp"), ("GIF", "image/gif")):
        assert PF.prepara_foto(_img(fmt))[1] == mt


@pytest.mark.parametrize("lang", LINGUE)
def test_vision_tiff_e_bmp_400_formato_senza_consumare_il_limite(manda_con_db, monkeypatch, avvisi, registri, lang):
    ordine = _ordine(monkeypatch)
    ch = _claude_pieno(monkeypatch, [_call(VERA)])
    for dati in (_tiff_strisce(12_000_000), _salva(Image.new("RGB", (640, 480)), "BMP")):
        t0 = time.monotonic()
        st, d = manda_con_db(dati, lang=lang)
        assert st == 400 and d["codice"] == "foto_formato" and d["errore"] == PF.MESSAGGI["formato"][lang]
        assert d["foto_rimborsata"] is False and time.monotonic() - t0 < 2
    assert ordine == [] and ch == [] and avvisi == [] and registri == []


# ═══════════════════════ QUARTO GIRO — P2: mutanti X2, X3, X4 della verifica ═══════════════════════

def test_riempimento_ff_prima_di_ogni_scansione_non_nasconde_la_bomba(monkeypatch):
    """Mutante X2: 0xFF 0xFF è riempimento (libjpeg lo salta), non un marcatore. Una bomba con FF FF davanti a ogni
    SOS si ferma lo stesso; la stessa foto entro il tetto si decodifica (il riempimento è JPEG valido)."""
    def con_riempimento(d):
        assert d.count(b"\xff\xda") == _n_scansioni(d)            # nei dati compressi FF è sempre seguito da 00
        return d.replace(b"\xff\xda", b"\xff\xff\xda")
    ok = con_riempimento(_bomba_di_scansioni(20))
    assert PF.prepara_foto(ok)[1] == "image/jpeg"
    bomba = con_riempimento(_bomba_di_scansioni(3000))
    _nessuna_decodifica(monkeypatch)
    t0 = time.monotonic()
    with pytest.raises(PF.FotoNonValida) as e:
        PF.controlla_byte(bomba)
    assert e.value.codice == "non_supportata" and time.monotonic() - t0 < 1


class _Orologio:
    """Sostituisce il modulo time dentro preparazione_foto: monotonic() restituisce i valori dati, poi l'ultimo."""

    def __init__(self, *valori):
        self.valori = list(valori)

    def monotonic(self):
        return self.valori.pop(0) if len(self.valori) > 1 else self.valori[0]


def test_semaforo_pieno_al_massimo_una_riga_di_log_al_minuto(monkeypatch, capsys):
    """Mutante X3: il 503 per semaforo pieno non scrive una riga per ogni caso, ma una al minuto col totale."""
    monkeypatch.setattr(PF, "_occupato", {"n": 0, "ultimo_log": 0.0})
    ora = [1000.0]
    monkeypatch.setattr(PF, "time", type("T", (), {"monotonic": staticmethod(lambda: ora[0])}))
    for _ in range(30):
        PF._segna_occupato()
        ora[0] += 1.0                                              # 30 casi in 30 s
    righe = [r for r in capsys.readouterr().out.splitlines() if "[FOTO]" in r]
    assert len(righe) == 1 and "totale dall'avvio: 1)" in righe[0]
    ora[0] = 1000.0 + 61
    PF._segna_occupato()
    righe = [r for r in capsys.readouterr().out.splitlines() if "[FOTO]" in r]
    assert len(righe) == 1 and "totale dall'avvio: 31)" in righe[0]


@pytest.mark.parametrize("trascorsi, interrotta", [(9.5, False), (10.5, True)])
def test_tetto_di_tempo_della_decodifica_e_10_secondi(monkeypatch, trascorsi, interrotta):
    """Mutante X4: il tetto è 10 s dall'inizio della decodifica (orologio finto: la prima lettura dell'ora fissa
    l'inizio, le successive dicono quanto è passato)."""
    assert PF.TEMPO_MAX_DECODIFICA == 10.0
    monkeypatch.setattr(PF, "time", _Orologio(1000.0, 1000.0 + trascorsi))
    dati = _salva(Image.new("RGB", (3000, 2000), (5, 6, 7)), "JPEG")
    if interrotta:
        monkeypatch.setattr(PF, "_ricomprimi", lambda *a, **k: pytest.fail("interrotta solo alla ricompressione"))
        with pytest.raises(PF.FotoNonValida) as e:
            PF.prepara_foto(dati)
        assert e.value.codice == "non_supportata"
    else:
        assert PF.prepara_foto(dati)[1] == "image/jpeg"


def test_pillow_sempre_limitato_ai_quattro_formati(monkeypatch):
    """Mutante F7 (riscritto per il quarto giro): la firma si controlla prima, ma Pillow resta comunque limitato ai
    quattro formati (difesa in profondità: un plugin permissivo non gira mai su un file dell'utente)."""
    visti, vero = [], Image.open
    monkeypatch.setattr(Image, "open", lambda *a, **k: visti.append(k.get("formats")) or vero(*a, **k))
    for dati in (_img("PNG"), _img("GIF"), _img("WEBP"), _salva(Image.new("RGB", (3000, 2000)), "JPEG")):
        PF.prepara_foto(dati)
    assert visti and all(f == ("JPEG", "PNG", "WEBP", "GIF") for f in visti), visti


def test_commento_gif_mai_copiato_e_contato_nei_blocchi():
    """Il commento del GIF aveva un tetto suo (Pillow lo concatena: 40 000 sottoblocchi da 255 byte = 17 s su db4fac0).
    Cambiato di proposito (sesto giro): il commento non si copia più nel buffer ricostruito (Pillow non lo vede mai),
    quindi basta il tetto dei blocchi: 4000 sottoblocchi da 255 byte passano e costano poco, oltre 4096 no."""
    def con_commento(n):
        return _gif_prima_del_fotogramma(b"\x21\xfe" + (b"\xffc" + b"c" * 254) * min(n - 1, 100_000) + b"\x00")
    r = PF.ricostruisci(con_commento(4000))
    assert b"\x21\xfe" not in r.dati and len(r.dati) < 2000
    t0 = time.process_time()
    PF.prepara_foto(con_commento(4000))
    assert time.process_time() - t0 < 1
    with pytest.raises(PF.FotoNonValida) as e:
        PF.controlla_byte(con_commento(4097))
    assert e.value.codice == "non_supportata"
