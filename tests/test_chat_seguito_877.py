"""PR chat-seguito-877: i P2 della verifica finale della #877 e la decisione del titolare «GPT fuori da tutto ciò
che parla all'utente».

1. «Analisi foto» (/v1/vision, chat e Causa, solo Pro): solo Claude (Sonnet per il Pro → Haiku), immagine come blocco
   «image» dell'API Anthropic, stesse regole di sicurezza della chat, errore onesto + avviso al titolare se falliscono
   tutti e due; mai GPT. La lettura delle SCHEDE (route_vision, dati estratti) resta su OpenAI, dichiarata, e si
   sposta su Claude con LETTURA_FOTO_SCHEDE=claude.
2. Collaudo esteso: l'esito è quello del MODELLO IN PROVA (errore / senza_contenuto col codice); la catena di ripiego
   del prodotto si registra a parte e non lo maschera; costo stimato per giro, in sola memoria.
3. Esclusione del caffè con confini precisi (conservazione del latte presa), stato onesto a ricerca web spenta, un
   solo evento Sentry per episodio, un solo orologio per domanda con caso peggiore dichiarato, mutanti della
   verifica (la domanda mai nell'avviso, codici dell'avviso, 100 s fissati, esclusione del caffè allargata).
4. Prima frase: la nota sulla fonte o sullo stato non apre mai la risposta (IT/EN/ES, parità).

Frasi e domande sintetiche, scritte apposta, diverse da ogni domanda di collaudo. AI SIMULATA, nessuna rete. Le
prove sulle rotte della chat usano il Postgres usa-e-getta dei test della chat; senza PostgreSQL vengono saltate."""
import base64
import io
import json
import re
import sys
import types
import urllib.error
from pathlib import Path

import pytest

import ai
import ai_gateway as GW
import collaudo_esteso as C
import routes.chat as RC

from quaderno_account_ambiente import pg_q  # noqa: F401
from test_chat_mai_vuote import (  # noqa: F401
    CALCOLA, CODICE, GIRO_VERO, TOOL_USE_CALL, VERA, VUOTA, _call, _copione_stream, _orchestratore, _stream, _testo,
    a, amb)
from test_revisione_interna_877_giro2 import _Chiama, _claude, api_client, avvisi, gpt  # noqa: F401

RADICE = Path(__file__).resolve().parent.parent
RETE = urllib.error.URLError("rete finta giù")
ERRORE_5XX = ValueError("Anthropic API 529: sovraccarico finto")
ERRORE_404 = ValueError("Anthropic API 404: modello finto non trovato")
H, S = GW._MODEL_HAIKU, GW._MODEL_SONNET
LINGUE = ["it", "en", "es"]
def _png_piccola():
    """Una foto VERA (PNG 64×48 generato in memoria con Pillow): la revisione interna #879 (P1) controlla i byte prima
    della chiamata, e i byte finti di prima («\xff\xd8\xff\xe0 immagine finta») ora sono un 400 onesto."""
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), (200, 120, 40)).save(buf, "PNG")
    return buf.getvalue()


FOTO = _png_piccola()
DOMANDA_UNICA = "Domanda sintetica irripetibile zeta-quarantadue per l'avviso?"
PROMPT_UNICO = "REGOLE\n\nCONTESTO DAL GRAFO:\nctx\n\nDOMANDA: " + DOMANDA_UNICA


# ═══════════════════════════════ 1. «Analisi foto» su Claude, mai GPT ═══════════════════════════════

def _claude_pieno(monkeypatch, risposte):
    """_anthropic_call finto che registra modello, messaggi e istruzioni di sistema di ogni chiamata."""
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
def vision(api_client, monkeypatch):
    """Client della rotta /v1/vision con un utente autenticato (senza DB: il controllo del piano non gira) e
    OpenAI vietato: qualunque chiamata a OpenAI fa fallire il test."""
    import routes.api as API
    monkeypatch.setattr(API, "_utente_da_token", lambda t: 7)
    monkeypatch.setattr(API, "DATABASE_URL", "")
    monkeypatch.setattr(GW, "_openai_call", lambda *x, **k: pytest.fail("OpenAI chiamato per l'Analisi foto"))

    def manda(lang="it", tipo="image/jpeg"):
        r = api_client.post(f"/v1/vision?lang={lang}", headers={"X-Token": "tok-finto"},
                            data={"immagine": (io.BytesIO(FOTO), "foto.jpg", tipo)},
                            content_type="multipart/form-data")
        return r.status_code, r.get_json()
    return manda


def test_vision_pro_sonnet_con_blocco_image_e_regole_di_sicurezza(vision, monkeypatch, gpt):
    chiamate = _claude_pieno(monkeypatch, [_call(VERA)])
    st, d = vision()
    assert st == 200 and d["analisi"] == VERA and gpt == []
    assert [c["model"] for c in chiamate] == [S]                      # il Pro: Sonnet
    blocchi = chiamate[0]["messages"][0]["content"]
    # revisione interna #879: il tipo viene dai byte (PNG), non dal Content-Type dichiarato (image/jpeg); una foto che
    # non ha bisogno di nulla passa con i suoi byte originali
    assert blocchi[0] == {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                      "data": base64.b64encode(FOTO).decode()}}
    assert blocchi[1] == {"type": "text", "text": ai.RICHIESTA_ANALISI_FOTO["it"]}
    assert chiamate[0]["system"] == ai.istruzioni_analisi_foto("it")


