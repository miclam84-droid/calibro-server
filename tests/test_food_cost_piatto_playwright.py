"""PR food-cost-piatto nel browser vero, telefono 412×915.

Pagine vere servite da Flask, /calcola vero (motore, nessuna AI), Quaderno e listino veri su un
Postgres locale usa-e-getta (tests/quaderno_account_ambiente.py). Nessuna rete esterna.

Percorso completo dell'utente nuovo:
1. home → «Food cost di un piatto» → cinque righe, porzioni, prezzo IVA inclusa → costo a porzione,
   food cost %, margine (numeri fatti a mano) → «Salva nel Quaderno» → il Quaderno lo mostra →
   «Riapri nel calcolatore» rimette i dati;
2. scarto e riga senza prezzo: totale parziale dichiarato, «prezzo mancante», food cost «almeno»;
3. valori impossibili: campo segnato (negativo) o messaggio del motore (scarto 100%);
4. listino del Quaderno: il prezzo è proposto (modificabile, con l'etichetta «dal tuo listino»);
5. Menu: la voce con le grammature scritte dà il food cost riga per riga, «prezzo mancante» dove
   manca, e il link al calcolatore con le righe precompilate;
6. EN ed ES;
7. con l'account: salvato sull'account.
Senza Playwright/Chromium o senza PostgreSQL i test vengono saltati.
Screenshot in /home/claude/docs/sprint6/food-cost-screenshot/ se la cartella esiste."""
import json
import os
import threading

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from quaderno_account_ambiente import pg_q, nuovo_db, collega  # noqa: E402,F401
from salvataggi_ambiente import link_conferma  # noqa: E402

FOTO = "/home/claude/docs/sprint6/food-cost-screenshot"
TEL = {"viewport": {"width": 412, "height": 915}, "is_mobile": True, "has_touch": True, "locale": "it-IT"}
DESC_GIRO = "spaghetti 100 g, pomodoro 150 g, olio extravergine d'oliva 10 g, basilico 3 g, sale 2 g"


@pytest.fixture(scope="module")
def srv(pg_q):  # noqa: F811
    from werkzeug.serving import make_server
    import routes.chat as chat
    from routes.home_nuova import bp_home_nuova
    nuova, dsn = nuovo_db(pg_q)
    with pytest.MonkeyPatch.context() as mp:
        segnaposto = {"app": None}
        server = make_server("127.0.0.1", 0, lambda e, s: segnaposto["app"](e, s), threaded=True)
        base = "http://127.0.0.1:%d" % server.server_port
        app, posta = collega(mp, nuova, dsn, base)
        app.register_blueprint(bp_home_nuova)
        app.add_url_rule("/calcola", "calcola_prova", chat.calcola, methods=["POST"])
        import traduzioni
        mp.setattr(traduzioni, "traduci_dict_dal_vivo", lambda *a, **k: (_ for _ in ()).throw(AssertionError("AI")))
        segnaposto["app"] = app.wsgi_app
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield {"base": base, "posta": posta}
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


@pytest.fixture()
def telefono(browser, srv):
    aperti = []

    def _f(lingua="it"):
        ctx = browser.new_context(**TEL)
        ctx.add_init_script("try{localStorage.setItem('matter_lang','%s')}catch(e){}" % lingua)
        p = ctx.new_page()
        p.set_default_timeout(8000)
        p.errori = []
        p.on("pageerror", lambda e: p.errori.append(str(e)))
        p.route("**/*", lambda r: r.continue_() if r.request.url.startswith(srv["base"]) else r.abort())
        aperti.append((ctx, p))
        return p
    yield _f
    for ctx, p in aperti:
        assert p.errori == [], p.errori
        ctx.close()


def _foto(p, nome, intera=False):
    if os.path.isdir(FOTO):
        p.screenshot(path=os.path.join(FOTO, nome), full_page=intera)


def _niente_scroll_orizzontale(p):
    assert p.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    # e nessun campo che esce dallo schermo (un overflow nascosto non fa scroll ma taglia il campo)
    fuori = p.evaluate("""() => Array.from(document.querySelectorAll('input,select,button,.riga,.res-card'))
        .filter(e => e.offsetParent !== null && e.getBoundingClientRect().right > window.innerWidth + 1)
        .map(e => e.className || e.id || e.tagName)""")
    assert fuori == [], fuori


