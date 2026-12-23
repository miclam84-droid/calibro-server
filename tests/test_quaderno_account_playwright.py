"""Quaderno sull'account (PR quaderno-account) nel browser vero, telefono 412×915.

Pagine vere servite da Flask, API vere del Quaderno su un Postgres locale usa-e-getta
(tests/quaderno_account_ambiente.py). Email di conferma simulata (letta da una lista).
Simulati nel browser solo i dati del GRAFO che il database di prova non ha (profili di gusto,
schede e confronto del Laboratorio, presi dai test della PR #830) e la risposta di /chiedi in
Analizza: nessuna chiamata AI, nessuna rete esterna.

Flussi:
1. due telefoni, stesso account: stesso Quaderno (leggere, scrivere, archiviare);
   anonimo → iscrizione: le voci del telefono NON passano da sole; il riquadro su /account chiede,
   «Sì, sono mie» le sposta; «Esci»: il telefono non mostra più il Quaderno; un altro account e un
   anonimo non vedono niente;
2. telefono condiviso (giro 2, revisore 23/12): A scrive da anonimo, B accede → le voci non passano
   a B; B dice «no» → restano sul telefono, la domanda non torna sul Quaderno ma resta su Account;
   A accede e dice «sì» → passano ad A;
3. dopo l'accesso, da un ALTRO telefono: Quaderno (food cost col tuo listino), «Riapri in Componi»,
   salva in Componi, «Porta nel Menu» e food cost del Menu, Planner (i tuoi prezzi presenti),
   Laboratorio (confronto salvato e riaperto), Analizza (salvata e riaperta); dopo «Esci» il
   Planner torna ai prezzi di riferimento;
4. cancellazione dell'account dalla pagina: le voci del Quaderno spariscono.
Senza Playwright/Chromium o senza PostgreSQL i test vengono saltati."""
import json
import re
import threading
from urllib.parse import unquote

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from quaderno_account_ambiente import pg_q, nuovo_db, collega  # noqa: E402,F401
from salvataggi_ambiente import link_conferma  # noqa: E402
from test_laboratorio_unico import API as API_LAB  # noqa: E402  (dati del grafo finti della #830)

TEL = {"viewport": {"width": 412, "height": 915}, "is_mobile": True, "has_touch": True, "locale": "it-IT"}
PROFILO = {"trovato": True, "proprieta": {"dolce": 3, "salato": 1, "acido": 2, "amaro": 1, "umami": 4, "grasso": 5},
           "proprieta_meta": {}}
# dati del grafo finti: tutto ciò che NON è Quaderno (quaderno2, listino, misure sensoriali) e
# non è una pagina; i profili di gusto per Componi; /chiedi per Analizza.
API_GRAFO = {k: v for k, v in API_LAB.items() if not k.startswith("/v1/misure-sensoriali/")}
VERI = ("/v1/quaderno2", "/v1/listino", "/v1/misura-sensoriale", "/v1/misure-sensoriali/", "/v1/menu/food-cost",
        "/v1/planner/genera", "/v1/auth/", "/v1/esperiment", "/v1/conversazioni", "/v1/banco/", "/static/")
PAGINE = ("/quaderno", "/account", "/componi-nuovo", "/menu-nuovo", "/planner-nuovo", "/lab/", "/analizza",
          "/esperimenti", "/sw.js", "/manifest")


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
    reg = {"errori_js": [], "chiedi": 0}
    p.on("pageerror", lambda e: reg["errori_js"].append(str(e)))

    def instrada(route):
        req = route.request
        url = req.url
        if not url.startswith(srv["base"]):
            return route.abort()                       # niente rete esterna (font ecc.)
        percorso = url[len(srv["base"]):]
        chiave = percorso.split("?")[0]
        if chiave.startswith(VERI) or chiave.startswith(PAGINE) or chiave == "/":
            return route.continue_()
        if re.match(r"^/chiedi(/stream)?$", chiave) and req.method == "POST":
            reg["chiedi"] += 1
            return route.fulfill(status=200, content_type="application/json",
                                 body=json.dumps({"risposta": "RISPOSTA SIMULATA: cosa succede, dove migliorare."}))
        if chiave.startswith("/v1/profilo-gusto/") and chiave not in API_GRAFO:
            corpo = dict(PROFILO, nome=unquote(chiave.split("/v1/profilo-gusto/")[1]))
            return route.fulfill(status=200, content_type="application/json", body=json.dumps(corpo))
        corpo = API_GRAFO.get(chiave)
        if req.method == "GET" and corpo is not None:
            return route.fulfill(status=200, content_type="application/json", body=json.dumps(corpo))
        return route.fulfill(status=404, content_type="application/json", body="{}")
    p.route("**/*", instrada)
    return ctx, p, reg


