"""Quaderno sull'account (PR quaderno-account) — lato pagine, senza browser.

Un tentativo parziale (PR #834, proposta P1) aveva mandato il token solo da alcune pagine: dopo
l'accesso i prezzi sparivano dal Planner, «Riapri in Componi» non trovava la ricetta, i
salvataggi da /lab non si vedevano. Qui si controlla che TUTTE le chiamate delle pagine servite
verso il Quaderno e le sue viste (lista, apri, salva, aggiorna, listino, misure sensoriali,
esperimenti, food cost, Planner) passino da un aiuto che manda il token quando c'è.

1. Statico: ogni fetch verso quegli indirizzi, nei file serviti, usa uno degli aiuti censiti.
2. Gli aiuti VERI, estratti dai file ed eseguiti con node: con l'accesso fatto mandano X-Token
   e X-Device-Id (un UUID, mai il token); senza accesso niente X-Token.
Le pagine vecchie non servite (index.html, index2.html, static/matter.js, matter-quaderno2.js,
matter-composer2.js, scheda-nuovo.html, menu-builder-nuovo.html) restano com'erano."""
import json
import re
import shutil
import subprocess

import pytest

from js_funzioni import estrai_funzione, leggi

TOKEN = "A" * 20 + "b-_" + "9" * 20
UUID_OK = "3f2b8c1e-9a4d-4e7b-8c2a-1d5e6f7a8b9c"

# Indirizzi che leggono o scrivono il Quaderno (quaderno_record) per identità.
RE_URL_QUADERNO = re.compile(
    r"""fetch\(\s*['"](/v1/quaderno2/|/v1/listino|/v1/misura-sensoriale|/v1/misure-sensoriali/|"""
    r"""/v1/menu/food-cost|/v1/planner/genera|/v1/esperimento/completa)""")
RE_STRUM_FC = re.compile(r"""strumPost\(\s*"/v1/menu/food-cost"[^;]*?,\s*true\s*\)""")

# file servito → aiuti che mandano il token (nome con cui compaiono nella chiamata)
AIUTI = {
    "templates/quaderno-nuovo.html": ("_h(",),
    "templates/lab-esperimento.html": ("_idH(",),
    "templates/componi-nuovo.html": ("idH(",),
    "templates/analizza.html": ("idH(",),
    "templates/esperimenti.html": ("H()",),
    "static/quaderno-sposta.js": ("intestazioni(",),   # domanda e «sì» dello spostamento (giro 2)
    "static/menu-nuovo.js": ("hdrQuaderno(",),
    "static/matter-planner.js": ("_plIdentita(",),
    "templates/banco-food-cost.html": ("H(",),          # PR food-cost-piatto: listino, salva, riapri
}


def _chiamate(testo):
    """(posizione, i 400 caratteri dall'inizio della chiamata: dentro c'è l'argomento delle intestazioni)."""
    out = []
    for m in RE_URL_QUADERNO.finditer(testo):
        out.append((m.start(), testo[m.start():m.start() + 400]))
    return out


@pytest.mark.parametrize("f", sorted(AIUTI))
def test_ogni_chiamata_al_quaderno_usa_un_aiuto_col_token(f):
    t = leggi(f)
    trovate = _chiamate(t)
    assert trovate, f
    for pos, pezzo in trovate:
        riga = t.count("\n", 0, pos) + 1
        assert any(a in pezzo for a in AIUTI[f]), "%s:%d chiamata senza l'aiuto col token: %s" % (f, riga, pezzo[:120])


def test_menu_food_cost_col_token():
    t = leggi("static/menu-nuovo.js")
    assert RE_STRUM_FC.search(t), "il food cost del Menu deve passare dall'identità del Quaderno"
    assert not re.search(r"""strumPost\(\s*"/v1/menu/food-cost",\s*\{[^}]*\}\s*\)""", t)


