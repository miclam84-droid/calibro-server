"""Azioni esplicite (regola PR 3, revisore 13/12) e pulsante «Elimina account», nel browser vero.

A) /chiedi-nuovo?q=… scrive la domanda nel campo e mette il fuoco, ma NON invia nulla:
   nessuna POST verso /chiedi o /chiedi/stream finché l'utente non preme «Chiedi».
   Il «ponte» dai calcolatori (invia=false) fa lo stesso; quello dalla home (invia=true,
   l'utente ha già premuto «Chiedi» nella home) invia una volta sola, come prima.
B) /account: la sezione «Elimina account» c'è solo con accesso; il primo clic non chiama
   il server; la conferma esplicita (password + casella + pulsante finale) chiama
   DELETE /v1/auth/cancella-account una volta sola; errori del server mostrati per esteso.

Pagine vere servite da Flask; tutte le API sono finte (intercettate dal browser).
Senza Playwright o senza Chromium il test viene saltato (in CI non c'è)."""
import json
import threading

import flask
import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from js_funzioni import RADICE  # noqa: E402
from routes.chat_nuovo import bp_chat_nuovo  # noqa: E402
from routes.account_nuovo import bp_account_nuovo  # noqa: E402

TOKEN = "tok-prova-123"
OK_MSG = "Account cancellato. Abbiamo cancellato: email e password … NON abbiamo cancellato: 1) l'abbonamento …"
ERR_500 = ("Non è stato possibile cancellare l'account: nessun dato è stato cancellato. "
           "Riprova tra poco o scrivi a privacy@matterlab.app.")


@pytest.fixture(scope="module")
def server():
    from werkzeug.serving import make_server
    app = flask.Flask("azioni_esplicite_prova", root_path=RADICE, template_folder="templates", static_folder="static")
    app.register_blueprint(bp_chat_nuovo)
    app.register_blueprint(bp_account_nuovo)
    srv = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield "http://127.0.0.1:%d" % srv.server_port
    srv.shutdown()


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:  # Chromium non installato
            pytest.skip("Chromium non disponibile: %s" % e)
        yield b
        b.close()


def _contesto(browser, server, pagina, init_script=None, risposta_delete=(200, {"ok": True, "messaggio": OK_MSG})):
    ctx = browser.new_context(locale="it-IT")
    if init_script:
        ctx.add_init_script(init_script)
    pg = ctx.new_page()
    pg.set_default_timeout(5000)
    chiamate = {"chiedi": [], "delete": []}

    def instrada(route):
        req = route.request
        url = req.url
        if url.startswith(server + pagina) or url.startswith(server + "/static/"):
            return route.continue_()
        if "/chiedi" in url and req.method == "POST":
            chiamate["chiedi"].append({"url": url, "body": req.post_data})
            if "/chiedi/stream" in url:      # lo stream non c'è: la pagina ripiega su /chiedi
                return route.fulfill(status=500, content_type="application/json", body="{}")
            return route.fulfill(status=200, content_type="application/json",
                                 body=json.dumps({"risposta": "Risposta di prova."}))
        if "/v1/auth/cancella-account" in url:
            chiamate["delete"].append({"method": req.method, "headers": req.headers, "body": req.post_data})
            st, corpo = risposta_delete
            return route.fulfill(status=st, content_type="application/json", body=json.dumps(corpo))
        if url.startswith(server):
            return route.fulfill(status=200, content_type="application/json", body="{}")
        return route.abort()   # niente rete esterna (font ecc.)

    pg.route("**/*", instrada)
    return ctx, pg, chiamate


# ── A) niente domande inviate da sole ─────────────────────────────────────────

def test_q_nell_indirizzo_precompila_e_non_invia(browser, server):
    ctx, pg, ch = _contesto(browser, server, "/chiedi-nuovo")
    try:
        pg.goto(server + "/chiedi-nuovo?q=prova&lang=it")
        pg.wait_for_selector("#domanda")
        pg.wait_for_timeout(800)
        assert ch["chiedi"] == [], "una domanda è partita senza clic su «Chiedi»"
        assert pg.input_value("#domanda") == "prova"
        assert pg.evaluate("document.activeElement && document.activeElement.id") == "domanda"
        # solo il clic esplicito invia
        pg.click("#invia")
        pg.wait_for_function("document.querySelectorAll('.pensa').length === 0", timeout=5000)
        pg.wait_for_timeout(300)
        assert len(ch["chiedi"]) >= 1
        assert json.loads(ch["chiedi"][0]["body"])["domanda"] == "prova"
    finally:
        ctx.close()


