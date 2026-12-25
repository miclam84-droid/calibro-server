"""Salvataggi e accesso verificati DA UTENTE (criterio di lancio C9, 23/12), nel browser vero.

Telefono emulato 412×915. Pagine vere servite da Flask, API vere su un Postgres locale
usa-e-getta (tests/salvataggi_ambiente.py). Esterni simulati: l'email di conferma (letta da una
lista), le risposte AI di Chiedi e di Causa (date dal browser, nessuna chiamata reale).
Senza Playwright/Chromium o senza PostgreSQL il test viene saltato.

Flussi: iscrizione → email → link → collegato → esci → accesso (password sbagliata e giusta);
Quaderno (nuovo appunto, rilettura dopo ricarica, archivia, altro dispositivo); Esperimenti → Quaderno;
Memoria del banco (anonimo → accesso: le misure restano sul telefono fino al sì; altro telefono; altro utente);
Chiedi (conversazioni salvate e riaperte; anonimo avvisato); Elimina account dalla pagina;
lingua scelta che resta dopo la ricarica; Causa (attesa dichiarata IT/EN/ES, secondi, limite 60 s)."""
import json
import threading

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from test_cancella_account import pg  # noqa: E402,F401  (fixture)
from salvataggi_ambiente import nuovo_db, collega, link_conferma  # noqa: E402

TEL = {"viewport": {"width": 412, "height": 915}, "is_mobile": True, "has_touch": True, "locale": "it-IT"}


@pytest.fixture(scope="module")
def srv(pg):  # noqa: F811
    from werkzeug.serving import make_server
    nuova = nuovo_db(pg)
    with pytest.MonkeyPatch.context() as mp:
        # porta scelta prima di collegare (serve a MATTER_BASE_URL, il link nell'email)
        segnaposto = {"app": None}
        server = make_server("127.0.0.1", 0, lambda e, s: segnaposto["app"](e, s), threaded=True)
        base = "http://127.0.0.1:%d" % server.server_port
        app, posta = collega(mp, nuova, base)
        segnaposto["app"] = app.wsgi_app
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield {"base": base, "posta": posta, "nuova": nuova}
        server.shutdown()


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:  # Chromium non installato
            pytest.skip("Chromium non disponibile: %s" % e)
        yield b
        b.close()


def _telefono(browser, srv, init=None):
    ctx = browser.new_context(**TEL)
    if init:
        ctx.add_init_script(init)
    pg_ = ctx.new_page()
    pg_.set_default_timeout(8000)

    def instrada(route):   # niente rete esterna (font, immagini remote)
        if route.request.url.startswith(srv["base"]):
            return route.continue_()
        return route.abort()
    pg_.route("**/*", instrada)
    return ctx, pg_


def _conta(srv, sql, params=()):
    c = srv["nuova"]()
    cur = c.cursor()
    cur.execute(sql, params)
    n = cur.fetchone()[0]
    c.close()
    return n


def _iscrivi(pg_, srv, email, pw):
    pg_.goto(srv["base"] + "/account?lang=it")
    pg_.click("#tab-iscriviti")
    pg_.fill("#form-iscriviti input[name=email]", email)
    pg_.fill("#form-iscriviti input[name=password]", pw)
    pg_.click("#form-iscriviti button[type=submit]")
    pg_.wait_for_selector("#form-iscriviti .acc-msg:not([hidden])")
    assert "Controlla la tua email" in pg_.inner_text("#form-iscriviti .acc-msg")
    link = link_conferma(srv["posta"], email)
    assert link, "email di conferma (simulata) non arrivata"
    pg_.goto(srv["base"] + link)
    pg_.wait_for_selector("#acc-stato:not([hidden])")


def _accedi(pg_, srv, email, pw):
    pg_.goto(srv["base"] + "/account?lang=it")
    pg_.fill("#form-accedi input[name=email]", email)
    pg_.fill("#form-accedi input[name=password]", pw)
    pg_.click("#form-accedi button[type=submit]")


