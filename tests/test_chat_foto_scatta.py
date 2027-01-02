"""PR chat-foto-scatta (decisione del titolare 30/12): «Scatta» e «Galleria» nella barra della chat nuova /chiedi-nuovo.

1. TEMPLATE: i due input (accept JPEG per primo; capture="environment" solo su «Scatta»), i due bottoni (etichetta
   scritta dentro il nome accessibile, in it/en/es), nella barra ma FUORI dalla riga del campo; il controllo
   dell'HEIC caricato; i bottoni cablati una volta sola (dal blocco della chat, non anche da quello della voce).
2. JS sotto node (gira anche in CI, dove Chromium non c'è): la sezione FOTO della pagina eseguita con un DOM
   minimo finto. Abbonato → una richiesta a /v1/vision con campo «immagine» e X-Token, analisi come bolla di Matter
   e nella storia; non abbonato e HEIC → nessuna richiesta; 400 → messaggio del server com'è, senza «Riprova»;
   429 → messaggio del server + quante ne tornano; 503 → messaggio del server con «Riprova» che rimanda la stessa
   foto; 401 → foglio di accesso, nessun invio da solo; testo nella barra → resta nel campo, detto.
3. INTEGRAZIONE: il contratto che la pagina usa (indirizzo, campo, intestazione presi DAL TEMPLATE) contro il vero
   /v1/vision con una foto JPEG valida (modello simulato) e con il modello giù (503, messaggio onesto).

Nessuna rete, nessuna AI vera. Il test nel browser vero è tests/test_chat_foto_scatta_playwright.py."""
import html.parser
import io
import json
import os
import re
import shutil
import subprocess

import pytest
from PIL import Image

RADICE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGINA = os.path.join(RADICE, "templates", "chat-nuovo.html")
ACCETTA = "image/jpeg,image/png,image/webp"


def _testo():
    with open(PAGINA, encoding="utf-8") as f:
        return f.read()


