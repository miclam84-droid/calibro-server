"""Service worker (static/sw.js), errore visto in produzione 19/12 nella console di
/admin/verifica-selezione: «TypeError: Failed to convert value to 'Response'».
Causa: con la rete che fallisce e la risorsa assente dalla cache, `caches.match` dà
undefined e il gestore fetch lo passa a respondWith.
Il file VERO viene eseguito con node, con `self`, `caches` e `fetch` finti. Nessuna rete."""
import json
import os
import shutil
import subprocess

import pytest

RADICE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

AMBIENTE = r"""
const _ascolti = {};
const self = { addEventListener(t, f){ _ascolti[t] = f; }, skipWaiting(){}, clients: { claim(){} } };
let _cache = {};            // url -> Response
let _reteOk = false;
const caches = {
  async match(req){ return _cache[req.url]; },
  async open(){ return { async put(){}, async addAll(){} }; },
  async keys(){ return []; }, async delete(){ return true; }
};
async function fetch(req){
  if (!_reteOk) throw new TypeError('Failed to fetch');
  return new Response('dalla rete', {status: 200});
}
"""

CORPO = r"""
async function prova(url, metodo){
  let risposta = null, chiamato = false;
  const ev = { request: { url: url, method: metodo || 'GET' },
               respondWith(p){ chiamato = true; risposta = p; } };
  _ascolti.fetch(ev);
  if (!chiamato) return {gestito: false};
  const r = await risposta;
  const valida = r instanceof Response;
  return {gestito: true, valida: valida, status: valida ? r.status : null,
          testo: valida && r.type !== 'error' ? await r.text() : null};
}
"""


def _esegui(corpo, cache=None, rete_ok=False):
    node = shutil.which("node")
    if not node:
        pytest.skip("node non disponibile")
    with open(os.path.join(RADICE, "static", "sw.js"), encoding="utf-8") as f:
        sw = f.read()
    righe_cache = "".join(
        "_cache[%s] = new Response(%s, {status: 200});\n" % (json.dumps(u), json.dumps(t))
        for u, t in (cache or {}).items())
    script = (AMBIENTE + sw + "\n" + righe_cache + "_reteOk = %s;\n" % ("true" if rete_ok else "false")
              + CORPO + "(async function(){ const e = await (async function(){ " + corpo + " })();"
              " console.log(JSON.stringify(e)); })()"
              ".catch(function(e){ console.log(JSON.stringify({eccezione: String(e)})); });\n")
    p = subprocess.run([node, "-"], input=script, capture_output=True, text=True, timeout=30)
    assert p.returncode == 0, p.stderr
    righe = [r for r in p.stdout.splitlines() if r.strip()]
    assert righe, p.stderr
    return json.loads(righe[-1])


B = "https://matter.example"


def test_pagina_offline_non_in_cache_da_una_response_valida():
    e = _esegui("return await prova('%s/aiuto');" % B)
    assert e["gestito"] is True
    assert e["valida"] is True, e
    assert e["status"] == 503
    assert "offline" in e["testo"].lower()


def test_asset_offline_non_in_cache_da_una_response_valida():
    e = _esegui("return await prova('%s/static/matter-lab.js');" % B)
    assert e["gestito"] is True
    assert e["valida"] is True, e
    assert e["status"] == 503


def test_offline_in_cache_serve_la_copia_salvata():
    url = B + "/static/matter-lab.js"
    e = _esegui("return await prova('%s');" % url, cache={url: "copia salvata"})
    assert e == {"gestito": True, "valida": True, "status": 200, "testo": "copia salvata"}


def test_online_passa_la_risposta_della_rete():
    e = _esegui("return await prova('%s/aiuto');" % B, rete_ok=True)
    assert e["status"] == 200 and e["testo"] == "dalla rete"


def test_pagine_admin_non_passano_dal_service_worker():
    for u in ("/admin/verifica-selezione", "/admin", "/admin/verifica-selezione?x=1"):
        e = _esegui("return await prova('%s%s');" % (B, u))
        assert e == {"gestito": False}, u


def test_richieste_non_get_non_passano_dal_service_worker():
    e = _esegui("return await prova('%s/aiuto', 'POST');" % B)
    assert e == {"gestito": False}


def test_versione_cache_aumentata():
    with open(os.path.join(RADICE, "static", "sw.js"), encoding="utf-8") as f:
        sw = f.read()
    assert "const CACHE = 'matter-lab-v7';" in sw
