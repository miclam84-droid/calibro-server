"""Revisione #880, P1 (XSS nei link del markdown) nel browser vero, telefono 412×915.

1. /chiedi-nuovo, risposta in streaming col corpus di payload noti: nel DOM delle bolle nessun attributo
   evento, nessun href che non sia http(s), nessun <img>/<svg>/<iframe>/<script>/<style>; passando sopra,
   mettendo il fuoco e cliccando i link non parte niente (window.__x resta indefinito); il link normale
   resta un link (href, target _blank, rel noopener noreferrer).
2. Storico riaperto (convApri: l'elenco e la conversazione arrivano dal server, qui simulati): stesse prove,
   e il titolo della conversazione resta testo.
3. Anteprima della carta con l'accento scelto dal modello «red;background:url(…)»: il server lo rimette al
   colore di sempre e la pagina disegna solo esadecimale.
4. Le altre pagine della classe, nel browser: Causa (link alle fonti), Protocolli (riferimenti),
   Laboratorio (esc dentro value="…"). La pagina admin e l'HTML del server sono in test_xss_link_md.py.

Postgres VERO usa-e-getta, pagine e API vere servite da Flask; AI SIMULATA, nessuna rete esterna (le
richieste fuori dal server di prova vengono interrotte). Senza Playwright/Chromium o PostgreSQL: saltati."""
import json

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

import ai_gateway as GW  # noqa: E402
from quaderno_account_ambiente import pg_q  # noqa: E402,F401
from test_onesta_utente_playwright import _telefono, browser, s, srv  # noqa: E402,F401
import test_xss_link_md as X  # noqa: E402

NORMALE = "Vedi [la fonte](https://example.org/fonte?a=1&b=2) per i dettagli."
FINE = "Fine del corpus."
TESTO = "\n\n".join(X.CORPUS + [NORMALE, FINE])

# Tutto ciò che nel DOM della lista potrebbe eseguire codice o portare fuori.
SONDA = r"""(sel) => {
  const root = document.querySelector(sel);
  const out = {eventi: [], href: [], vietati: [], link: []};
  root.querySelectorAll('*').forEach(el => {
    for (const a of el.attributes) {
      if (/^on/i.test(a.name)) out.eventi.push(el.tagName + ' ' + a.name);
      if (/^(href|src|srcdoc|xlink:href|formaction|action|style)$/i.test(a.name) && el.tagName !== 'A'
          && !el.closest('.menu-ant') && !el.closest('.bolla--matter[style]')) out.vietati.push(el.tagName + ' ' + a.name);
    }
    if (/^(IMG|SVG|IFRAME|SCRIPT|STYLE|OBJECT|EMBED|FORM|INPUT|TEXTAREA|BUTTON|LINK|META|BASE)$/i.test(el.tagName)
        && el.closest('.bolla--matter') && !el.closest('.menu-ant')) out.vietati.push(el.tagName);
    if (el.tagName === 'A') {
      const h = el.getAttribute('href') || '';
      out.link.push({href: h, target: el.getAttribute('target'), rel: el.getAttribute('rel'), testo: el.textContent});
      let ok = false;
      try { const u = new URL(h, location.href); ok = (u.protocol === 'https:' || u.protocol === 'http:'); } catch (e) {}
      if (!ok) out.href.push(h);
    }
  });
  return out;
}"""


def _prova_link(p, sel):
    """Passa sopra, mette il fuoco e clicca ogni link (le uscite verso altri siti sono interrotte)."""
    n = p.locator(sel + " a").count()
    for i in range(n):
        a = p.locator(sel + " a").nth(i)
        a.hover()
        a.focus()
        a.dispatch_event("mouseover")
        a.dispatch_event("focus")
    p.evaluate("""(sel) => document.querySelectorAll(sel + ' *').forEach(el => {
        ['mouseover','mouseenter','focus','click','load','error','animationstart'].forEach(t => {
          if (t !== 'click' || el.tagName !== 'A') el.dispatchEvent(new Event(t)); }); })""", sel)
    p.wait_for_timeout(150)
    return p.evaluate("typeof window.__x")