class _Tag(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.per_id = {}
        self.ordine = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        a["_tag"] = tag
        if a.get("id"):
            self.per_id[a["id"]] = a
            self.ordine.append(a["id"])


def _tag():
    p = _Tag()
    p.feed(_testo())
    return p


def _dizionario():
    """window.I18N_DICT della pagina: chiave → {it, en, es}."""
    t = _testo()
    corpo = t[t.index("window.I18N_DICT = {"):t.index("};", t.index("window.I18N_DICT = {"))]
    voci = {}
    for m in re.finditer(r'^\s*(\w+): \{it:"((?:[^"\\]|\\.)*)", en:"((?:[^"\\]|\\.)*)", es:"((?:[^"\\]|\\.)*)"\}',
                         corpo, re.M):
        voci[m.group(1)] = {"it": m.group(2), "en": m.group(3), "es": m.group(4)}
    return voci


# ═════════ 1. template ═════════

@pytest.mark.parametrize("ident, capture", [("foto-input", True), ("foto-galleria", False)])
def test_input_accept_jpeg_per_primo_e_capture_solo_su_scatta(ident, capture):
    a = _tag().per_id[ident]
    assert a["_tag"] == "input" and a.get("type") == "file" and "hidden" in a
    assert a.get("accept") == ACCETTA
    assert (a.get("capture") == "environment") if capture else ("capture" not in a)


@pytest.mark.parametrize("ident, chiave, chiave_aria, it", [
    ("btn-foto", "foto_scatta", "foto_scatta_aria", "Scatta"),
    ("btn-galleria", "foto_galleria", "foto_galleria_aria", "Galleria")])
def test_bottoni_con_etichetta_dentro_il_nome_accessibile_in_tre_lingue(ident, chiave, chiave_aria, it):
    t = _testo()
    a = _tag().per_id[ident]
    assert a["_tag"] == "button" and a.get("type") == "button"
    assert "chat-mic" in a.get("class", "") and "chat-foto" in a.get("class", "")   # stile dei bottoni esistenti
    assert a.get("data-i18n-aria") == chiave_aria
    d = _dizionario()
    assert d[chiave]["it"] == it and a.get("aria-label") == d[chiave_aria]["it"]
    for lang in ("it", "en", "es"):
        assert d[chiave][lang].lower() in d[chiave_aria][lang].lower(), (ident, lang)   # label in name (WCAG 2.5.3)
    # l'etichetta scritta nel bottone, tradotta dal motore i18n
    i = t.index('id="' + ident + '"')
    assert 'data-i18n="' + chiave + '">' + it + "</span>" in t[i:t.index("</button>", i)]


def test_bottoni_nella_barra_sopra_il_campo_non_nella_riga_del_campo():
    t = _testo()
    barra, form, fine_form = t.index('<div class="chat-barra">'), t.index('<form class="chat-form"'), t.index("</form>")
    for ident in ("btn-foto", "foto-input", "btn-galleria", "foto-galleria"):
        i = t.index('id="' + ident + '"')
        assert barra < i < form, ident
    assert 'id="btn-mic"' in t[form:fine_form] and 'id="invia"' in t[form:fine_form]   # voce e invio dove erano


def test_tocco_di_44_px_e_fuoco_visibile():
    t = _testo()
    assert re.search(r"\.chat-mic\.chat-foto\{[^}]*height:44px; min-width:44px", t)
    assert ".chat-mic:focus-visible{outline:2px solid var(--ink)" in t


def test_controllo_dell_heic_caricato_prima_del_blocco_della_chat():
    t = _testo()
    assert '<script src="/static/foto-formato.js?v=1"></script>' in t
    assert t.index("foto-formato.js") < t.index("function inviaFoto(")


def test_bottoni_cablati_una_volta_sola():
    t = _testo()
    # il blocco della voce non cabla le foto nella chat (isChat): lo fa il blocco della chat
    assert "if(!btn || !inp || isChat) return;" in t
    assert t.count('[["btn-foto", "foto-input"], ["btn-galleria", "foto-galleria"]]') == 2
    assert "window.MatterMedia = { apriAccesso: function(){ openLogin(); } };" in t


def test_messaggio_per_i_non_abbonati_in_tre_lingue():
    t = _testo()
    assert ('var FOTO_SOLO_ABBONATI = {it:"L\'analisi delle foto è per gli abbonati.", en:"Photo analysis is for '
            'subscribers.",\n                            es:"El análisis de fotos es para suscriptores."};') in t


# ═════════ 2. JS sotto node: la sezione FOTO della pagina con un DOM finto ═════════

_INIZIO = "  // ── FOTO NELLA CHAT (decisione del titolare 30/12)"
_FINE = "  // genera/recupera il device id all'avvio"

_NODO = r"""
const fs = require("fs");
const sezione = fs.readFileSync(process.argv[1], "utf8");
const formato = fs.readFileSync(process.argv[2], "utf8");
const scenario = JSON.parse(process.argv[3]);

function el(id, extra){
  const e = Object.assign({id, hidden: true, className: "", textContent: "", value: "", disabled: false, files: null,
    figli: [], ascoltatori: {}, clicks: 0,
    appendChild(x){ this.figli.push(x); return x; },
    addEventListener(t, f){ this.ascoltatori[t] = f; },
    click(){ this.clicks++; },
    querySelector(){ return null; }}, extra || {});
  return e;
}
const E = {"media-msg": el("media-msg"), "btn-foto": el("btn-foto"), "btn-galleria": el("btn-galleria"),
           "foto-input": el("foto-input"), "foto-galleria": el("foto-galleria"),
           "btn-mic": el("btn-mic", {classList: {contains: c => (scenario.mic || []).includes(c)}})};
global.window = {_lang: scenario.lang || "it"};
global.document = {getElementById: id => E[id] || null,
                   createElement: t => el(null, {tag: t}), createTextNode: s => ({testo: s})};
const mem = {matter_token: scenario.token || null, matter_piano: scenario.piano || null};
global.localStorage = {getItem: k => (k in mem ? mem[k] : null)};
global.URL = {createObjectURL: () => "blob:finto"};
global.FormData = function(){ this.campi = []; this.append = (k, v, n) => this.campi.push([k, n]); };
eval(formato);

const out = {fetch: [], bolle: [], errori: [], note: [], storia: [], salvate: [], accesso: 0, pensa: [], blocchi: []};
let risposte = scenario.risposte.slice();
global.fetch = (url, opz) => {
  out.fetch.push({url, header: opz.headers, campi: opz.body.campi, metodo: opz.method});
  const r = risposte.shift();
  if (r === "rete") return Promise.reject(new Error("rete"));
  return Promise.resolve({status: r.status, ok: r.status >= 200 && r.status < 300,
                          json: () => Promise.resolve(r.corpo)});
};
window.MatterMedia = {apriAccesso(){ out.accesso++; }};
let inVolo = false;
const lista = el("lista"), form = el("form"), input = el("domanda", {value: scenario.testo || ""}), history = [];
function _L(o){ return o[window._lang] || o.it; }
function getTok(){ return mem.matter_token || ""; }
function entraInConversazione(){}
function scrollGiu(){}
function nascondiEsempi(){}
function bloccaInvio(b){ inVolo = b; out.blocchi.push(b); }
function mostraPensa(){ const t = {textContent: ""}; const p = el(null, {querySelector: () => t, parentNode: null});
  out.pensa.push(t); return p; }
function aggiungiBolla(testo, tipo){ out.bolle.push([tipo, testo]); }
let riprova = null;
function aggiungiErrore(testo, onRetry){ out.errori.push([testo, typeof onRetry === "function"]);
  if (onRetry) riprova = onRetry; }
function convSalva(q, r){ out.salvate.push([q, r]); }

eval(sezione);

const tocca = scenario.bottone || "btn-foto";
const inp = tocca === "btn-foto" ? E["foto-input"] : E["foto-galleria"];
E[tocca].ascoltatori.click();
out.picker = inp.clicks;
out.avvisoDopoClick = E["media-msg"].hidden ? "" : E["media-msg"].textContent;
out.linkAccedi = E["media-msg"].figli.filter(f => f.tag === "a").map(f => f.textContent);
if (inp.clicks) {
  inp.files = [scenario.file];
  inp.ascoltatori.change();
  out.inputSvuotato = inp.value === "";
}
setTimeout(() => {
  out.avviso = E["media-msg"].hidden ? "" : E["media-msg"].textContent;
  out.storia = history;
  out.testoCampo = input.value;
  out.inVolo = inVolo;
  if (scenario.riprova && riprova) {
    riprova();
    setTimeout(() => { out.dopoRiprova = {fetch: out.fetch.length, bolle: out.bolle}; console.log(JSON.stringify(out)); }, 30);
  } else console.log(JSON.stringify(out));
}, 30);
"""

JPEG = {"type": "image/jpeg", "name": "image.jpg"}
OK = {"status": 200, "corpo": {"analisi": "  Crosta dorata, cottura giusta.  ", "lang": "it"}}


def _esegui(scenario):
    nodo = shutil.which("node")
    if not nodo:
        pytest.skip("node non disponibile")
    t = _testo()
    sezione = t[t.index(_INIZIO):t.index(_FINE)]
    tmp = os.path.join(os.environ.get("TMPDIR", "/tmp"), "chat-foto-sezione-%d.js" % os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(sezione)
    try:
        r = subprocess.run([nodo, "-e", _NODO, tmp, os.path.join(RADICE, "static", "foto-formato.js"),
                            json.dumps(scenario)], capture_output=True, text=True, timeout=30)
    finally:
        os.unlink(tmp)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def _abbonato(**k):
    s = {"token": "tok-pro", "piano": "pro", "file": JPEG, "risposte": [OK]}
    s.update(k)
    return s


def test_js_abbonato_una_richiesta_e_analisi_come_bolla_di_matter():
    o = _esegui(_abbonato())
    assert o["picker"] == 1 and o["inputSvuotato"] is True
    assert len(o["fetch"]) == 1
    f = o["fetch"][0]
    assert f["url"] == "/v1/vision?lang=it" and f["metodo"] == "POST"
    assert f["header"] == {"X-Token": "tok-pro"} and f["campi"] == [["immagine", "image.jpg"]]
    assert o["pensa"][0]["textContent"] == "Analizzo la foto…"
    assert o["bolle"] == [["matter", "Crosta dorata, cottura giusta."]] and o["errori"] == []
    assert o["storia"] == [{"q": "[Foto mandata all'Analisi foto]", "r": "Crosta dorata, cottura giusta."}]
    assert o["salvate"] == [["[Foto mandata all'Analisi foto]", "Crosta dorata, cottura giusta."]]
    assert o["blocchi"] == [True, False] and o["inVolo"] is False and o["avviso"] == ""


def test_js_galleria_stesso_invio_in_inglese():
    o = _esegui(_abbonato(bottone="btn-galleria", lang="en"))
    assert o["picker"] == 1 and o["fetch"][0]["url"] == "/v1/vision?lang=en"
    assert o["pensa"][0]["textContent"] == "Analysing the photo…"
    assert o["storia"][0]["q"] == "[Photo sent to Photo analysis]"


@pytest.mark.parametrize("token, piano, link", [(None, None, True), ("tok-free", "free", False),
                                                ("tok-pro", None, False)],
                         ids=["senza_accesso", "piano_gratuito", "piano_sconosciuto"])
@pytest.mark.parametrize("lang, atteso", [("it", "L'analisi delle foto è per gli abbonati."),
                                          ("en", "Photo analysis is for subscribers."),
                                          ("es", "El análisis de fotos es para suscriptores.")])
def test_js_non_abbonato_messaggio_e_nessuna_richiesta(token, piano, link, lang, atteso):
    o = _esegui({"token": token, "piano": piano, "file": JPEG, "risposte": [OK], "lang": lang})
    assert o["picker"] == 0 and o["fetch"] == [] and o["bolle"] == [] and o["errori"] == []
    assert o["avvisoDopoClick"] == atteso
    assert bool(o["linkAccedi"]) is link


@pytest.mark.parametrize("stato", ["rec", "busy"])
def test_js_microfono_occupato_la_foto_aspetta(stato):
    o = _esegui(_abbonato(mic=[stato]))
    assert o["picker"] == 0 and o["fetch"] == []


def test_js_heic_fermato_prima_dell_invio():
    o = _esegui(_abbonato(file={"type": "image/heic", "name": "IMG_1.HEIC"}))
    assert o["fetch"] == [] and o["bolle"] == [] and o["avviso"].startswith("Questa foto è in HEIC")


def test_js_testo_nella_barra_resta_nel_campo_e_lo_si_dice():
    o = _esegui(_abbonato(testo="È cotta bene?"))
    assert o["testoCampo"] == "È cotta bene?" and len(o["fetch"]) == 1
    assert o["fetch"][0]["campi"] == [["immagine", "image.jpg"]]          # /v1/vision non riceve testo
    assert "il testo che hai scritto resta nel campo" in o["avviso"]


def test_js_errore_dell_utente_messaggio_del_server_senza_riprova():
    msg = "Questo file non è un'immagine: usa una foto in JPEG o PNG."
    o = _esegui(_abbonato(risposte=[{"status": 400, "corpo": {"errore": msg, "codice": "foto_non_immagine"}}]))
    assert o["errori"] == [[msg, False]] and o["bolle"] == [] and o["storia"] == [] and o["inVolo"] is False


def test_js_limite_raggiunto_messaggio_del_server_e_quante_ne_tornano():
    msg = "Hai usato le 30 analisi foto di oggi: il conteggio si azzera fra circa 3 ore."
    o = _esegui(_abbonato(risposte=[{"status": 429, "corpo": {"errore": msg, "codice": "limite_foto_giornaliero",
                                                              "limite": 30, "riprova_tra_secondi": 7300}}]))
    assert o["errori"] == [[msg + " Poi ne avrai di nuovo 30.", False]]


def test_js_503_messaggio_del_server_e_riprova_con_la_stessa_foto():
    msg = ("Il servizio di risposta non è disponibile in questo momento: non è arrivata nessuna risposta. Riprova tra "
           "poco. Codice di riferimento: R1 Questa foto non è stata conteggiata nelle analisi di oggi.")
    o = _esegui(_abbonato(risposte=[{"status": 503, "corpo": {"errore": msg, "codice": "ai_non_disponibile",
                                                              "foto_rimborsata": True}}, OK], riprova=True))
    assert o["errori"] == [[msg, True]]
    assert o["dopoRiprova"]["fetch"] == 2 and o["dopoRiprova"]["bolle"] == [["matter", "Crosta dorata, cottura giusta."]]


def test_js_503_senza_corpo_riprova_piu_tardi():
    o = _esegui(_abbonato(risposte=[{"status": 503, "corpo": None}]))
    assert o["errori"] == [["L'Analisi foto non è disponibile in questo momento. Riprova più tardi.", True]]


def test_js_rete_giu_riprova():
    o = _esegui(_abbonato(risposte=["rete"]))
    assert o["errori"] == [["Errore di rete durante l'analisi della foto. Riprova.", True]] and o["inVolo"] is False


def test_js_sessione_scaduta_foglio_di_accesso_nessun_invio_da_solo():
    o = _esegui(_abbonato(risposte=[{"status": 401, "corpo": {"errore": "autenticazione richiesta"}}]))
    assert o["accesso"] == 1 and len(o["fetch"]) == 1
    assert o["errori"][0][0].startswith("La sessione è scaduta") and o["errori"][0][1] is True


def test_js_403_dal_server_messaggio_per_gli_abbonati():
    o = _esegui(_abbonato(risposte=[{"status": 403, "corpo": {"errore": "Vision è disponibile nel piano Pro"}}]))
    assert o["errori"] == [["L'analisi delle foto è per gli abbonati.", False]]


# ═════════ 3. integrazione: il contratto della pagina contro il vero /v1/vision ═════════

def _contratto():
    t = _testo()
    corpo = t[t.index("function inviaFoto("):t.index("// cablaggio: il bottone apre")]
    url = re.search(r'fetch\("(/v1/vision\?lang=)" \+ encodeURIComponent', corpo).group(1)
    campo = re.search(r'fd\.append\("(\w+)", file', corpo).group(1)
    header = re.search(r'headers: \{ "([\w-]+)": getTok\(\) \}', corpo).group(1)
    return url, campo, header


def _jpeg():
    buf = io.BytesIO()
    Image.new("RGB", (320, 240), (190, 130, 60)).save(buf, "JPEG", quality=85)
    return buf.getvalue()


@pytest.fixture
def invia_come_la_pagina(monkeypatch):
    import flask
    import db
    import routes.api as API
    import urllib.request
    monkeypatch.setattr(API, "_utente_da_token", lambda t: 7 if t == "tok-pro" else None)
    monkeypatch.setattr(API, "DATABASE_URL", "")
    monkeypatch.setattr(db, "_get_conn", lambda: pytest.fail("database non previsto"))
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: pytest.fail("rete vietata nel test"))
    app = flask.Flask(__name__)
    app.add_url_rule("/v1/vision", "vision", API.vision, methods=["POST"])
    c = app.test_client()
    url, campo, header = _contratto()

    def f(dati, lang="it", token="tok-pro"):
        r = c.post(url + lang, headers={header: token}, data={campo: (io.BytesIO(dati), "image.jpg", "image/jpeg")},
                   content_type="multipart/form-data")
        return r.status_code, r.get_json()
    return f


def test_contratto_della_pagina(invia_come_la_pagina):
    assert _contratto() == ("/v1/vision?lang=", "immagine", "X-Token")


def test_integrazione_foto_jpeg_valida_analisi(invia_come_la_pagina, monkeypatch):
    import ai_gateway as GW
    viste = []

    def call(model, messages, **k):
        viste.append((model, messages[0]["content"][0]["source"]["media_type"]))
        return {"content": [{"type": "text", "text": "Crosta dorata, cottura giusta."}], "stop_reason": "end_turn"}, 1.0
    monkeypatch.setattr(GW, "_anthropic_call", call)
    monkeypatch.setattr(GW, "_openai_call", lambda *a, **k: pytest.fail("GPT chiamato per l'Analisi foto"))
    st, d = invia_come_la_pagina(_jpeg())
    assert st == 200 and d == {"analisi": "Crosta dorata, cottura giusta.", "lang": "it"}
    assert viste == [(GW._MODEL_SONNET, "image/jpeg")]


@pytest.mark.parametrize("lang, frase", [("it", "Riprova tra poco."), ("en", "Try again shortly."),
                                         ("es", "Inténtalo de nuevo en un rato.")])
def test_integrazione_modello_giu_503_con_messaggio_onesto(invia_come_la_pagina, monkeypatch, lang, frase):
    import ai_gateway as GW

    def giu(model, messages, **k):
        raise ValueError("Anthropic API 529: finto")
    monkeypatch.setattr(GW, "_anthropic_call", giu)
    monkeypatch.setattr(GW, "avvisa_titolare", lambda codice, dettaglio="": "RIF1")
    st, d = invia_come_la_pagina(_jpeg(), lang=lang)
    # la pagina mostra d["errore"] così com'è, con «Riprova»
    assert st == 503 and d["codice"] == "ai_non_disponibile" and frase in d["errore"] and "RIF1" in d["errore"]
    assert "analisi" not in d


def test_integrazione_senza_token_valido_401(invia_come_la_pagina, monkeypatch):
    import ai_gateway as GW
    monkeypatch.setattr(GW, "_anthropic_call", lambda *a, **k: pytest.fail("modello chiamato senza accesso"))
    assert invia_come_la_pagina(_jpeg(), token="scaduto")[0] == 401
