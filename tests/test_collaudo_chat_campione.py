"""/admin/collaudo-chat pronto per il C1 (direzione del collaudo 23/12/2026, §6c).

Cosa garantiscono questi test:
- il campione nuovo si incolla (o si sceglie da file) nella pagina e parte SOLO se lo sha256
  calcolato nel browser coincide con quello registrato; la lista non va mai al server (nessuna
  rotta nuova, l'unica chiamata della pagina è /chiedi/stream con una domanda alla volta) e in
  localStorage non finiscono i campi diversi dal testo (risposta attesa, fonte…);
- i risultati si salvano con una chiave nuova (v3): quelli del 12/12 (v2) non si riprendono;
  si possono solo scaricare e cancellare. «Scarica e azzera» scarica sempre prima di azzerare;
- /chiedi/stream?collaudo accetta, oltre all'header X-Admin-Secret, la sessione di /admin/accesso
  con il token CSRF (controllo centrale admin_auth.admin_ok); header sbagliato nega sempre.
Nessuna rete, nessuna chiamata AI: modello finto lato server, fetch finta nel JavaScript.
"""
import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

import ai
import ai_gateway as GW

RADICE = Path(__file__).resolve().parent.parent
TPL = (RADICE / "templates" / "admin-collaudo-chat.html").read_text(encoding="utf-8")
SEGRETO = "segreto-di-prova-collaudo"
DOMANDA = "Il mio Negroni mescolato è troppo acquoso, perché?"     # una delle 30 note, già pubblica


# ───────────────────────── server: autorizzazione del collaudo ─────────────────────────

@pytest.fixture
def app_collaudo(monkeypatch):
    monkeypatch.setenv("ADMIN_SECRET", SEGRETO)
    import app as A
    visti = []

    def finto_stream(model, messages, **k):
        visti.append(model)
        if k.get("riporta_modello"):
            yield {"tipo": "modello", "model": model}           # come l'API: id effettivo della chiamata
        yield {"tipo": "testo", "delta": "ok"}
        yield {"tipo": "stop", "stop_reason": "end_turn"}
    monkeypatch.setattr(GW, "_anthropic_stream", finto_stream)
    monkeypatch.setattr(ai, "_haiku_raw", lambda prompt, max_tokens=600: "")
    return A.app.test_client(), visti


def _con_sessione(client):
    import admin_auth
    valore, csrf = admin_auth.crea_sessione()
    client.set_cookie(admin_auth.NOME_COOKIE, valore)
    client.set_cookie(admin_auth.NOME_COOKIE_CSRF, csrf)
    return csrf


def _stream(client, query="?collaudo=haiku&lang=it", headers=None):
    r = client.post("/chiedi/stream" + query, json={"domanda": DOMANDA, "history": []}, headers=headers or {})
    corpo = r.get_data(as_text=True)
    return r.status_code, corpo


def test_sessione_con_csrf_vale_per_il_collaudo(app_collaudo):
    c, visti = app_collaudo
    csrf = _con_sessione(c)
    st, corpo = _stream(c, headers={"X-CSRF-Token": csrf, "X-Collaudo-Id": "abc-1"})
    assert st == 200
    assert '"collaudo_meta"' in corpo and '"collaudo_fine"' in corpo and '"abc-1"' in corpo
    assert visti and all(m == GW._MODEL_HAIKU for m in visti)


def test_sessione_e_sonnet(app_collaudo):
    c, visti = app_collaudo
    csrf = _con_sessione(c)
    st, _ = _stream(c, "?collaudo=sonnet&lang=it", {"X-CSRF-Token": csrf})
    assert st == 200 and visti and all(m == GW._MODEL_SONNET for m in visti)


@pytest.mark.parametrize("csrf_inviato", [None, "", "token-sbagliato"])
def test_sessione_senza_csrf_giusto_403(app_collaudo, csrf_inviato):
    c, visti = app_collaudo
    _con_sessione(c)
    h = {} if csrf_inviato is None else {"X-CSRF-Token": csrf_inviato}
    st, _ = _stream(c, headers=h)
    assert st == 403 and visti == []