def _verifica(p, sel):
    d = p.evaluate(SONDA, sel)
    assert d["eventi"] == [] and d["href"] == [] and d["vietati"] == [], d
    assert _prova_link(p, sel) == "undefined"
    return d


def test_chat_streaming_corpus_xss_niente_esegue_e_il_link_normale_funziona(browser, s, monkeypatch):  # noqa: F811
    def stream(model, messages, **k):
        for i in range(0, len(TESTO), 97):            # a pezzi: passa anche dal render intermedio (safeMd)
            yield {"tipo": "testo", "delta": TESTO[i:i + 97]}
        yield {"tipo": "stop", "stop_reason": "end_turn"}
    monkeypatch.setattr(GW, "_anthropic_stream", stream)
    ctx, p, errori = _telefono(browser, s)
    # ogni nodo che entra nella lista durante lo streaming (anche per un solo frame) viene controllato
    p.add_init_script("""(function(){ const P = '[onmouseover],[onerror],[onload],[onfocus],[onclick],img,svg,iframe,script,style,object,embed';
      new MutationObserver(ms => ms.forEach(m => m.addedNodes.forEach(n => {
        if (n.nodeType === 1 && n.closest('#lista') && (n.matches(P) || n.querySelector(P)))
          (window.__visti = window.__visti || []).push(n.outerHTML.slice(0, 200)); })))
      .observe(document, {childList: true, subtree: true}); })();""")
    p.goto(s["base"] + "/chiedi-nuovo?lang=it")
    p.fill("#domanda", "Domanda sintetica di prova per il corpus.")
    p.click("#invia")
    p.wait_for_function("document.querySelector('#lista').innerText.indexOf(%s) !== -1" % json.dumps(FINE))
    p.wait_for_function("!document.querySelector('.pensa')")
    d = _verifica(p, "#lista")
    # durante lo streaming nessun nodo pericoloso è mai entrato nella lista (nemmeno per un frame)
    assert p.evaluate("window.__visti || []") == []
    normali = [x for x in d["link"] if x["testo"] == "la fonte"]
    assert normali == [{"href": "https://example.org/fonte?a=1&b=2", "target": "_blank",
                        "rel": "noopener noreferrer", "testo": "la fonte"}], d["link"]
    testo = p.inner_text("#lista")
    assert "<img src=x onerror=" in testo and "javascript:window.__x=1" in testo   # il payload si legge come testo
    assert errori == []
    ctx.close()


def test_storico_riaperto_convapri_stesse_difese(browser, s):  # noqa: F811
    ctx, p, errori = _telefono(browser, s)
    p.add_init_script("localStorage.setItem('matter_token', 'tok-finto-di-prova');")
    elenco = {"conversazioni": [{"id": "c1", "titolo": '<img src=x onerror="window.__x=1">', "n": 2,
                                 "aggiornata": "2027-01-02T10:00:00"}]}
    conv = {"conversazione_id": "c1", "messaggi": [{"ruolo": "utente", "testo": '<img src=x onerror="window.__x=1">'},
                                                   {"ruolo": "matter", "testo": TESTO, "fonte": "web"}]}

    def risposta(route):
        u = route.request.url
        if u.endswith("/v1/conversazioni") or "/v1/conversazioni?" in u:
            return route.fulfill(status=200, content_type="application/json", body=json.dumps(elenco))
        if "/v1/conversazioni/c1" in u:
            return route.fulfill(status=200, content_type="application/json", body=json.dumps(conv))
        return route.continue_() if u.startswith(s["base"]) else route.abort()
    p.unroute("**/*")
    p.route("**/*", risposta)
    p.goto(s["base"] + "/chiedi-nuovo?lang=it")
    p.click("#conv-apri")
    p.wait_for_selector(".conv-voce-txt")
    assert p.locator("#conv-lista img").count() == 0
    assert '<img src=x onerror="window.__x=1">' in p.inner_text("#conv-lista")
    p.click(".conv-voce-txt")
    p.wait_for_function("document.querySelector('#lista').innerText.indexOf(%s) !== -1" % json.dumps(FINE))
    d = _verifica(p, "#lista")
    assert [x["href"] for x in d["link"] if x["testo"] == "la fonte"] == ["https://example.org/fonte?a=1&b=2"]
    assert errori == []
    ctx.close()