def test_ponte_da_calcolatore_precompila_e_non_invia(browser, server):
    seme = json.dumps({"t": "Perché il sour è dolce?", "invia": False, "ts": 0})
    init = ("try{ if(location.pathname==='/chiedi-nuovo'){ var o=%s; o.ts=Date.now();"
            " sessionStorage.setItem('matter_chiedi_seme', JSON.stringify(o)); } }catch(e){}" % seme)
    ctx, pg, ch = _contesto(browser, server, "/chiedi-nuovo", init_script=init)
    try:
        pg.goto(server + "/chiedi-nuovo?lang=it")
        pg.wait_for_selector("#domanda")
        pg.wait_for_timeout(800)
        assert ch["chiedi"] == []
        assert pg.input_value("#domanda") == "Perché il sour è dolce?"
    finally:
        ctx.close()


def test_ponte_dalla_home_invia_una_volta(browser, server):
    # invia=true lo imposta SOLO il form della home, dopo il clic su «Chiedi» della home
    seme = json.dumps({"t": "domanda dalla home", "invia": True, "ts": 0})
    init = ("try{ if(location.pathname==='/chiedi-nuovo' && !window.__fatto){ window.__fatto=1; var o=%s;"
            " o.ts=Date.now(); sessionStorage.setItem('matter_chiedi_seme', JSON.stringify(o)); } }catch(e){}" % seme)
    ctx, pg, ch = _contesto(browser, server, "/chiedi-nuovo", init_script=init)
    try:
        pg.goto(server + "/chiedi-nuovo?lang=it")
        pg.wait_for_selector("#domanda")
        pg.wait_for_timeout(1000)
        domande = [json.loads(c["body"])["domanda"] for c in ch["chiedi"]]
        # stream (finto, 500) + ripiego su /chiedi: è UNA domanda, inviata una volta
        assert domande and set(domande) == {"domanda dalla home"}
        assert len([c for c in ch["chiedi"] if "/chiedi/stream" not in c["url"]]) <= 1
    finally:
        ctx.close()


# ── B) Elimina account ───────────────────────────────────────────────────────

LOGIN = "try{ if(!sessionStorage.getItem('__giro')){ sessionStorage.setItem('__giro','1'); localStorage.setItem('matter_token','%s'); localStorage.setItem('matter_email','a@b.it'); } }catch(e){}" % TOKEN


def _apri_fino_al_passo2(pg):
    pg.click("#btn-canc-apri")
    pg.wait_for_selector("#canc-passo1", state="visible")
    pg.click("#btn-canc-avanti")
    pg.wait_for_selector("#canc-passo2", state="visible")


def test_sezione_solo_con_accesso(browser, server):
    ctx, pg, ch = _contesto(browser, server, "/account")
    try:
        pg.goto(server + "/account?lang=it")
        pg.wait_for_selector("#acc-ospite", state="visible")
        assert not pg.is_visible("#btn-canc-apri")
        assert not pg.is_visible("#acc-canc")
    finally:
        ctx.close()


def test_primo_clic_non_cancella_e_conferma_chiama_una_volta(browser, server):
    ctx, pg, ch = _contesto(browser, server, "/account", init_script=LOGIN)
    try:
        pg.goto(server + "/account?lang=it")
        pg.wait_for_selector("#btn-canc-apri", state="visible")
        assert pg.inner_text("#btn-canc-apri") == "Elimina account"
        pg.click("#btn-canc-apri")
        pg.wait_for_selector("#canc-passo1", state="visible")
        testo = pg.inner_text("#canc-passo1")
        assert "Non cancelliamo" in testo and "Stripe" in testo and "privacy@matterlab.app" in testo
        pg.wait_for_timeout(300)
        assert ch["delete"] == []                       # il primo clic apre solo la spiegazione
        pg.click("#btn-canc-avanti")
        pg.wait_for_selector("#canc-passo2", state="visible")
        assert ch["delete"] == []
        assert pg.is_disabled("#btn-canc-conferma")     # senza password e casella
        pg.fill("#canc-pw", "segreta123")
        assert pg.is_disabled("#btn-canc-conferma")     # manca la casella
        pg.check("#canc-spunta")
        assert pg.is_enabled("#btn-canc-conferma")
        pg.click("#btn-canc-conferma")
        pg.wait_for_selector("#acc-cancellato", state="visible")
        assert len(ch["delete"]) == 1
        d = ch["delete"][0]
        assert d["method"] == "DELETE"
        assert d["headers"].get("authorization") == "Bearer " + TOKEN
        corpo = json.loads(d["body"])
        assert corpo["password"] == "segreta123" and corpo["lang"] == "it"
        assert pg.inner_text("#acc-cancellato-txt") == OK_MSG     # testo del server, per intero
        assert pg.evaluate("localStorage.getItem('matter_token')") is None
        assert not pg.is_visible("#acc-stato") and not pg.is_visible("#acc-ospite")
        assert pg.get_attribute("#btn-canc-home", "href") == "/nuovo"
    finally:
        ctx.close()