def _lista_quaderno(pg_, srv):
    pg_.goto(srv["base"] + "/quaderno?lang=it")
    pg_.wait_for_function("document.getElementById('lista-state').hidden || "
                          "/Nessun|Non riesco/.test(document.getElementById('lista-state').textContent)")
    return [e.inner_text() for e in pg_.query_selector_all(".qd-item .qd-item-t")]


def _misura(pg_, srv, valore):
    pg_.goto(srv["base"] + "/banco/profilo?lang=it")
    pg_.fill("#fen", "Acidità")
    pg_.fill("#val", valore)
    pg_.fill("#uni", "%")
    pg_.click("#salva")
    pg_.wait_for_function("/Registrato|Non sono|Errore/.test(document.getElementById('hint').textContent)")
    assert "Registrato" in pg_.inner_text("#hint")


def _profilo(pg_, srv):
    pg_.goto(srv["base"] + "/banco/profilo?lang=it")
    pg_.wait_for_function("document.getElementById('prof').textContent.trim().length > 0")
    return pg_.inner_text("#prof")


# ── accesso ─────────────────────────────────────────────────────────────────

def test_iscrizione_email_link_collegato_esci_e_accesso(browser, srv):
    ctx, p = _telefono(browser, srv)
    try:
        _iscrivi(p, srv, "acc@prova.local", "password-acc-1")
        sub = p.inner_text("#acc-stato-sub")
        assert "conversazioni di Chiedi" in sub and "Il tuo Quaderno è sull'account" in sub   # PR quaderno-account
        assert "al sicuro sull'account" not in p.content()
        p.click("#btn-logout")
        p.wait_for_selector("#acc-ospite:not([hidden])")
        _accedi(p, srv, "acc@prova.local", "password-sbagliata")
        p.wait_for_selector("#form-accedi .acc-msg:not([hidden])")
        assert p.is_hidden("#acc-stato")
        _accedi(p, srv, "acc@prova.local", "password-acc-1")
        p.wait_for_selector("#acc-stato:not([hidden])")
        assert p.inner_text("#acc-stato-sub").startswith("Collegato come acc@prova.local")
    finally:
        ctx.close()


def test_password_dimenticata_email_link_nuova_password(browser, srv):
    ctx, p = _telefono(browser, srv)
    try:
        _iscrivi(p, srv, "reset@prova.local", "password-vecchia")
        p.click("#btn-logout")
        p.wait_for_selector("#acc-ospite:not([hidden])")
        p.click("#tab-reset")
        p.fill("#form-reset input[name=email]", "reset@prova.local")
        p.click("#form-reset button[type=submit]")
        p.wait_for_selector("#form-reset .acc-msg:not([hidden])")
        link = link_conferma(srv["posta"], "reset@prova.local", "reset")
        assert link, "email di reset (simulata) non arrivata"
        p.goto(srv["base"] + link)
        p.wait_for_selector("#form-reset-conferma:not([hidden])")
        p.fill("#form-reset-conferma input[name=password]", "password-nuova-1")
        p.click("#form-reset-conferma button[type=submit]")
        p.wait_for_selector("#form-reset-conferma .acc-msg.ok:not([hidden])")
        p.wait_for_selector("#form-accedi:not([hidden])", timeout=5000)
        assert p.is_visible(".acc-tabs")                 # le tab tornano (prima restavano nascoste)
        p.fill("#form-accedi input[name=email]", "reset@prova.local")
        p.fill("#form-accedi input[name=password]", "password-vecchia")
        p.click("#form-accedi button[type=submit]")
        p.wait_for_selector("#form-accedi .acc-msg:not([hidden])")
        assert p.is_hidden("#acc-stato")                 # la vecchia password non vale più
        p.fill("#form-accedi input[name=password]", "password-nuova-1")
        p.click("#form-accedi button[type=submit]")
        p.wait_for_selector("#acc-stato:not([hidden])")
    finally:
        ctx.close()