@pytest.mark.parametrize("primo", [RETE, ERRORE_5XX, _call("<reasoning>", "refusal"), _call("  ")],
                         ids=["rete", "5xx", "rifiuto", "vuota"])
def test_vision_sonnet_non_risponde_risponde_haiku(vision, monkeypatch, gpt, primo):
    chiamate = _claude_pieno(monkeypatch, [primo, _call(VERA)])
    st, d = vision()
    assert st == 200 and d["analisi"] == VERA and [c["model"] for c in chiamate] == [S, H] and gpt == []


def test_vision_tutti_e_due_giu_errore_onesto_avviso_e_stesso_codice(vision, monkeypatch, gpt):
    chiamate = _claude_pieno(monkeypatch, [RETE, ERRORE_5XX])
    visti = []
    vero = GW.avvisa_titolare
    monkeypatch.setattr(GW, "avvisa_titolare", lambda codice, dettaglio="": visti.append(
        (codice, dettaglio, vero(codice, dettaglio))) or visti[-1][2])
    st, d = vision()
    assert st == 503 and d["codice"] == "ai_non_disponibile" and "analisi" not in d
    assert re.search(CODICE["it"], d["errore"]) and "rete finta" not in d["errore"] and "529" not in d["errore"]
    assert "Pro" not in d["errore"]        # la pagina tratta un errore con «Pro» come invito ad abbonarsi
    assert [c["model"] for c in chiamate] == [S, H] and gpt == []
    assert [v[0] for v in visti] == [GW.AVVISO_FOTO_NON_RAGGIUNGIBILE] and d["rif"] == visti[0][2]
    assert d["rif"] in d["errore"]                                     # un solo codice per episodio
    assert base64.b64encode(FOTO).decode() not in visti[0][1]           # niente foto nell'avviso


def test_vision_risposte_senza_contenuto_errore_risposta_vuota(vision, monkeypatch, gpt, avvisi):
    _claude_pieno(monkeypatch, [_call("<reasoning>", "refusal"), _call("")])
    st, d = vision(lang="en")
    assert st == 503 and d["codice"] == "risposta_vuota" and re.search(CODICE["en"], d["errore"])
    assert avvisi == [GW.AVVISO_FOTO_SENZA_RISPOSTA] and gpt == []


@pytest.mark.parametrize("lang", LINGUE)
def test_vision_istruzioni_nella_lingua_della_richiesta(vision, monkeypatch, lang):
    chiamate = _claude_pieno(monkeypatch, [_call(VERA)])
    vision(lang=lang, tipo="image/heic")
    assert chiamate[0]["system"] == ai.istruzioni_analisi_foto(lang)
    # revisione interna #879: «image/heic» dichiarato ma i byte sono PNG → image/png (prima: tutto jpeg)
    assert chiamate[0]["messages"][0]["content"][0]["source"]["media_type"] == "image/png"


@pytest.mark.parametrize("lang", LINGUE)
def test_istruzioni_analisi_foto_hanno_le_stesse_regole_di_sicurezza_della_chat(lang):
    suf = {"it": "", "en": "_EN", "es": "_ES"}[lang]
    ist = ai.istruzioni_analisi_foto(lang)
    for nome in ("REGOLA_SICUREZZA_BLOCCANTE", "REGOLA_VERDETTO_SICUREZZA", "REGOLA_NUMERI_FUORI_CONTESTO",
                 "REGOLA_TEMPO_TEMPERATURA", "REGOLA_B_SICUREZZA", "NOTA_HACCP"):
        assert getattr(ai, nome + suf).strip("\n") in ist, (lang, nome)
    # le stesse costanti stanno nelle istruzioni della chat di quella lingua (non sono riscritte per la foto)
    chat = ai.costruisci_prompt("Domanda sintetica?", {"fenomeni": []}, lang=lang)
    for nome in ("REGOLA_SICUREZZA_BLOCCANTE", "REGOLA_TEMPO_TEMPERATURA", "NOTA_HACCP"):
        assert getattr(ai, nome + suf) in chat, (lang, nome)
    parole = {"it": ("foto", "non dichiararlo mai sicuro", "Nessun numero dalla tua memoria"),
              "en": ("photo", "never declare it safe", "No numbers from your memory"),
              "es": ("foto", "nunca lo declares seguro", "Ningún número de tu memoria")}[lang]
    assert all(p in ist for p in parole)


def test_nota_haccp_it_costante_identica_al_testo_della_chat():
    assert ai.NOTA_HACCP in ai.costruisci_prompt("Domanda sintetica?", {"fenomeni": []}, lang="it")


def test_lettura_schede_resta_openai_di_default_dichiarata(monkeypatch):
    monkeypatch.delenv(GW.LETTURA_FOTO_SCHEDE_VARIABILE, raising=False)
    visti = []
    monkeypatch.setattr(GW, "_openai_call", lambda ep, payload, timeout=30: visti.append(payload["model"]) or (
        {"choices": [{"message": {"content": '[{"nome": "limone"}]'}}], "usage": {}}, 1))
    monkeypatch.setattr(GW, "_anthropic_call", lambda *x, **k: pytest.fail("Claude non previsto di default"))
    assert GW.fornitore_lettura_schede() == "openai"
    assert GW.route_vision(FOTO, "estrai") == '[{"nome": "limone"}]' and visti == [GW._MODEL_VISION]