def test_anteprima_carta_accento_del_modello_solo_esadecimale(browser, s, monkeypatch):  # noqa: F811
    chiamate = []

    def stream(model, messages, **k):
        chiamate.append(1)
        if len(chiamate) == 1:
            yield {"tipo": "tool_use", "id": "tu1", "name": "componi_menu",
                   "input": {"titolo": "Carta", "accent": "red;background:url(https://e.invalid/x)",
                             "voci": [{"nome": "Piatto", "prezzo": "9"}]}}
            yield {"tipo": "stop", "stop_reason": "tool_use"}
        else:
            yield {"tipo": "testo", "delta": "Ecco la carta."}
            yield {"tipo": "stop", "stop_reason": "end_turn"}
    monkeypatch.setattr(GW, "_anthropic_stream", stream)
    ctx, p, errori = _telefono(browser, s)
    with p.expect_response(lambda r: "/chiedi/stream" in r.url) as info:
        p.goto(s["base"] + "/chiedi-nuovo?lang=it")
        p.fill("#domanda", "Preparami una carta di prova con un piatto.")
        p.click("#invia")
    p.wait_for_selector(".menu-ant")
    p.wait_for_function("!document.querySelector('.pensa')")
    corpo = info.value.text()
    assert '"accent": "#9e4d1c"' in corpo and "e.invalid" not in corpo          # il server l'ha rimesso
    stile = p.evaluate("document.querySelector('.menu-ant span[style*=\"border-radius:3px\"]').getAttribute('style')")
    assert "background:#9e4d1c;" in stile and "url(" not in stile
    assert errori == []
    ctx.close()


# ─── 4. le altre pagine della classe, funzioni vere nel browser vero ───
def _pagina(browser):
    ctx = browser.new_context()
    p = ctx.new_page()
    p.route("**/*", lambda r: r.fulfill(status=200, body="") if r.request.url.startswith("http://sonda.invalid")
            else r.abort())
    p.goto("http://sonda.invalid/")
    p.set_content("<div id=out></div>")
    return ctx, p


def test_causa_protocolli_laboratorio_nel_browser(browser):  # noqa: F811
    ctx, p = _pagina(browser)
    causa = X.leggi("templates/causa-nuovo.html")
    p.add_script_tag(content=X._funzioni(causa, ["esc", "apprLista", "apprHtml"], ["urlSicuro"]) +
                     "\nfunction _L(o){ return o.it; }")
    urls = X.URL_PERICOLOSI_GRAFO + ["https://doi.org/10.1/x"]
    p.evaluate("(u) => { document.getElementById('out').innerHTML = u.map(x => apprHtml({grado:'g', fonti:"
               "[{autori:'A', url:x, titolo:'<img src=x onerror=window.__x=1>'}]}, true)).join(''); }", urls)
    d = _verifica(p, "#out")
    assert [x["href"] for x in d["link"]] == ["https://doi.org/10.1/x"]

    pr = X.leggi("templates/protocolli-nuovo.html")
    import re
    nota = re.search(r"^\s*var NOTA_INTERNA = .*;$", pr, re.M).group(0)
    e = re.search(r"var e = function\(s\)\{.*?\}\); \};", pr, re.S).group(0)
    p.add_script_tag(content=nota + "\n" + e + "\n" + X._funzioni(pr, ["riferimenti"], ["urlSicuro"]))
    p.evaluate("(u) => { document.getElementById('out').innerHTML = riferimenti({il_punto:{evidence:"
               "u.map((x, i) => ({source:'F' + i, url:x}))}}).map(r => r.url ? '<a href=\"'+e(r.url)+'\" "
               "target=\"_blank\" rel=\"noopener noreferrer\">'+e(r.testo)+'</a>' : e(r.testo)).join(''); }", urls)
    d = _verifica(p, "#out")
    assert [x["href"] for x in d["link"]] == ["https://doi.org/10.1/x"]

    lab = X.leggi("templates/lab-esperimento.html")
    p.add_script_tag(content="var escLab = (function(){ " + X.estrai_funzione(lab, "function esc(") + " return esc; })();")
    p.evaluate("(v) => { document.getElementById('out').innerHTML = v.map(x => '<select><option value=\"'+escLab(x)+'\" "
               "data-id=\"'+escLab(x)+'\">'+escLab(x)+'</option></select>').join(''); }", X.VIRGOLETTE)
    d = p.evaluate(SONDA, "#out")
    assert d["eventi"] == [] and _prova_link(p, "#out") == "undefined"
    assert p.evaluate("[...document.querySelectorAll('#out option')].map(o => o.value)") == X.VIRGOLETTE
    ctx.close()