def test_header_sbagliato_nega_anche_con_sessione(app_collaudo):
    c, visti = app_collaudo
    csrf = _con_sessione(c)
    st, _ = _stream(c, headers={"X-CSRF-Token": csrf, "X-Admin-Secret": "sbagliato"})
    assert st == 403 and visti == []


def test_header_giusto_come_prima(app_collaudo):
    c, visti = app_collaudo
    st, corpo = _stream(c, headers={"X-Admin-Secret": SEGRETO})
    assert st == 200 and '"collaudo_meta"' in corpo and visti


def test_senza_nulla_403_e_chiave_nell_indirizzo_400(app_collaudo):
    c, visti = app_collaudo
    assert _stream(c)[0] == 403
    assert _stream(c, "?collaudo=haiku&lang=it&s=" + SEGRETO)[0] == 400
    assert visti == []


def test_modello_non_ammesso_403_anche_autorizzato(app_collaudo):
    c, visti = app_collaudo
    assert _stream(c, "?collaudo=opus&lang=it", {"X-Admin-Secret": SEGRETO})[0] == 403
    assert visti == []


def test_cookie_falso_403(app_collaudo):
    c, visti = app_collaudo
    import admin_auth
    c.set_cookie(admin_auth.NOME_COOKIE, "non-firmato")
    c.set_cookie(admin_auth.NOME_COOKIE_CSRF, "x")
    assert _stream(c, headers={"X-CSRF-Token": "x"})[0] == 403 and visti == []


def test_il_collaudo_usa_il_controllo_centrale():
    src = (RADICE / "routes" / "chat.py").read_text(encoding="utf-8")
    blocco = src[src.index("_collaudo = (request.args.get(\"collaudo\")"):src.index("payload = request.get_json(force=True", src.index("def chiedi_stream"))]
    assert "admin_ok(request)" in blocco
    assert "compare_digest" not in blocco and "request.args.get(\"s\")" not in blocco


def test_pagina_si_apre_senza_dati(app_collaudo):
    c, _ = app_collaudo
    r = c.get("/admin/collaudo-chat")
    assert r.status_code == 200 and r.headers.get("Cache-Control") == "no-store"
    t = r.get_data(as_text=True)
    assert 'id="camp-testo"' in t and 'id="camp-sha"' in t and "Scarica e azzera" in t


# ───────────────────────── pagina: controlli statici ─────────────────────────

def _script():
    i = TPL.index("<script>\n(function(){")
    return TPL[i + len("<script>"):TPL.index("</script>", i)]


def test_statico_una_sola_chiamata_di_rete():
    s = _script()
    assert re.findall(r"fetch\(\s*([^,]+),", s) == ['"/chiedi/stream?collaudo=" + modello + "&lang=it"']
    assert "XMLHttpRequest" not in s and "sendBeacon" not in s and "WebSocket" not in s


def test_statico_chiave_v3_e_v2_solo_da_scaricare():
    s = _script()
    assert 'K = "matter_collaudo_v3"' in s and 'K_VECCHIA = "matter_collaudo_v2"' in s
    assert re.findall(r"localStorage\.setItem\(\s*([A-Za-z_]+)", s) == ["K"]
    assert re.findall(r"localStorage\.removeItem\(\s*([A-Za-z_]+)", s) == ["K_VECCHIA"]
    assert "Azzera risultati salvati" not in TPL          # niente azzera senza scaricare


def test_statico_sessione_e_csrf():
    assert '<script src="/static/admin-sessione.js"></script>' in TPL
    s = _script()
    assert 'sec ? {"X-Admin-Secret": sec} : {"X-CSRF-Token": csrf()}' in s
    assert "?s=" not in TPL and "&s=" not in TPL


# ───────────────────────── pagina: comportamento (node, DOM e fetch finti) ─────────────────────────