def _iscrivi(p, srv, email, pw):
    p.goto(srv["base"] + "/account?lang=it")
    p.click("#tab-iscriviti")
    p.fill("#form-iscriviti input[name=email]", email)
    p.fill("#form-iscriviti input[name=password]", pw)
    p.click("#form-iscriviti button[type=submit]")
    p.wait_for_selector("#form-iscriviti .acc-msg:not([hidden])")
    link = link_conferma(srv["posta"], email)
    assert link, "email di conferma (simulata) non arrivata"
    p.goto(srv["base"] + link)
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
    assert p.evaluate("localStorage.getItem('matter_token')") is None


def _lista(p, srv):
    p.goto(srv["base"] + "/quaderno?lang=it")
    p.wait_for_function("document.getElementById('lista-state').hidden || "
                        "/Nessun|Non riesco/.test(document.getElementById('lista-state').textContent)")
    return sorted(e.inner_text() for e in p.query_selector_all(".qd-item .qd-item-t"))


def _nuovo_appunto(p, srv, titolo, testo):
    p.goto(srv["base"] + "/quaderno?lang=it")
    p.click("#btn-nuovo")
    p.fill("#f-titolo", titolo)
    p.fill("#f-testo", testo)
    p.click("#btn-salva")
    p.wait_for_selector("#vista-dettaglio:not([hidden]) .qd-det-body")


def _prezzo(p, srv, ing, prezzo):
    p.goto(srv["base"] + "/quaderno?lang=it")
    p.click("#btn-listino")
    p.fill("#p-ing", ing)
    p.fill("#p-prezzo", prezzo)
    p.click("#btn-salva-prezzo")
    p.wait_for_function("document.getElementById('listino-lista').textContent.indexOf(%s) >= 0" % json.dumps(ing))


def _apri_voce(p, srv, titolo):
    _lista(p, srv)
    p.click(".qd-item:has-text(%s)" % json.dumps(titolo, ensure_ascii=False))
    p.wait_for_selector("#vista-dettaglio:not([hidden]) .res-head")


def _riquadro(p, sel="#acc-quaderno-sposta"):
    p.wait_for_selector(sel + ":not([hidden]) #qd-sposta-t")
    return p.inner_text(sel)


def _si(p, sel="#acc-quaderno-sposta"):
    p.click(sel + " #qd-sposta-si")
    p.wait_for_selector(sel + " .qd-sposta-esito.ok")
    return p.inner_text(sel + " .qd-sposta-esito")


def _conta(srv, sql, params=()):
    c = srv["nuova"]()
    cur = c.cursor()
    cur.execute(sql, params)
    n = cur.fetchone()[0]
    c.close()
    return n


# ── 1. due telefoni, spostamento all'iscrizione, «Esci», isolamento ────────────