# ═════════ Giro di correzione 02/01 (revisione indipendente #882) ═════════
def _funzioni_chat():
    src = X.CHAT
    a = src.index("  function _escHtml(s){")
    b = src.index("  // DURANTE lo streaming")
    return src[a:b] + "\nwindow.T = {mettiMd: mettiMd, _ripulisciMd: _ripulisciMd};"


_OSSERVA = """() => { window.__bad = []; const ok = {A: 1, STRONG: 1, EM: 1, BR: 1};
  window.alert = window.confirm = window.prompt = function(){ window.__x = 1; };
  new MutationObserver(ms => { for (const m of ms) for (const n of m.addedNodes) {
    const tutti = [n]; if (n.querySelectorAll) tutti.push(...n.querySelectorAll('*'));
    for (const e of tutti) { if (e.nodeType === 8) window.__bad.push('COMMENTO'); if (e.nodeType !== 1 || e.id === 'out' || e.classList.contains('caso')) continue;
      if (!ok[e.tagName]) window.__bad.push('TAG ' + e.tagName);
      for (const at of e.attributes) { if (!/^(href|target|rel)$/.test(at.name)) window.__bad.push('ATTR ' + e.tagName + ' ' + at.name);
        if (at.name === 'href' && !/^https?:\\/\\//.test(at.value)) window.__bad.push('HREF ' + at.value); } } } })
  .observe(document.getElementById('out'), {childList: true, subtree: true}); }"""


def test_rete_di_sicurezza_da_sola_html_grezzo_nel_browser(browser):  # noqa: F811
    """P2-2: HTML GREZZO (corpus OWASP) → <template> → SOLO _ripulisciMd → DOM, come se mdToHtml sbagliasse.
    MutationObserver sul contenitore: nessun nodo fuori da A/STRONG/EM/BR, nessun attributo fuori da
    href/target/rel, nessun href non http(s), nemmeno per un frame; eventi su ogni nodo: window.__x resta
    indefinito. Uccide M2 (_MD_TAG con IMG e SVG) e M3 (attributi non tolti)."""
    ctx, p = _pagina(browser)
    p.add_script_tag(content=_funzioni_chat())
    p.evaluate(_OSSERVA)
    p.evaluate("""(H) => { const out = document.getElementById('out'); H.forEach(h => {
        const t = document.createElement('template'); t.innerHTML = h; T._ripulisciMd(t.content);
        const d = document.createElement('div'); d.className = 'caso'; out.appendChild(d); d.appendChild(t.content); }); }""",
               X.RETE_GREZZO)
    assert p.evaluate("window.__bad") == []
    assert _prova_link(p, "#out") == "undefined"
    assert p.evaluate("typeof window.__x") == "undefined"
    html = p.evaluate("[...document.querySelectorAll('#out > .caso')].map(d => d.innerHTML)")
    assert html[13] == '<a href="https://e.invalid/ok" target="_blank" rel="noopener noreferrer">ok</a>'
    assert html[15] == "<strong>b</strong>" and html[11] == "js" and html[0] == ""
    # P2-1 nel browser vero: il link con l'apostrofo resta link, codificato
    d = p.evaluate("() => { const e = document.createElement('div'); "
                   "T.mettiMd(e, \"Fonte: [L'Aquila](https://it.wikipedia.org/wiki/L'Aquila)\"); return e.innerHTML; }")
    assert d == ('Fonte: <a href="https://it.wikipedia.org/wiki/L%27Aquila" target="_blank" '
                 "rel=\"noopener noreferrer\">L'Aquila</a>")
    ctx.close()