AMBIENTE = r"""
const _el = {};
function _nuovo(id){ return {id:id, value:'', innerHTML:'', textContent:'', hidden:false, disabled:false,
  checked:false, files:null, onclick:null, onchange:null, remove(){}, click(){}}; }
const document = { getElementById(id){ return _el[id] || (_el[id] = _nuovo(id)); },
  createElement(){ const a = {href:'', download:'', remove(){}, click(){ _scaricati.push({nome:a.download, href:a.href}); }}; return a; },
  body: { appendChild(){} } };
document.getElementById('ins-note').checked = true;
const _scaricati = [], _blob = {};
let _nb = 0;
URL.createObjectURL = (b) => { const k = 'blob:' + (++_nb); _blob[k] = b; return k; };
URL.revokeObjectURL = () => {};
const _store = Object.assign({}, __INIZIALE__);
const localStorage = { getItem(k){ return (k in _store) ? _store[k] : null; },
  setItem(k, v){ _store[k] = String(v); }, removeItem(k){ delete _store[k]; } };
var setTimeout = function(){ return 0; }, clearTimeout = function(){};
const window = { crypto: globalThis.crypto, adminCsrf: () => 'csrf-di-prova' };
const location = { host: 'prova' };
class FileReader { readAsArrayBuffer(f){ this.result = f._buf; this.onload(); } }
const _chiamate = [];
let _status = 200;
async function fetch(url, opz){
  const h = opz.headers, corpo = JSON.parse(opz.body);
  _chiamate.push({url, headers: h, corpo, credentials: opz.credentials});
  if (_status !== 200) return {status: _status, ok: false, body: null};
  const enc = new TextEncoder();
  const ev = [{tipo:'collaudo_meta', collaudo_id: h['X-Collaudo-Id'], commit: 'c0ffee', modello_richiesto: 'claude-haiku-5-5'},
              {tipo:'token', delta:'risposta finta'},
              {tipo:'collaudo_fine', modello_richiesto: 'claude-haiku-5-5', modelli_effettivi: ['claude-haiku-5-5']}];
  const pezzi = ev.map(e => enc.encode('data: ' + JSON.stringify(e) + '\n\n'));
  return {status: 200, ok: true, body: {getReader(){ return {read: async () => pezzi.length ? {done:false, value: pezzi.shift()} : {done:true}}; }}};
}
"""

FINE = r"""
(async () => {
  try { await (async function(){ __SCENARIO__ })(); }
  catch (e) { console.log(JSON.stringify({eccezione: String(e && e.stack || e)})); return; }
})();
"""


def _node(scenario, iniziale=None):
    if not shutil.which("node"):
        pytest.skip("node non disponibile")
    js = (AMBIENTE.replace("__INIZIALE__", json.dumps(iniziale or {}))
          + _script() + FINE.replace("__SCENARIO__", scenario))
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]
    righe = [l for l in r.stdout.splitlines() if l.startswith("{")]
    assert righe, r.stdout[-2000:] + r.stderr[-2000:]
    out = json.loads(righe[-1])
    assert "eccezione" not in out, out.get("eccezione")
    return out


def _sha(t):
    return hashlib.sha256(t.encode("utf-8")).hexdigest()


CAMPIONE = [
    {"id": "C1", "settore": "Bar", "categoria": "M", "sicurezza": True, "domanda": "Domanda di prova uno?",
     "risposta_attesa": "TESTO-ATTESO-RISERVATO", "fonte": "FONTE-RISERVATA"},
    {"id": "C2", "settore": "Cucina", "categoria": "V", "domanda": "Domanda di prova due?"},
    "Domanda di prova tre?",
]
TESTO = json.dumps(CAMPIONE, ensure_ascii=False, indent=1)


def _carica(testo, sha):
    return ("document.getElementById('camp-testo').value = " + json.dumps(testo) + ";"
            "document.getElementById('camp-sha').value = " + json.dumps(sha) + ";"
            "await document.getElementById('camp-carica').onclick();")