def test_nessun_altro_file_servito_chiama_il_quaderno_senza_aiuto():
    # i file serviti che chiamano il Quaderno sono tutti censiti in AIUTI
    import os
    from js_funzioni import RADICE
    vecchi = {"templates/index.html", "templates/index2.html", "static/matter.js", "static/matter-quaderno2.js",
              "static/matter-composer2.js", "templates/scheda-nuovo.html", "templates/menu-builder-nuovo.html",
              "static/matter-menubuilder.js"}
    fuori = []
    for cartella in ("templates", "static"):
        for radice, _d, files in os.walk(os.path.join(RADICE, cartella)):
            for nome in files:
                if not nome.endswith((".html", ".js")):
                    continue
                rel = os.path.relpath(os.path.join(radice, nome), RADICE)
                if rel in vecchi or rel in AIUTI:
                    continue
                with open(os.path.join(radice, nome), encoding="utf-8", errors="replace") as fh:
                    if RE_URL_QUADERNO.search(fh.read()):
                        fuori.append(rel)
    assert not fuori, "file che chiamano il Quaderno senza essere censiti: %s" % fuori


def test_le_pagine_vecchie_non_sono_servite():
    from js_funzioni import RADICE
    import os
    rotte = ""
    for radice, _d, files in os.walk(os.path.join(RADICE, "routes")):
        for nome in files:
            if nome.endswith(".py"):
                with open(os.path.join(radice, nome), encoding="utf-8") as fh:
                    rotte += fh.read()
    for t in ("index.html", "index2.html", "scheda-nuovo.html", "menu-builder-nuovo.html"):
        assert not re.search(r"render_template\(\s*['\"]%s['\"]" % re.escape(t), rotte), t


# ── aiuti veri, eseguiti con node ──────────────────────────────────────────────

AMBIENTE = r"""
const window = globalThis;
const _store = {};
const localStorage = { getItem(k){ return Object.prototype.hasOwnProperty.call(_store,k) ? _store[k] : null; },
                       setItem(k,v){ _store[k] = String(v); }, removeItem(k){ delete _store[k]; } };
"""


def _node(store, codice, espr):
    node = shutil.which("node")
    if not node:
        pytest.skip("node non disponibile")
    script = AMBIENTE + "Object.assign(_store, " + json.dumps(store) + ");\n" + codice + \
        "\nconsole.log(JSON.stringify(" + espr + "));\n"
    p = subprocess.run([node, "-"], input=script, capture_output=True, text=True, timeout=30)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout.strip().splitlines()[-1])


def _casi():
    q = leggi("templates/quaderno-nuovo.html")
    lab = leggi("templates/lab-esperimento.html")
    co = leggi("templates/componi-nuovo.html")
    an = leggi("templates/analizza.html")
    es = leggi("templates/esperimenti.html")
    mn = leggi("static/menu-nuovo.js")
    pl = leggi("static/matter-planner.js")
    qs = leggi("static/quaderno-sposta.js")
    fc = leggi("templates/banco-food-cost.html")
    return [
        ("banco-food-cost#H", "\n".join(estrai_funzione(fc, x) for x in ("function _uuid(", "function devId(", "function token(", "function H(")), "H()"),
        ("quaderno-nuovo#_h", "\n".join(estrai_funzione(q, x) for x in ("function _uuid(", "function _dev(", "function _h(")), "_h()"),
        ("lab-esperimento#_idH", "\n".join(estrai_funzione(lab, x) for x in ("function _uuid(", "function _devId(", "function _idH(")), "_idH()"),
        ("componi-nuovo#idH", "\n".join(estrai_funzione(co, x) for x in ("function devId(", "function idH(")), "idH()"),
        ("analizza#idH", "\n".join(estrai_funzione(an, x) for x in ("function _uuid(", "function devId(", "function idH(")), "idH()"),
        ("esperimenti#H", "\n".join(estrai_funzione(es, x) for x in ("function _uuid(", "function deviceId(", "function H(")), "H()"),
        ("menu-nuovo.js#hdrQuaderno", "\n".join(estrai_funzione(mn, x) for x in ("function devId(", "function hdrId(", "function hdrQuaderno(")), "hdrQuaderno()"),
        ("matter-planner.js#_plIdentita", estrai_funzione(pl, "function _plIdentita("), "_plIdentita({})"),
        ("quaderno-sposta.js#intestazioni", "\n".join(estrai_funzione(qs, x) for x in ("function leggi(", "function intestazioni(")), "intestazioni()"),
    ]


