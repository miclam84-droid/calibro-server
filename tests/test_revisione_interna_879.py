"""Revisione interna della PR #879 (chat-seguito-877), primo giro di correzione: P1 e P2.

P1  /v1/vision e lettura delle schede su Claude: foto controllata e preparata PRIMA della chiamata (tipo dai byte,
    orientamento EXIF, lato lungo ≤ 1568 px, peso sotto il limite dell'API con margine); foto vuota, non immagine,
    HEIC o enorme = errore dell'utente (400 onesto, niente avviso, niente Sentry). Immagini VERE generate in memoria.
P2-1 collaudo: «ok» solo se tutto il testo finale viene dal modello in prova (in test_chat_seguito_877).
P2-2 costo: cache al suo prezzo (in test_chat_seguito_877). P2-3 eccezione della foto non inghiottita.
P2-4 caffè: durate in ore e mantenimento contano, nessuna soglia di temperatura. P2-5 battito dello stream e pagina
    che non rifà la domanda su /chiedi dopo un evento. P2-6 limite giornaliero delle foto (atomico, Postgres vero).
P2-7 costo della lettura schede registrato una volta. P2-8 nessun rimando a regole assenti nelle istruzioni della foto.
P2-9 mutanti sopravvissuti del revisore.

Frasi sintetiche scritte apposta; AI SIMULATA, nessuna rete."""
import base64
import hashlib
import io
import json
import os
import re
import threading
import time
import urllib.error

import pytest
from PIL import Image

import ai
import ai_gateway as GW

try:
    import preparazione_foto as PF
except ImportError:           # sulla base ad6a2e1 il modulo non c'è: i test che lo usano devono essere rossi
    PF = None

from test_chat_mai_vuote import GIRO_VERO, VERA, _call  # noqa: F401
from haccp_t1_ambiente import pg_haccp  # noqa: F401
from test_revisione_interna_877_giro2 import api_client, avvisi, gpt  # noqa: F401

H, S = GW._MODEL_HAIKU, GW._MODEL_SONNET
LINGUE = ["it", "en", "es"]
RETE = urllib.error.URLError("rete finta giù")


# ═══════════════════════════════ immagini vere, in memoria ═══════════════════════════════

def _img(formato="JPEG", dim=(64, 48), modo="RGB", rumore=False, **k):
    if rumore:
        im = Image.frombytes(modo, dim, os.urandom(dim[0] * dim[1] * len(modo)))
    else:
        im = Image.new(modo, dim, (200, 120, 40, 128)[:len(modo)])
    buf = io.BytesIO()
    im.save(buf, formato, **k)
    return buf.getvalue()


def _jpeg_grande():
    """Foto del telefono: 4000×3000 con rumore, qualità 95 → molti MB (oltre il limite con margine)."""
    dati = _img("JPEG", (4000, 3000), rumore=True, quality=95)
    assert len(dati) > PF.LIMITE_BYTE_FOTO
    return dati


def _png_trasparente_grande():
    im = Image.new("RGBA", (2400, 1600), (0, 0, 0, 0))
    for x in range(0, 2400, 40):
        for y in range(0, 1600, 40):
            im.putpixel((x, y), (255, 0, 0, 255))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def _jpeg_ruotato():
    """200×100 con EXIF Orientation=6 (il telefono era girato): dopo la correzione deve essere 100×200."""
    im = Image.new("RGB", (200, 100), (10, 200, 10))
    exif = im.getexif()
    exif[0x0112] = 6
    buf = io.BytesIO()
    im.save(buf, "JPEG", exif=exif.tobytes())
    return buf.getvalue()


HEIC_FINTO = b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic" + b"\x00" * 200
NON_IMMAGINE = b"questo non e' un'immagine, e' testo qualsiasi " * 20


def _apri(dati):
    return Image.open(io.BytesIO(dati))


# ═══════════════════════════════ P1: preparazione della foto ═══════════════════════════════