USCITA = ("console.log(JSON.stringify({stato: document.getElementById('stato').innerHTML,"
          " camp: document.getElementById('camp-stato').innerHTML, testo: document.getElementById('camp-testo').value,"
          " lista: document.getElementById('lista').innerHTML, vecchi: document.getElementById('vecchi').hidden,"
          " store: _store, chiamate: _chiamate, scaricati: _scaricati.map(s => s.nome),"
          " blob: await Promise.all(_scaricati.map(s => _blob[s.href].text()))}));")


def test_risultati_v2_non_ripresi_e_scaricabili():
    vecchi = {"haiku": {str(i): {"esito": "ok", "id": "vecchio"} for i in range(30)}, "sonnet": {}}
    out = _node("document.getElementById('sec').value = 'chiave';"
                "await document.getElementById('go-h').onclick();"
                "document.getElementById('vecchi-scarica').onclick();" + USCITA,
                {"matter_collaudo_v2": json.dumps(vecchi)})
    assert len(out["chiamate"]) == 30                          # nessuna domanda saltata come «già fatta»
    assert out["scaricati"] == ["collaudo-chat-risultati-v2.json"]
    assert json.loads(out["blob"][0]) == vecchi                # archivio integrale
    assert "matter_collaudo_v2" not in out["store"] and out["vecchi"] is True
    v3 = json.loads(out["store"]["matter_collaudo_v3"])
    assert v3["versione"] == 3 and len(v3["note"]["haiku"]) == 30 and v3["campione"] is None


def test_avviso_risultati_v2_visibile():
    out = _node(USCITA, {"matter_collaudo_v2": "{}"})
    assert out["vecchi"] is False


def test_campione_con_impronta_giusta_e_sessione():
    out = _node(_carica(TESTO, _sha(TESTO))
                + "document.getElementById('sec').value = '';"
                "await document.getElementById('go-s').onclick();"
                "document.getElementById('exp-md').onclick();" + USCITA)
    assert "Campione caricato: 3 domande" in out["camp"] and out["testo"] == ""
    assert [c["corpo"]["domanda"] for c in out["chiamate"]] == [
        "Domanda di prova uno?", "Domanda di prova due?", "Domanda di prova tre?"]
    for c in out["chiamate"]:
        assert c["url"] == "/chiedi/stream?collaudo=sonnet&lang=it" and c["corpo"]["history"] == []
        assert c["headers"]["X-CSRF-Token"] == "csrf-di-prova" and "X-Admin-Secret" not in c["headers"]
        assert c["credentials"] == "same-origin"
        assert set(c["corpo"]) == {"domanda", "history"}       # al server solo il testo della domanda
    salvato = out["store"]["matter_collaudo_v3"]
    for riservato in ("TESTO-ATTESO-RISERVATO", "FONTE-RISERVATA", "risposta_attesa"):
        assert riservato not in salvato and riservato not in out["blob"][0]
    v3 = json.loads(salvato)
    assert v3["campione"]["sha256"] == _sha(TESTO) and v3["campione"]["n"] == 3
    assert [v3["campione"]["sonnet"][str(i)]["esito"] for i in range(3)] == ["ok"] * 3
    r0 = v3["campione"]["sonnet"]["0"]
    assert (r0["voce"], r0["settore"], r0["categoria"], r0["sicurezza"], r0["autorizzazione"]) == ("C1", "Bar", "M", True, "sessione")
    assert v3["note"] == {"haiku": {}, "sonnet": {}}
    assert out["scaricati"] == ["collaudo-chat-" + v3["creato"][:10] + ".md"]
    assert "Campione nuovo · impronta sha256 " + _sha(TESTO) in out["blob"][0]


def test_campione_chiave_nel_campo_va_nell_header():
    out = _node(_carica(TESTO, _sha(TESTO)) + "document.getElementById('sec').value = 'chiave-prova';"
                "await document.getElementById('go-h').onclick();" + USCITA)
    assert len(out["chiamate"]) == 3
    assert all(c["headers"]["X-Admin-Secret"] == "chiave-prova" and "X-CSRF-Token" not in c["headers"]
               for c in out["chiamate"])


