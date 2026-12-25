"""Memoria del banco e stato dei fenomeni sull'account SOLO con il sì (PR misure-consenso), nel
browser vero, telefono 412×915.

Pagine vere servite da Flask (/banco/profilo, /account, /quaderno), API vere su un Postgres locale
usa-e-getta (tests/quaderno_account_ambiente.py). Email di conferma simulata. Nessuna AI, nessuna
rete esterna. Il riquadro è lo stesso del Quaderno (static/quaderno-sposta.js), esteso.

Flussi:
1. telefono condiviso: A misura da anonimo, B accede → le misure non passano; il riquadro (su
   Memoria del banco) chiede con il conteggio; B dice «no» → restano; su Account resta la via per
   spostarle; A accede e dice sì → passano ad A; B e un anonimo non vedono niente; IT/EN/ES;
2. misura nata dopo l'anteprima: resta sul telefono, la domanda si rifà solo per lei; misura dello
   stesso fenomeno dopo l'anteprima → «sono cambiati», niente spostato;
3. sì ripetuto (stessi id): niente doppioni;
4. cancellazione dell'account dalla pagina: le misure spostate spariscono, quelle mai spostate restano.
Senza Playwright/Chromium o senza PostgreSQL i test vengono saltati."""
import threading

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from quaderno_account_ambiente import pg_q, nuovo_db, collega  # noqa: E402,F401
from salvataggi_ambiente import link_conferma  # noqa: E402

TEL = {"viewport": {"width": 412, "height": 915}, "is_mobile": True, "has_touch": True, "locale": "it-IT"}
BOX = "#banco-sposta"
ACC = "#acc-quaderno-sposta"


@pytest.fixture(scope="module")
def srv(pg_q):  # noqa: F811
    from werkzeug.serving import make_server
    nuova, dsn = nuovo_db(pg_q)
    with pytest.MonkeyPatch.context() as mp:
        segnaposto = {"app": None}
        server = make_server("127.0.0.1", 0, lambda e, s: segnaposto["app"](e, s), threaded=True)
        base = "http://127.0.0.1:%d" % server.server_port
        app, posta = collega(mp, nuova, dsn, base)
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


def _telefono(browser, srv):
    ctx = browser.new_context(**TEL)
    p = ctx.new_page()
    p.set_default_timeout(8000)
    reg = {"errori_js": []}
    p.on("pageerror", lambda e: reg["errori_js"].append(str(e)))
    p.route("**/*", lambda r: r.continue_() if r.request.url.startswith(srv["base"]) else r.abort())
    return ctx, p, reg


def _conta(srv, sql, params=()):
    c = srv["nuova"]()
    cur = c.cursor()
    cur.execute(sql, params)
    n = cur.fetchone()[0]
    c.close()
    return n


def _iscrivi(p, srv, email, pw):
    p.goto(srv["base"] + "/account?lang=it")
    p.click("#tab-iscriviti")
    p.fill("#form-iscriviti input[name=email]", email)
    p.fill("#form-iscriviti input[name=password]", pw)
    p.click("#form-iscriviti button[type=submit]")
    p.wait_for_selector("#form-iscriviti .acc-msg:not([hidden])")
    p.goto(srv["base"] + link_conferma(srv["posta"], email))
    p.wait_for_selector("#acc-stato:not([hidden])")


def _accedi(p, srv, email, pw):
    p.goto(srv["base"] + "/account?lang=it")
    p.fill("#form-accedi input[name=email]", email)
    p.fill("#form-accedi input[name=password]", pw)
    p.click("#form-accedi button[type=submit]")
    p.wait_for_selector("#acc-stato:not([hidden])")


def _esci(p, srv):
    p.goto(srv["base"] + "/account?lang=it")
    p.click("#btn-logout")
    p.wait_for_selector("#acc-ospite:not([hidden])")