def test_due_telefoni_stesso_account_spostamento_esci_isolamento(browser, srv):
    ctx1, p1, r1 = _telefono(browser, srv)
    ctx2, p2, r2 = _telefono(browser, srv)
    ctx3, p3, r3 = _telefono(browser, srv)
    ctx4, p4, r4 = _telefono(browser, srv)
    try:
        # anonimo sul telefono 1
        _nuovo_appunto(p1, srv, "Appunto da anonimo", "scritto prima di iscrivermi")
        assert "Senza account resta solo su questo dispositivo" in p1.inner_text("#qd-dove")
        # iscrizione dal telefono 1 (link di conferma): la voce NON passa da sola; la pagina chiede
        _iscrivi(p1, srv, "uno@prova.local", "password-uno-1")
        r = _riquadro(p1)
        assert "Su questo telefono c'è 1 voce del Quaderno scritta senza accesso. Vuoi spostarla sul tuo account?" in r
        assert "Appunto da anonimo" in r and "Sì, sono mie: spostale" in r and "No, lasciale su questo telefono" in r
        sub = p1.inner_text("#acc-stato-sub")
        assert "Il tuo Quaderno è sull'account" in sub and "Dopo «Esci» questo telefono non li mostra più" in sub
        assert _lista(p1, srv) == []                              # prima del sì l'account è vuoto
        p1.goto(srv["base"] + "/account?lang=it")
        assert _si(p1) == "Fatto: 1 voce spostata sul tuo account."
        assert _lista(p1, srv) == ["Appunto da anonimo"]
        _nuovo_appunto(p1, srv, "Scritto da collegato", "dal telefono 1")
        # telefono 2, stesso account: stesso Quaderno
        _accedi(p2, srv, "uno@prova.local", "password-uno-1")
        p2.wait_for_timeout(300)
        assert p2.is_hidden("#acc-quaderno-sposta")            # niente da spostare dal telefono 2
        assert _lista(p2, srv) == ["Appunto da anonimo", "Scritto da collegato"]
        _apri_voce(p2, srv, "Appunto da anonimo")
        assert p2.inner_text(".qd-det-body") == "scritto prima di iscrivermi"
        p2.once("dialog", lambda d: d.accept())
        p2.click("#btn-archivia")
        p2.wait_for_selector("#vista-lista:not([hidden])")
        assert _lista(p1, srv) == ["Scritto da collegato"]       # l'archiviazione si vede sul telefono 1
        # «Esci» sul telefono 1: il Quaderno dell'account non si vede più
        _esci(p1, srv)
        assert _lista(p1, srv) == []
        # un altro account e un anonimo non vedono niente
        _iscrivi(p3, srv, "due@prova.local", "password-due-2")
        p3.wait_for_timeout(300)
        assert p3.is_hidden("#acc-quaderno-sposta")
        assert _lista(p3, srv) == []
        assert _lista(p4, srv) == []
        # rientro sul telefono 1: il Quaderno torna
        _accedi(p1, srv, "uno@prova.local", "password-uno-1")
        assert _lista(p1, srv) == ["Scritto da collegato"]
        for r in (r1, r2, r3, r4):
            assert r["errori_js"] == [], r["errori_js"]
    finally:
        for c in (ctx1, ctx2, ctx3, ctx4):
            c.close()


# ── 2. telefono condiviso: le voci di A non passano a B ────────────────────────