def test_impronta_sbagliata_non_parte():
    out = _node(_carica(TESTO, "0" * 64)
                + "document.getElementById('ins-camp').checked = true; document.getElementById('ins-note').checked = false;"
                "await document.getElementById('go-h').onclick();" + USCITA)
    assert "NON corrispondente" in out["camp"] and out["chiamate"] == []
    assert "Carica prima il campione" in out["stato"]
    assert json.loads(out["store"].get("matter_collaudo_v3", '{"campione": null}'))["campione"] is None
    assert out["testo"] == TESTO                                # la lista non viene toccata né salvata


@pytest.mark.parametrize("sha", ["", "abc", "g" * 64])
def test_impronta_malformata(sha):
    out = _node(_carica(TESTO, sha) + USCITA)
    assert "non valida" in out["camp"] and "matter_collaudo_v3" not in out["store"]


def test_a_capo_finale_perso_nella_copia():
    out = _node(_carica(TESTO, _sha(TESTO + "\n")) + USCITA)
    assert "Campione caricato" in out["camp"] and "a capo finale" in out["camp"]


def test_lista_non_valida_anche_con_impronta_giusta():
    for testo in ('{"x": 1}', "[]", '[{"id":"A","domanda":"uno"},{"id":"A","domanda":"due"}]', "non json"):
        out = _node(_carica(testo, _sha(testo)) + USCITA)
        assert "Campione caricato" not in out["camp"], testo
        assert "matter_collaudo_v3" not in out["store"]


def test_altro_campione_rifiutato_finche_non_si_azzera():
    altro = json.dumps(["Un'altra domanda?"])
    out = _node(_carica(TESTO, _sha(TESTO)) + _carica(altro, _sha(altro)) + USCITA)
    assert "altro campione" in out["camp"]
    out = _node(_carica(TESTO, _sha(TESTO)) + "document.getElementById('reset').onclick();"
                + _carica(altro, _sha(altro)) + USCITA)
    assert "Campione caricato: 1 domande" in out["camp"]


def test_scarica_e_azzera():
    out = _node(_carica(TESTO, _sha(TESTO)) + "document.getElementById('sec').value = 'k';"
                "await document.getElementById('go-h').onclick();"
                "document.getElementById('reset').onclick();" + USCITA)
    assert len(out["scaricati"]) == 1 and out["scaricati"][0].endswith(".json")
    archivio = json.loads(out["blob"][0])
    assert len(archivio["campione"]["haiku"]) == 3              # scaricato PRIMA di azzerare
    nuovo = json.loads(out["store"]["matter_collaudo_v3"])
    assert nuovo["campione"] is None and nuovo["note"] == {"haiku": {}, "sonnet": {}}
    assert "azzerati" in out["stato"]


def test_campione_da_file_byte_esatti():
    grezzo = "\ufeff" + TESTO + "\r\n"                         # BOM e a capo Windows: contano nell'impronta
    sha = hashlib.sha256(grezzo.encode("utf-8")).hexdigest()
    out = _node("document.getElementById('camp-file').onchange({target: {files: [{_buf: new TextEncoder().encode("
                + json.dumps(grezzo) + ").buffer}]}});"
                "document.getElementById('camp-sha').value = " + json.dumps(sha) + ";"
                "await document.getElementById('camp-carica').onclick();" + USCITA)
    assert "Campione caricato: 3 domande" in out["camp"] and "byte esatti" in out["camp"]


def test_403_ferma_il_giro():
    out = _node(_carica(TESTO, _sha(TESTO)) + "_status = 403; document.getElementById('sec').value = '';"
                "await document.getElementById('go-h').onclick();" + USCITA)
    assert len(out["chiamate"]) == 1 and "nessuna sessione admin valida" in out["stato"]


def test_ripresa_salta_le_gia_fatte_del_campione():
    out = _node(_carica(TESTO, _sha(TESTO)) + "document.getElementById('sec').value = 'k';"
                "await document.getElementById('go-h').onclick(); _chiamate.length = 0;"
                "await document.getElementById('go-h').onclick();" + USCITA)
    assert out["chiamate"] == []