def _misura(p, srv, fen, valore):
    p.goto(srv["base"] + "/banco/profilo?lang=it")
    p.fill("#fen", fen)
    p.fill("#val", valore)
    p.fill("#uni", "%")
    p.click("#salva")
    p.wait_for_function("/Registrato|Non sono|Errore/.test(document.getElementById('hint').textContent)")
    assert "Registrato" in p.inner_text("#hint")


def _profilo(p, srv):
    p.goto(srv["base"] + "/banco/profilo?lang=it")
    p.wait_for_function("document.getElementById('prof').textContent.trim().length > 0")
    return p.inner_text("#prof")


def _riquadro(p, sel=BOX):
    p.wait_for_selector(sel + ":not([hidden]) #qd-sposta-t")
    return p.inner_text(sel)


def _si(p, sel=BOX):
    p.click(sel + " #qd-sposta-si")
    p.wait_for_selector(sel + " .qd-sposta-esito.ok")
    return p.inner_text(sel + " #qd-sposta-fatto")


def _salva_anonimo(p, fen, valore):
    """Un'altra scheda dello stesso telefono, senza accesso, registra una misura."""
    return p.evaluate("""([f, v]) => fetch('/v1/banco/salva', {method:'POST', headers:{'Content-Type':'application/json',
        'X-Device-Id': localStorage.getItem('matter_device_id')}, body: JSON.stringify({fenomeno:f, valore:v, unita:'%'})})
        .then(r => r.status)""", [fen, valore])


def _niente_sbordo(p):
    assert p.evaluate("document.documentElement.scrollWidth") <= 412


# ── 1. telefono condiviso ──────────────────────────────────────────────────────

def test_telefono_condiviso_misure_di_a_non_passano_a_b(browser, srv):
    ctxa, pa, ra = _telefono(browser, srv)
    ctxb, pb, rb = _telefono(browser, srv)
    ctxx, px, rx = _telefono(browser, srv)        # il telefono condiviso
    ctxz, pz, rz = _telefono(browser, srv)        # un anonimo qualsiasi
    try:
        _iscrivi(pa, srv, "anna.m@prova.local", "password-anna-1")
        _iscrivi(pb, srv, "bruno.m@prova.local", "password-bruno-1")
        for v in ("1,0", "1,1", "1,2"):
            _misura(px, srv, "Acidità del sour", v)
        assert "e, se sono tue, potrai spostarle sul tuo account" in px.inner_text("#conserva-txt")
        # B accede dal telefono condiviso: niente passa, il riquadro chiede con il conteggio
        _accedi(px, srv, "bruno.m@prova.local", "password-bruno-1")
        assert "Ancora nessun fenomeno" in _profilo(px, srv)
        r = _riquadro(px)
        assert ("Su questo telefono ci sono dati salvati senza accesso: 3 misure della Memoria del banco e "
                "lo stato di 1 fenomeno del Mirino (studiato o misurato). Vuoi spostarli sul tuo account?") in r
        assert "Memoria del banco: Acidità del sour" in r
        assert "potrebbero essere di un'altra persona: spostali solo se sono tuoi" in r
        assert "Sì, sono miei: spostali" in r and "No, lasciali su questo telefono" in r
        _niente_sbordo(px)
        # in inglese e spagnolo
        for lang, frase in (("en", "This phone has data saved without signing in: 3 Bench memory measurements and "
                                   "the status of 1 phenomenon in the Sight (studied or measured)."),
                            ("es", "En este teléfono hay datos guardados sin iniciar sesión: 3 medidas de la Memoria "
                                   "de la mesa y el estado de 1 fenómeno de la Mira (estudiado o medido).")):
            px.goto(srv["base"] + "/banco/profilo?lang=" + lang)
            assert frase in _riquadro(px)
        px.evaluate("localStorage.setItem('matter_lang','it')")
        px.goto(srv["base"] + "/banco/profilo?lang=it")
        _riquadro(px)
        px.click(BOX + " #qd-sposta-no")
        assert "Restano su questo telefono, senza account. Puoi spostarli quando vuoi dalla pagina Account." \
            in px.inner_text(BOX)
        assert _conta(srv, "SELECT count(*) FROM misure_banco WHERE chiave_tipo='device' "
                           "AND fenomeno='Acidità del sour'") == 3
        # la domanda non torna sulla Memoria del banco; su Account resta la via per spostarli
        _profilo(px, srv)
        px.wait_for_timeout(300)
        assert px.is_hidden(BOX)
        px.goto(srv["base"] + "/account?lang=it")
        r = _riquadro(px, ACC)
        assert "Su questo telefono restano dati salvati senza accesso: 3 misure della Memoria del banco" in r
        assert px.inner_text(ACC + " #qd-sposta-dopo") == "Spostali sul mio account"
        assert "Ancora nessun fenomeno" in _profilo(pb, srv)            # B, dal suo telefono: niente
        # B esce; A accede dal telefono condiviso: la domanda c'è (il «no» era di B), A dice sì
        _esci(px, srv)
        _accedi(px, srv, "anna.m@prova.local", "password-anna-1")
        assert "3 misure della Memoria del banco" in _riquadro(px, ACC)
        assert _si(px, ACC) == ("Fatto: ho spostato sul tuo account 3 misure della Memoria del banco e lo stato "
                                "di 1 fenomeno del Mirino (studiato o misurato).")
        assert "su 3 misure" in _profilo(px, srv)
        assert "su 3 misure" in _profilo(pa, srv)                       # A le ritrova dal suo telefono
        assert "Ancora nessun fenomeno" in _profilo(pb, srv)
        assert "Ancora nessun fenomeno" in _profilo(pz, srv)
        uid_b = _conta(srv, "SELECT id FROM utenti WHERE email='bruno.m@prova.local'")
        assert _conta(srv, "SELECT count(*) FROM stato_fenomeni WHERE chiave_tipo='user' AND chiave=%s",
                      (str(uid_b),)) == 0
        for reg in (ra, rb, rx, rz):
            assert reg["errori_js"] == [], reg["errori_js"]
    finally:
        for c in (ctxa, ctxb, ctxx, ctxz):
            c.close()