CASI = _casi()


@pytest.mark.parametrize("nome,codice,espr", CASI, ids=[c[0] for c in CASI])
def test_aiuto_con_accesso_manda_token_e_device(nome, codice, espr):
    h = _node({"matter_token": TOKEN, "matter_device_id": UUID_OK}, codice, espr)
    assert h.get("X-Token") == TOKEN, (nome, h)
    assert h.get("X-Device-Id") == UUID_OK, (nome, h)


@pytest.mark.parametrize("nome,codice,espr", CASI, ids=[c[0] for c in CASI])
def test_aiuto_senza_accesso_niente_token(nome, codice, espr):
    h = _node({"matter_device_id": UUID_OK}, codice, espr)
    assert "X-Token" not in h, (nome, h)
    assert h.get("X-Device-Id") == UUID_OK, (nome, h)


@pytest.mark.parametrize("nome,codice,espr", CASI, ids=[c[0] for c in CASI])
def test_aiuto_col_token_ma_senza_device_non_usa_il_token_come_device(nome, codice, espr):
    h = _node({"matter_token": TOKEN}, codice, espr)
    assert h.get("X-Device-Id") != TOKEN, (nome, h)
    assert h.get("X-Token") == TOKEN, (nome, h)


# ── giro 2 (revisore 23/12): lo spostamento è esplicito ────────────────────────

def test_spostamento_solo_col_si_nelle_pagine():
    qs = leggi("static/quaderno-sposta.js")
    # l'unico POST di spostamento parte dal pulsante «Sì»; il «No» non chiama il server
    assert qs.count("fetch(\"/v1/quaderno2/dispositivo/sposta\"") == 1
    i = qs.index('si.addEventListener("click"')
    assert qs.index("fetch(\"/v1/quaderno2/dispositivo/sposta\"") > i
    # giro 3: il «sì» manda gli id esatti dell'anteprima, non la firma (PR misure-consenso: anche
    # quelli della Memoria del banco e dello stato dei fenomeni, ids_banco)
    assert "body: JSON.stringify({ ids: (d.ids || []).concat(d.ids_banco || []) })" in qs
    assert "{ firma: d.firma }" not in qs
    # due «sì» insieme dallo stesso account: il 409 «riprova» ricarica l'anteprima e lo dice (IT/EN/ES)
    assert 'res.status === 409 && res.j.codice === "riprova"' in qs
    for testo in ("Riprova: un altro dispositivo sta spostando gli stessi dati.",
                  "Try again: another device is moving the same data.",
                  "Inténtalo de nuevo: otro dispositivo está pasando los mismos datos."):
        assert testo in qs, testo
    no = estrai_funzione(qs[qs.index('no.addEventListener("click", function'):], "function")
    assert "fetch" not in no and "segnaRifiuto" in no
    assert "setItem(\"matter_device_id\"" not in qs and "setItem('matter_device_id'" not in qs   # non crea device_id
    for testo in ("Sì, sono mie: spostale", "No, lasciale su questo telefono", "Yes, they're mine: move them",
                  "No, leave them on this phone", "Sí, son mías: pásalas", "No, déjalas en este teléfono"):
        assert testo in qs, testo
    for f, slot in (("templates/account-nuovo.html", "acc-quaderno-sposta"), ("templates/quaderno-nuovo.html", "qd-sposta"),
                    ("templates/banco-profilo.html", "banco-sposta")):
        t = leggi(f)
        assert '<script src="/static/quaderno-sposta.js' in t and 'id="%s"' % slot in t, f
        assert "MatterQuadernoSposta.monta(" in t, f
    acc = leggi("templates/account-nuovo.html")
    assert "{sempre:true}" in acc                  # su Account resta sempre la via per spostarle dopo
    assert "sempre:true" not in leggi("templates/quaderno-nuovo.html")   # sul Quaderno un «no» basta