# ───────────────────────── nel browser vero (Playwright, viewport da telefono) ─────────────────────────

def test_flusso_nel_browser_telefono(app_collaudo):
    """sha256 calcolato da crypto.subtle vero, sessione di /admin/accesso con CSRF, avviso v2,
    «Scarica e azzera» con download vero, nessuno scorrimento orizzontale a 390 px."""
    sync_api = pytest.importorskip("playwright.sync_api")
    import threading
    from werkzeug.serving import make_server
    import admin_auth
    import app as A
    _, visti = app_collaudo
    srv = make_server("127.0.0.1", 0, A.app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://localhost:{srv.server_port}"
    try:
        try:
            pw = sync_api.sync_playwright().start()
        except Exception as e:
            pytest.skip(f"Playwright non avviabile: {e}")
        try:
            try:
                browser = pw.chromium.launch()
            except Exception as e:
                pytest.skip(f"Chromium non disponibile: {e}")
            ctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True,
                                      has_touch=True, device_scale_factor=3, accept_downloads=True)
            valore, csrf = admin_auth.crea_sessione()
            ctx.add_cookies([{"name": admin_auth.NOME_COOKIE, "value": valore, "url": base, "httpOnly": True},
                             {"name": admin_auth.NOME_COOKIE_CSRF, "value": csrf, "url": base}])
            page = ctx.new_page()
            page.goto(base + "/admin/collaudo-chat")
            page.evaluate("localStorage.setItem('matter_collaudo_v2', '{\"haiku\":{\"0\":{\"esito\":\"ok\"}}}')")
            page.reload()
            assert page.is_visible("#vecchi")
            assert page.evaluate("document.documentElement.scrollWidth") <= 390

            # domande che nel grafo locale dei test trovano un fenomeno (vedi limiti: senza fenomeno lo
            # stream oggi va in errore anche in produzione, con il ripiego della pagina pubblica su /chiedi)
            testo = json.dumps([{"id": "B1", "settore": "Bar", "domanda": DOMANDA, "risposta_attesa": "TESTO-ATTESO-RISERVATO"},
                                {"id": "F1", "domanda": "La mia meringa piange, perché?"},
                                {"id": "K1", "domanda": "Perché la carne non rosola in padella?"}], ensure_ascii=False)
            page.fill("#camp-testo", testo)
            page.fill("#camp-sha", "f" * 64)
            page.click("#camp-carica")
            assert "NON corrispondente" in page.inner_text("#camp-stato")
            page.fill("#camp-sha", _sha(testo))
            page.click("#camp-carica")
            page.wait_for_function("document.getElementById('camp-stato').textContent.includes('Campione caricato')")
            assert page.input_value("#camp-testo") == ""

            page.click("#go-h")                                   # chiave vuota: vale la sessione
            page.wait_for_function("document.getElementById('stato').textContent.includes('giro terminato')", timeout=30000)
            assert page.inner_text("#lista").count("Haiku: ok") == 3
            assert len(visti) >= 3 and all(m == GW._MODEL_HAIKU for m in visti)
            salvato = page.evaluate("localStorage.getItem('matter_collaudo_v3')")
            assert "TESTO-ATTESO-RISERVATO" not in salvato and '"autorizzazione": "sessione"' not in salvato
            assert json.loads(salvato)["campione"]["haiku"]["0"]["autorizzazione"] == "sessione"

            with page.expect_download() as dl:
                page.click("#reset")
            assert dl.value.suggested_filename.startswith("collaudo-chat-") and dl.value.suggested_filename.endswith(".json")
            assert json.loads(page.evaluate("localStorage.getItem('matter_collaudo_v3')"))["campione"] is None
            assert page.evaluate("document.documentElement.scrollWidth") <= 390
            browser.close()
        finally:
            pw.stop()
    finally:
        srv.shutdown()