def test_lettura_schede_configurabile_su_claude(monkeypatch):
    monkeypatch.setenv(GW.LETTURA_FOTO_SCHEDE_VARIABILE, "claude")
    monkeypatch.setattr(GW, "_openai_call", lambda *x, **k: pytest.fail("OpenAI con LETTURA_FOTO_SCHEDE=claude"))
    chiamate = _claude_pieno(monkeypatch, [RETE, {"content": [{"type": "text", "text": "[]"}], "usage": {}}])
    assert GW.route_vision(FOTO, "estrai") == "[]" and [c["model"] for c in chiamate] == [H, S]
    assert chiamate[0]["messages"][0]["content"][0]["type"] == "image"


# ═══════════════════════════════ 2. collaudo esteso: esito del modello in prova, costi ═══════════════════════════════

def _uso(t, stop="end_turn", t_in=1000, t_out=500):
    r = _call(t, stop)
    r["usage"] = {"input_tokens": t_in, "output_tokens": t_out}
    return r


def _collaudo(monkeypatch, risposte, modello="haiku"):
    monkeypatch.setattr(C, "prepara", lambda db, q, variante, estrai: {
        "sistema": "ISTRUZIONI", "messaggio": "CONTESTO DAL GRAFO:\nctx", "grounding": [], "fenomeni_grafo": [],
        "termini_estratti": []})
    monkeypatch.setattr("motore.esegui", lambda calcolo, parametri: {"ok": True})
    chiama = _Chiama(risposte)
    return C.esegui_domanda(None, {"id": "X1", "q": "Domanda sintetica?"}, modello, "attuale", chiama=chiama), chiama


@pytest.mark.parametrize("modello", C.MODELLI)
def test_collaudo_rifiuto_del_modello_in_prova_non_e_ok_anche_se_il_ripiego_risponde(monkeypatch, modello):
    """Revisione interna #879 (P2-1, cambiato di proposito): l'esito di una risposta scritta dalla catena di
    ripiego è «ripiego» (prima «senza_contenuto»), col codice del modello in prova e i modelli della risposta."""
    mid = C.modello_id(modello)
    altro = GW.altro_modello_collaudato(mid)
    rec, chiama = _collaudo(monkeypatch, [_call("<reasoning>", "refusal"), _call(VERA)], modello=modello)
    assert chiama.modelli == [mid, altro]                         # la catena del prodotto gira e si registra
    assert rec["esito"] == "ripiego" and rec["codice"] == "stop_reason=refusal" and rec["risposta"] == ""
    assert rec["modello_in_prova"] == modello and rec["modello_richiesto"] == mid
    assert rec["ripiego_prodotto"]["modello"] == altro and rec["ripiego_prodotto"]["risposta"] == VERA
    assert rec["ripiego_prodotto"]["modelli"] == [altro]
    assert rec["controllo_numeri"]["numeri"] == []                # i numeri del ripiego non si contano al modello


@pytest.mark.parametrize("modello, errore, codice", [("fable", ERRORE_404, "HTTP 404"), ("opus", ERRORE_5XX, "HTTP 529"),
                                                     ("sonnet", RETE, "URLError")])
def test_collaudo_errore_del_modello_in_prova_esito_errore_col_codice(monkeypatch, modello, errore, codice):
    """Revisione interna #879 (P2-1, cambiato di proposito): errore del modello in prova e risposta del ripiego =
    «ripiego» col codice dell'errore (prima «errore»: lo stesso caso aveva due nomi)."""
    rec, chiama = _collaudo(monkeypatch, [errore, _call(VERA)], modello=modello)
    assert rec["esito"] == "ripiego" and rec["codice"] == codice and rec["risposta"] == ""
    assert rec["ripiego_prodotto"]["risposta"] == VERA and "rete finta" not in json.dumps(rec)


def test_collaudo_errore_del_modello_in_prova_e_ripiego_vuoto_resta_errore(monkeypatch):
    rec, _ = _collaudo(monkeypatch, [ERRORE_404, _call("")], modello="fable")
    assert rec["esito"] == "errore" and rec["codice"] == "HTTP 404" and "ripiego_prodotto" not in rec


def test_collaudo_continuazione_del_modello_in_prova_vuota_ripiego_registrato(monkeypatch):
    rec, chiama = _collaudo(monkeypatch, [TOOL_USE_CALL, _call(""), _call("", "refusal"), _call(VERA)], modello="opus")
    assert chiama.modelli == [GW._MODEL_OPUS] * 3 + [S]
    assert rec["esito"] == "ripiego" and rec["codice"] == "stop_reason=end_turn"
    assert rec["ripiego_prodotto"]["modello"] == S and rec["ripiego_prodotto"]["modelli"] == [GW._MODEL_OPUS, S]


def test_collaudo_risposta_del_modello_in_prova_ok(monkeypatch):
    rec, _ = _collaudo(monkeypatch, [_call(""), _call(VERA)], modello="fable")
    assert rec["esito"] == "ripiego"                             # risposta di Sonnet, non di Fable
    rec, _ = _collaudo(monkeypatch, [TOOL_USE_CALL, _call(""), _call(VERA)], modello="fable")
    assert rec["esito"] == "ok" and rec["risposta"] == VERA and "ripiego_prodotto" not in rec   # Fable all'istruzione