# ── Quaderno ────────────────────────────────────────────────────────────────

def test_quaderno_nuovo_appunto_ricarica_archivia_altro_dispositivo(browser, srv):
    ctx, p = _telefono(browser, srv)
    ctx2, p2 = _telefono(browser, srv)
    try:
        p.goto(srv["base"] + "/quaderno?lang=it")
        assert "Se hai fatto l'accesso, il tuo Quaderno è sull'account" in p.inner_text("#qd-dove")   # PR quaderno-account
        p.click("#btn-nuovo")
        p.fill("#f-titolo", "Idea per il sour")
        p.fill("#f-testo", "più lime, meno sciroppo")
        p.click("#btn-salva")
        p.wait_for_selector("#vista-dettaglio:not([hidden]) .qd-det-body")
        assert p.inner_text(".qd-det-body") == "più lime, meno sciroppo"
        p.reload()
        assert _lista_quaderno(p, srv) == ["Idea per il sour"]
        assert _lista_quaderno(p2, srv) == []              # un altro telefono non lo vede
        p.click(".qd-item")
        p.wait_for_selector("#vista-dettaglio:not([hidden]) .qd-det-body")
        p.once("dialog", lambda d: d.accept())
        p.click("#btn-archivia")
        p.wait_for_selector("#vista-lista:not([hidden])")
        assert _lista_quaderno(p, srv) == []
        for lang, frase in (("en", "If you're signed in, your Notebook is on your account"),
                            ("es", "Si has iniciado sesión, tu Cuaderno está en la cuenta")):
            p.goto(srv["base"] + "/quaderno?lang=" + lang)
            assert frase in p.inner_text("#qd-dove")
    finally:
        ctx.close()
        ctx2.close()


def test_esperimenti_salva_nel_quaderno(browser, srv):
    ctx, p = _telefono(browser, srv)
    try:
        p.goto(srv["base"] + "/esperimenti?f=fen-acidita&lang=it")
        p.wait_for_selector("#prova:not([hidden])")
        p.fill("#esito", "riuscito")
        p.click("#fatto")
        p.wait_for_function("/Salvato|Non sono/.test(document.getElementById('hint').textContent)")
        assert "Salvato nel Quaderno" in p.inner_text("#hint")
        assert _lista_quaderno(p, srv) == ["Esperimento · Acidità"]
    finally:
        ctx.close()


# ── Memoria del banco (il salvataggio di Calcola) ───────────────────────────

def test_memoria_banco_resta_dopo_l_accesso_e_va_all_utente_giusto(browser, srv):
    ctx, p = _telefono(browser, srv)
    ctx2, p2 = _telefono(browser, srv)
    ctx3, p3 = _telefono(browser, srv)
    try:
        for v in ("1,0", "1,1", "1,2"):
            _misura(p, srv, v)
        assert "su 3 misure" in _profilo(p, srv)
        assert "Senza account è salvata solo su questo dispositivo" in p.inner_text("#conserva-txt")
        _iscrivi(p, srv, "banco@prova.local", "password-banco-1")
        # PR misure-consenso: all'accesso le misure NON passano da sole; la pagina chiede
        assert "Ancora nessun fenomeno" in _profilo(p, srv)
        p.wait_for_selector("#banco-sposta:not([hidden]) #qd-sposta-t")
        assert "3 misure della Memoria del banco" in p.inner_text("#banco-sposta")
        p.click("#banco-sposta #qd-sposta-si")
        p.wait_for_selector("#banco-sposta .qd-sposta-esito.ok")
        # col sì la pagina (che legge col token) le mostra sull'account
        p.wait_for_function("document.getElementById('prof').textContent.indexOf('su 3 misure') >= 0")
        assert "su 3 misure" in _profilo(p, srv)
        assert "salvata sul tuo account" in p.inner_text("#conserva-txt")
        # stesso account, altro telefono
        _accedi(p2, srv, "banco@prova.local", "password-banco-1")
        p2.wait_for_selector("#acc-stato:not([hidden])")
        assert "su 3 misure" in _profilo(p2, srv)
        # un altro utente non vede le misure
        _iscrivi(p3, srv, "altro@prova.local", "password-altro-1")
        assert "Ancora nessun fenomeno" in _profilo(p3, srv)
        # uscendo, sul telefono restano visibili solo le misure del dispositivo (nessuna)
        p.goto(srv["base"] + "/account?lang=it")
        p.click("#btn-logout")
        assert "Ancora nessun fenomeno" in _profilo(p, srv)
    finally:
        ctx.close()
        ctx2.close()
        ctx3.close()