def test_telefono_condiviso_a_scrive_b_accede_dice_no_a_accede_dice_si(browser, srv):
    ctxa, pa, _ = _telefono(browser, srv)
    ctxb, pb, _ = _telefono(browser, srv)
    ctxx, px, rx = _telefono(browser, srv)        # il telefono condiviso
    try:
        _iscrivi(pa, srv, "anna@prova.local", "password-anna-1")
        _iscrivi(pb, srv, "bruno@prova.local", "password-bruno-1")
        # A, senza accesso, scrive sul telefono condiviso
        _nuovo_appunto(px, srv, "Nota A", "a")
        _nuovo_appunto(px, srv, "Nota B", "b")
        _prezzo(px, srv, "zafferano", "5000")
        # B accede dal telefono condiviso: gli viene CHIESTO, niente passa da solo
        _accedi(px, srv, "bruno@prova.local", "password-bruno-1")
        r = _riquadro(px)
        assert "Su questo telefono ci sono 3 voci del Quaderno scritte senza accesso. Vuoi spostarle sul tuo account?" in r
        assert "Nota A" in r and "Nota B" in r and "Prezzo: zafferano" in r
        assert "potrebbero essere di un'altra persona" in r
        assert _lista(px, srv) == []
        # in inglese e spagnolo
        for lang, frase in (("en", "This phone has 3 Notebook entries written without signing in."),
                            ("es", "En este teléfono hay 3 entradas del Cuaderno escritas sin iniciar sesión.")):
            px.goto(srv["base"] + "/account?lang=" + lang)
            assert frase in _riquadro(px)
        px.evaluate("localStorage.setItem('matter_lang','it')")
        px.goto(srv["base"] + "/account?lang=it")
        _riquadro(px)
        px.click("#acc-quaderno-sposta #qd-sposta-no")
        assert "Restano su questo telefono, senza account." in px.inner_text("#acc-quaderno-sposta")
        # sul Quaderno la domanda non torna; su Account resta la via per spostarle dopo
        assert _lista(px, srv) == [] and px.is_hidden("#qd-sposta")
        px.goto(srv["base"] + "/account?lang=it")
        r = _riquadro(px)
        assert "Su questo telefono restano 3 voci del Quaderno scritte senza accesso." in r
        assert px.is_visible("#qd-sposta-dopo")
        assert _conta(srv, "SELECT count(*) FROM quaderno_record WHERE chiave_tipo='device' AND titolo IN "
                           "('Nota A','Nota B','Prezzo: zafferano')") == 3
        assert _lista(pb, srv) == []                                  # B, dal suo telefono: niente
        # B esce: le voci sono ancora del telefono
        _esci(px, srv)
        assert _lista(px, srv) == ["Nota A", "Nota B"]
        # A accede dal telefono condiviso: la domanda c'è (il «no» era di B) e A dice sì
        _accedi(px, srv, "anna@prova.local", "password-anna-1")
        assert "ci sono 3 voci" in _riquadro(px)
        assert _si(px) == "Fatto: 3 voci spostate sul tuo account."
        assert _lista(px, srv) == ["Nota A", "Nota B"]
        assert _lista(pa, srv) == ["Nota A", "Nota B"]                # A le ritrova dal suo telefono
        assert _lista(pb, srv) == []
        uid = _conta(srv, "SELECT id FROM utenti WHERE email='anna@prova.local'")
        assert _conta(srv, "SELECT count(*) FROM quaderno_record WHERE chiave_tipo='user' AND chiave=%s",
                      (str(uid),)) == 3
        assert rx["errori_js"] == [], rx["errori_js"]
    finally:
        for c in (ctxa, ctxb, ctxx):
            c.close()


# ── 2b. giro 3: voce nata tra l'anteprima e il sì ─────────────────────────────

def test_voce_nata_dopo_l_anteprima_non_si_sposta_e_la_domanda_torna_solo_per_lei(browser, srv):
    ctx, p, reg = _telefono(browser, srv)
    try:
        _nuovo_appunto(p, srv, "Vista nell'anteprima", "a")
        _iscrivi(p, srv, "sei@prova.local", "password-sei-6")
        assert "c'è 1 voce" in _riquadro(p) and "Vista nell'anteprima" in _riquadro(p)
        # mentre il riquadro è aperto, un'altra scheda dello stesso telefono scrive da anonima
        p.evaluate("""() => fetch('/v1/quaderno2/salva', {method:'POST', headers:{'Content-Type':'application/json',
            'X-Device-Id': localStorage.getItem('matter_device_id')}, body: JSON.stringify({porta:'quaderno',
            funzione:'appunto', tipo:'nota', titolo:"Nata dopo l'anteprima", stato_input:{}, stato_output:{testo:'b'}})})
            .then(r => r.json())""")
        assert _si(p) == "Fatto: 1 voce spostata sul tuo account."
        # la domanda si ripresenta, solo per la voce nuova
        p.wait_for_selector("#acc-quaderno-sposta #qd-sposta-t")
        r = p.inner_text("#acc-quaderno-sposta")
        assert "c'è 1 voce" in r and "Nata dopo l'anteprima" in r and "Vista nell'anteprima" not in r
        assert _lista(p, srv) == ["Vista nell'anteprima"]
        assert _conta(srv, "SELECT count(*) FROM quaderno_record WHERE chiave_tipo='device' "
                           "AND titolo='Nata dopo l''anteprima'") == 1
        assert reg["errori_js"] == [], reg["errori_js"]
    finally:
        ctx.close()


# ── 3. Planner, Menu, Componi, Lab, Analizza dopo l'accesso, da un altro telefono ─