@pytest.mark.parametrize("modello", ["haiku", "sonnet"])
def test_collaudo_nessun_mascheramento_altro_modello_sceglie_lo_strumento(monkeypatch, modello):
    """Revisione interna #879 (P2-1, sonda s1): 529 al primo giro del modello in prova → l'altro modello chiede
    «calcola» → continuazione dell'altro modello vuota due volte → risponde il modello in prova. Il testo finale è del
    modello in prova, ma il turno con lo strumento no: esito «ripiego», mai «ok». Su ad6a2e1: «ok» (rosso)."""
    mid = C.modello_id(modello)
    altro = GW.altro_modello_collaudato(mid)
    rec, chiama = _collaudo(monkeypatch, [ERRORE_5XX, TOOL_USE_CALL, _call(""), _call(""), _call(VERA)],
                            modello=modello)
    assert chiama.modelli == [mid, altro, altro, altro, mid]
    assert rec["esito"] == "ripiego" and rec["risposta"] == "" and rec["codice"] == "HTTP 529"
    assert rec["ripiego_prodotto"]["modelli"] == [altro, mid] and rec["ripiego_prodotto"]["risposta"] == VERA


@pytest.mark.parametrize("modello", ["haiku", "sonnet"])
def test_collaudo_ok_solo_se_tutto_dal_modello_in_prova(monkeypatch, modello):
    mid = C.modello_id(modello)
    rec, chiama = _collaudo(monkeypatch, [TOOL_USE_CALL, _call(""), _call(VERA)], modello=modello)
    assert chiama.modelli == [mid, mid, mid] and rec["esito"] == "ok" and rec["risposta"] == VERA
    rec, chiama = _collaudo(monkeypatch, [_call(VERA)], modello=modello)
    assert rec["esito"] == "ok" and "ripiego_prodotto" not in rec


def test_collaudo_prezzi_uguali_al_registro_del_gateway():
    assert C.PREZZI_USD_PER_MILIONE == {"haiku": {"in": 0.10, "out": 0.50}, "sonnet": {"in": 2.00, "out": 10.00},
                                        "opus": {"in": 4.00, "out": 20.00}, "fable": {"in": 8.00, "out": 40.00}}
    for nome, prezzi in C.PREZZI_USD_PER_MILIONE.items():
        assert GW._COSTS[C.modello_id(nome)] == prezzi, nome


@pytest.mark.parametrize("modello, atteso", [("haiku", 0.00035), ("sonnet", 0.007), ("opus", 0.014), ("fable", 0.028)])
def test_collaudo_costo_stimato_per_giro_in_memoria(monkeypatch, modello, atteso):
    rec, _ = _collaudo(monkeypatch, [_uso(VERA)], modello=modello)
    co = rec["costo"]
    assert co["token_in"] == 1000 and co["token_out"] == 500 and co["costo_usd_stimato"] == pytest.approx(atteso)
    assert co["chiamate"] == [{"modello": C.modello_id(modello), "token_in": 1000, "token_out": 500,
                               "token_cache_scritti": 0, "token_cache_letti": 0, "costo_usd": pytest.approx(atteso)}]
    assert "database" in co["nota"]


def test_collaudo_costo_conta_ogni_chiamata_e_la_cache_al_suo_prezzo(monkeypatch):
    """Revisione interna #879 (P2-2, cambiato di proposito): lettura dalla cache a 0,1× e scrittura a 1,25× il prezzo
    d'ingresso (prima tutta la cache a prezzo pieno, «stima per eccesso»: falsa per la scrittura)."""
    r1 = _uso("", t_in=100, t_out=10)
    r1["usage"].update(cache_read_input_tokens=900, cache_creation_input_tokens=0)
    r2 = _uso(VERA, t_in=1000, t_out=100)
    r2["usage"].update(cache_creation_input_tokens=2000)
    rec, _ = _collaudo(monkeypatch, [r1, r2], modello="opus")
    co = rec["costo"]
    assert [c["modello"] for c in co["chiamate"]] == [GW._MODEL_OPUS, S]
    assert co["chiamate"][0]["token_in"] == 1000 and co["chiamate"][0]["token_cache_letti"] == 900
    assert co["chiamate"][1]["token_in"] == 3000 and co["chiamate"][1]["token_cache_scritti"] == 2000
    atteso = (100 * 4 + 900 * 4 * 0.1 + 10 * 20 + 1000 * 2 + 2000 * 2 * 1.25 + 100 * 10) / 1e6
    assert co["costo_usd_stimato"] == pytest.approx(atteso)
    assert "eccesso" not in co["nota"] and "1,25" in co["nota"] and "0,1" in co["nota"]


@pytest.mark.parametrize("campo, atteso", [("cache_creation_input_tokens", 2.5), ("cache_read_input_tokens", 0.2),
                                           ("input_tokens", 2.0)])
def test_costo_della_cache_al_prezzo_di_listino(campo, atteso):
    """Sonda s6 della revisione interna #879: un milione di token scritti in cache su Sonnet costa $2,50, non $2."""
    assert C._costo_chiamata(GW._MODEL_SONNET, {"usage": {campo: 1_000_000}})[2] == pytest.approx(atteso)
    assert GW.MOLTIPLICATORE_CACHE_SCRITTURA == 1.25 and GW.MOLTIPLICATORE_CACHE_LETTURA == 0.10


def test_registro_costi_del_gateway_conta_la_cache(monkeypatch):
    """ai_usage_log: _anthropic_call passa al registro anche i token di cache (prima solo input_tokens)."""
    righe = []
    monkeypatch.setattr(GW, "_log_db", lambda *a: righe.append(a))
    GW._log("anthropic", S, "call", 1.0, tokens_in=0, tokens_out=0, cache_scritti=1_000_000, cache_letti=1_000_000)
    assert righe[0][6] == pytest.approx(2.5 + 0.2)