def test_foto_piccola_passa_con_i_suoi_byte():
    dati = _img("PNG")
    assert PF.prepara_foto(dati) == (dati, "image/png")
    dati = _img("WEBP")
    assert PF.prepara_foto(dati) == (dati, "image/webp")
    dati = _img("GIF")
    assert PF.prepara_foto(dati)[1] == "image/gif"


def test_foto_grande_ridotta_e_ricompressa_sotto_il_limite():
    out, mt = PF.prepara_foto(_jpeg_grande())
    im = _apri(out)
    assert mt == "image/jpeg" and im.format == "JPEG" and max(im.size) <= PF.LATO_LUNGO_MAX
    assert len(out) <= PF.LIMITE_BYTE_FOTO and len(base64.b64encode(out)) <= PF.LIMITE_API_BASE64 // 2
    assert PF.LATO_LUNGO_MAX == 1568 and PF.LIMITE_API_BASE64 == 10_000_000


def test_png_con_trasparenza_resta_png_con_trasparenza():
    out, mt = PF.prepara_foto(_png_trasparente_grande())
    im = _apri(out)
    assert mt == "image/png" and im.mode == "RGBA" and max(im.size) <= PF.LATO_LUNGO_MAX
    assert im.getextrema()[3][0] == 0                       # il canale alfa c'è ancora


def test_orientamento_exif_applicato():
    out, mt = PF.prepara_foto(_jpeg_ruotato())
    assert mt == "image/jpeg" and _apri(out).size == (100, 200)


def test_formato_non_ammesso_rifiutato_anche_se_pillow_lo_leggerebbe():
    """Cambiato di proposito (revisione #879, quarto giro): BMP e TIFF non si convertono più, si rifiutano con
    «formato non supportato» prima di Pillow (il TIFF costava 28 s di CPU e 2,9 GB all'apertura)."""
    for fmt in ("BMP", "TIFF"):
        with pytest.raises(PF.FotoNonValida) as e:
            PF.prepara_foto(_img(fmt))
        assert e.value.codice == "formato"


@pytest.mark.parametrize("dati, codice", [(b"", "vuota"), (HEIC_FINTO, "formato"), (NON_IMMAGINE, "non_immagine"),
                                          (_img("JPEG")[:60], "non_immagine")],
                         ids=["vuota", "heic", "non_immagine", "jpeg_troncato"])
def test_foto_non_valida_errore_dell_utente(dati, codice):
    with pytest.raises(PF.FotoNonValida) as e:
        PF.prepara_foto(dati)
    assert e.value.codice == codice


def test_messaggi_onesti_in_tre_lingue_senza_pro():
    assert PF.MESSAGGI["formato"]["it"] == "Formato non supportato: usa JPEG o PNG."
    from routes import api as API
    tutti = [m for d in PF.MESSAGGI.values() for m in d.values()]
    for d in (API._LIMITE_FOTO_SUPERATO, API._LIMITE_FOTO_NON_VERIFICABILE, API._FOTO_RIFIUTATA):
        tutti += list(d.values())
    for m in tutti:
        assert "Pro" not in m, m        # la pagina tratta un errore con «Pro» come invito ad abbonarsi
    for c in PF.MESSAGGI:
        assert set(PF.MESSAGGI[c]) == set(LINGUE)


# ═══════════════════════════════ P1: /v1/vision ═══════════════════════════════

def _claude_pieno(monkeypatch, risposte):
    chiamate = []

    def call(model, messages, **k):
        chiamate.append({"model": model, "messages": messages, "system": k.get("system")})
        r = risposte[min(len(chiamate), len(risposte)) - 1]
        if isinstance(r, Exception):
            raise r
        return r, 1.0
    monkeypatch.setattr(GW, "_anthropic_call", call)
    return chiamate


@pytest.fixture
def registri(monkeypatch):
    """Le chiamate a errori_interni.registra (log protetto + Sentry): un errore dell'utente non ne fa nessuna."""
    import errori_interni
    visti = []
    vero = errori_interni.registra
    monkeypatch.setattr(errori_interni, "registra", lambda e, rif, contesto="": visti.append(contesto) or vero(
        e, rif, contesto))
    return visti


