"""Revisione #880, P1 fuori dal diff — XSS nei link del markdown di Matter, chiuso PER CLASSE.

Il caso: in templates/chat-nuovo.html _escHtml non escapava le virgolette e la regola dei link ammetteva
«"» nell'indirizzo, quindi [clic](https://e.invalid/"onmouseover="…") diventava <a … onmouseover=…>,
eseguibile sulla stessa origine del token (localStorage.matter_token).

La classe (ogni punto in cui testo del modello o del grafo diventa HTML):
  A. renderer markdown della chat nuova (mdToHtml + _urlSicuro + rete di sicurezza mettiMd sul DOM);
  B. link a fonti e riferimenti che arrivano dal grafo (Causa: apprHtml; Protocolli: riferimenti) —
     solo http(s) validato, mai javascript:/data:/vbscript:;
  C. funzioni di escape usate DENTRO attributi che non escapavano le virgolette (lab-esperimento, analizza,
     atlas-studio, chat-nuovo) + GUARDIA: ogni funzione esc* delle pagine servite escapa & < > ";
  D. HTML costruito dal server con testo salvato: /protocollo/<id> (link condivisibile ?dev=), il render
     del menu da body, la pagina admin di revisione del patrimonio;
  E. campi delle schede della chat (accento del menu scelto dal modello dentro uno style, formato, numeri).

Node esegue le funzioni VERE estratte dai file; l'HTML risultante si analizza con html.parser. Il browser
vero è in test_xss_link_md_playwright.py (locale). Nessuna rete, nessun modello, nessuna produzione."""
import json
import os
import re
import shutil
import subprocess
import urllib.parse
from html.parser import HTMLParser

import pytest

from js_funzioni import RADICE, leggi


def estrai_funzione(testo, inizio):
    """Come js_funzioni.estrai_funzione, ma salta anche le regex letterali (/[&<>"']/g) e i commenti:
    le funzioni di escape hanno virgolette dentro le regex e confonderebbero il conteggio delle graffe."""
    i = testo.index(inizio)
    k = testo.index("{", i)
    livello, stringa, prec = 0, None, "{"
    while k < len(testo):
        c = testo[k]
        if stringa:
            if c == "\\":
                k += 2
                continue
            if c == stringa:
                stringa, prec = None, c
            k += 1
            continue
        if c == "/" and testo[k + 1:k + 2] == "/":
            k = testo.find("\n", k) if "\n" in testo[k:] else len(testo)
            continue
        if c == "/" and testo[k + 1:k + 2] == "*":
            k = testo.index("*/", k) + 2
            continue
        if c == "/" and prec in "(,=:[!&|?{};+-*%<>~^":
            k += 1
            classe = False
            while k < len(testo):
                d = testo[k]
                if d == "\\":
                    k += 2
                    continue
                if d == "[":
                    classe = True
                elif d == "]":
                    classe = False
                elif d == "/" and not classe:
                    break
                k += 1
            prec = "/"
            k += 1
            continue
        if c in "'\"`":
            stringa = c
        elif c == "{":
            livello += 1
        elif c == "}":
            livello -= 1
            if livello == 0:
                return testo[i:k + 1]
        if not c.isspace():
            prec = c
        k += 1
    raise ValueError("funzione non chiusa: " + inizio)

# ─── corpus di payload noti (attributi evento, javascript: offuscato, entità, virgolette, backtick, SVG) ───
CORPUS = [
    '[clic](https://e.invalid/"onmouseover="window.__x=1"data-a=")',            # il caso della revisione
    "[clic](https://e.invalid/'onmouseover='window.__x=1'data-a=')",
    "[clic](https://e.invalid/`onmouseover=`window.__x=1`)",
    '[clic](https://e.invalid/"autofocus/onfocus="window.__x=1)',
    '[**b**](https://e.invalid/a"onfocus="window.__x=1"autofocus=")',
    '**[x](https://e.invalid/**)" onmouseover="window.__x=1**',
    "[clic](javascript:window.__x=1)",
    "[clic](JaVaScRiPt:window.__x=1)",
    "[clic]( javascript:window.__x=1)",
    "[clic](java\tscript:window.__x=1)",
    "[clic](&#106;avascript:window.__x=1)",
    "[clic](&#x6A;avascript&colon;window.__x=1)",
    "[clic](javascript&#58;window.__x=1)",
    "[clic](data:text/html;base64,PHNjcmlwdD53aW5kb3cuX194PTE8L3NjcmlwdD4=)",
    "[clic](vbscript:msgbox(1))",
    "[clic](https:javascript:window.__x=1)",
    "[clic](https://e.invalid/&quot;onmouseover=&quot;window.__x=1)",
    "[clic](https://e.invalid/\u0000\"onmouseover=window.__x=1)",
    "[clic](https://e.invalid/\u2028\"onmouseover=window.__x=1)",
    "[banca](https://banca.invalid@e.invalid/)",
    '<img src=x onerror="window.__x=1">',
    "<svg onload=window.__x=1>",
    '<svg><a xlink:href="javascript:window.__x=1"><text>x</text></a></svg>',
    "</script><script>window.__x=1</script>",
    '<a href="javascript:window.__x=1">x</a>',
    '![img](https://e.invalid/x.png"onerror="window.__x=1)',
    "![img](javascript:window.__x=1)",
    "*<img src=x onerror=window.__x=1>*",
    "`<img src=x onerror=window.__x=1>`",
    '# <iframe srcdoc="<script>window.__x=1</script>">',
    "[x](https://e.invalid/)<style>*{background:url(//e.invalid)}</style>",
    "\u0000 0\u0001 [x](https://e.invalid/) \u00000\u0001",                        # segnaposto finti
]
URL_PERICOLOSI = [
    "javascript:window.__x=1", "JaVaScRiPt:window.__x=1", " javascript:window.__x=1",
    "java\tscript:window.__x=1", "&#106;avascript:window.__x=1", "data:text/html,<script>1</script>",
    "vbscript:msgbox(1)", 'https://e.invalid/"onmouseover="window.__x=1',
    "https://e.invalid/`x", "https://u:p@e.invalid/", "//e.invalid/x", "https:javascript:1",
]
# per i link dal grafo anche i caratteri di controllo (nella chat il NUL si toglie prima, come segnaposto)
URL_PERICOLOSI_GRAFO = URL_PERICOLOSI + ["https://e.invalid/\u0000x", "https://e.invalid/\u2028x"]


