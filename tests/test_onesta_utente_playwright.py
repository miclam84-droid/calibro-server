"""PR onesta-utente nel browser vero, telefono 412×915 (TEST-4): le tre pagine toccate.

1. carta pubblica: senza conferma del ristoratore «allergeni in verifica: chiedere al personale»,
   nessun numero, nessun bollino; nessuno scroll orizzontale;
2. editor della carta (/menu-nuovo): dopo «Salva la carta» il pannello «Allergeni da confermare»
   mostra certi / possibili / bollini proposti; «Confermo» salva sul server e solo quel piatto
   esce dichiarato sulla carta pubblica;
3. chat (/chiedi-nuovo) con il servizio AI giù: errore chiaro, nessuna frase finta, quota intatta;
4. paywall: «Matter Pro: in arrivo», nessun prezzo, nessun pulsante di acquisto.

Postgres VERO usa-e-getta, pagine e API vere servite da Flask; AI SIMULATA (nessuna chiamata a un
modello), nessuna rete esterna. Con ONESTA_FOTO=<cartella> salva gli screenshot «dopo».
Senza Playwright/Chromium o senza PostgreSQL i test vengono saltati."""
import json
import os
import threading

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

import ai_gateway as GW  # noqa: E402
import routes.menu_builder as mb  # noqa: E402
from quaderno_account_ambiente import pg_q, nuovo_db  # noqa: E402,F401
from test_chiedi_token import azzera, prepara  # noqa: E402

TEL = {"viewport": {"width": 412, "height": 915}, "is_mobile": True, "has_touch": True, "locale": "it-IT"}
DEV_TEL = "99999999-9999-4999-8999-999999999999"
FOTO = os.environ.get("ONESTA_FOTO", "")


def _foto(p, nome, intera=True):
    if FOTO:
        os.makedirs(FOTO, exist_ok=True)
        p.screenshot(path=os.path.join(FOTO, nome), full_page=intera)


@pytest.fixture(scope="module")
def srv(pg_q):  # noqa: F811
    from werkzeug.serving import make_server
    nuova, dsn = nuovo_db(pg_q)
    with pytest.MonkeyPatch.context() as mp:
        segnaposto = {"app": None}
        server = make_server("127.0.0.1", 0, lambda e, s: segnaposto["app"](e, s), threaded=True)
        base = "http://127.0.0.1:%d" % server.server_port
        app, reg, tok = prepara(mp, nuova, dsn, base)

        def chiudi(c):
            try:
                c.close()
            except Exception:
                pass
        # menu sul Postgres di prova; la colonna `proprietario` (G1) si aggiunge QUI, sul db locale
        mp.setattr(mb, "_conn", nuova)
        mp.setattr(mb, "_release", chiudi)
        mb._ensure_menu_table()
        c = nuova()
        cur = c.cursor()
        cur.execute("ALTER TABLE menu ADD COLUMN IF NOT EXISTS proprietario TEXT")
        c.commit()
        c.close()
        app.register_blueprint(mb.bp_menu)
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


def _telefono(browser, srv):
    ctx = browser.new_context(**TEL)
    ctx.add_init_script("localStorage.setItem('matter_device_id', %s);" % json.dumps(DEV_TEL))
    p = ctx.new_page()
    p.set_default_timeout(10000)
    errori = []
    p.on("pageerror", lambda e: errori.append(str(e)))
    p.route("**/*", lambda route: route.continue_() if route.request.url.startswith(srv["base"])
            else route.abort())
    return ctx, p, errori


def _senza_scroll_orizzontale(p):
    larghezza = p.evaluate("document.documentElement.scrollWidth")
    assert larghezza <= 412, larghezza


def _righe_trial(s):
    c = s["nuova"]()
    cur = c.cursor()
    cur.execute("SELECT COUNT(*) FROM trial_chat")
    n = cur.fetchone()[0]
    c.close()
    return n


