"""Chiedi riconosce l'account (PR chiedi-token) nel browser vero, telefono 412×915.

Pagina /chiedi-nuovo vera servita da Flask, API vere (chat, listino, Quaderno, accesso) su un
Postgres locale usa-e-getta; AI SIMULATA lato server (tests/test_chiedi_token.prepara): nessuna
chiamata a un modello, si registra QUALE modello il server avrebbe chiesto. Niente rete esterna.

Flussi:
1. collegato gratuito con un prezzo nel listino dell'account (salvato da un altro telefono):
   la domanda parte con X-Token, il food cost della chat mostra il prezzo «dal tuo listino»,
   modello Haiku;
2. Pro: X-Token in streaming, modello Sonnet; se lo streaming non parte, anche il ripiego
   bloccante /chiedi manda il token e resta Sonnet;
3. anonimo: nessun X-Token, risposta normale, Haiku;
4. token scaduto: la pagina risponde come per un anonimo, senza messaggi d'errore;
5. anonimo con 3 domande usate, poi accesso gratuito sullo stesso telefono: la quarta è
   rifiutata (la quota è dell'account E del dispositivo).
Senza Playwright/Chromium o senza PostgreSQL i test vengono saltati."""
import json
import threading

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

import ai_gateway as GW  # noqa: E402
from quaderno_account_ambiente import pg_q, nuovo_db  # noqa: E402,F401
from test_chiedi_token import prepara, azzera  # noqa: E402

TEL = {"viewport": {"width": 412, "height": 915}, "is_mobile": True, "has_touch": True, "locale": "it-IT"}
DEV_TEL = "55555555-5555-4555-8555-555555555555"


@pytest.fixture(scope="module")
def srv(pg_q):  # noqa: F811
    from werkzeug.serving import make_server
    nuova, dsn = nuovo_db(pg_q)
    with pytest.MonkeyPatch.context() as mp:
        segnaposto = {"app": None}
        server = make_server("127.0.0.1", 0, lambda e, s: segnaposto["app"](e, s), threaded=True)
        base = "http://127.0.0.1:%d" % server.server_port
        app, reg, tok = prepara(mp, nuova, dsn, base)
        segnaposto["app"] = app.wsgi_app
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield {"base": base, "reg": reg, "tok": tok, "nuova": nuova, "c": app.test_client()}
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


@pytest.fixture
def s(srv):
    azzera(srv["nuova"], srv["reg"])
    return srv


def _telefono(browser, srv, token=None, rompi_stream=False):
    ctx = browser.new_context(**TEL)
    # identità del telefono PRIMA che la pagina parta: device fisso, token se «collegato»
    init = "localStorage.setItem('matter_device_id', %s);" % json.dumps(DEV_TEL)
    if token:
        init += "localStorage.setItem('matter_token', %s);" % json.dumps(token)
    ctx.add_init_script(init)
    p = ctx.new_page()
    p.set_default_timeout(10000)
    reg = {"errori_js": [], "richieste": []}
    p.on("pageerror", lambda e: reg["errori_js"].append(str(e)))

    def instrada(route):
        req = route.request
        url = req.url
        if not url.startswith(srv["base"]):
            return route.abort()                       # niente rete esterna (font ecc.)
        percorso = url[len(srv["base"]):].split("?")[0]
        if percorso in ("/chiedi", "/chiedi/stream") and req.method == "POST":
            reg["richieste"].append({"percorso": percorso, "headers": dict(req.headers)})
            if rompi_stream and percorso == "/chiedi/stream":
                return route.abort()                   # lo streaming non parte → ripiego bloccante
        return route.continue_()
    p.route("**/*", instrada)
    return ctx, p, reg


def _chiedi(p, srv, domanda):
    p.goto(srv["base"] + "/chiedi-nuovo?lang=it")
    p.fill("#domanda", domanda)
    p.click("#invia")