def _node(script):
    node = shutil.which("node")
    if not node:
        pytest.skip("node non disponibile")
    p = subprocess.run([node, "-"], input=script, capture_output=True, text=True, timeout=30)
    assert p.returncode == 0, p.stderr
    righe = [r for r in p.stdout.split("\n") if r.strip()]   # non splitlines: U+2028 nel corpus
    assert righe, p.stderr
    return json.loads(righe[-1])


def _funzioni(testo, nomi, opzionali=()):
    """Testo delle funzioni JS con quei nomi (le opzionali solo se esistono: su master non c'erano)."""
    parti = [estrai_funzione(testo, "function %s(" % n) for n in nomi]
    parti += [estrai_funzione(testo, "function %s(" % n) for n in opzionali if ("function %s(" % n) in testo]
    return "\n".join(parti)


class _Raccogli(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tag, self.testo = [], []

    def handle_starttag(self, t, a):
        self.tag.append((t, a))

    def handle_startendtag(self, t, a):
        self.tag.append((t, a))

    def handle_data(self, d):
        self.testo.append(d)


def _href_sicuro(v):
    v = v or ""
    if re.search(r"[\s\"'`<>\\\x00-\x1f\x7f]", v):
        return False
    if re.match(r"^/(?![/\\])", v):          # percorso della stessa origine costruito dalla pagina
        return True
    p = urllib.parse.urlsplit(v)
    return p.scheme in ("http", "https") and bool(p.netloc) and "@" not in p.netloc


def controlla(html, ammessi, attr=None):
    """Nessun elemento fuori da `ammessi`, nessun attributo evento o fuori elenco, href solo http(s)."""
    attr = attr or {}
    r = _Raccogli()
    r.feed(html)
    r.close()
    for t, attrs in r.tag:
        assert t in ammessi, (t, html)
        for k, v in attrs:
            assert not k.startswith("on"), (t, k, html)
            assert k in attr.get(t, ()) or k in attr.get("*", ()), (t, k, html)
            if k == "href":
                assert _href_sicuro(v), (v, html)
    return r


# ════════════════════════ A. chat nuova: mdToHtml ════════════════════════
CHAT = leggi("templates/chat-nuovo.html")
MD_AMMESSI = {"a", "strong", "em", "br"}
MD_ATTR = {"a": ("href", "target", "rel")}


def _md(testi):
    codice = _funzioni(CHAT, ["_escHtml", "mdToHtml"], ["_urlSicuro", "_mdInline"])
    return _node(codice + "\nconsole.log(JSON.stringify(" + json.dumps(testi) + ".map(mdToHtml)));")


def test_chat_md_corpus_xss_nessun_attributo_evento_ne_href_pericoloso():
    for testo, html in zip(CORPUS, _md(CORPUS)):
        r = controlla(html, MD_AMMESSI, MD_ATTR)
        for t, attrs in r.tag:
            if t == "a":
                d = dict(attrs)
                assert d.get("target") == "_blank" and "noopener" in d.get("rel", ""), (testo, html)


def test_chat_md_url_pericolosi_restano_testo():
    testi = ["[clic](%s)" % u for u in URL_PERICOLOSI]
    for testo, html in zip(testi, _md(testi)):
        r = controlla(html, MD_AMMESSI, MD_ATTR)
        assert not [t for t, _ in r.tag if t == "a"], (testo, html)


def test_chat_md_link_normali_e_formattazione_funzionano_ancora():
    testi = ["Vedi [la fonte](https://example.org/a?b=1&c=2#s) qui.",
             "**grassetto** e *corsivo*",
             "[**Titolo**](http://example.org/x)",
             "# Titolo\n- voce uno\n- voce due",
             "Due link: [uno](https://example.org/1) e [due](https://example.org/2)."]
    out = _md(testi)
    r = controlla(out[0], MD_AMMESSI, MD_ATTR)
    a = [dict(x) for t, x in r.tag if t == "a"]
    assert a == [{"href": "https://example.org/a?b=1&c=2#s", "target": "_blank", "rel": "noopener noreferrer"}]
    assert "".join(r.testo) == "Vedi la fonte qui."
    assert out[1] == "<strong>grassetto</strong> e <em>corsivo</em>"
    r = controlla(out[2], MD_AMMESSI, MD_ATTR)
    assert [t for t, _ in r.tag] == ["a", "strong"] and dict(r.tag[0][1])["href"] == "http://example.org/x"
    assert out[3] == "<strong>Titolo</strong><br>• voce uno<br>• voce due"
    r = controlla(out[4], MD_AMMESSI, MD_ATTR)
    assert [dict(x)["href"] for t, x in r.tag if t == "a"] == ["https://example.org/1", "https://example.org/2"]


def test_chat_md_apostrofi_e_virgolette_si_vedono_come_testo():
    out = _md(["L'uovo \"fresco\" `cotto` & <crudo>"])[0]
    r = controlla(out, MD_AMMESSI, MD_ATTR)
    assert "".join(r.testo) == "L'uovo \"fresco\" `cotto` & <crudo>" and not r.tag


def test_chat_tutte_le_bolle_passano_dalla_rete_di_sicurezza():
    """Nessun innerHTML = mdToHtml(...) diretto: bolla, streaming e render finale (e quindi lo storico
    riaperto con convApri, che usa aggiungiBolla) passano da mettiMd (template inerte + elenco chiuso)."""
    assert not re.search(r"(?<!tpl\.)innerHTML\s*=\s*mdToHtml", CHAT)
    assert CHAT.count("tpl.innerHTML = mdToHtml(") == 1
    assert CHAT.count("mettiMd(") >= 4
    corpo = estrai_funzione(CHAT, "function mettiMd(")
    assert 'createElement("template")' in corpo and "_ripulisciMd(tpl.content)" in corpo
    rip = estrai_funzione(CHAT, "function _ripulisciMd(")
    assert "_urlSicuro(href)" in rip and "removeAttribute" in rip


def test_esperimenti_mdlight_corpus_solo_tag_fissi_senza_attributi():
    """L'altro renderer markdown lato client («Provalo stasera», testo dal grafo): non costruisce attributi
    né link; con il corpus escono solo h4/ol/li/p/strong senza attributi."""
    esp = leggi("templates/esperimenti.html")
    codice = _funzioni(esp, ["esc", "mdLight"])
    out = _node(codice + "\nconsole.log(JSON.stringify(" + json.dumps(CORPUS) + ".map(mdLight)));")
    for h in out:
        controlla(h, {"h4", "ol", "li", "p", "strong"})


# ════════════════════════ E. schede della chat: accento, formato ════════════════════════
_STUB_SCHEDE = r"""
var _ultimo = null;
function entraInConversazione(){}
var lista = { appendChild: function(c){ _ultimo = c; return c; } };
function _L(o){ return o.it; }
function _generaCartaDaMenu(){}
var document = { createElement: function(){ return { style:{}, innerHTML:"", className:"",
  querySelector: function(){ return { addEventListener: function(){} }; } }; } };
"""


def test_chat_accento_del_menu_solo_esadecimale_e_formato_escapato():
    codice = _funzioni(CHAT, ["escHtml", "aggiungiMenuAnteprima", "aggiungiDownload"])
    accenti = ["red;background:url(https://e.invalid/x)", '#123456" onmouseover="window.__x=1',
               "#1b3a6b", "abc", "#12345"]
    js = (_STUB_SCHEDE + codice + "\nvar out = [];\n" + json.dumps(accenti) + ".forEach(function(a){"
          "aggiungiMenuAnteprima({dati:{accent:a, voci:[{nome:'P', prezzo:'9'}]}}); out.push(_ultimo.innerHTML); });"
          "\naggiungiDownload({id:'f1', nome:'x.pdf', formato:'<img src=x onerror=window.__x=1>'});"
          "out.push(_ultimo.innerHTML);\nconsole.log(JSON.stringify(out));")
    out = _node(js)
    colori = [re.search(r"background:#([^;\"]*);display:inline-block", h).group(1) for h in out[:5]]
    assert colori == ["9e4d1c", "9e4d1c", "1b3a6b", "abc", "9e4d1c"], colori
    for h in out[:5]:
        assert "url(" not in h and "onmouseover" not in h
    controlla(out[5], {"a", "span"}, {"a": ("href", "download", "style"), "span": ("aria-hidden", "style")})


# ════════════════════════ B. link dal grafo: Causa e Protocolli ════════════════════════
def test_causa_link_alle_fonti_solo_http_validato():
    causa = leggi("templates/causa-nuovo.html")
    codice = _funzioni(causa, ["esc", "apprLista", "apprHtml"], ["urlSicuro"])
    urls = URL_PERICOLOSI_GRAFO + ["https://doi.org/10.1000/xyz?a=1&b=2"]
    js = (codice + "\nfunction _L(o){ return o.it; }\nconsole.log(JSON.stringify(" + json.dumps(urls) +
          ".map(function(u){ return apprHtml({grado:'g', fonti:[{autori:'A', anno:2020, titolo:'T', url:u}]}, true); })));")
    out = _node(js)
    amm = {"div", "span", "a", "ul", "li"}
    attr = {"*": ("class",), "a": ("class", "href", "target", "rel")}
    for u, h in zip(urls[:-1], out[:-1]):
        r = controlla(h, amm, attr)
        assert not [t for t, _ in r.tag if t == "a"], (u, h)
    r = controlla(out[-1], amm, attr)
    a = [dict(x) for t, x in r.tag if t == "a"]
    assert len(a) == 1 and a[0]["href"] == "https://doi.org/10.1000/xyz?a=1&b=2" and "noopener" in a[0]["rel"]


def test_protocolli_riferimenti_solo_http_validato():
    pr = leggi("templates/protocolli-nuovo.html")
    codice = _funzioni(pr, ["riferimenti"], ["urlSicuro"])
    nota = re.search(r"^\s*var NOTA_INTERNA = .*;$", pr, re.M).group(0)
    urls = URL_PERICOLOSI_GRAFO + ["https://example.org/ref"]
    ev = [{"source": "Fonte %d" % i, "url": u} for i, u in enumerate(urls)] + ["javascript:window.__x=1",
                                                                             "https://example.org/s"]
    js = (nota + "\n" + codice + "\nconsole.log(JSON.stringify(riferimenti({il_punto:{evidence:" +
          json.dumps(ev) + "}}).map(function(r){ return r.url; })));")
    out = _node(js)
    n = len(URL_PERICOLOSI_GRAFO)
    assert out[:n] == [""] * n, out
    assert out[n:] == ["https://example.org/ref", "", "https://example.org/s"], out
    assert "rel=\"noopener noreferrer\"" in pr


# ════════════════════════ C. escape dentro attributi + guardia di classe ════════════════════════
VIRGOLETTE = ['"onmouseover="window.__x=1', "x\" autofocus onfocus=\"window.__x=1", "'><img src=x onerror=1>",
              "a&b<c>d\"e'f"]


@pytest.mark.parametrize("percorso,nome", [
    ("templates/lab-esperimento.html", "esc"),
    ("templates/analizza.html", "esc"),
    ("templates/atlas-studio.html", "esc"),
    ("templates/chat-nuovo.html", "_escHtml"),
    ("templates/chat-nuovo.html", "_esc"),
])
def test_escape_in_attributo_non_esce_mai_dall_attributo(percorso, nome):
    testo = leggi(percorso)
    codice = estrai_funzione(testo, "function %s(" % nome)
    if nome == "_esc":      # _esc (DOM su master, oggi delega a esc dello stesso blocco)
        codice = _FINTO_DOM + estrai_funzione(testo, "function esc(") + "\n" + codice
    js = (codice + "\nconsole.log(JSON.stringify(" + json.dumps(VIRGOLETTE) + ".map(function(p){ return "
          "'<option value=\"'+" + nome + "(p)+'\" data-id=\"'+" + nome + "(p)+'\">'+" + nome + "(p)+'</option>'; })));")
    for p, h in zip(VIRGOLETTE, _node(js)):
        r = controlla(h, {"option"}, {"option": ("value", "data-id")})
        assert dict(r.tag[0][1]) == {"value": p, "data-id": p}, (p, h)
        assert "".join(r.testo) == p


# Vecchio frontend (index.html / index2.html e i moduli caricati SOLO da loro): non servito dal 25/10,
# /app e /app2 fanno redirect a /nuovo (guardia sotto). Fuori dalla guardia, dichiarato.
_VECCHIO = {"templates/index.html", "templates/index2.html"}


def _file_serviti():
    tpl = sorted("templates/" + f for f in os.listdir(os.path.join(RADICE, "templates")) if f.endswith(".html"))
    tpl = [t for t in tpl if t not in _VECCHIO]
    js = set()
    for t in tpl:
        for m in re.findall(r"/static/([A-Za-z0-9_.-]+\.js)", leggi(t)):
            if os.path.exists(os.path.join(RADICE, "static", m)):
                js.add("static/" + m)
    return tpl + sorted(js)


_NOME_ESC = r"(_?esc(?:Html|V|Attr)?)"
_DEF_ESC = re.compile(r"(?:function\s+" + _NOME_ESC + r"\s*\(|(?:var|let|const)\s+" + _NOME_ESC + r"\s*=|"
                      r"window\." + _NOME_ESC + r"\s*=)")

_FINTO_DOM = r"""
var window = {};
var document = { createElement: function(){ var o = { _t: "" };
  Object.defineProperty(o, "textContent", { set: function(v){ this._t = String(v); }, get: function(){ return this._t; } });
  Object.defineProperty(o, "innerHTML", { get: function(){ return this._t.replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;"); } });
  return o; } };
"""


def _definizione(testo, i):
    """Testo della definizione che comincia in i: fino alla graffa di chiusura se è una function con corpo
    a graffe, altrimenti la riga (le arrow function su una riga)."""
    riga_fine = testo.find("\n", i)
    riga = testo[i:riga_fine if riga_fine != -1 else len(testo)]
    if "function" in riga.split("{")[0] or riga.lstrip().startswith("function"):
        return estrai_funzione(testo[i:], testo[i:i + 12]) + ";"
    return riga


def test_guardia_ogni_escape_delle_pagine_servite_escapa_le_virgolette():
    """Chiusura per classe: qualunque funzione esc*/_esc*/escHtml di una pagina servita (template e script
    che carica) deve escapare & < > e le virgolette doppie, perché prima o poi finisce in un attributo.
    Una copia nuova senza virgolette fa fallire questo test."""
    casi = []
    for f in _file_serviti():
        testo = leggi(f)
        defs = [(m.group(1) or m.group(2) or m.group(3), m.start()) for m in _DEF_ESC.finditer(testo)]
        for nome, i in defs:
            casi.append((f, nome, _definizione(testo, i)))
    assert len(casi) >= 30, len(casi)
    js = [_FINTO_DOM, "var out = [];"]
    per_file = {}
    for f, nome, d in casi:
        per_file.setdefault(f, []).append((nome, d))
    for f, voci in per_file.items():          # tutte le definizioni di un file nello stesso scope (_esc → esc)
        corpo = "\n".join(d for _, d in voci)
        prove = "".join("try{ var F = (typeof " + n + " === 'function') ? " + n + " : window." + n +
                        "; out.push([" + json.dumps(f + ":" + n) + ", F('\"<>&x')]); }catch(e){ out.push([" +
                        json.dumps(f + ":" + n) + ", 'ERRORE ' + e]); }\n" for n, _ in voci)
        js.append("(function(){\n" + corpo + "\n" + prove + "})();")
    js.append("console.log(JSON.stringify(out));")
    cattivi = [(k, v) for k, v in _node("\n".join(js))
               if v.startswith("ERRORE") or re.search(r"[\"<>]|&(?!amp;|lt;|gt;|quot;|#34;|#x22;)", v)]
    assert not cattivi, cattivi


def test_guardia_nessun_attributo_tra_apici_singoli_costruito_da_dati():
    """Le esc* che escapano solo " bastano perché nessuna pagina servita costruisce attributi tra apici
    singoli concatenando dati (attr='…'+x+'…')."""
    pat = re.compile(r"=\\'\"?\s*\+|='\"\s*\+|=\\''\s*\+")
    trovati = [(f, m.group(0)) for f in _file_serviti() for m in pat.finditer(leggi(f))]
    assert not trovati, trovati


def test_guardia_vecchio_frontend_non_servito():
    """La vecchia chat (static/matter.js, matter-chat.js con _formattaRispostaChat) e index/index2 non sono
    servite: /app e /app2 fanno redirect, nessuna rotta rende index.html o index2.html, nessuna pagina
    servita carica matter.js o matter-chat.js."""
    import app as A
    c = A.app.test_client()
    for u in ("/app", "/app2"):
        r = c.get(u)
        assert r.status_code in (301, 302, 303, 307, 308) and r.headers["Location"].endswith("/nuovo"), u
    for radice, _, files in os.walk(os.path.join(RADICE, "routes")):
        for f in files:
            if f.endswith(".py"):
                t = open(os.path.join(radice, f), encoding="utf-8").read()
                assert not re.search(r"render_template\(\s*[\"']index2?\.html", t), f
    assert not re.search(r"render_template\(\s*[\"']index2?\.html", open(os.path.join(RADICE, "app.py"), encoding="utf-8").read())
    for f in _file_serviti():
        assert not re.search(r"/static/matter(-chat)?\.js", leggi(f)), f


# ════════════════════════ D. HTML costruito dal server ════════════════════════
_PAYLOAD_SRV = '"><img src=x onerror="window.__x=1"><script>window.__x=1</script>'


def test_protocollo_pagina_stampabile_escapa_tutto_il_testo_salvato(monkeypatch):
    """/protocollo/<id>?dev=<id> si apre da un link: chi salva un record col PROPRIO dispositivo poteva
    mandarlo a un altro utente e il titolo/le note finivano grezzi nella pagina (stessa origine del token)."""
    from flask import Flask
    import routes.protocollo as P
    rec = {"id": "qr-1", "creato_at": "2027-01-02", "porta": _PAYLOAD_SRV, "funzione": _PAYLOAD_SRV,
           "tipo": "t", "titolo": _PAYLOAD_SRV, "lingua": "it",
           "stato_input": {_PAYLOAD_SRV: {"valore": _PAYLOAD_SRV, "unita": _PAYLOAD_SRV}},
           "stato_output": {"k": _PAYLOAD_SRV}, "provenienza": {"p": _PAYLOAD_SRV}, "note_lab": _PAYLOAD_SRV}
    monkeypatch.setattr(P, "_leggi", lambda *a: rec)
    monkeypatch.setattr(P, "_chiave", lambda: (None, None))
    app = Flask(__name__)
    app.register_blueprint(P.bp_protocollo)
    r = app.test_client().get("/protocollo/qr-1?dev=11111111-1111-4111-8111-111111111111")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    controlla(html, {"html", "head", "meta", "title", "link", "style", "body", "div", "h1", "h2", "table",
                     "tr", "td"},
              {"*": ("class", "style"), "html": ("lang",), "meta": ("charset", "name", "content"),
               "link": ("rel", "href"), "td": ("class", "colspan")})
    assert html.count("&lt;img src=x onerror=") >= 5


def test_menu_render_da_body_escapa_anche_gli_attributi():
    from flask import Flask
    import routes.menu_builder as mb
    app = Flask(__name__)
    app.register_blueprint(mb.bp_menu)
    corpo = {"titolo": _PAYLOAD_SRV, "locale": _PAYLOAD_SRV, "note": _PAYLOAD_SRV, "footer": _PAYLOAD_SRV,
             "logo": 'https://e.invalid/l.png" onerror="window.__x=1', "foto": True,
             "voci": [{"nome": _PAYLOAD_SRV, "prezzo": "9", "descrizione": _PAYLOAD_SRV,
                       "immagine": 'https://e.invalid/i.png" onerror="window.__x=1'}]}
    r = app.test_client().post("/v1/menu/render", json=corpo)
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    controlla(html, {"html", "head", "meta", "title", "style", "body", "div", "h1", "h2", "img", "span"},
              {"*": ("class",), "html": ("lang",), "meta": ("charset", "name", "content"),
               "img": ("class", "src", "alt", "loading")})


def test_admin_revisione_testo_del_grafo_escapato(monkeypatch):
    from flask import Flask
    import admin_auth
    import routes.admin as AD
    monkeypatch.setattr(admin_auth, "admin_ok", lambda req: True)
    app = Flask(__name__)
    app.register_blueprint(AD.bp)
    html = app.test_client().get("/admin/revisione").get_data(as_text=True)
    codice = _funzioni(html, [], ["esc"]) + "\n" + estrai_funzione(html, "async function carica(")
    d = {"id": _PAYLOAD_SRV, "nome": _PAYLOAD_SRV, "sospetto": 'x" onmouseover="window.__x=1', "fatti": 1,
         "rimasti": 2, "contenuto": {"il_punto": {"segnale": _PAYLOAD_SRV, "modo": _PAYLOAD_SRV},
                                     "punto_critico": _PAYLOAD_SRV, "disciplina": _PAYLOAD_SRV,
                                     "fenomeni": [_PAYLOAD_SRV]}}
    js = ("var _el = {}; var document = { getElementById: function(id){ return _el[id] || (_el[id] = {innerHTML:''}); },"
          " querySelector: function(){ return null; } };\nvar caso;\n"
          "async function fetch(){ return { json: async function(){ return " + json.dumps(d) + "; } }; }\n" +
          codice + "\ncarica().then(function(){ console.log(JSON.stringify([_el.app.innerHTML, _el.prog.innerHTML])); });")
    app_html, prog = _node(js)
    fissi = {"giudica('vero')", "mostraNota();giudica('falso')", "mostraNota()", "giudica('non_so')"}
    r = _Raccogli()
    r.feed(app_html)
    for t, attrs in r.tag:
        assert t in {"div", "span", "b", "textarea", "button"}, (t, app_html)
        for k, v in attrs:
            assert k in ("class", "id", "placeholder") or (k == "onclick" and v in fissi), (t, k, v)
    controlla(prog, {"b"})


# ════════════════════════ Giro di correzione 02/01 (revisione indipendente #882) ════════════════════════
# P2-1: l'apostrofo nell'indirizzo (Wikipedia: L'Aquila, Pasta_all'amatriciana) torna link, codificato %27,
#       nelle tre copie di urlSicuro (chat, Causa, Protocolli), che restano allineate.
# P2-2: la rete di sicurezza (_ripulisciMd) provata DA SOLA con HTML grezzo, come se mdToHtml sbagliasse.
# P2-3: il chip «strumento» (?strumento=) accetta solo percorsi interni: niente //2130706433.
APOSTROFI = [("https://it.wikipedia.org/wiki/L'Aquila", "https://it.wikipedia.org/wiki/L%27Aquila"),
             ("https://it.wikipedia.org/wiki/Pasta_all'amatriciana",
              "https://it.wikipedia.org/wiki/Pasta_all%27amatriciana"),
             ("https://example.org/cerca?q=sant'agata#l'uovo", "https://example.org/cerca?q=sant%27agata#l%27uovo")]


def test_chat_link_con_apostrofo_torna_link_codificato():
    testi = ["Fonte: [L'Aquila](%s)" % u for u, _ in APOSTROFI]
    for (u, atteso), html in zip(APOSTROFI, _md(testi)):
        r = controlla(html, MD_AMMESSI, MD_ATTR)
        a = [dict(x) for t, x in r.tag if t == "a"]
        assert a == [{"href": atteso, "target": "_blank", "rel": "noopener noreferrer"}], (u, html)
        assert "".join(r.testo) == "Fonte: L'Aquila", html
        assert "'" not in html.split("</a>")[0].split(">")[0], html      # niente apostrofo grezzo nell'attributo


def test_causa_e_protocolli_link_con_apostrofo_torna_link_codificato():
    causa = leggi("templates/causa-nuovo.html")
    codice = _funzioni(causa, ["esc", "apprLista", "apprHtml"], ["urlSicuro"])
    js = (codice + "\nfunction _L(o){ return o.it; }\nconsole.log(JSON.stringify(" + json.dumps([u for u, _ in APOSTROFI]) +
          ".map(function(u){ return apprHtml({grado:'g', fonti:[{autori:'A', anno:2020, titolo:'T', url:u}]}, true); })));")
    amm = {"div", "span", "a", "ul", "li"}
    attr = {"*": ("class",), "a": ("class", "href", "target", "rel")}
    for (u, atteso), h in zip(APOSTROFI, _node(js)):
        a = [dict(x) for t, x in controlla(h, amm, attr).tag if t == "a"]
        assert [x["href"] for x in a] == [atteso], (u, h)
    pr = leggi("templates/protocolli-nuovo.html")
    nota = re.search(r"^\s*var NOTA_INTERNA = .*;$", pr, re.M).group(0)
    ev = [{"source": "F", "url": u} for u, _ in APOSTROFI] + [u for u, _ in APOSTROFI]
    js = (nota + "\n" + _funzioni(pr, ["riferimenti"], ["urlSicuro"]) + "\nconsole.log(JSON.stringify(riferimenti("
          "{il_punto:{evidence:" + json.dumps(ev) + "}}).map(function(r){ return r.url; })));")
    assert _node(js) == [a for _, a in APOSTROFI] * 2


def _corpo_url_sicuro(testo, nome):
    """Corpo di urlSicuro senza commenti e col valore di rifiuto normalizzato (null nella chat e in Causa,
    "" nei Protocolli): le tre copie devono restare identiche."""
    c = estrai_funzione(testo, "function %s(" % nome)
    c = re.sub(r"//[^\n]*", "", c.split("{", 1)[1])
    return re.sub(r"\s+", "", c).replace('return"";', "returnnull;")


def test_tre_copie_di_urlsicuro_identiche():
    copie = {"chat": _corpo_url_sicuro(CHAT, "_urlSicuro"),
             "causa": _corpo_url_sicuro(leggi("templates/causa-nuovo.html"), "urlSicuro"),
             "protocolli": _corpo_url_sicuro(leggi("templates/protocolli-nuovo.html"), "urlSicuro")}
    assert len(set(copie.values())) == 1, copie


# ─── P2-2: la rete da sola. Node non ha un DOM: l'HTML grezzo si analizza qui (html.parser, con la regola del
# browser per SVG/MathML: tagName minuscolo) in un albero di nodi finti con le stesse proprietà che
# _ripulisciMd usa (nodeType, tagName, attributes, childNodes, textContent, replaceChild, removeChild,
# removeAttribute, setAttribute). Il browser vero fa la stessa prova in test_xss_link_md_playwright.py.
X_ = "window.__x=1"
RETE_GREZZO = [
    f'<img src=x onerror="{X_}">', f"<IMG SRC=x OnErRoR={X_}>", f"<svg onload={X_}>",
    f'<svg><a xlink:href="javascript:{X_}"><text>x</text></a></svg>',
    f"<svg><animate onbegin={X_} attributeName=x dur=1s></svg>", f"<svg><set attributeName=onmouseover to={X_}></svg>",
    f"<math><mtext><table><mglyph><style><img src=x onerror={X_}>", f"<script>{X_}</script>",
    f'<iframe srcdoc="<script>parent.__x=1</script>"></iframe>', f"<details open ontoggle={X_}>x</details>",
    f"<input autofocus onfocus={X_}>", f'<a href="javascript:{X_}">js</a>', f'<a href=" javascript:{X_}">js</a>',
    f'<a href="https://e.invalid/ok" onmouseover="{X_}" style="position:fixed;inset:0" id=a class=c>ok</a>',
    f'<a href="https://e.invalid/ok" target=_self rel=opener ping=https://e.invalid/p>ok2</a>',
    f'<strong onclick="{X_}" style="background:url(javascript:{X_})">b</strong>',
    f'<em style="background:url(javascript:{X_})" onmouseover={X_}>e</em>', f"<br onload={X_} class=x>",
    f'<strong><img src=x onerror="{X_}"><a href="javascript:{X_}">x</a></strong>',
    f'<a href="https://e.invalid"><img src=x onerror="{X_}"><strong onclick="{X_}">in</strong></a>',
    f"<em><svg onload={X_}></svg></em>", f'<div onmouseover="{X_}">d</div>', f"<!--<img src=x onerror={X_}>-->",
    f'<form action="javascript:{X_}"><button formaction="javascript:{X_}">f</button></form>',
    f"<style>*{{background:url(javascript:{X_})}}</style>", f"<object data=javascript:{X_}></object>",
    f"<a is=x-a href=https://e.invalid/is>is</a>", f'<a href="https://u:p@e.invalid/">cred</a>',
]
_VUOTI = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}