COMPOSER = {"porta": "laboratorio", "funzione": "composer", "tipo": "ricetta", "titolo": "Risotto di prova",
            "stato_input": {"componenti": [{"nome": "riso", "quantita": 320}, {"nome": "burro", "quantita": 40}]},
            "stato_output": {"profilo": []},
            "provenienza": {"versione_motore": "componi-1.0", "stato_dato": "stimato"}}


def _planner(p, srv):
    p.goto(srv["base"] + "/planner-nuovo")
    p.click(".pl-avanti")
    with p.expect_response(lambda r: "/v1/planner/genera" in r.url) as risp:
        p.click(".pl-progetta")
    j = risp.value.json()
    assert "errore" not in j, j
    p.wait_for_function("document.getElementById('vista-body').textContent.indexOf('€') >= 0")
    return j["analisi"]


def test_planner_menu_componi_lab_analizza_dopo_l_accesso(browser, srv):
    ctx1, p1, r1 = _telefono(browser, srv)
    ctx2, p2, r2 = _telefono(browser, srv)
    try:
        # telefono 1, da anonimo: una ricetta di Componi (salvata come la salva la pagina) e il
        # prezzo del riso nel listino; il Planner usa già il tuo prezzo
        p1.goto(srv["base"] + "/quaderno?lang=it")
        rid = p1.evaluate("""r => fetch('/v1/quaderno2/salva', {method:'POST', headers:{'Content-Type':'application/json',
            'X-Device-Id': localStorage.getItem('matter_device_id')}, body: JSON.stringify(r)}).then(x => x.json())
            .then(j => j.id)""", COMPOSER)
        assert rid
        _prezzo(p1, srv, "riso", "4,00")
        assert _planner(p1, srv)["food_cost_piatti_prezzo_tuo"] > 0
        _iscrivi(p1, srv, "quattro@prova.local", "password-quattro-4")
        # al ritorno sul Quaderno il riquadro chiede; col sì la lista si ricarica con le voci
        _lista(p1, srv)
        assert "ci sono 2 voci" in _riquadro(p1, "#qd-sposta")
        assert _si(p1, "#qd-sposta") == "Fatto: 2 voci spostate sul tuo account."
        p1.wait_for_function("document.querySelectorAll('.qd-item').length === 1")
        assert _lista(p1, srv) == ["Risotto di prova"]
        assert p1.is_hidden("#qd-sposta")

        # telefono 2, stesso account
        _accedi(p2, srv, "quattro@prova.local", "password-quattro-4")
        # Quaderno: dettaglio della ricetta, food cost col TUO listino
        _apri_voce(p2, srv, "Risotto di prova")
        p2.wait_for_function("/prezzi|Prezzi|insufficienti/.test(document.getElementById('qd-fc-body').textContent)")
        assert "prezzi misti (tuoi + riferimento)" in p2.inner_text("#qd-fc-body")
        # «Riapri in Componi»: la ricetta dell'account si apre (prima: «Non trovo questa ricetta»)
        href = p2.get_attribute("a[href^='/componi-nuovo?ric=']", "href")
        assert href == "/componi-nuovo?ric=" + rid
        p2.click("a[href^='/componi-nuovo?ric=']")
        p2.wait_for_function("document.querySelectorAll('#lista .comp').length === 2")
        assert p2.input_value("#salva-titolo") == "Risotto di prova"
        assert "Non trovo questa ricetta" not in p2.inner_text("main")
        # salva in Componi (sull'account) e «Porta nel Menu»
        p2.fill("#salva-titolo", "Risotto di prova v2")
        p2.click("#btn-salva")
        p2.wait_for_selector("#salva-esito.esito-ok")
        nuovo = p2.get_attribute("#porta-menu", "href").split("ric=")[1]
        assert _conta(srv, "SELECT count(*) FROM quaderno_record WHERE id=%s AND chiave_tipo='user'", (nuovo,)) == 1
        p2.click("#porta-menu")
        p2.wait_for_function("document.querySelectorAll('#voci li').length === 1")
        assert "Risotto di prova v2" in p2.inner_text("#voci")
        assert "Non trovo questa ricetta" not in p2.inner_text("main")
        p2.click("#strum-fc")
        p2.wait_for_function("/prezzi|insufficienti|serve/.test((document.getElementById('strum-fc-body')||{}).textContent||'')")
        assert "prezzi misti" in p2.inner_text("#strum-fc-body")
        # Planner: i tuoi prezzi restano presenti dopo l'accesso, da un altro telefono
        a = _planner(p2, srv)
        assert a["food_cost_piatti_con_prezzo"] > 0 and a["food_cost_piatti_prezzo_tuo"] > 0
        assert "dal tuo listino" in a["food_cost_fonte"]
        # Laboratorio: il confronto salvato va nel Quaderno dell'account e si riapre dal telefono 1
        p2.goto(srv["base"] + "/lab/pomodoro")
        p2.wait_for_selector("#cf-b")
        p2.fill("#cf-b", "basilico")
        p2.click("#cf-go")
        p2.wait_for_selector("#cf-salva")
        p2.click("#cf-salva")
        p2.wait_for_function("document.getElementById('cf-salva').textContent.indexOf('✓')>=0")
        _apri_voce(p1, srv, "Confronto: Pomodoro · Basilico")
        assert p1.get_attribute("#qd-riapri-lab", "href") == "/lab/pomodoro?con=basilico"
        # Analizza: salvata dal telefono 2, riaperta dal telefono 1 senza chiamare l'AI
        p2.goto(srv["base"] + "/analizza")
        p2.fill("#an-nome", "Cipolle di prova")
        p2.fill("#an-ingr", "cipolla, aceto")
        p2.fill("#an-pass", "taglio, cuocio, condisco")
        p2.click("#an-go")
        p2.click("#an-salva")
        p2.wait_for_function("document.getElementById('an-salva-msg').textContent.indexOf('Salvata') >= 0")
        n_chiedi = r1["chiedi"]
        _apri_voce(p1, srv, "Cipolle di prova")
        p1.click("#qd-riapri-analizza")
        p1.wait_for_selector("#an-salvata")
        assert p1.input_value("#an-nome") == "Cipolle di prova"
        assert r1["chiedi"] == n_chiedi
        # dopo «Esci» il telefono 1 torna ai prezzi di riferimento e al Quaderno vuoto
        _esci(p1, srv)
        assert _planner(p1, srv)["food_cost_piatti_prezzo_tuo"] == 0
        assert _lista(p1, srv) == []
        for r in (r1, r2):
            assert r["errori_js"] == [], r["errori_js"]
    finally:
        ctx1.close()
        ctx2.close()


