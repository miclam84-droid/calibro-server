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
    """Gli altri decoder di Pillow (ICO, PSD, EPS con Ghostscript…) non girano su un file dell'utente."""
    with pytest.raises(PF.FotoNonValida) as e:
        PF.prepara_foto(_salva(Image.new("RGB", (64, 64)), "ICO"))
    assert e.value.codice == "non_immagine"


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
    """exif_transpose lavora sull'immagine già ridotta (prima copiava l'immagine intera)."""
    from PIL import ImageOps
    viste = []
    vero = ImageOps.exif_transpose
    monkeypatch.setattr(ImageOps, "exif_transpose", lambda im, **k: viste.append(im.size) or vero(im, **k))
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


def test_foto_non_valida_dopo_il_conteggio_rimborsata(manda_con_db, monkeypatch, avvisi, registri):
    ordine = _ordine(monkeypatch)
    st, d = manda_con_db(HEIC_FINTO)
    assert st == 400 and ordine == ["conta", "prepara", ("rimborso", 7, "FIN")] and avvisi == [] and registri == []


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
