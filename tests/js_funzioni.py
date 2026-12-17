"""Aiuto per i test dei frontend (rilievi del revisore 17/12): estrae UNA funzione JavaScript
dal file vero (static/*.js o templates/*.html) e la esegue con node, con DOM e fetch finti.
Se node non c'è, il test viene saltato. Nessuna rete, nessun browser."""
import json
import os
import shutil
import subprocess

import pytest

RADICE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def leggi(percorso):
    with open(os.path.join(RADICE, percorso), encoding="utf-8") as f:
        return f.read()


def estrai_funzione(testo, inizio):
    """Testo della funzione che comincia con `inizio` (es. 'async function inviaSupporto(')
    fino alla graffa che la chiude. Salta stringhe e template literal."""
    i = testo.index(inizio)
    j = testo.index("{", i)
    livello, k, stringa = 0, j, None
    while k < len(testo):
        c = testo[k]
        if stringa:
            if c == "\\":
                k += 2
                continue
            if c == stringa:
                stringa = None
        elif c in "'\"`":
            stringa = c
        elif c == "{":
            livello += 1
        elif c == "}":
            livello -= 1
            if livello == 0:
                return testo[i:k + 1]
        k += 1
    raise ValueError("funzione non chiusa: " + inizio)


AMBIENTE = r"""
const _el = {};
function _nuovo(id){ return {id:id, textContent:'', value:'', innerHTML:'', disabled:false,
  style:{}, _attr:{}, _ascolti:{}, classList:{add(){}, remove(){}, toggle(){}},
  setAttribute(k,v){ this._attr[k]=v; if(k==='disabled') this.disabled=true; },
  removeAttribute(k){ delete this._attr[k]; if(k==='disabled') this.disabled=false; },
  addEventListener(t,f){ this._ascolti[t]=f; }, _figli:[],
  appendChild(c){ this._figli.push(c); return c; }, focus(){} }; }
const document = { getElementById(id){ return _el[id] || (_el[id] = _nuovo(id)); },
  querySelector(s){ return _el[s] || (_el[s] = _nuovo(s)); }, createElement(){ return _nuovo('nuovo'); } };
const localStorage = { getItem(){ return ''; }, setItem(){} };
const _timer = [];
function setTimeout(f, ms){ _timer.push(ms); return 0; }
const _chiamate = [];
let _risposta = {status: 200, corpo: {}};
async function fetch(url, opz){
  const metodo = (opz && opz.method) || 'GET';
  _chiamate.push({url:url, metodo:metodo});
  const r = _risposta[metodo] || _risposta;   // risposta unica o per metodo {GET:..., POST:...}
  return {ok: r.status >= 200 && r.status < 300, status: r.status,
          json: async function(){ return r.corpo; }};
}
function _L(o){ return o.it; }
"""


def esegui(codice_funzioni, corpo_async, risposta):
    """Esegue `corpo_async` (dentro una funzione async) dopo aver definito le funzioni.
    `risposta` = {"status": 429, "corpo": {...}} oppure per metodo {"GET": {...}, "POST": {...}}. Restituisce il JSON stampato da `esito(...)`."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node non disponibile")
    script = (AMBIENTE + "\n_risposta = " + json.dumps(risposta) + ";\n" + codice_funzioni +
              "\nfunction esito(o){ console.log(JSON.stringify(o)); }\n"
              "(async function(){\n" + corpo_async + "\n})().catch(function(e){ console.log(JSON.stringify({eccezione:String(e)})); });\n")
    p = subprocess.run([node, "-"], input=script, capture_output=True, text=True, timeout=30)
    assert p.returncode == 0, p.stderr
    righe = [r for r in p.stdout.splitlines() if r.strip()]
    assert righe, p.stderr
    return json.loads(righe[-1])