# ── 2. dati nati o cambiati dopo l'anteprima ───────────────────────────────────

def test_misura_nata_dopo_l_anteprima_resta_e_la_domanda_torna_solo_per_lei(browser, srv):
    ctx, p, reg = _telefono(browser, srv)
    try:
        _misura(p, srv, "Acidità", "1,0")
        _iscrivi(p, srv, "sette.m@prova.local", "password-sette-7")
        _profilo(p, srv)
        assert "1 misura della Memoria del banco" in _riquadro(p)
        # mentre il riquadro è aperto, un'altra scheda registra da anonima un fenomeno nuovo
        assert _salva_anonimo(p, "Brix", 12) == 200
        assert _si(p).startswith("Fatto: ho spostato sul tuo account 1 misura della Memoria del banco")
        # la domanda si ripresenta, solo per la misura nuova
        p.wait_for_selector(BOX + " #qd-sposta-t")
        r = p.inner_text(BOX)
        assert "Memoria del banco: Brix" in r and "Acidità" not in r
        assert _conta(srv, "SELECT count(*) FROM misure_banco WHERE chiave_tipo='device' AND fenomeno='Brix'") == 1
        uid = _conta(srv, "SELECT id FROM utenti WHERE email='sette.m@prova.local'")
        assert _conta(srv, "SELECT count(*) FROM misure_banco WHERE chiave_tipo='user' AND chiave=%s",
                      (str(uid),)) == 1
        # una misura dello STESSO fenomeno dopo l'anteprima: lo stato è cambiato → niente spostato
        _profilo(p, srv)
        _riquadro(p)
        assert _salva_anonimo(p, "Brix", 13) == 200
        p.click(BOX + " #qd-sposta-si")
        p.wait_for_function("document.getElementById('banco-sposta').textContent.indexOf('sono cambiati') >= 0")
        assert "I dati di questo telefono sono cambiati: non ho spostato niente. Controlla di nuovo." \
            in p.inner_text(BOX)
        assert "2 misure della Memoria del banco" in p.inner_text(BOX)      # l'anteprima è aggiornata
        assert _conta(srv, "SELECT count(*) FROM misure_banco WHERE chiave_tipo='device' AND fenomeno='Brix'") == 2
        assert _si(p).startswith("Fatto: ho spostato sul tuo account 2 misure della Memoria del banco")
        assert _conta(srv, "SELECT count(*) FROM misure_banco WHERE chiave_tipo='device'") == 0
        assert reg["errori_js"] == [], reg["errori_js"]
    finally:
        ctx.close()