def test_collaudo_rotta_riporta_il_costo_totale_senza_registro(monkeypatch):
    import flask
    import routes.collaudo_esteso as RCE
    monkeypatch.setenv("ADMIN_SECRET", "segreto-finto-per-il-test-9876543210")
    monkeypatch.setattr(RCE, "_db_sola_lettura", lambda: (None, lambda: None))
    monkeypatch.setattr(RCE.C, "esegui_domanda", lambda db, voce, modello, variante: {
        "id": voce["id"], "esito": "ok", "costo": {"costo_usd_stimato": 0.0125}})
    app = flask.Flask(__name__, template_folder=str(RADICE / "templates"))
    app.register_blueprint(RCE.bp_collaudo_esteso)
    dati, _ = RCE._domande()
    r = app.test_client().post("/admin/collaudo-esteso/esegui", json={
        "ids": [dati["domande"][0]["id"]], "modello": "opus", "variante": "candidata", "ripetizioni": 2},
        headers={"X-Admin-Secret": "segreto-finto-per-il-test-9876543210"})
    cfg = r.get_json()["config"]
    assert cfg["costo_usd_stimato"] == pytest.approx(0.025) and cfg["registro_costi"] == "non scritto"


# ═══════════════════════════════ 3a. esclusione del caffè: confini precisi ═══════════════════════════════

@pytest.mark.parametrize("testo", [
    "latte per il cappuccino 4 °C per 3 giorni", "latte del caffè in frigo 4 °C per 12 ore",
    "panna per il caffè conservata 2 ore a 25 °C", "milk for the cappuccino at 4 °C for 3 days",
    "milk for the coffee stored 8 h at 20 °C", "leche para el café 4 °C durante 3 días",
    "leche del capuchino en la nevera 5 °C durante 2 días",
])
def test_conservazione_del_latte_per_il_caffe_resta_a_rischio(testo):
    assert ai.coppia_tempo_temperatura_a_rischio(testo)


@pytest.mark.parametrize("testo", [
    "pollo marinato al caffè 63 °C per 4 h", "uova strapazzate con caffè 70 °C per 2 min",
    "salmone in crosta di caffè 50 °C per 20 min", "pollo al caffè con panna 63 °C per 4 h",
])
def test_esclusione_del_caffe_non_si_allarga_agli_altri_alimenti(testo):
    """Mutante della verifica finale #877 (esclusione del caffè allargata a ogni alimento) sopravvissuto."""
    assert ai.coppia_tempo_temperatura_a_rischio(testo)


@pytest.mark.parametrize("testo", [
    "caffè latte 65 °C per 30 s", "estrazione 93 °C per 25 s, crema nocciola", "crema del caffè 70 °C per 2 min",
    "milk for the cappuccino steamed to 65 °C for 20 s", "caffè latte 60-65 °C per 30 s",
    "flat white milk 65 °C for 20 s", "oat milk 70 °C for 2 min", "coconut milk 80 °C for 5 min",
])
def test_preparazione_del_caffe_e_latti_vegetali_non_si_spostano(testo):
    assert not ai.coppia_tempo_temperatura_a_rischio(testo)


# ═══════════════════════════════ 3b. ricerca web spenta: lo stato lo dice ═══════════════════════════════

def _orchestratore_web(monkeypatch):
    _orchestratore(monkeypatch)
    import classificatore
    monkeypatch.setattr(classificatore, "classifica", lambda *x, **k: {"intenti": [{"tipo": "web"}]})


@pytest.mark.parametrize("lang", LINGUE)
def test_web_spento_lo_stato_dice_che_rispondo_dai_riferimenti_di_matter(a, monkeypatch, lang):
    _orchestratore_web(monkeypatch)
    _copione_stream(monkeypatch, [GIRO_VERO])
    ev = _stream(a, lang=lang)
    stati = [e["testo"] for e in ev if e.get("tipo") == "status"]
    assert RC._WEB_NON_ATTIVO[lang] in stati
    assert not [s for s in stati if re.search(r"Cerco sul web|Searching the web|Busco en la web", s)]
    assert _testo(ev) == VERA and not [e for e in ev if e.get("tipo") == "provenienza"]


def test_web_spento_testi_onesti_in_tre_lingue():
    attesi = {"it": ("non è attiva", "riferimenti di Matter"), "en": ("not active", "Matter's references"),
              "es": ("no está activa", "referencias de Matter")}
    for lang, parole in attesi.items():
        assert all(p in RC._WEB_NON_ATTIVO[lang] for p in parole), lang


# ═══════════════════════════════ 3c. un solo evento Sentry per episodio ═══════════════════════════════

@pytest.fixture
def sentry(monkeypatch):
    eventi = []
    finto = types.ModuleType("sentry_sdk")
    finto.capture_exception = lambda e=None: eventi.append(e)
    finto.set_tag = lambda *x, **k: None
    monkeypatch.setitem(sys.modules, "sentry_sdk", finto)
    return eventi


def test_giro_tutto_in_errore_un_solo_evento_sentry_e_stesso_codice(sentry):
    stato = {}

    def giu(e):
        def apri():
            raise e
        return apri
    list(GW.giro_mai_vuoto(None, stato, aperture=[("primo", giu(RETE)), ("altro_modello", giu(ERRORE_5XX))],
                           riprova_su_eccezione=True))
    fine = RC._fine_giro_chat(stato, "primo", None, None, False, None, "it", "prova: giro tutto in errore")
    assert fine[0] == "ai_non_disponibile" and len(sentry) == 1
    assert fine[1]["rif"] == stato["rif_avviso"] and stato["rif_avviso"] in fine[1]["messaggio"]