@pytest.fixture
def manda(api_client, monkeypatch):
    import routes.api as API
    monkeypatch.setattr(API, "_utente_da_token", lambda t: 7)
    monkeypatch.setattr(API, "DATABASE_URL", "")
    monkeypatch.setattr(GW, "_openai_call", lambda *x, **k: pytest.fail("OpenAI chiamato per l'Analisi foto"))

    def f(dati, lang="it", tipo="image/jpeg"):
        r = api_client.post(f"/v1/vision?lang={lang}", headers={"X-Token": "tok-finto"},
                            data={"immagine": (io.BytesIO(dati), "foto.jpg", tipo)},
                            content_type="multipart/form-data")
        return r.status_code, r.get_json()
    return f


def test_vision_foto_grande_arriva_ridotta_e_risponde(manda, monkeypatch, avvisi, registri):
    ch = _claude_pieno(monkeypatch, [_call(VERA)])
    st, d = manda(_jpeg_grande())
    assert st == 200 and d["analisi"] == VERA and [c["model"] for c in ch] == [S]
    src = ch[0]["messages"][0]["content"][0]["source"]
    assert src["media_type"] == "image/jpeg" and len(src["data"]) <= PF.LIMITE_API_BASE64 // 2
    assert max(_apri(base64.b64decode(src["data"])).size) <= 1568
    assert avvisi == [] and registri == []


def test_vision_png_trasparente_e_orientamento(manda, monkeypatch):
    ch = _claude_pieno(monkeypatch, [_call(VERA), _call(VERA)])
    assert manda(_png_trasparente_grande())[0] == 200
    assert ch[0]["messages"][0]["content"][0]["source"]["media_type"] == "image/png"
    assert manda(_jpeg_ruotato(), tipo="application/octet-stream")[0] == 200
    src = ch[1]["messages"][0]["content"][0]["source"]
    assert src["media_type"] == "image/jpeg" and _apri(base64.b64decode(src["data"])).size == (100, 200)


@pytest.mark.parametrize("lang", LINGUE)
@pytest.mark.parametrize("dati, tipo, codice", [(b"", "image/jpeg", "foto_vuota"),
                                                (HEIC_FINTO, "image/heic", "foto_formato"),
                                                (NON_IMMAGINE, "image/jpeg", "foto_non_immagine")],
                         ids=["vuota", "heic", "non_immagine"])
def test_vision_errori_dell_utente_400_senza_avviso_ne_sentry(manda, monkeypatch, avvisi, registri, gpt, lang, dati,
                                                             tipo, codice):
    ch = _claude_pieno(monkeypatch, [_call(VERA)])
    st, d = manda(dati, lang=lang, tipo=tipo)
    assert st == 400 and d["codice"] == codice and d["errore"] == PF.MESSAGGI[codice[5:]][lang]
    assert ch == [] and avvisi == [] and registri == [] and gpt == []


def test_vision_heic_messaggio_esatto(manda, monkeypatch):
    _claude_pieno(monkeypatch, [_call(VERA)])
    assert manda(HEIC_FINTO, tipo="image/heic")[1]["errore"] == "Formato non supportato: usa JPEG o PNG."


def test_vision_400_del_fornitore_non_e_servizio_non_disponibile(manda, monkeypatch, avvisi):
    err = urllib.error.HTTPError("u", 400, "Bad Request", {}, io.BytesIO(b"{}"))
    ch = _claude_pieno(monkeypatch, [err, err])
    st, d = manda(_img("PNG"))
    assert st == 422 and d["codice"] == "foto_rifiutata" and "non è disponibile" not in d["errore"]
    assert d["errore"].startswith("Non sono riuscito a leggere questa foto")
    assert avvisi == [GW.AVVISO_FOTO_RIFIUTATA] and d["rif"] in d["errore"] and [c["model"] for c in ch] == [S, H]