VOCI = [{"nome": "Tiramisù della casa", "prezzo": "6", "sezione": "Dolci",
         "descrizione": "mascarpone, uova, savoiardi, caffè"},
        {"nome": "Crêpe alla Nutella", "prezzo": "6", "sezione": "Dolci",
         "descrizione": "farina, latte, uova, nutella"},
        {"nome": "Patate al forno", "prezzo": "4", "sezione": "Contorni",
         "descrizione": "patate, olio, rosmarino"}]


# ═════════ 1. carta pubblica senza conferma ═════════

def test_carta_pubblica_senza_conferma(browser, s):
    r = s["c"].post("/v1/menu/crea", headers={"X-Device-Id": DEV_TEL},
                    json={"titolo": "Carta di prova", "lingua": "it", "voci": VOCI})
    mid = r.get_json()["id"]
    ctx, p, errori = _telefono(browser, s)
    p.goto(s["base"] + f"/carta/{mid}?template=essenziale")
    testo = p.inner_text("body")
    assert testo.count("allergeni in verifica: chiedere al personale") == 3
    assert "il ristoratore non ha ancora confermato gli allergeni" in testo
    assert p.locator("sup.al").count() == 0
    basso = testo.lower()
    assert "vegano" not in basso and "senza glutine" not in basso and "senza lattosio" not in basso
    assert "Allergeni presenti" not in testo and "Informazione certa" not in testo
    _senza_scroll_orizzontale(p)
    _foto(p, "dopo-carta-pubblica-senza-conferma_tel_it.png")
    assert errori == []
    ctx.close()


# ═════════ 2. editor: conferma piatto per piatto ═════════

def test_editor_conferma_e_carta_dichiara_solo_il_piatto_confermato(browser, s):
    ctx, p, errori = _telefono(browser, s)
    p.goto(s["base"] + "/menu-nuovo?lang=it")
    for v in VOCI:
        p.fill("#vl-nome", v["nome"])
        p.fill("#vl-sezione", v["sezione"])
        p.fill("#vl-prezzo", v["prezzo"])
        p.fill("#vl-desc", v["descrizione"])
        p.click("#vl-add")
    p.click("#btn-salva")
    p.wait_for_selector("#conf-all:not([hidden])")
    pannello = p.inner_text("#conf-all")
    assert "Allergeni da confermare" in pannello and "D.Lgs 231/2017" in pannello
    assert "Glutine, Uova, Latte" in pannello                 # certi del tiramisù
    assert "Possibili, da verificare:" in pannello            # crêpe: frutta a guscio, soia
    assert "vegano" in pannello                               # bollino PROPOSTO delle patate
    assert pannello.count("Da confermare") == 3
    assert "confermali piatto per piatto" in p.inner_text("#salva-esito")
    _senza_scroll_orizzontale(p)
    p.locator("#conf-all .conf-voce").first.scroll_into_view_if_needed()
    _foto(p, "dopo-editor-da-confermare_tel_it.png", intera=False)
    # conferma del primo piatto: «fatto» solo dopo la risposta del server
    p.click("#conf-all .conf-btn[data-indice='0']")
    p.wait_for_selector("#conf-all .conf-voce.is-ok")
    assert "Confermato il" in p.inner_text("#conf-all .conf-voce.is-ok")
    assert p.inner_text("#conf-all").count("Da confermare") == 2
    p.locator("#conf-all .conf-voce.is-ok").scroll_into_view_if_needed()
    _foto(p, "dopo-editor-confermato_tel_it.png", intera=False)
    # la carta pubblica: il tiramisù è dichiarato, gli altri due no
    c = s["nuova"]()
    cur = c.cursor()
    cur.execute("SELECT id, voci FROM menu WHERE proprietario=%s ORDER BY aggiornato_il DESC LIMIT 1",
                ("d:" + DEV_TEL,))
    mid, voci = cur.fetchone()
    c.close()
    # revisione interna #870 (P3): impronta del dispositivo, non il suo uuid
    assert voci[0]["allergeni_conferma"]["da"] == mb._impronta_chi("d:" + DEV_TEL)
    assert voci[0]["allergeni_conferma"]["il"] and DEV_TEL not in json.dumps(voci)
    p.goto(s["base"] + f"/carta/{mid}?template=essenziale")
    testo = p.inner_text("body")
    assert testo.count("allergeni in verifica: chiedere al personale") == 2
    assert p.locator("sup.al").count() == 1
    assert "Allergeni dichiarati dal ristoratore" in testo
    _senza_scroll_orizzontale(p)
    _foto(p, "dopo-carta-pubblica-un-piatto-confermato_tel_it.png")
    assert errori == []
    ctx.close()