def _albero(html):
    """HTML grezzo → albero JSON: testo = str, commento = {"!": …}, elemento = {"t", "a", "c"}."""
    radice = {"t": "#frammento", "a": [], "c": []}
    pila = [radice]
    estranei = []                                           # profondità SVG/MathML

    class P(HTMLParser):
        def handle_starttag(self, t, a):
            estraneo = t in ("svg", "math") or bool(estranei)
            el = {"t": t if estraneo else t.upper(), "a": [[k, v or ""] for k, v in a], "c": []}
            pila[-1]["c"].append(el)
            if t not in _VUOTI:
                pila.append(el)
                if estraneo:
                    estranei.append(t)

        def handle_startendtag(self, t, a):
            estraneo = t in ("svg", "math") or bool(estranei)
            pila[-1]["c"].append({"t": t if estraneo else t.upper(), "a": [[k, v or ""] for k, v in a], "c": []})

        def handle_endtag(self, t):
            for i in range(len(pila) - 1, 0, -1):
                if pila[i]["t"].lower() == t:
                    for el in pila[i:]:
                        if estranei and el["t"] == el["t"].lower():
                            estranei.pop()
                    del pila[i:]
                    return

        def handle_data(self, d):
            pila[-1]["c"].append(d)

        def handle_comment(self, d):
            pila[-1]["c"].append({"!": d})
    p = P(convert_charrefs=True)
    p.feed(html)
    p.close()
    return radice