def _riga(p, i, nome=None, q=None, prezzo=None, unita=None, scarto=None):
    """Compila la riga i (da 1); aggiunge righe se servono."""
    while p.locator("#righe .riga").count() < i:
        p.click("#agg")
    r = p.locator("#righe .riga").nth(i - 1)
    if nome is not None:
        r.locator(".r-nome").fill(nome)
        r.locator(".r-nome").dispatch_event("change")
    if q is not None:
        r.locator(".r-q").fill(q)
    if unita is not None:
        r.locator(".r-u").select_option(unita)
    if prezzo is not None:
        r.locator(".r-p").fill(prezzo)
    if scarto is not None:
        r.locator(".r-s").fill(scarto)
    return r


def _calcola(p):
    p.click("#calcola")
    p.wait_for_function("document.getElementById('fc-risultato') || "
                        "(!document.getElementById('state').hidden && document.getElementById('state').classList.contains('err'))")


def _spaghetti(p):
    p.fill("#piatto", "Spaghetti al pomodoro")
    _riga(p, 1, "spaghetti", "100", "1,20")
    _riga(p, 2, "pomodoro", "150", "2")
    _riga(p, 3, "olio extravergine d'oliva", "10", "9")
    _riga(p, 4, "basilico", "3", "20")
    _riga(p, 5, "sale", "2", "0,5")
    p.fill("#porzioni", "1")
    p.fill("#prezzo_vendita", "10")
    p.select_option("#iva_inclusa", "si")
    p.fill("#iva_perc", "10")


# ── 1. percorso completo: home → calcolo → Quaderno → riapri ───────────────────

def test_1_utente_nuovo_dalla_home_al_numero_e_al_quaderno(telefono, srv):
    p = telefono()
    p.goto(srv["base"] + "/nuovo")
    _foto(p, "01-home-calcola.png")
    p.click('a.c4[href="/banco/food-cost"]')
    p.wait_for_url("**/banco/food-cost")
    p.wait_for_selector("#righe .riga")
    assert p.inner_text("h1") == "Food cost di un piatto"
    assert p.locator("#righe .riga").count() == 2
    _foto(p, "02-food-cost-vuoto.png")
    _spaghetti(p)
    _calcola(p)
    ris = p.inner_text("#fc-risultato")
    # a mano: 0,12 + 0,30 + 0,09 + 0,06 + 0,001 = 0,571 → € 0,57 ; 10 ÷ 1,10 = 9,09 ;
    # 0,571 ÷ 9,0909 = 6,28% → 6,3% ; 9,0909 − 0,571 = 8,52
    for atteso in ("€ 0,57", "€ 10,00", "IVA 10% inclusa", "€ 9,09", "6,3%", "€ 8,52"):
        assert atteso in ris, (atteso, ris)
    assert p.is_visible("#fc-mirino") and not p.locator("#fc-parziale").count()
    assert "riferimento operativo" in p.inner_text("#out")
    assert "DPR 633/1972" in p.inner_text("#out")
    _niente_scroll_orizzontale(p)
    _foto(p, "03-food-cost-risultato.png", intera=True)
    # salva nel Quaderno (anonimo: resta sul telefono, e lo dice)
    p.click("#salva")
    p.wait_for_selector("#salva-esito:not([hidden])")
    assert "Salvato nel Quaderno di questo telefono" in p.inner_text("#salva-esito")
    _foto(p, "04-salvato.png")
    p.click("#salva-esito a[href='/quaderno']")
    p.wait_for_selector(".qd-item")
    voce = p.locator(".qd-item", has_text="Food cost · Spaghetti al pomodoro")
    assert voce.count() == 1
    voce.first.click()
    p.wait_for_selector("#qd-riapri-fc")
    det = p.inner_text("#dettaglio")
    assert "€ 0,57" in det and "6,3%" in det and "food cost di un piatto" in det.lower() and "sale € 0,001" in det
    _foto(p, "05-quaderno-dettaglio.png", intera=True)
    p.click("#qd-riapri-fc")
    p.wait_for_url("**/banco/food-cost?ric=*")
    p.wait_for_function("document.querySelectorAll('#righe .riga').length === 5")
    assert p.input_value("#piatto") == "Spaghetti al pomodoro"
    assert p.locator("#righe .riga .r-p").nth(0).input_value() == "1,2"
    assert p.input_value("#prezzo_vendita") == "10" and "Riaperto dal Quaderno" in p.inner_text("#state")
    _calcola(p)
    assert "6,3%" in p.inner_text("#fc-risultato")


# ── 2. scarto, pezzi e riga senza prezzo ───────────────────────────────────────