def test_editor_conferma_di_uno_stato_vecchio_409_e_ricarica(browser, s):
    """Revisione interna #870 (P1): l'editor mostra il tiramisù con glutine, uova e latte; da
    un'altra scheda gli allergeni scritti a mano diventano glutine e latte (stessa impronta).
    «Confermo» dalla prima scheda: 409, niente salvato, il pannello ricarica e mostra lo stato
    nuovo con il motivo; la carta pubblica non dichiara nulla."""
    ctx, p, errori = _telefono(browser, s)
    p.goto(s["base"] + "/menu-nuovo?lang=it")
    for v in VOCI[:1]:
        p.fill("#vl-nome", v["nome"])
        p.fill("#vl-sezione", v["sezione"])
        p.fill("#vl-prezzo", v["prezzo"])
        p.fill("#vl-desc", v["descrizione"])
        p.click("#vl-add")
    p.click("#btn-salva")
    p.wait_for_selector("#conf-all:not([hidden])")
    assert "Glutine, Uova, Latte" in p.inner_text("#conf-all")
    c = s["nuova"]()
    cur = c.cursor()
    cur.execute("SELECT id FROM menu WHERE proprietario=%s ORDER BY aggiornato_il DESC LIMIT 1",
                ("d:" + DEV_TEL,))
    mid = cur.fetchone()[0]
    c.close()
    h = {"X-Device-Id": DEV_TEL}
    voci = s["c"].get(f"/v1/menu/{mid}", headers=h).get_json()["voci"]
    voci[0].pop("allergeni_fonte", None)
    voci[0]["allergeni"] = [1, 7]                          # «altra scheda»: scritti a mano
    r = s["c"].post(f"/v1/menu/{mid}/salva", headers=h, json={"voci": voci})
    assert r.status_code == 200 and r.get_json()["allergeni_voci"][0]["fonte"] == "ristoratore"
    risposte = []
    p.on("response", lambda resp: risposte.append(resp.status) if "/allergeni/conferma" in resp.url else None)
    p.click("#conf-all .conf-btn[data-indice='0']")
    p.wait_for_selector("#conf-all .conf-err--alto")
    pannello = p.inner_text("#conf-all")
    assert risposte == [409]
    assert "sono cambiati da quando li hai visti" in pannello and "NON è stata salvata" in pannello
    assert "Glutine, Latte" in pannello and "Glutine, Uova, Latte" not in pannello   # stato nuovo
    assert "Confermato il" not in pannello and p.locator("#conf-all .conf-voce.is-ok").count() == 0
    c = s["nuova"]()
    cur = c.cursor()
    cur.execute("SELECT voci FROM menu WHERE id=%s", (mid,))
    assert "allergeni_conferma" not in cur.fetchone()[0][0]
    c.close()
    _senza_scroll_orizzontale(p)
    _foto(p, "dopo-editor-409-stato-nuovo_tel_it.png", intera=False)
    p.goto(s["base"] + f"/carta/{mid}?template=essenziale")
    testo = p.inner_text("body")
    assert "Allergeni dichiarati dal ristoratore" not in testo and p.locator("sup.al").count() == 0
    assert errori == []
    ctx.close()


# ═════════ 3. chat con il servizio AI giù ═════════