_DOM_FINTO_RETE = r"""
function _testo(s){ return { nodeType: 3, data: s, parentNode: null, get textContent(){ return this.data; } }; }
var document = { createTextNode: _testo };
function _nodo(j){
  if(typeof j === "string") return _testo(j);
  if(j["!"] !== undefined) return { nodeType: 8, data: j["!"], parentNode: null, get textContent(){ return this.data; } };
  var e = { nodeType: j.t === "#frammento" ? 11 : 1, tagName: j.t, parentNode: null, childNodes: [],
    attributes: j.a.map(function(x){ return { name: x[0], value: x[1] }; }),
    removeAttribute: function(n){ this.attributes = this.attributes.filter(function(x){ return x.name !== n; }); },
    setAttribute: function(n, v){ this.removeAttribute(n); this.attributes.push({ name: n, value: String(v) }); },
    replaceChild: function(nuovo, vecchio){ var i = this.childNodes.indexOf(vecchio); if(i < 0) throw new Error("non figlio");
      this.childNodes[i] = nuovo; nuovo.parentNode = this; vecchio.parentNode = null; return vecchio; },
    removeChild: function(c){ var i = this.childNodes.indexOf(c); if(i < 0) throw new Error("non figlio");
      this.childNodes.splice(i, 1); c.parentNode = null; return c; },
    get textContent(){ return this.childNodes.map(function(c){ return c.nodeType === 8 ? "" : c.textContent; }).join(""); } };
  j.c.forEach(function(c){ var n = _nodo(c); n.parentNode = e; e.childNodes.push(n); });
  return e;
}
function _serializza(n){
  if(n.nodeType === 3) return n.data;
  if(n.nodeType === 8) return { "!": n.data };
  return { t: n.tagName, a: n.attributes.map(function(x){ return [x.name, x.value]; }), c: n.childNodes.map(_serializza) };
}
"""