# ── Chiedi: conversazioni ───────────────────────────────────────────────────

def _ai_finta(route):
    if route.request.method != "POST":
        return route.continue_()
    if "/chiedi/stream" in route.request.url:   # lo stream non c'è: la pagina ripiega su /chiedi
        return route.fulfill(status=500, content_type="application/json", body="{}")
    domanda = (json.loads(route.request.post_data or "{}").get("domanda") or "")
    return route.fulfill(status=200, content_type="application/json",
                         body=json.dumps({"risposta": "RISPOSTA SIMULATA a: " + domanda}))


def test_chiedi_conversazioni_salvate_riaperte_e_separate(browser, srv):
    ctx, p = _telefono(browser, srv)
    ctx2, p2 = _telefono(browser, srv)
    ctx3, p3 = _telefono(browser, srv)
    try:
        _iscrivi(p, srv, "chiedi@prova.local", "password-chiedi-1")
        p.route("**/chiedi**", _ai_finta)
        p.goto(srv["base"] + "/chiedi-nuovo?lang=it")
        assert p.is_hidden("#ctx-anon")
        for q in ("Perché il sour è aspro?", "E con più zucchero?"):
            p.fill("#domanda", q)
            p.click("#invia")
            p.wait_for_function("document.body.innerText.indexOf(%s) >= 0" % json.dumps("RISPOSTA SIMULATA a: " + q))
        p.wait_for_timeout(500)          # il salvataggio parte a fine risposta, in silenzio
        p.reload()
        p.click("#conv-apri")
        p.wait_for_selector("#conv-lista .conv-voce")
        assert p.inner_text("#conv-lista .conv-voce-tit") == "Perché il sour è aspro?"
        p.click("#conv-lista .conv-voce-txt")
        p.wait_for_function("document.body.innerText.indexOf('RISPOSTA SIMULATA a: E con più zucchero?') >= 0")

        _iscrivi(p2, srv, "chiedi2@prova.local", "password-chiedi-2")
        p2.goto(srv["base"] + "/chiedi-nuovo?lang=it")
        p2.click("#conv-apri")
        p2.wait_for_selector("#conv-lista .conv-vuoto")

        p3.route("**/chiedi**", _ai_finta)
        p3.goto(srv["base"] + "/chiedi-nuovo?lang=it")
        assert "Senza account questa conversazione non viene salvata" in p3.inner_text("#ctx-anon")
    finally:
        ctx.close()
        ctx2.close()
        ctx3.close()


# ── Elimina account ─────────────────────────────────────────────────────────

def test_elimina_account_dalla_pagina(browser, srv):
    ctx, p = _telefono(browser, srv)
    try:
        _iscrivi(p, srv, "via@prova.local", "password-via-12")
        _misura(p, srv, "1,5")
        p.goto(srv["base"] + "/account?lang=it")
        p.click("#btn-canc-apri")
        assert "il Quaderno dell'account" in p.inner_text("#canc-passo1")   # PR quaderno-account
        p.click("#btn-canc-avanti")
        p.fill("#canc-pw", "password-via-12")
        p.check("#canc-spunta")
        p.click("#btn-canc-conferma")
        p.wait_for_selector("#acc-cancellato:not([hidden])")
        assert "il Quaderno dell'account" in p.inner_text("#acc-cancellato-txt")
        assert _conta(srv, "SELECT count(*) FROM utenti WHERE email='via@prova.local'") == 0
        assert p.evaluate("localStorage.getItem('matter_token')") is None
    finally:
        ctx.close()