def test_doppio_invio_una_sola_chiamata(browser, server):
    ctx, pg, ch = _contesto(browser, server, "/account", init_script=LOGIN)
    try:
        pg.goto(server + "/account?lang=it")
        pg.wait_for_selector("#btn-canc-apri", state="visible")
        _apri_fino_al_passo2(pg)
        pg.fill("#canc-pw", "segreta123")
        pg.check("#canc-spunta")
        pg.evaluate("(function(){ var f=document.getElementById('canc-passo2'); f.requestSubmit(); f.requestSubmit(); })()")
        pg.wait_for_selector("#acc-cancellato", state="visible")
        pg.wait_for_timeout(300)
        assert len(ch["delete"]) == 1
    finally:
        ctx.close()


def test_errore_del_server_mostrato_e_niente_uscita(browser, server):
    ctx, pg, ch = _contesto(browser, server, "/account", init_script=LOGIN,
                            risposta_delete=(500, {"errore": ERR_500}))
    try:
        pg.goto(server + "/account?lang=it")
        pg.wait_for_selector("#btn-canc-apri", state="visible")
        _apri_fino_al_passo2(pg)
        pg.fill("#canc-pw", "segreta123")
        pg.check("#canc-spunta")
        pg.click("#btn-canc-conferma")
        pg.wait_for_selector("#canc-msg", state="visible")
        assert pg.inner_text("#canc-msg") == ERR_500
        assert len(ch["delete"]) == 1
        assert pg.evaluate("localStorage.getItem('matter_token')") == TOKEN   # ancora collegato
        assert pg.is_visible("#canc-passo2") and not pg.is_visible("#acc-cancellato")
        assert pg.is_enabled("#btn-canc-conferma")                            # si può riprovare
    finally:
        ctx.close()


def test_errore_senza_testo_messaggio_chiaro(browser, server):
    ctx, pg, ch = _contesto(browser, server, "/account", init_script=LOGIN, risposta_delete=(502, {}))
    try:
        pg.goto(server + "/account?lang=it")
        pg.wait_for_selector("#btn-canc-apri", state="visible")
        _apri_fino_al_passo2(pg)
        pg.fill("#canc-pw", "x")
        pg.check("#canc-spunta")
        pg.click("#btn-canc-conferma")
        pg.wait_for_selector("#canc-msg", state="visible")
        t = pg.inner_text("#canc-msg")
        assert "502" in t and "privacy@matterlab.app" in t
        assert pg.evaluate("localStorage.getItem('matter_token')") == TOKEN
    finally:
        ctx.close()


def test_password_sbagliata_resta_al_passo2(browser, server):
    ctx, pg, ch = _contesto(browser, server, "/account", init_script=LOGIN,
                            risposta_delete=(401, {"errore": "password non corretta"}))
    try:
        pg.goto(server + "/account?lang=it")
        pg.wait_for_selector("#btn-canc-apri", state="visible")
        _apri_fino_al_passo2(pg)
        pg.fill("#canc-pw", "sbagliata")
        pg.check("#canc-spunta")
        pg.click("#btn-canc-conferma")
        pg.wait_for_selector("#canc-msg", state="visible")
        assert pg.inner_text("#canc-msg") == "password non corretta"
        assert pg.is_visible("#canc-passo2")
        assert pg.evaluate("localStorage.getItem('matter_token')") == TOKEN
    finally:
        ctx.close()


def test_sessione_scaduta_torna_ad_accedi(browser, server):
    ctx, pg, ch = _contesto(browser, server, "/account", init_script=LOGIN,
                            risposta_delete=(401, {"errore": "autenticazione richiesta"}))
    try:
        pg.goto(server + "/account?lang=it")
        pg.wait_for_selector("#btn-canc-apri", state="visible")
        _apri_fino_al_passo2(pg)
        pg.fill("#canc-pw", "segreta123")
        pg.check("#canc-spunta")
        pg.click("#btn-canc-conferma")
        pg.wait_for_selector("#form-accedi .acc-msg", state="visible")
        assert pg.inner_text("#form-accedi .acc-msg") == "autenticazione richiesta"
        assert pg.evaluate("localStorage.getItem('matter_token')") is None
    finally:
        ctx.close()


def test_testi_in_tre_lingue():
    t = open(RADICE + "/templates/account-nuovo.html", encoding="utf-8").read()
    for chiave in ("acc_cancella_btn", "acc_cancella_titolo", "acc_cancella_cosa", "acc_cancella_non",
                   "acc_cancella_avanti", "acc_cancella_annulla", "acc_cancella_pw", "acc_cancella_spunta",
                   "acc_cancella_conferma", "acc_cancella_home"):
        riga = [r for r in t.splitlines() if r.strip().startswith(chiave + ":")]
        assert len(riga) == 1, chiave
        for lingua in ("it:", "en:", "es:"):
            assert lingua in riga[0], (chiave, lingua)
    assert "confirm(" not in t and "alert(" not in t   # conferma dentro la pagina, nessuna finestra del browser