def _rete_node(htmls):
    codice = _funzioni(CHAT, ["_ripulisciMd"], ["_urlSicuro"])
    rete = re.search(r"^\s*var _MD_TAG = .*;$", CHAT, re.M).group(0)
    return _node(_DOM_FINTO_RETE + rete + "\n" + codice + "\nconsole.log(JSON.stringify(" +
                 json.dumps([_albero(h) for h in htmls]) +
                 ".map(function(j){ var f = _nodo(j); _ripulisciMd(f); return _serializza(f); })));")


def _visita(n, out):
    if isinstance(n, dict) and "t" in n:
        out.append(n)
        for c in n["c"]:
            _visita(c, out)
    elif isinstance(n, dict):
        out.append(n)                                       # commento sopravvissuto
    return out


def test_rete_di_sicurezza_da_sola_html_grezzo_solo_a_strong_em_br_senza_attributi():
    """P2-2: HTML GREZZO (corpus OWASP) dritto in _ripulisciMd, senza mdToHtml davanti: escono solo
    A/STRONG/EM/BR, nessun commento, nessun attributo tranne href (http(s) rivalidato), target e rel fissi.
    Uccide M2 (_MD_TAG allargato a IMG/SVG) e M3 (attributi non tolti)."""
    out = _rete_node(RETE_GREZZO)
    for h, f in zip(RETE_GREZZO, out):
        nodi = _visita(f, [])[1:]
        for n in nodi:
            assert "t" in n, ("commento rimasto", h, f)
            assert n["t"] in ("A", "STRONG", "EM", "BR"), (h, n["t"])
            d = dict(n["a"])
            if n["t"] == "A":
                assert set(d) == {"href", "target", "rel"}, (h, d)
                assert _href_sicuro(d["href"]) and d["target"] == "_blank" and d["rel"] == "noopener noreferrer", (h, d)
            else:
                assert d == {}, (h, n)
    per = dict(zip(RETE_GREZZO, out))
    ok = per[RETE_GREZZO[13]]["c"][0]
    assert ok["t"] == "A" and dict(ok["a"]) == {"href": "https://e.invalid/ok", "target": "_blank",
                                                "rel": "noopener noreferrer"} and ok["c"] == ["ok"]
    assert per[RETE_GREZZO[15]]["c"] == [{"t": "STRONG", "a": [], "c": ["b"]}]
    assert per[RETE_GREZZO[11]]["c"] == ["js"]                        # javascript: → solo testo
    assert per[RETE_GREZZO[0]]["c"] == [""]                           # <img> → testo vuoto
    assert all(not _visita(per[h], [])[1:] for h in RETE_GREZZO[:11])  # IMG/SVG/MathML/script… tutti testo