def test_vision_400_e_5xx_resta_non_raggiungibile(manda, monkeypatch, avvisi):
    err = urllib.error.HTTPError("u", 400, "Bad Request", {}, io.BytesIO(b"{}"))
    _claude_pieno(monkeypatch, [err, ValueError("Anthropic API 529: finto")])
    st, d = manda(_img("PNG"))
    assert st == 503 and d["codice"] == "ai_non_disponibile" and avvisi == [GW.AVVISO_FOTO_NON_RAGGIUNGIBILE]


def test_vision_eccezione_non_inghiottita(manda, monkeypatch, avvisi, capsys):
    """P2-3 (sonda s3): tipo dell'errore nel log, avviso al titolare col suo codice, codice nel messaggio."""
    monkeypatch.setattr(ai, "istruzioni_analisi_foto", lambda l: (_ for _ in ()).throw(KeyError("difetto finto")))
    _claude_pieno(monkeypatch, [_call(VERA)])
    st, d = manda(_img("PNG"))
    out = capsys.readouterr()
    assert st == 503 and "KeyError" in out.out + out.err and "difetto finto" not in json.dumps(d)
    assert avvisi == [GW.AVVISO_FOTO_ERRORE_INTERNO] and d["rif"] in d["errore"]


def test_vision_rifiuto_di_sonnet_con_testo_passa_a_haiku(manda, monkeypatch):
    """Mutante R3 del revisore: un rifiuto con testo leggibile non si mostra, si passa a Haiku."""
    ch = _claude_pieno(monkeypatch, [_call("Mi dispiace, non posso analizzare questa foto.", "refusal"),
                                     _call(VERA)])
    st, d = manda(_img("PNG"))
    assert st == 200 and d["analisi"] == VERA and [c["model"] for c in ch] == [S, H]


def test_vision_avviso_senza_testo_della_richiesta(manda, monkeypatch):
    """Mutante R10 del revisore: nel dettaglio dell'avviso solo modelli e stop_reason."""
    visti = []
    monkeypatch.setattr(GW, "avvisa_titolare", lambda codice, dettaglio="": visti.append(dettaglio) or "RIF1")
    _claude_pieno(monkeypatch, [RETE, RETE])
    manda(_img("PNG"))
    assert visti and all(ai.RICHIESTA_ANALISI_FOTO[l] not in visti[0] for l in LINGUE)


# ═══════════════════════════════ P2-6: limite giornaliero delle foto ═══════════════════════════════

class _CurPiano:
    def __init__(self):
        self.fatto = []

    def execute(self, sql, par=None):
        self.fatto.append(sql)

    def fetchone(self):
        return ("pro",)

    def close(self):
        pass


class _ConnPiano:
    def __init__(self):
        self.c = _CurPiano()

    def cursor(self):
        return self.c

    def commit(self):
        pass

    def rollback(self):
        pass


@pytest.fixture
def manda_con_db(api_client, monkeypatch):
    import routes.api as API
    monkeypatch.setattr(API, "_utente_da_token", lambda t: 7)
    monkeypatch.setattr(API, "DATABASE_URL", "postgres://finto")
    monkeypatch.setattr(API, "_get_conn", lambda: _ConnPiano())
    monkeypatch.setattr(API, "_release_conn", lambda c: None)

    def f(dati, lang="it"):
        r = api_client.post(f"/v1/vision?lang={lang}", headers={"X-Token": "tok-finto"},
                            data={"immagine": (io.BytesIO(dati), "foto.png", "image/png")},
                            content_type="multipart/form-data")
        return r.status_code, r.get_json()
    return f


@pytest.mark.parametrize("lang", LINGUE)
def test_limite_foto_superato_429_onesto_senza_chiamate(manda_con_db, monkeypatch, avvisi, lang):
    import routes.api as API
    monkeypatch.setattr(API, "consuma_foto_del_giorno", lambda cur, uid: (False, 7300))
    ch = _claude_pieno(monkeypatch, [_call(VERA)])
    st, d = manda_con_db(_img("PNG"), lang=lang)
    assert st == 429 and d["codice"] == "limite_foto_giornaliero" and d["limite"] == 30 and ch == [] and avvisi == []
    # secondo giro (P2, «1 ore»): il messaggio passa da messaggio_limite_foto (singolare/plurale) — cambiato di proposito
    assert d["errore"] == API.messaggio_limite_foto(lang, 7300)
    assert {"it": "fra circa 3 ore.", "en": "in about 3 hours.", "es": "en unas 3 horas."}[lang] in d["errore"]