def test_2_scarto_e_totale_parziale_dichiarato(telefono, srv):
    p = telefono()
    p.goto(srv["base"] + "/banco/food-cost")
    p.wait_for_selector("#righe .riga")
    _riga(p, 1, "carciofi", "200", "4", scarto="60")      # compri 500 g → € 2,00
    _riga(p, 2, "guanciale", "40")                          # prezzo mancante
    _riga(p, 3, "limone", "1", "0,30", unita="pz")          # € 0,30
    p.fill("#prezzo_vendita", "8")
    p.select_option("#iva_inclusa", "no")
    _calcola(p)
    assert "Totale parziale" in p.inner_text("#fc-parziale")
    righe = p.inner_text("#fc-righe")
    assert "compri 500 g" in righe and "prezzo mancante" in righe and "€ 2,00" in righe and "1 pezzi" in righe
    ris = p.inner_text("#fc-risultato")
    assert "€ 2,30" in ris and "Food cost (almeno)" in ris and "28,8%" in ris     # 2,30 ÷ 8 = 28,75 → 28,8
    assert "Margine a porzione (al massimo)" in ris and "IVA esclusa" in ris
    assert not p.locator("#fc-mirino").count()           # nessun giudizio a soglie su un costo parziale
    assert "almeno 28.8%" in p.inner_text("#out")
    _niente_scroll_orizzontale(p)
    _foto(p, "06-parziale-scarto.png", intera=True)


# ── 3. valori impossibili ──────────────────────────────────────────────────────

def test_3_valori_impossibili_rifiutati(telefono, srv):
    p = telefono()
    p.goto(srv["base"] + "/banco/food-cost")
    p.wait_for_selector("#righe .riga")
    _riga(p, 1, "farina", "-5", "1")
    p.click("#calcola")
    p.wait_for_selector(".num-msg")
    assert "negativo" in p.inner_text(".num-msg") and "Correggi i campi segnati" in p.inner_text("#state")
    assert not p.locator("#fc-risultato").count()
    _riga(p, 1, q="100", scarto="100")
    _calcola(p)
    assert "Non posso calcolare" in p.inner_text("#state") and "scarto del 100%" in p.inner_text("#state")
    _riga(p, 1, scarto="10")
    p.fill("#porzioni", "0")
    _calcola(p)
    assert "Porzioni" in p.inner_text("#state") and "maggiore di zero" in p.inner_text("#state")
    _foto(p, "07-valore-impossibile.png")


# ── 4 e 5. listino e Menu ──────────────────────────────────────────────────────

def _metti_nel_listino(p, ingrediente, prezzo):
    st = p.evaluate("""([i, pk]) => fetch('/v1/listino', {method:'POST', headers:{'Content-Type':'application/json',
        'X-Device-Id': localStorage.getItem('matter_device_id')}, body: JSON.stringify({ingrediente:i, prezzo_kg:pk,
        fornitore:'Fornitore di prova'})}).then(r => r.status)""", [ingrediente, prezzo])
    assert st == 200


def test_4_5_listino_proposto_e_menu_con_grammature_scritte(telefono, srv):
    p = telefono()
    p.goto(srv["base"] + "/banco/food-cost")
    p.wait_for_selector("#righe .riga")
    _metti_nel_listino(p, "spaghetti", 1.8)
    p.reload()
    p.wait_for_selector("#listino-info:not([hidden])")
    assert "Prezzi nel tuo listino: 1." in p.inner_text("#listino-info")
    r = _riga(p, 1, "Spaghetti", "100")
    assert r.locator(".r-p").input_value() == "1,8" and r.locator(".chip-listino").is_visible()
    assert "dal tuo listino" in r.locator(".chip-listino").inner_text()
    _foto(p, "08-listino-proposto.png")
    r.locator(".r-p").fill("1,9")                                   # modificabile: l'etichetta va via
    assert not r.locator(".chip-listino").is_visible()

    # Menu: voce libera con le grammature nella descrizione (il passo 8 del giro), più una riga senza prezzo
    p.goto(srv["base"] + "/menu-nuovo")
    p.wait_for_selector("#vl-nome")
    p.fill("#vl-nome", "Spaghetti al pomodoro")
    p.fill("#vl-prezzo", "10")
    p.fill("#vl-desc", DESC_GIRO + ", katsuobushi 5 g")
    p.click("#vl-add")
    p.click("#strum-fc")
    p.wait_for_function("/€/.test((document.getElementById('strum-fc-body')||{}).textContent||'')")
    body = p.inner_text("#strum-fc-body")
    assert "dosi lette dalla descrizione" in body and "prezzo mancante" in body
    assert "serve una preparazione profilata" not in body
    # spaghetti dal TUO listino (100 g × 1,80 = 0,18), gli altri dai prezzi di riferimento dichiarati
    assert "spaghetti 100 g · € 0,18" in body and "katsuobushi 5 g · prezzo mancante" in body
    assert "parziale: 5/6" in body and "prezzi misti" in body
    p.locator("#strum-fc-body").scroll_into_view_if_needed()
    _niente_scroll_orizzontale(p)
    _foto(p, "09-menu-food-cost.png")
    p.click("#strum-fc-body a.strum-link")
    p.wait_for_url("**/banco/food-cost#d=*")
    p.wait_for_function("document.querySelectorAll('#righe .riga').length === 6")
    assert p.input_value("#piatto") == "Spaghetti al pomodoro" and p.input_value("#prezzo_vendita") == "10"
    assert "Righe portate dal Menu" in p.inner_text("#state")
    q = [p.locator("#righe .riga .r-q").nth(i).input_value() for i in range(6)]
    assert q == ["100", "150", "10", "3", "2", "5"]
    # nessun prezzo di riferimento copiato: solo il listino (spaghetti), gli altri vuoti
    pr = [p.locator("#righe .riga .r-p").nth(i).input_value() for i in range(6)]
    assert pr == ["1,8", "", "", "", "", ""]
    _foto(p, "10-calcolatore-dal-menu.png", intera=True)
    _calcola(p)
    assert "Totale parziale" in p.inner_text("#fc-parziale") and "5 su 6" in p.inner_text("#fc-parziale")