def test_chat_ai_giu_errore_chiaro_e_quota_intatta(browser, s, monkeypatch):
    def stream_rotto(*a, **k):
        raise ValueError("ANTHROPIC_API_KEY non configurata")
        yield  # pragma: no cover

    def call_rotta(*a, **k):
        raise ValueError("ANTHROPIC_API_KEY non configurata")
    monkeypatch.setattr(GW, "_anthropic_stream", stream_rotto)
    monkeypatch.setattr(GW, "_anthropic_call", call_rotta)
    ctx, p, errori = _telefono(browser, s)
    p.goto(s["base"] + "/chiedi-nuovo?lang=it")
    p.fill("#domanda", "Perché il sour è troppo dolce?")
    p.click("#invia")
    p.wait_for_selector(".bolla--errore")
    err = p.inner_text(".bolla--errore")
    assert "Il servizio di risposta non è disponibile in questo momento" in err
    assert "La domanda non è stata conteggiata tra quelle gratuite di oggi." in err
    assert "ecco da dove partire" not in p.inner_text("#lista")
    assert p.locator(".bolla--matter").count() == 0
    assert _righe_trial(s) == 0
    _senza_scroll_orizzontale(p)
    _foto(p, "dopo-chat-servizio-giu_tel_it.png", intera=False)
    assert errori == []
    ctx.close()


def test_chat_stream_errore_mostra_il_messaggio_con_codice_senza_ripiego(browser, s, monkeypatch):
    """Revisione interna #870 (P3, UI-6): l'evento error dello stream porta il messaggio del server
    (servizio giù, quota, codice di riferimento). La pagina lo mostra così com'è, con «Riprova», e
    NON ripiega su /chiedi (secondo tentativo AI, codice perso)."""
    def stream_rotto(*a, **k):
        raise ValueError("ANTHROPIC_API_KEY non configurata")
        yield  # pragma: no cover

    def call_rotta(*a, **k):
        raise ValueError("ANTHROPIC_API_KEY non configurata")
    monkeypatch.setattr(GW, "_anthropic_stream", stream_rotto)
    monkeypatch.setattr(GW, "_anthropic_call", call_rotta)
    ctx, p, errori = _telefono(browser, s)
    chiamate = []
    p.on("request", lambda req: chiamate.append(req.url.split("?")[0].replace(s["base"], ""))
         if req.method == "POST" else None)
    p.goto(s["base"] + "/chiedi-nuovo?lang=it")
    p.fill("#domanda", "Perché il sour è troppo dolce?")
    p.click("#invia")
    p.wait_for_selector(".bolla--errore")
    err = p.inner_text(".bolla--errore")
    assert "Il servizio di risposta non è disponibile in questo momento" in err
    assert "Codice di riferimento: " in err
    assert "ANTHROPIC_API_KEY" not in err
    assert p.locator(".bolla--errore .bolla--errore-retry").count() == 1
    assert chiamate.count("/chiedi/stream") == 1 and "/chiedi" not in chiamate
    assert _righe_trial(s) == 0
    _senza_scroll_orizzontale(p)
    assert errori == []
    ctx.close()


# ═════════ 4. paywall senza prezzo né acquisto ═════════

def test_paywall_matter_pro_in_arrivo(browser, s):
    for _ in range(3):   # le 3 domande gratuite di oggi, dallo stesso telefono
        r = s["c"].post("/chiedi", headers={"X-Device-Id": DEV_TEL, "Content-Type": "application/json"},
                        data=json.dumps({"domanda": "Perché?", "lang": "it"}))
        assert r.status_code == 200
    ctx, p, errori = _telefono(browser, s)
    p.goto(s["base"] + "/chiedi-nuovo?lang=it")
    p.fill("#domanda", "Perché il sour è troppo dolce?")
    p.click("#invia")
    p.wait_for_selector(".ms-card .pw-pro")
    card = p.inner_text(".ms-card")
    assert "Matter Pro: in arrivo" in card
    assert "€" not in card and "19,99" not in card and "Passa a Matter Pro" not in card
    assert p.locator(".ms-card .pw-cta").count() == 0
    _foto(p, "dopo-chat-paywall_tel_it.png", intera=False)
    p.click(".ms-card .pw-chiudi")
    assert p.locator(".ms-scrim:not([hidden]) .pw-pro").count() == 0
    assert errori == []
    ctx.close()