# ── 3. sì ripetuto ─────────────────────────────────────────────────────────────

def test_si_ripetuto_non_duplica(browser, srv):
    ctx, p, reg = _telefono(browser, srv)
    try:
        _misura(p, srv, "pH", "3,2")
        _iscrivi(p, srv, "otto.m@prova.local", "password-otto-8")
        _profilo(p, srv)
        _riquadro(p)
        d = p.evaluate("""() => fetch('/v1/quaderno2/dispositivo', {headers:{'X-Device-Id': localStorage.getItem('matter_device_id'),
            'X-Token': localStorage.getItem('matter_token')}}).then(r => r.json())""")
        _si(p)
        rip = p.evaluate("""(ids) => fetch('/v1/quaderno2/dispositivo/sposta', {method:'POST', headers:{'Content-Type':'application/json',
            'X-Device-Id': localStorage.getItem('matter_device_id'), 'X-Token': localStorage.getItem('matter_token')},
            body: JSON.stringify({ids: ids})}).then(r => r.json())""", d["ids"] + d["ids_banco"])
        assert rip == {"ok": True, "spostate": 0, "spostate_misure": 0, "spostati_stati": 0, "restanti": 0}
        assert _conta(srv, "SELECT count(*) FROM misure_banco WHERE fenomeno='pH'") == 1
        assert _conta(srv, "SELECT count(*) FROM stato_fenomeni WHERE fenomeno='pH'") == 1
        _profilo(p, srv)
        p.wait_for_timeout(300)
        assert p.is_hidden(BOX)
        assert reg["errori_js"] == [], reg["errori_js"]
    finally:
        ctx.close()


# ── 4. cancellazione dell'account dalla pagina ─────────────────────────────────

def test_cancellazione_account_toglie_le_misure_spostate(browser, srv):
    ctx, p, reg = _telefono(browser, srv)
    ctx2, p2, _ = _telefono(browser, srv)
    try:
        _misura(p, srv, "Idratazione", "70")
        _misura(p2, srv, "Mai spostata", "1")                 # anonima su un altro telefono
        _iscrivi(p, srv, "nove.m@prova.local", "password-nove-9")
        _profilo(p, srv)
        _riquadro(p)
        _si(p)
        _misura(p, srv, "Da collegato", "2")
        uid = _conta(srv, "SELECT id FROM utenti WHERE email='nove.m@prova.local'")
        assert _conta(srv, "SELECT count(*) FROM misure_banco WHERE chiave_tipo='user' AND chiave=%s", (str(uid),)) == 2
        p.goto(srv["base"] + "/account?lang=it")
        p.click("#btn-canc-apri")
        p.click("#btn-canc-avanti")
        p.fill("#canc-pw", "password-nove-9")
        p.check("#canc-spunta")
        p.click("#btn-canc-conferma")
        p.wait_for_selector("#acc-cancellato:not([hidden])")
        assert "misure della Memoria del banco" in p.inner_text("#acc-cancellato-txt")
        assert _conta(srv, "SELECT count(*) FROM misure_banco WHERE chiave_tipo='user' AND chiave=%s", (str(uid),)) == 0
        assert _conta(srv, "SELECT count(*) FROM stato_fenomeni WHERE chiave_tipo='user' AND chiave=%s", (str(uid),)) == 0
        assert _conta(srv, "SELECT count(*) FROM misure_banco WHERE fenomeno='Mai spostata' AND chiave_tipo='device'") == 1
        assert reg["errori_js"] == [], reg["errori_js"]
    finally:
        ctx.close()
        ctx2.close()