# ── 6. EN ed ES ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("lingua,h1,etich,attesi", [
    ("en", "Dish food cost", "Amount used", ("Food cost at least", "price missing", "Partial total")),
    ("es", "Food cost de un plato", "Cantidad usada", ("Food cost de al menos", "falta el precio", "Total parcial")),
])
def test_6_inglese_e_spagnolo(telefono, srv, lingua, h1, etich, attesi):
    p = telefono(lingua)
    p.goto(srv["base"] + "/banco/food-cost")
    p.wait_for_selector("#righe .riga")
    assert p.inner_text("h1") == h1 and etich in p.inner_text("#righe")
    _riga(p, 1, "pasta", "100", "1.5" if lingua == "en" else "1,5")
    _riga(p, 2, "basil", "3")
    p.fill("#prezzo_vendita", "11")
    _calcola(p)
    testo = p.inner_text("#out")
    for a in attesi:
        assert a in testo, (a, testo)
    _niente_scroll_orizzontale(p)
    _foto(p, "11-food-cost-%s.png" % lingua, intera=True)


# ── 7. con l'account ───────────────────────────────────────────────────────────

def test_7_con_l_account_si_salva_sull_account(telefono, srv):
    p = telefono()
    p.goto(srv["base"] + "/account?lang=it")
    p.click("#tab-iscriviti")
    p.fill("#form-iscriviti input[name=email]", "fc@prova.local")
    p.fill("#form-iscriviti input[name=password]", "password-fc-123")
    p.click("#form-iscriviti button[type=submit]")
    p.wait_for_selector("#form-iscriviti .acc-msg:not([hidden])")
    p.goto(srv["base"] + link_conferma(srv["posta"], "fc@prova.local"))
    p.wait_for_selector("#acc-stato:not([hidden])")
    p.goto(srv["base"] + "/banco/food-cost")
    p.wait_for_selector("#righe .riga")
    p.fill("#piatto", "Piatto con account")
    _riga(p, 1, "riso", "80", "3")
    _calcola(p)
    p.click("#salva")
    p.wait_for_selector("#salva-esito:not([hidden])")
    assert "sul tuo account" in p.inner_text("#salva-esito")
    lista = p.evaluate("""() => fetch('/v1/quaderno2/lista', {headers:{'X-Device-Id': localStorage.getItem('matter_device_id'),
        'X-Token': localStorage.getItem('matter_token')}}).then(r => r.json())""")
    assert lista["identita"]["tipo"] == "user"
    assert [r["titolo"] for r in lista["record"] if r["funzione"] == "food_cost_piatto"] == ["Food cost · Piatto con account"]
    # un altro telefono senza account non lo vede
    p2 = telefono()
    p2.goto(srv["base"] + "/quaderno?lang=it")
    p2.wait_for_function("document.getElementById('lista-state').hidden || /Nessun/.test(document.getElementById('lista-state').textContent)")
    assert "Piatto con account" not in p2.inner_text("body")
    _ = json  # noqa