# ── preferenza: lingua ──────────────────────────────────────────────────────

def test_lingua_scelta_resta_dopo_la_ricarica(browser, srv):
    ctx, p = _telefono(browser, srv)
    try:
        p.goto(srv["base"] + "/quaderno")
        assert p.inner_text("#btn-nuovo") == "+ Nuovo appunto"
        p.click("#lang-switch")                      # it → en
        assert p.inner_text("#btn-nuovo") == "+ New note"
        p.reload()
        assert p.inner_text("#btn-nuovo") == "+ New note"
        assert p.evaluate("localStorage.getItem('matter_lang')") == "en"
    finally:
        ctx.close()


# ── Causa: attesa dichiarata ────────────────────────────────────────────────

# risposta di /v1/diagnosi simulata nel browser, con un ritardo (nessuna chiamata AI)
DIAGNOSI_FINTA = """(function(){ var f0 = window.fetch; window.fetch = function(u, o){
  if (String(u).indexOf('/v1/diagnosi') >= 0){ return new Promise(function(res, rej){
    var t = setTimeout(function(){ res(new Response(JSON.stringify({fenomeno:'lievitazione',
      cause:[{causa:'impasto poco maturo', probabilita:'media'}], sensori_da_controllare:[]}),
      {status:200, headers:{'Content-Type':'application/json'}})); }, window.__RITARDO || 2500);
    if (o && o.signal){ o.signal.addEventListener('abort', function(){ clearTimeout(t);
      rej(new DOMException('aborted', 'AbortError')); }); } }); }
  return f0.apply(this, arguments); }; })();"""


def test_causa_dichiara_l_attesa_e_mostra_i_secondi(browser, srv):
    ctx, p = _telefono(browser, srv, init=DIAGNOSI_FINTA)
    try:
        for lang, frase in (("it", "La risposta può richiedere fino a 40 secondi."),
                            ("en", "The answer can take up to 40 seconds."),
                            ("es", "La respuesta puede tardar hasta 40 segundos.")):
            p.goto(srv["base"] + "/causa-nuovo?lang=" + lang)
            assert p.inner_text("#causa-attesa") == frase
            assert p.is_visible("#causa-attesa")
        p.goto(srv["base"] + "/causa-nuovo?lang=it")
        p.fill("#sintomo", "il cornicione non cresce")
        p.click("#btn-diagnosi")
        p.wait_for_function("(document.getElementById('attesa-sec')||{}).textContent && "
                            "/^1 s/.test(document.getElementById('attesa-sec').textContent)", timeout=4000)
        assert "può richiedere fino a 40 secondi" in p.inner_text("#attesa-sec")
        assert p.is_disabled("#btn-diagnosi")
        p.wait_for_selector("#risultati:not([hidden])", timeout=6000)
        assert p.is_hidden("#stato") and p.is_enabled("#btn-diagnosi")
    finally:
        ctx.close()


def test_causa_smette_di_aspettare_dopo_60_secondi(browser, srv):
    ctx, p = _telefono(browser, srv, init="window.__RITARDO = 999999;" + DIAGNOSI_FINTA)
    try:
        p.clock.install()
        p.goto(srv["base"] + "/causa-nuovo?lang=it")
        p.fill("#sintomo", "il drink è troppo dolce")
        p.click("#btn-diagnosi")
        p.clock.run_for(59000)
        assert "59 s" in p.inner_text("#attesa-sec")
        p.clock.run_for(2000)
        p.wait_for_function("/smesso di aspettare/.test(document.getElementById('stato').textContent)")
        assert p.inner_text("#stato") == "Nessuna risposta dopo 60 secondi: ho smesso di aspettare. Riprova tra poco."
        assert p.is_enabled("#btn-diagnosi")
    finally:
        ctx.close()