def test_limite_foto_consumato_solo_per_foto_valide_e_prima_della_chiamata(manda_con_db, monkeypatch):
    import routes.api as API
    ordine = []
    monkeypatch.setattr(API, "consuma_foto_del_giorno", lambda cur, uid: ordine.append(("conta", uid)) or (True, None))
    ch = _claude_pieno(monkeypatch, [_call(VERA)])
    vero = GW.route_analisi_foto
    monkeypatch.setattr(GW, "route_analisi_foto", lambda *a, **k: ordine.append(("ai",)) or vero(*a, **k))
    assert manda_con_db(b"")[0] == 400 and ordine == []                    # foto vuota: non conta
    assert manda_con_db(_img("PNG"))[0] == 200 and ordine == [("conta", 7), ("ai",)] and len(ch) == 1


def test_limite_foto_non_verificabile_fail_closed(manda_con_db, monkeypatch):
    import routes.api as API
    monkeypatch.setattr(API, "consuma_foto_del_giorno", lambda cur, uid: (_ for _ in ()).throw(RuntimeError("db giù")))
    ch = _claude_pieno(monkeypatch, [_call(VERA)])
    st, d = manda_con_db(_img("PNG"))
    assert st == 503 and ch == [] and "db giù" not in json.dumps(d)


def test_limite_foto_atomico_su_postgres_vero(pg_haccp):
    """30 foto consentite su 40 richieste SIMULTANEE dello stesso account (UPSERT con il limite dentro); un altro
    account ha il suo contatore. Tabella locale_limiti dal file di migrazione vero (già in produzione dal 29/12)."""
    from haccp_t1_ambiente import SQL_COMANDO, esegui_file, nuovo_db, sql
    import routes.api as API
    nuova = nuovo_db(pg_haccp, "foto")
    esegui_file(nuova, SQL_COMANDO)
    esiti, barriera = [], threading.Barrier(40)

    def una():
        c = nuova()
        cur = c.cursor()
        barriera.wait()
        esiti.append(API.consuma_foto_del_giorno(cur, 7))
        c.commit()
        c.close()
    fili = [threading.Thread(target=una) for _ in range(40)]
    [t.start() for t in fili]
    [t.join() for t in fili]
    assert sum(1 for ok, _ in esiti if ok) == API.LIMITE_FOTO_AL_GIORNO == 30
    assert all(0 < att <= 86400 for ok, att in esiti if not ok)
    assert sql(nuova, "SELECT chiave, conteggio FROM locale_limiti") == [("foto:7", 30)]
    c = nuova()
    assert API.consuma_foto_del_giorno(c.cursor(), 8)[0] is True     # secondo giro: (True, finestra) per il rimborso
    c.commit()
    c.close()


def test_contatore_delle_foto_cancellato_con_l_account():
    src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "cancellazione_account.py"),
               encoding="utf-8").read()
    assert '"foto:" + uid' in src


# ═══════════════════════════════ P1 + P2-7 + R11: lettura delle schede su Claude ═══════════════════════════════

def test_lettura_schede_claude_prepara_la_foto(monkeypatch):
    monkeypatch.setenv(GW.LETTURA_FOTO_SCHEDE_VARIABILE, "claude")
    ch = _claude_pieno(monkeypatch, [{"content": [{"type": "text", "text": "[]"}], "usage": {}}])
    assert GW.route_vision(_jpeg_grande(), "estrai") == "[]"
    src = ch[0]["messages"][0]["content"][0]["source"]
    assert src["media_type"] == "image/jpeg" and max(_apri(base64.b64decode(src["data"])).size) <= 1568