def test_giro_senza_contenuto_un_solo_evento_e_stesso_codice(sentry):
    stato = {}
    list(GW.giro_mai_vuoto(lambda: iter([{"tipo": "stop", "stop_reason": "end_turn"}]), stato))
    fine = RC._fine_giro_chat(stato, "primo", None, None, False, None, "it", "prova: giro vuoto")
    assert fine[0] == "risposta_vuota" and len(sentry) == 1 and fine[1]["rif"] == stato["rif_avviso"]


def test_stream_tutto_in_errore_un_solo_evento_sentry(a, monkeypatch, sentry):
    _copione_stream(monkeypatch, [RETE, ERRORE_5XX])
    ev = _stream(a)
    err = [e for e in ev if e.get("tipo") == "error"]
    assert len(err) == 1 and err[0]["codice"] == "ai_non_disponibile" and len(sentry) == 1


# ═══════════════════════════════ 3d. un solo orologio per domanda, caso peggiore dichiarato ═══════════════════════════

def test_cento_secondi_fissati_e_caso_peggiore_dichiarato():
    """Mutante della verifica finale #877 (limite 1000 s) sopravvissuto: il valore è fissato qui."""
    assert GW.TEMPO_MASSIMO_NUOVO_TENTATIVO == 100 and GW.TEMPO_MASSIMO_ESTRAZIONE == 20
    # revisione interna #879 (P2-5, cambiato di proposito): la continuazione ha sempre una riprova entro 150 s, quindi
    # il caso peggiore dichiarato cresce: /chiedi 20 + 150 + 45, stream 20 + 150 + 90 (era 165 / 210)
    assert GW.TETTO_RIPROVA_CONTINUAZIONE == 150 and GW.KEEPALIVE_STREAM == 15
    assert GW.TEMPO_TOTALE_DICHIARATO == {"chiedi": 215, "stream": 260}
    # sul sorgente (le rotte dei test della chat sostituiscono le funzioni del gateway)
    src = (RADICE / "ai_gateway.py").read_text(encoding="utf-8")
    firma = re.search(r"def _anthropic_call\(([^)]*)\)", src).group(1)
    assert "timeout=45" in firma and GW.TIMEOUT_CHIAMATA == 45
    corpo = src[src.index("def _anthropic_stream("):src.index("\ndef ", src.index("def _anthropic_stream("))]
    assert "urlopen(req, timeout=90)" in corpo and GW.TIMEOUT_STREAM_SILENZIO == 90


def test_route_chat_il_primo_giro_conta_nei_cento_secondi(monkeypatch, gpt):
    tempi = iter([0.0, 100.0] + [500.0] * 10)
    monkeypatch.setattr(GW, "_orologio", lambda: next(tempi))
    claude = _claude(monkeypatch, [RETE, _call(VERA)])
    esito = {}
    assert GW.route_chat(PROMPT_UNICO, modello=H, esito=esito) is None
    assert claude == [H] and esito["ai_non_disponibile"] is True and gpt == []


def test_route_chat_cento_secondi_letterali(monkeypatch, gpt):
    """Revisione interna #879 (P2-5, cambiato di proposito): a 120 s la continuazione ha ancora la sua riprova
    garantita (tentativo 2, entro 150 s), ma non il tentativo 3 (oltre i 100 s). Prima: nessuna riprova a 100 s."""
    monkeypatch.setattr("motore.esegui", lambda *x, **k: {"ok": True})
    tempi = iter([0.0, 120.0, 120.0] + [500.0] * 10)
    monkeypatch.setattr(GW, "_orologio", lambda: next(tempi))
    claude = _claude(monkeypatch, [TOOL_USE_CALL, _call(""), _call(""), _call(VERA)])
    assert GW.route_chat(PROMPT_UNICO, modello=H) is None and claude == [H, H, H]


@pytest.mark.parametrize("t, attese", [(99.0, 4), (100.0, 3), (149.0, 3), (150.0, 2)])
def test_route_chat_continuazione_riprova_garantita_entro_il_tetto(monkeypatch, gpt, t, attese):
    """Revisione interna #879 (P2-5): orologio unico; la continuazione ha SEMPRE una riprova se parte entro
    TETTO_RIPROVA_CONTINUAZIONE (150 s) dall'inizio del primo giro, anche oltre i 100 s; gli altri tentativi entro
    100 s. Su ad6a2e1: a 100 e 149 s nessuna riprova (rosso)."""
    monkeypatch.setattr("motore.esegui", lambda *x, **k: {"ok": True})
    tempi = iter([0.0] + [t] * 10)
    monkeypatch.setattr(GW, "_orologio", lambda: next(tempi))
    claude = _claude(monkeypatch, [TOOL_USE_CALL, _call(""), _call(""), _call("")])
    assert GW.route_chat(PROMPT_UNICO, modello=H) is None and len(claude) == attese


@pytest.mark.parametrize("t, passi", [(120.0, ["continuazione", "istruzione"]), (150.0, ["continuazione"])])
def test_stream_continuazione_riprova_garantita_entro_il_tetto(t, passi):
    stato = {}
    aperture = [("continuazione", lambda: iter(VUOTA)), ("istruzione", lambda: iter(VUOTA)),
                ("altro_modello", lambda: iter(GIRO_VERO))]
    list(GW.giro_mai_vuoto(None, stato, aperture=aperture, riprova_su_eccezione=True, tempo_massimo=100,
                           inizio=0.0, orologio=lambda: t, continuazione=True))
    assert stato["passi"] == passi and stato["vuoto"] is True
    # il primo giro NON ha la riprova garantita oltre i 100 s
    stato = {}
    list(GW.giro_mai_vuoto(None, stato, aperture=aperture[:2], riprova_su_eccezione=True, tempo_massimo=100,
                           inizio=0.0, orologio=lambda: 120.0))
    assert stato["passi"] == ["continuazione"]