# ── 4. cancellazione dell'account dalla pagina ─────────────────────────────────

def test_cancellazione_account_toglie_il_quaderno(browser, srv):
    ctx1, p1, r1 = _telefono(browser, srv)
    try:
        _nuovo_appunto(p1, srv, "Da cancellare", "x")
        _iscrivi(p1, srv, "cinque@prova.local", "password-cinque-5")
        _si(p1)
        _nuovo_appunto(p1, srv, "Anche questo", "y")
        uid = _conta(srv, "SELECT id FROM utenti WHERE email='cinque@prova.local'")
        assert _conta(srv, "SELECT count(*) FROM quaderno_record WHERE chiave_tipo='user' AND chiave=%s", (str(uid),)) == 2
        p1.goto(srv["base"] + "/account?lang=it")
        p1.click("#btn-canc-apri")
        assert "il Quaderno dell'account" in p1.inner_text("#canc-passo1")
        p1.click("#btn-canc-avanti")
        p1.fill("#canc-pw", "password-cinque-5")
        p1.check("#canc-spunta")
        p1.click("#btn-canc-conferma")
        p1.wait_for_selector("#acc-cancellato:not([hidden])")
        assert "il Quaderno dell'account" in p1.inner_text("#acc-cancellato-txt")
        assert _conta(srv, "SELECT count(*) FROM quaderno_record WHERE chiave_tipo='user' AND chiave=%s", (str(uid),)) == 0
        assert _conta(srv, "SELECT count(*) FROM quaderno_record WHERE titolo IN ('Da cancellare','Anche questo')") == 0
        assert _lista(p1, srv) == []
        assert r1["errori_js"] == [], r1["errori_js"]
    finally:
        ctx1.close()