@pytest.mark.parametrize("dati", [b"", HEIC_FINTO, NON_IMMAGINE], ids=["vuota", "heic", "non_immagine"])
def test_lettura_schede_claude_foto_non_valida_nessuna_chiamata(monkeypatch, dati):
    monkeypatch.setenv(GW.LETTURA_FOTO_SCHEDE_VARIABILE, "claude")
    ch = _claude_pieno(monkeypatch, [_call(VERA)])
    with pytest.raises(PF.FotoNonValida):
        GW.route_vision(dati, "estrai")
    assert ch == []


def test_lettura_schede_claude_analizza_foto_errore_onesto_senza_registro(monkeypatch, registri):
    import foto
    monkeypatch.setenv(GW.LETTURA_FOTO_SCHEDE_VARIABILE, "claude")
    ch = _claude_pieno(monkeypatch, [_call(VERA)])
    r = foto.analizza_foto(HEIC_FINTO, media_type="image/heic", lang="en")
    assert r["errore"] == PF.MESSAGGI["formato"]["en"] and ch == [] and registri == []


def test_lettura_schede_claude_riconosci_ingredienti_400(api_client, monkeypatch, registri):
    import utils
    monkeypatch.setenv(GW.LETTURA_FOTO_SCHEDE_VARIABILE, "claude")
    monkeypatch.setattr(utils, "entro_limite_ai_pubblico", lambda *a, **k: True)
    ch = _claude_pieno(monkeypatch, [_call(VERA)])
    r = api_client.post("/v1/menu/riconosci-ingredienti", data={"immagini": (io.BytesIO(HEIC_FINTO), "f.heic",
                                                                              "image/heic")},
                        content_type="multipart/form-data")
    assert r.status_code == 400 and r.get_json()["codice"] == "foto_formato" and ch == [] and registri == []


def test_lettura_schede_claude_sonnet_solo_col_permesso_del_limitatore(monkeypatch):
    """Mutante R11 del revisore: prima del ripiego su Sonnet si consulta il limitatore."""
    monkeypatch.setenv(GW.LETTURA_FOTO_SCHEDE_VARIABILE, "claude")
    ch = _claude_pieno(monkeypatch, [RETE, {"content": [{"type": "text", "text": "[]"}], "usage": {}}])
    with pytest.raises(urllib.error.URLError):
        GW.route_vision(_img("PNG"), "estrai", prima_del_ripiego=lambda: False)
    assert [c["model"] for c in ch] == [H]
    assert GW.route_vision(_img("PNG"), "estrai", prima_del_ripiego=lambda: True) == "[]"


class _RispostaHTTP:
    def __init__(self, corpo):
        self.corpo = corpo

    def read(self):
        return self.corpo

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_lettura_schede_claude_costo_registrato_una_volta(monkeypatch):
    """P2-7: una chiamata = una riga in ai_usage_log (prima «call» + «vision», con gli stessi token)."""
    monkeypatch.setenv(GW.LETTURA_FOTO_SCHEDE_VARIABILE, "claude")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "chiave-finta-del-test")
    corpo = json.dumps({"content": [{"type": "text", "text": "[]"}], "stop_reason": "end_turn",
                        "usage": {"input_tokens": 1000, "output_tokens": 10}}).encode()
    monkeypatch.setattr(GW.urllib.request, "urlopen", lambda req, timeout=None: _RispostaHTTP(corpo))
    righe = []
    monkeypatch.setattr(GW, "_log_db", lambda *a: righe.append(a))
    assert GW.route_vision(_img("PNG"), "estrai") == "[]"
    assert len(righe) == 1 and righe[0][4] == 1000


# ═══════════════════════════════ P2-4: caffè e latte, durate in ore ═══════════════════════════════