def _percorso_interno_js():
    if "function _percorsoInterno(" in CHAT:
        return estrai_funzione(CHAT, "function _percorsoInterno(")
    # testa prima del giro di correzione: la regola era la regex in linea sul chip
    rx = re.search(r"if\(_str && (/\^.*?/i)\.test\(_str\)\)", CHAT).group(1)
    return "function _percorsoInterno(s){ return !!s && " + rx + ".test(s); }"


def test_chip_strumento_solo_percorsi_interni():
    """P2-3: ?strumento= diventa l'href del chip. Solo percorsi della stessa origine: una sola / iniziale,
    niente //host (anche IP decimale o esadecimale), niente schema, niente \\."""
    buoni = ["/banco/cocktail", "/banco/panificazione", "/banco", "/banco/food_cost-2/"]
    cattivi = ["//2130706433", "//0x7f000001", "//e.invalid/x", "///e.invalid", "/\\e.invalid", "\\\\e.invalid",
               "https://e.invalid", "javascript:alert(1)", "/banco//x", "/", "", "banco", "/ban co", "/%2Fe.invalid",
               "/banco?x=1", "/banco#x", "/" + "a" * 250]
    out = _node(_percorso_interno_js() + "\nconsole.log(JSON.stringify(" + json.dumps(buoni + cattivi) +
                ".map(function(s){ return _percorsoInterno(s) === true; })));")
    assert dict(zip(buoni + cattivi, out)) == {**{b: True for b in buoni}, **{c: False for c in cattivi}}
