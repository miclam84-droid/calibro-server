"""Corsia veloce (sicurezza), revisore 19/12 — lato pagine: il token di sessione non fa MAI
da device_id. Un dispositivo che ha il token (accesso fatto) ma non ha ancora un
matter_device_id deve generare un UUID v4, salvarlo in matter_device_id e usare quello.

Funzioni VERE estratte dai file (templates/*.html, static/*.js), eseguite con node con un
localStorage finto. Più un controllo statico: nessuna pagina usa il token come ripiego.
Se node non c'è, i test che lo usano vengono saltati."""
import json
import os
import re
import shutil
import subprocess

import pytest

from js_funzioni import estrai_funzione, leggi

RADICE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOKEN = "A" * 20 + "b-_" + "9" * 20                       # 43 caratteri, formato del token
UUID_OK = "3f2b8c1e-9a4d-4e7b-8c2a-1d5e6f7a8b9c"
RE_UUID4 = r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"

AMBIENTE = r"""
const window = globalThis;
const _store = {};
const localStorage = { getItem(k){ return Object.prototype.hasOwnProperty.call(_store,k) ? _store[k] : null; },
                       setItem(k,v){ _store[k] = String(v); }, removeItem(k){ delete _store[k]; } };
const _chiamate = [];
async function fetch(url, opz){ _chiamate.push({url:url, opz:opz||{}});
  return {ok:true, status:200, json: async function(){ return {}; }}; }
const document = { getElementById(){ return {innerHTML:'', value:'', style:{}}; },
                   querySelector(){ return null; }, querySelectorAll(){ return []; } };
function _L(o){ return o.it; }
function esc(s){ return String(s==null?'':s); }
var _escV = esc;
"""


def _node(prelude_store, codice, corpo, senza_crypto=False):
    node = shutil.which("node")
    if not node:
        pytest.skip("node non disponibile")
    script = (AMBIENTE
              + ("Object.defineProperty(globalThis,'crypto',{value:undefined,configurable:true,writable:true});\n"
                 if senza_crypto else "")
              + "Object.assign(_store, " + json.dumps(prelude_store) + ");\n"
              + codice + "\nfunction esito(o){ console.log(JSON.stringify(o)); }\n"
              + "(async function(){\n" + corpo + "\n})().catch(function(e){ console.log(JSON.stringify({eccezione:String(e)})); });\n")
    p = subprocess.run([node, "-"], input=script, capture_output=True, text=True, timeout=30)
    assert p.returncode == 0, p.stderr
    righe = [r for r in p.stdout.splitlines() if r.strip()]
    assert righe, p.stderr
    return json.loads(righe[-1])


def _tutte(testo, inizio):
    """Tutte le funzioni del file che cominciano con `inizio` (alcune pagine ne hanno due)."""
    out, da = [], 0
    while True:
        i = testo.find(inizio, da)
        if i < 0:
            return out
        out.append(estrai_funzione(testo[i:], inizio))
        da = i + len(inizio)


# (file, codice di contorno + funzioni, espressione JS che restituisce il device_id)
def _casi():
    casi = []
    for f in ("templates/chat-nuovo.html", "templates/causa-nuovo.html",
              "templates/componi-nuovo.html", "static/menu-nuovo.js"):
        for k, fn in enumerate(_tutte(leggi(f), "function devId(")):
            casi.append((f"{f}#devId{k + 1}", fn, "devId()"))
    acc = leggi("templates/account-nuovo.html")
    casi.append(("templates/account-nuovo.html#devId",
                 'var K_TOKEN="matter_token", K_DEV="matter_device_id";\n' + estrai_funzione(acc, "function devId("),
                 "devId()"))
    q = leggi("templates/quaderno-nuovo.html")
    casi.append(("templates/quaderno-nuovo.html#_dev",
                 estrai_funzione(q, "function _uuid(") + "\n" + estrai_funzione(q, "function _dev("), "_dev()"))
    lab = leggi("templates/laboratorio.html")
    casi.append(("templates/laboratorio.html#_devId",
                 estrai_funzione(lab, "function _uuid(") + "\n" + estrai_funzione(lab, "function _devId("),
                 "_devId()"))
    mb = leggi("templates/menu-builder-nuovo.html")
    casi.append(("templates/menu-builder-nuovo.html#_statoHeaders",
                 estrai_funzione(mb, "window._mbUuid = function(") + ";\n"
                 + estrai_funzione(mb, "window._statoHeaders = function(") + ";",
                 "window._statoHeaders({})['X-Device-Id']"))
    mj = leggi("static/matter.js")
    base_matter = estrai_funzione(mj, "function _deviceId(") + "\n" + estrai_funzione(mj, "function _uuidv4(") + "\nvar _memDeviceId=null;\n"
    q2 = leggi("static/matter-quaderno2.js")
    casi.append(("static/matter-quaderno2.js#_dev", base_matter + estrai_funzione(q2, "function _dev("), "_dev()"))
    dg = leggi("static/matter-diagnosi.js")
    casi.append(("static/matter-diagnosi.js#_diagCerca",
                 base_matter + "function _diagRender(){}\n" + estrai_funzione(dg, "function _diagCerca("),
                 "(_diagCerca('impasto colloso'), _chiamate[_chiamate.length-1].opz.headers['X-Device-Id'])"))
    gal = estrai_funzione(mj, "window._galInvia=function(")
    casi.append(("static/matter.js#_galInvia(account_id)",
                 base_matter + "var _galBusy=false; window._galInvia=null; var _formattaRispostaChat=null;\n"
                 "function _t(k){ return k; } function _galAutonomia(){}\n"
                 "const _galInput={get value(){ return 'ciao'; }, set value(v){}};\n"
                 "const _galF={insertAdjacentHTML(){}, querySelector(){ return null; }, appendChild(c){ return c; }};\n"
                 "document.getElementById=function(id){ return id==='gal-input'?_galInput:_galF; };\n"
                 "document.createElement=function(){ return {className:'',innerHTML:'',scrollIntoView(){},insertAdjacentHTML(){}}; };\n"
                 + gal + ";",
                 "(_galBusy=false, window._galInvia(), JSON.parse(_chiamate[_chiamate.length-1].opz.body).account_id)"))
    return casi