def test_analisi_foto_e_messaggi_della_foto_passano_dalla_rete(browser, s):  # noqa: F811
    """PR #880 (chat nuova, pulsanti foto): l'analisi che arriva da /v1/vision entra come bolla di Matter da
    aggiungiBolla → mettiMd (stesse difese della chat); il messaggio d'errore del server resta testo
    (aggiungiErrore → textContent). /v1/vision simulato dalla pagina, nessun modello."""
    ctx, p, errori = _telefono(browser, s)
    ctx.add_init_script("localStorage.setItem('matter_token', 'tok-finto-di-prova'); localStorage.setItem('matter_piano', 'pro');")
    risposte = [{"status": 200, "body": {"analisi": TESTO}},
                {"status": 400, "body": {"errore": '<img src=x onerror="window.__x=1"> foto non leggibile'}}]

    def vision(route):
        r = risposte.pop(0)
        return route.fulfill(status=r["status"], content_type="application/json", body=json.dumps(r["body"]))

    def altro(route):
        u = route.request.url
        if "/v1/vision" in u:
            return vision(route)
        if "/v1/conversazioni" in u:
            return route.fulfill(status=200, content_type="application/json", body="{}")
        return route.continue_() if u.startswith(s["base"]) else route.abort()
    p.unroute("**/*")
    p.route("**/*", altro)
    p.goto(s["base"] + "/chiedi-nuovo?lang=it")
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), (190, 130, 60)).save(buf, "JPEG")
    foto = {"name": "scatto.jpg", "mimeType": "image/jpeg", "buffer": buf.getvalue()}
    p.set_input_files("#foto-galleria", foto)
    p.wait_for_function("document.querySelector('#lista').innerText.indexOf(%s) !== -1" % json.dumps(FINE))
    p.wait_for_function("!document.querySelector('.pensa')")
    n = p.evaluate("""() => { const b = [...document.querySelectorAll('#lista .bolla--matter')]
        .filter(x => x.innerText.indexOf('Fine del corpus.') !== -1); if (b.length === 1) b[0].id = 'analisi'; return b.length; }""")
    assert n == 1
    d = _verifica(p, "#analisi")
    assert [x["href"] for x in d["link"] if x["testo"] == "la fonte"] == ["https://example.org/fonte?a=1&b=2"]
    p.set_input_files("#foto-galleria", foto)
    p.wait_for_selector(".bolla--errore")
    err = p.locator(".bolla--errore").last
    assert '<img src=x onerror="window.__x=1"> foto non leggibile' in err.inner_text()
    assert err.locator("img").count() == 0
    assert p.evaluate("typeof window.__x") == "undefined"
    assert errori == []
    ctx.close()


def test_chip_strumento_solo_percorsi_interni_nel_browser(browser, s):  # noqa: F811
    """P2-3: /chiedi-nuovo?strumento=//2130706433 (IP decimale) non diventa un link esterno: il chip resta
    nascosto e senza href. Un percorso interno vero (/banco/cocktail) funziona come prima."""
    import urllib.parse as U
    ctx, p, errori = _telefono(browser, s)
    for cattivo in ("//2130706433", "//0x7f000001", "/\\e.invalid", "https://e.invalid", "/banco//x"):
        p.goto(s["base"] + "/chiedi-nuovo?lang=it&strumento=" + U.quote(cattivo, safe="") + "&strumento_label=Apri")
        assert p.evaluate("document.getElementById('chat-strumento').hidden") is True, cattivo
        assert p.evaluate("document.getElementById('chat-strumento').getAttribute('href')") is None, cattivo
    p.goto(s["base"] + "/chiedi-nuovo?lang=it&strumento=%2Fbanco%2Fcocktail&strumento_label=Calcolatore")
    assert p.evaluate("document.getElementById('chat-strumento').hidden") is False
    assert p.evaluate("document.getElementById('chat-strumento').getAttribute('href')") == "/banco/cocktail"
    assert p.inner_text("#chat-strumento") == "Calcolatore"
    assert errori == []
    ctx.close()