def test_collegato_gratuito_food_cost_col_listino_dell_account(browser, s):
    t = s["tok"]["free"]
    # prezzo del burro salvato sull'account da un ALTRO telefono (API vera del listino)
    r = s["c"].post("/v1/listino", headers={"X-Token": t, "X-Device-Id": "66666666-6666-4666-8666-666666666666"},
                    json={"ingrediente": "burro", "prezzo_kg": 20})
    assert r.status_code == 200
    s["reg"]["tool"] = True
    ctx, p, reg = _telefono(browser, s, token=t)
    _chiedi(p, s, "Quanto costa 200 g di burro a porzione, venduto a 10 euro?")
    card = p.wait_for_selector("text=Food cost")
    p.wait_for_selector("[title='dal tuo listino']")
    testo = p.inner_text("#lista")
    assert "€4.00" in testo                               # 200 g × 20 €/kg, dal listino dell'account
    h = reg["richieste"][0]["headers"]
    assert reg["richieste"][0]["percorso"] == "/chiedi/stream"
    assert h.get("x-token") == t and h.get("x-device-id") == DEV_TEL
    assert set(s["reg"]["modelli"]) == {GW._MODEL_HAIKU}
    assert reg["errori_js"] == [] and card
    # revisore 25/12: dove si vede il limite (collegato gratuito) c'è la quota condivisa
    assert p.is_visible("#ctx-free")
    assert "un altro account gratuito sullo stesso telefono non ne aggiunge" in p.inner_text("#ctx-free")
    ctx.close()


def test_pro_sonnet_anche_nel_ripiego_bloccante(browser, s):
    t = s["tok"]["pro"]
    ctx, p, reg = _telefono(browser, s, token=t)
    _chiedi(p, s, "Perché la carne non rosola?")
    p.wait_for_selector(".bolla--matter >> text=Risposta simulata.")
    assert reg["richieste"][-1]["headers"].get("x-token") == t
    assert s["reg"]["modelli"] == [GW._MODEL_SONNET]
    ctx.close()

    s["reg"]["modelli"].clear()
    ctx, p, reg = _telefono(browser, s, token=t, rompi_stream=True)
    _chiedi(p, s, "Perché la carne non rosola?")
    p.wait_for_selector(".bolla--matter >> text=Risposta simulata.")
    percorsi = [x["percorso"] for x in reg["richieste"]]
    assert percorsi == ["/chiedi/stream", "/chiedi"]
    assert all(x["headers"].get("x-token") == t for x in reg["richieste"])
    assert s["reg"]["modelli"] == [GW._MODEL_SONNET]       # solo il bloccante ha chiamato il «modello»
    ctx.close()


def test_anonimo_nessun_token_e_haiku(browser, s):
    ctx, p, reg = _telefono(browser, s)
    _chiedi(p, s, "Perché la carne non rosola?")
    p.wait_for_selector(".bolla--matter >> text=Risposta simulata.")
    h = reg["richieste"][0]["headers"]
    assert "x-token" not in h and h.get("x-device-id") == DEV_TEL
    assert s["reg"]["modelli"] == [GW._MODEL_HAIKU]
    assert reg["errori_js"] == []
    ctx.close()


def test_token_scaduto_risponde_senza_errori(browser, s):
    ctx, p, reg = _telefono(browser, s, token=s["tok"]["scaduto"])
    _chiedi(p, s, "Perché la carne non rosola?")
    p.wait_for_selector(".bolla--matter >> text=Risposta simulata.")
    assert p.locator("text=non è disponibile").count() == 0
    assert s["reg"]["modelli"] == [GW._MODEL_HAIKU]
    assert reg["errori_js"] == []
    ctx.close()


def test_anonimo_poi_accesso_sullo_stesso_telefono_non_riparte_da_zero(browser, s):
    ctx, p, reg = _telefono(browser, s)
    p.goto(s["base"] + "/chiedi-nuovo?lang=it")
    for i in range(3):
        p.fill("#domanda", "Domanda %d" % (i + 1))
        p.click("#invia")
        p.wait_for_function("document.querySelectorAll('.bolla--matter').length >= %d" % (i + 1))
        p.wait_for_function("!document.getElementById('invia').disabled")
    ctx.close()
    assert len(s["reg"]["modelli"]) == 3
    # stesso telefono, ora con l'accesso (account gratuito): la quarta non passa
    ctx, p, reg = _telefono(browser, s, token=s["tok"]["free"])
    _chiedi(p, s, "Quarta domanda")
    # il gate risponde 402: la pagina apre il riquadro di Matter Pro col titolo del server
    p.wait_for_selector(".ms-scrim:not([hidden]) .ms-title")
    assert "3 domande di oggi" in p.inner_text(".ms-scrim .ms-title")
    # revisore 25/12: nel riquadro del limite c'è detto che la quota è condivisa (account + telefono)
    assert "un altro account gratuito sullo stesso telefono" in p.inner_text(".ms-scrim .pw-quota")
    assert len(s["reg"]["modelli"]) == 3                 # nessuna chiamata al «modello» in più
    assert reg["richieste"][0]["headers"].get("x-token") == s["tok"]["free"]
    ctx.close()