@pytest.mark.parametrize("testo", [
    "latte per il cappuccino lasciato a 25 °C per 6 ore", "latte del cappuccino 25 °C per 6 h",
    "leche para el café a 30 °C durante 5 horas", "leche del capuchino 30 °C durante 5 h",
    "milk for coffee held at 20 °C for 8 hours", "milk for the latte 20 °C for 8 h",
    "latte per il cappuccino mantenuto a 60 °C per 3 ore", "mantenimento a caldo del latte per il caffè 60 °C per 3 ore",
    "milk for the cappuccino kept hot at 60 °C for 3 hours", "leche para el café mantenida a 60 °C durante 3 horas",
    # durate in giorni senza parole di conservazione e senza temperatura da frigo (mutante R6 del revisore)
    "latte per il cappuccino a 30 °C per 2 giorni", "milk for the coffee at 25 °C for 2 days",
    "leche para el café a 25 °C durante 2 días", "latte per il macchiato a 20 °C per 1 settimana",
])
def test_conservazione_e_mantenimento_in_ore_e_giorni_restano_sicurezza(testo):
    assert ai.coppia_tempo_temperatura_a_rischio(testo)
    assert ai.frase_di_sicurezza(testo)


@pytest.mark.parametrize("testo", [
    "caffè latte 65 °C per 30 s", "estrazione 93 °C per 25 s, crema nocciola", "crema del caffè 70 °C per 2 min",
    "milk for the cappuccino steamed to 65 °C for 20 s",
    # nessuna soglia di temperatura: una temperatura bassa con una durata di preparazione non è conservazione
    # (prima la soglia di 10 °C senza fonte la prendeva; mutante R5 del revisore)
    "latte per il cappuccino 4 °C per 45 s", "milk for the cappuccino 4 °C for 30 s",
])
def test_preparazione_del_caffe_senza_soglie_di_temperatura(testo):
    assert not ai.coppia_tempo_temperatura_a_rischio(testo)


def test_nessuna_soglia_di_temperatura_nella_regola_della_conservazione():
    src = ai._CONSERVAZIONE_NELLA_FRASE.pattern
    assert "°" not in src and "10" not in src


# ═══════════════════════════════ P2-5: battito dello stream ═══════════════════════════════

def test_con_battito_manda_attesa_mentre_il_generatore_tace():
    import routes.chat as RC

    def lento():
        yield "a"
        time.sleep(0.35)
        yield "b"
    out = list(RC.con_battito(lento(), lambda: "BATTITO", intervallo=0.1))
    assert out[0] == "a" and out[-1] == "b" and out.count("BATTITO") >= 2


def test_con_battito_fa_risalire_l_eccezione():
    import routes.chat as RC

    def rotto():
        yield "a"
        raise KeyError("dentro lo stream")
    g = RC.con_battito(rotto(), lambda: "BATTITO", intervallo=0.1)
    assert next(g) == "a"
    with pytest.raises(KeyError):
        list(g)


def test_con_battito_chiusura_del_client_ferma_il_generatore():
    import routes.chat as RC
    chiuso = threading.Event()

    def infinito():
        try:
            while True:
                yield "x"
                time.sleep(0.01)
        finally:
            chiuso.set()
    g = RC.con_battito(infinito(), lambda: "B", intervallo=0.1)
    next(g)
    g.close()
    assert chiuso.wait(2)


def test_stream_della_chat_manda_il_battito_al_massimo_ogni_15_secondi():
    src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "routes", "chat.py"),
               encoding="utf-8").read()
    assert 'yield from con_battito(_gen_scelto(), lambda: sse({"tipo": "attesa"}))' in src
    assert GW.KEEPALIVE_STREAM == 15 and GW.KEEPALIVE_STREAM * 5 <= 75    # sotto il timer della pagina


def test_pagina_non_ripiega_su_chiedi_dopo_un_evento_dello_stream():
    """Il JS della pagina: ogni evento segna «ricevuto»; fallback() con «ricevuto» mostra l'errore onesto con
    Riprova e NON chiama inviaBloccante (/chiedi). Prova nel browser: test_revisione_interna_879_playwright."""
    src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates",
                            "chat-nuovo.html"), encoding="utf-8").read()
    fb = src[src.index("    function fallback(){"):src.index("    if(!window.fetch || !window.ReadableStream)")]
    assert fb.index("if(ricevuto){") < fb.index("inviaBloccante(domanda, payload);")
    blocco = fb[fb.index("if(ricevuto){"):fb.index("fallbackFatto = true;")]
    assert "inviaBloccante" not in blocco and "aggiungiErrore(" in blocco and "return;" in blocco
    ges = src[src.index("    function gestisci(ev){"):]
    assert ges.index("ricevuto = true;") < ges.index('if(ev.tipo === "token")')