def test_collaudo_continuazione_riprova_garantita_entro_il_tetto(monkeypatch):
    tempi = iter([0.0] + [120.0] * 20)
    monkeypatch.setattr(GW, "_orologio", lambda: next(tempi))
    rec, chiama = _collaudo(monkeypatch, [TOOL_USE_CALL, _call(""), _call(VERA)], modello="haiku")
    assert rec["passi_continuazione"] == ["continuazione", "istruzione"] and rec["esito"] == "ok"


def test_giro_mai_vuoto_conta_dall_inizio_passato():
    stato = {}
    aperture = [("primo", lambda: iter(VUOTA)), ("altro_modello", lambda: iter(GIRO_VERO))]
    list(GW.giro_mai_vuoto(None, stato, aperture=aperture, riprova_su_eccezione=True, tempo_massimo=100,
                           inizio=0.0, orologio=lambda: 100.0))
    assert stato["passi"] == ["primo"] and stato["vuoto"] is True


def _spia_giri(monkeypatch):
    visti = []
    vero = GW.giro_mai_vuoto

    def spia(*x, **k):
        visti.append({"inizio": k.get("inizio"), "tempo_massimo": k.get("tempo_massimo")})
        return vero(*x, **k)
    monkeypatch.setattr(GW, "giro_mai_vuoto", spia)
    return visti


def test_stream_primo_giro_e_continuazione_hanno_un_solo_orologio(a, monkeypatch):
    visti = _spia_giri(monkeypatch)
    _copione_stream(monkeypatch, [CALCOLA, GIRO_VERO])
    assert _testo(_stream(a)) == VERA
    assert len(visti) == 2 and visti[0]["inizio"] is not None and visti[0]["inizio"] == visti[1]["inizio"]
    assert {v["tempo_massimo"] for v in visti} == {100}


def test_orchestratore_primo_giro_e_continuazione_hanno_un_solo_orologio(a, monkeypatch):
    _orchestratore(monkeypatch)
    visti = _spia_giri(monkeypatch)
    _copione_stream(monkeypatch, [CALCOLA, GIRO_VERO])
    assert _testo(_stream(a)) == VERA
    assert len(visti) == 2 and visti[0]["inizio"] is not None and visti[0]["inizio"] == visti[1]["inizio"]
    assert {v["tempo_massimo"] for v in visti} == {100}


def test_estrazione_dei_termini_ha_il_suo_tetto_di_tempo(monkeypatch):
    visti = []
    monkeypatch.setattr(GW, "route_fast", lambda p, max_tokens=600, temperature=0, tempo_totale=None: visti.append(
        (max_tokens, tempo_totale)) or "maillard, carne")
    assert ai.estrai_entita("Domanda sintetica sulla rosolatura?") == ["maillard", "carne"]
    assert visti == [(40, GW.TEMPO_MASSIMO_ESTRAZIONE)]
    ai._haiku_raw("Traduci: farina", max_tokens=600)
    assert visti[-1] == (600, None)                                # le risposte lunghe come prima


def test_collaudo_primo_giro_conta_nei_cento_secondi(monkeypatch):
    tempi = iter([0.0, 100.0] + [500.0] * 10)
    monkeypatch.setattr(GW, "_orologio", lambda: next(tempi))
    rec, chiama = _collaudo(monkeypatch, [ERRORE_5XX, _call(VERA)])
    assert chiama.modelli == [H] and rec["esito"] == "errore" and rec["tempo_massimo_superato"] is True


# ═══════════════════════════════ 3e. avviso al titolare: mai la domanda, codici giusti ═══════════════════════════════

def _cattura_avvisi(monkeypatch, capsys):
    import errori_interni
    scritti = []
    monkeypatch.setattr(errori_interni, "registra", lambda e, rif, contesto="": scritti.append(f"{e} {contesto}"))
    monkeypatch.setattr(GW, "_log_db", lambda *x: scritti.append(" ".join(str(v) for v in x)))
    return lambda: " ".join(scritti) + capsys.readouterr().out


@pytest.mark.parametrize("risposte", [[RETE, ERRORE_5XX], [_call(""), _call("<reasoning>", "refusal")],
                                      [TOOL_USE_CALL, RETE, RETE, RETE], [TOOL_USE_CALL, _call(""), _call(""), _call("")]],
                         ids=["primo-errori", "primo-vuoto", "continuazione-errori", "continuazione-vuota"])
def test_avviso_al_titolare_non_contiene_mai_la_domanda(monkeypatch, capsys, gpt, risposte):
    """Mutante della verifica finale #877 (domanda dentro il dettaglio dell'avviso) sopravvissuto."""
    monkeypatch.setattr("motore.esegui", lambda *x, **k: {"ok": True})
    leggi = _cattura_avvisi(monkeypatch, capsys)
    _claude(monkeypatch, risposte)
    assert GW.route_chat(PROMPT_UNICO, modello=H) is None
    tutto = leggi()
    assert "[AVVISO-TITOLARE]" in tutto and "zeta-quarantadue" not in tutto and "irripetibile" not in tutto