CASI = _casi()


def test_censimento_completo_delle_funzioni():
    # 13 costruzioni del device_id che usavano (o potevano usare) il token: tutte coperte
    assert len(CASI) == 13, [c[0] for c in CASI]


@pytest.mark.parametrize("nome,codice,espr", CASI, ids=[c[0] for c in CASI])
@pytest.mark.parametrize("senza_crypto", [False, True], ids=["crypto", "senza-crypto"])
def test_col_token_e_senza_device_genera_uuid(nome, codice, espr, senza_crypto):
    e = _node({"matter_token": TOKEN}, codice,
              "const d = " + espr + "; esito({d:d, salvato:_store.matter_device_id||null,"
              " chiamate:_chiamate.map(function(c){ return JSON.stringify(c); })});", senza_crypto)
    assert "eccezione" not in e, e
    assert e["d"] != TOKEN, nome
    assert re.match(RE_UUID4, e["d"]), (nome, e["d"])
    assert e["salvato"] == e["d"], nome                  # salvato in matter_device_id
    assert not any(TOKEN in c for c in e["chiamate"]), nome


@pytest.mark.parametrize("nome,codice,espr", CASI, ids=[c[0] for c in CASI])
def test_device_gia_salvato_resta_lo_stesso(nome, codice, espr):
    e = _node({"matter_token": TOKEN, "matter_device_id": UUID_OK}, codice,
              "const a = " + espr + "; const b = " + espr + "; esito({a:a, b:b, salvato:_store.matter_device_id});")
    assert e["a"] == UUID_OK and e["b"] == UUID_OK and e["salvato"] == UUID_OK, (nome, e)


@pytest.mark.parametrize("nome,codice,espr", CASI, ids=[c[0] for c in CASI])
def test_senza_token_e_senza_device_genera_uuid_stabile(nome, codice, espr):
    e = _node({}, codice, "const a = " + espr + "; const b = " + espr + "; esito({a:a, b:b});")
    assert re.match(RE_UUID4, e["a"]) and e["a"] == e["b"], (nome, e)


# ───────────────────────── «Connetti» senza device dell'autore ─────────────────────────

def test_community_nuova_connetti_usa_l_id_della_ricetta():
    t = leggi("templates/community-nuova.html")
    codice = estrai_funzione(t, "function cardHtml(") + "\n" + estrai_funzione(t, "function connetti(")
    e = _node({}, codice,
              "const html = cardHtml({id: 7, nome:'Pane', autore:'Ada', dal_team:false});\n"
              "const team = cardHtml({id: 8, nome:'Pane', autore:'Team', dal_team:true});\n"
              "const btn = {closest(){ return {querySelector(){ return null; }}; }};\n"
              "const m = html.match(/data-conn=\"([^\"]*)\"/);\n"
              "connetti(m[1], btn); await new Promise(function(r){ setImmediate(r); });\n"
              "esito({html:html, team:team, url:_chiamate[0].url});")
    assert 'data-conn="7"' in e["html"]
    assert "data-conn" not in e["team"]                  # il team non ha un contatto
    assert e["url"] == "/v1/community/profilo?id_pubblica=7"


def test_matter_js_vetrina_connetti_usa_l_id_della_ricetta():
    mj = leggi("static/matter.js")
    codice = estrai_funzione(mj, "function _vetrinaCard(") + "\n" + estrai_funzione(mj, "async function _vetrinaConnetti(") \
        + "\nfunction _apriVista(){}\n"
    e = _node({}, codice,
              "const html = _vetrinaCard({id: 7, nome:'Pane', autore:'Ada', dati:{}, dal_team:false});\n"
              "await _vetrinaConnetti('7');\n"
              "esito({html:html, url:_chiamate[0].url});")
    assert "_vetrinaConnetti('7')" in e["html"]
    assert e["url"] == "/v1/community/profilo?id_pubblica=7"
    assert "autore_device" not in mj


# ───────────────────────── controllo statico ─────────────────────────

_RIPIEGO_TOKEN = re.compile(r"""\|\|\s*localStorage\.getItem\(\s*(['"]matter_token['"]|K_TOKEN)\s*\)""")


def test_nessuna_pagina_usa_il_token_come_ripiego():
    trovati = []
    for cartella in ("templates", "static"):
        for radice, _d, files in os.walk(os.path.join(RADICE, cartella)):
            for f in files:
                if not f.endswith((".html", ".js")):
                    continue
                p = os.path.join(radice, f)
                with open(p, encoding="utf-8", errors="replace") as fh:
                    for n, riga in enumerate(fh, 1):
                        if _RIPIEGO_TOKEN.search(riga):
                            trovati.append(f"{os.path.relpath(p, RADICE)}:{n}")
    assert not trovati, "token di sessione usato come ripiego del device_id: " + ", ".join(trovati)