# ═══════════════════════════════ P2-8: rimandi delle istruzioni della foto ═══════════════════════════════

IMPRONTA_FOTO = {
    "it": "33e1609d74a41207898f87153da1c8e7b44cae16ebd9d06f0d534a4c70506f1d",
    "en": "a40fe1e2fb7d295c7be06ad91cfa5aabf121866abccd97a9b732462621e1aa54",
    "es": "364698c89095cac7486da1cbfccc949b9f206dcf624352f439892c0e334e1e96",
}
RIMANDI = {
    "it": {"(regola sulla premessa)": "PREMESSA DELLA DOMANDA", "regola sui numeri-bersaglio": "Un numero-bersaglio",
           "regola sui valori di qualità": "VALORI DI QUALITÀ"},
    "en": {"(rule on the premise)": "PREMISE OF THE QUESTION", "rule on target numbers": "target number",
           "rule on quality values": "QUALITY VALUES"},
    "es": {"(regla sobre la premisa)": "PREMISA DE LA PREGUNTA", "regla sobre los números objetivo": "número objetivo",
           "regla sobre los valores de calidad": "VALORES DE CALIDAD"},
}


@pytest.mark.parametrize("lang", LINGUE)
def test_istruzioni_foto_ogni_rimando_trova_la_sua_regola(lang):
    ist = ai.istruzioni_analisi_foto(lang)
    for rimando, regola in RIMANDI[lang].items():
        if rimando in ist:
            assert regola in ist, (lang, rimando)
    assert next(iter(RIMANDI[lang])) in ist                       # il rimando della regola 12 c'è (e ora si risolve)
    numeri = sorted(int(m.group(1)) for m in re.finditer(r"(?m)^(\d+)\. ", ist))
    assert numeri == [5, 12, 13, 14, 15]


def test_istruzioni_foto_parita_e_impronta():
    numeri = {l: [int(m.group(1)) for m in re.finditer(r"(?m)^(\d+)\. ", ai.istruzioni_analisi_foto(l))]
              for l in LINGUE}
    assert numeri["it"] == numeri["en"] == numeri["es"]
    for l in LINGUE:
        assert getattr(ai, "REGOLA_PREMESSA" + {"it": "", "en": "_EN", "es": "_ES"}[l]) in ai.istruzioni_analisi_foto(l)
        assert hashlib.sha256(ai.istruzioni_analisi_foto(l).encode("utf-8")).hexdigest() == IMPRONTA_FOTO[l], l


def test_impronta_delle_istruzioni_della_chat_invariata():
    import collaudo_esteso as C
    assert C.impronta_testo_sha256("attuale") == "54cfe534064cd7b6e487dae5351fa343c30708d8b12241e8490901bfbd72a90e"


def test_banco_di_prova_cache_al_suo_prezzo_e_nessuna_stima_per_eccesso():
    """P2-2 per classe: il banco di prova (#878, unito nel ramo) usava la stessa «stima per eccesso» falsa."""
    import banco_prova as B
    assert B.costo_stimato(S, 1_000_000, 0, cache_scritti=1_000_000) == pytest.approx(2.5)
    assert B.costo_stimato(S, 1_000_000, 0, cache_letti=1_000_000) == pytest.approx(0.2)
    assert B.costo_stimato(S, 1_000_000, 0) == pytest.approx(2.0)
    radice = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for f in ("banco_prova.py", os.path.join("routes", "banco_prova.py"), os.path.join("templates",
                                                                                         "admin-banco-prova.html")):
        assert "per eccesso" not in open(os.path.join(radice, f), encoding="utf-8").read().replace(
            "«stima per eccesso»", ""), f