def test_avviso_del_giro_in_streaming_non_contiene_la_domanda(monkeypatch, capsys):
    leggi = _cattura_avvisi(monkeypatch, capsys)
    stato = {}
    list(GW.giro_mai_vuoto(lambda: iter([{"tipo": "testo", "delta": DOMANDA_UNICA[:10]},
                                         {"tipo": "stop", "stop_reason": "refusal"}]), stato))
    assert stato["vuoto"] and "zeta" not in leggi()


@pytest.mark.parametrize("risposte, codice", [
    ([TOOL_USE_CALL, RETE, RETE, RETE], GW.AVVISO_MODELLI_NON_RAGGIUNGIBILI),
    ([TOOL_USE_CALL, _call(""), _call(""), _call("")], GW.AVVISO_SENZA_RISPOSTA),
    ([TOOL_USE_CALL, RETE, _call(""), RETE], GW.AVVISO_SENZA_RISPOSTA),
], ids=["tutti-errori", "tutti-vuoti", "misti"])
def test_codici_dell_avviso_nella_continuazione_di_route_chat(monkeypatch, gpt, avvisi, risposte, codice):
    """Mutante della verifica finale #877 (codici dell'avviso invertiti nella continuazione) sopravvissuto."""
    monkeypatch.setattr("motore.esegui", lambda *x, **k: {"ok": True})
    _claude(monkeypatch, risposte)
    esito = {}
    assert GW.route_chat(PROMPT_UNICO, modello=H, esito=esito) is None
    assert avvisi == [codice] and esito.get("rif_avviso")


def test_errore_onesto_fuori_dalla_chat_usa_il_codice_dell_avviso():
    d = RC.messaggio_onesto_senza_risposta({"ai_non_disponibile": True, "rif_avviso": "ABCD1234"}, "it", "prova")
    assert d["rif"] == "ABCD1234" and d["messaggio"].endswith("ABCD1234")
    assert re.fullmatch(r"[0-9A-F]{8}", RC.messaggio_onesto_senza_risposta({}, "it", "prova")["rif"])


# ═══════════════════════════════ 4. prima frase: la nota sulla fonte non apre la risposta ═══════════════════════════

def _regola_prima(lang):
    return getattr(ai, {"it": "REGOLA_PRIMA_FRASE", "en": "REGOLA_PRIMA_FRASE_EN", "es": "REGOLA_PRIMA_FRASE_ES"}[lang])


ELEMENTI_PRIMA = {
    "it": ("PRIMA FRASE", "risponde alla domanda", "fonte", "stato", "non è mai la prima frase", "dopo la risposta",
           "accanto al valore", "il dato non ha una fonte indicata", "va tarato al banco"),
    "en": ("FIRST SENTENCE", "answers the question", "source", "status", "is never the first sentence",
           "after the answer", "next to the value", "the datum has no source given", "to be calibrated at the bench"),
    "es": ("PRIMERA FRASE", "responde a la pregunta", "fuente", "estado", "nunca es la primera frase",
           "después de la respuesta", "junto al valor", "el dato no tiene una fuente indicada",
           "hay que ajustarlo en el trabajo"),
}


@pytest.mark.parametrize("lang", LINGUE)
def test_regola_prima_frase_in_tre_lingue_nelle_istruzioni(lang):
    regola = _regola_prima(lang)
    assert [e for e in ELEMENTI_PRIMA[lang] if e not in regola] == []
    sistema = ai.costruisci_prompt("Domanda sintetica?", {"fenomeni": []}, lang=lang).split("CONTESTO DAL GRAFO:")[0]
    assert [r for r in sistema.split("\n") if r == regola] == [regola]          # una riga, una volta
    assert ai.PARITA_REGOLE["prima_frase"][lang] == [regola]


def test_regola_prima_frase_stesso_posto_nelle_tre_lingue():
    """Subito dopo la riga «dati di Matter» in ogni lingua (stessa struttura, CONT-23)."""
    for lang, dati in (("it", ai.REGOLA_DATI_DI_MATTER), ("en", ai.REGOLA_DATI_DI_MATTER_EN),
                       ("es", ai.REGOLA_DATI_DI_MATTER_ES)):
        righe = ai.costruisci_prompt("Domanda sintetica?", {"fenomeni": []}, lang=lang).split("\n")
        assert righe[righe.index(dati) + 1] == _regola_prima(lang), lang


def test_struttura_it_resta_la_prima_riga_e_la_risposta():
    assert "la prima riga È già la risposta" in ai.costruisci_prompt("Domanda sintetica?", {"fenomeni": []}, lang="it")


# ═══════════════════════════════ revisione interna #879 (P2-5): battito dello stream ═══════════════════════════════

def test_stream_manda_il_battito_mentre_aspetta_il_modello(a, monkeypatch):
    """Mentre il modello tace lo stream manda {"tipo": "attesa"} (qui ogni 0,05 s invece di 15 s): la pagina non
    resta muta e il suo timer non scatta. Il testo della risposta non cambia. Su ad6a2e1: nessun «attesa» (rosso)."""
    import time as _t
    monkeypatch.setattr(GW, "KEEPALIVE_STREAM", 0.05)

    def stream(model, messages, **k):
        _t.sleep(0.3)
        for ev in GIRO_VERO:
            yield ev
    monkeypatch.setattr(GW, "_anthropic_stream", stream)
    ev = _stream(a)
    assert _testo(ev) == VERA and [e for e in ev if e.get("tipo") == "attesa"]
    assert ev[-1].get("tipo") == "done"
