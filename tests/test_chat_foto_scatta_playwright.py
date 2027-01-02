"""PR chat-foto-scatta (decisione del titolare 30/12) nel browser vero, telefono 412×915, pagina /chiedi-nuovo.

Nella barra della chat nuova due bottoni foto: «Scatta» (input con capture="environment", apre la fotocamera) e
«Galleria» (senza capture). La foto va all'Analisi foto che esiste già (POST /v1/vision) e l'analisi arriva come
bolla di Matter, con la foto in anteprima nella bolla dell'utente. Chi non è abbonato legge «L'analisi delle foto è
per gli abbonati» e nessuna richiesta parte.

Postgres VERO usa-e-getta, pagine e /v1/vision VERI serviti da Flask (piano, limite giornaliero di 30 e rimborso sul
database di prova); il MODELLO è simulato (GW._anthropic_call), nessuna rete esterna. Senza Playwright/Chromium o
senza PostgreSQL i test vengono saltati (come gli altri test nel browser del repo)."""
import io
import json
import threading
import time

import pytest
from PIL import Image

sync_api = pytest.importorskip("playwright.sync_api")

import ai_gateway as GW  # noqa: E402
import routes.api as API  # noqa: E402
from quaderno_account_ambiente import pg_q, nuovo_db  # noqa: E402,F401
from test_chiedi_token import azzera, prepara  # noqa: E402
from test_onesta_utente_playwright import (  # noqa: E402,F401
    _foto, _senza_scroll_orizzontale, _telefono, browser)

ANALISI = "Analisi simulata: crosta dorata e uniforme, alveolatura regolare. Nessun segno di cottura insufficiente."
SOLO_ABBONATI = "L'analisi delle foto è per gli abbonati."


def _jpeg():
    """Una foto JPEG vera (in memoria), come quella che arriva dalla fotocamera del telefono."""
    buf = io.BytesIO()
    Image.new("RGB", (320, 240), (190, 130, 60)).save(buf, "JPEG", quality=85)
    return buf.getvalue()


def _file(nome="scatto.jpg", tipo="image/jpeg", dati=None):
    return {"name": nome, "mimeType": tipo, "buffer": _jpeg() if dati is None else dati}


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
        # /v1/vision VERO sul Postgres di prova: piano dell'utente, limite giornaliero e rimborso
        mp.setattr(API, "_get_conn", nuova)
        mp.setattr(API, "_release_conn", chiudi)
        mp.setattr(GW, "avvisa_titolare", lambda codice, dettaglio="": "RIF-PROVA")
        c = nuova()
        cur = c.cursor()
        cur.execute("CREATE TABLE IF NOT EXISTS locale_limiti (chiave TEXT NOT NULL, finestra TIMESTAMPTZ NOT NULL, "
                    "conteggio INTEGER NOT NULL CHECK (conteggio >= 0), PRIMARY KEY (chiave, finestra))")
        c.commit()
        c.close()
        app.add_url_rule("/v1/vision", "vision_prova", API.vision, methods=["POST"])
        segnaposto["app"] = app.wsgi_app
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield {"base": base, "reg": reg, "tok": tok, "nuova": nuova}
        server.shutdown()


@pytest.fixture
def s(srv):
    azzera(srv["nuova"], srv["reg"])
    c = srv["nuova"]()
    cur = c.cursor()
    cur.execute("DELETE FROM locale_limiti")
    c.commit()
    c.close()
    return srv


@pytest.fixture
def modello(monkeypatch):
    """Il modello dell'Analisi foto, simulato: `copione` = risposte in ordine (testo o eccezione); `viste` = chiamate."""
    stato = {"copione": [ANALISI], "viste": [], "attesa": 0.0}

    def call(model, messages, **k):
        stato["viste"].append({"model": model, "messages": messages})
        if stato["attesa"]:
            time.sleep(stato["attesa"])
        r = stato["copione"][min(len(stato["viste"]), len(stato["copione"])) - 1]
        if isinstance(r, Exception):
            raise r
        return {"content": [{"type": "text", "text": r}], "stop_reason": "end_turn"}, 1.0
    monkeypatch.setattr(GW, "_anthropic_call", call)
    return stato


def _pagina(browser, s, chi=None, piano=None):  # noqa: F811
    ctx, p, errori = _telefono(browser, s)
    if chi:
        ctx.add_init_script("localStorage.setItem('matter_token', %s); localStorage.setItem('matter_piano', %s);"
                            % (json.dumps(s["tok"][chi]), json.dumps(piano or "")))
    visione = []
    p.on("request", lambda r: visione.append(r) if "/v1/vision" in r.url else None)
    scelte = []
    p.on("filechooser", lambda fc: scelte.append(fc))
    p.goto(s["base"] + "/chiedi-nuovo?lang=it")
    return ctx, p, errori, visione, scelte


def _scegli(p, bottone, file):
    with p.expect_file_chooser() as fc:
        p.click(bottone)
    fc.value.set_files(file)
    return fc.value


def _conteggio_foto(s):
    c = s["nuova"]()
    cur = c.cursor()
    cur.execute("SELECT COALESCE(SUM(conteggio), 0) FROM locale_limiti WHERE chiave = %s",
                (API.CHIAVE_LIMITE_FOTO + str(s["tok"]["pro_id"]),))
    n = cur.fetchone()[0]
    c.close()
    return n


# ═════════ abbonato: lo scatto va all'Analisi foto e torna come risposta di Matter ═════════

def test_scatta_apre_la_fotocamera_e_l_analisi_arriva_come_bolla_di_matter(browser, s, modello):  # noqa: F811
    modello["attesa"] = 0.8                                   # per vedere i puntini nella bolla di Matter
    ctx, p, errori, visione, _ = _pagina(browser, s, "pro", "pro")
    _foto(p, "chat-foto-1-barra.png", intera=False)        # con ONESTA_FOTO=<cartella>
    fc = _scegli(p, "#btn-foto", _file())
    assert fc.element.get_attribute("capture") == "environment"
    assert fc.element.get_attribute("accept") == "image/jpeg,image/png,image/webp"
    # in caricamento: foto nella bolla dell'utente, puntini con il passo in corso, invio e foto bloccati
    p.wait_for_selector(".bolla--utente img.bolla-foto")
    assert p.inner_text(".pensa .pensa-txt") == "Analizzo la foto…"
    assert p.is_disabled("#invia") and p.is_disabled("#btn-foto") and p.is_disabled("#btn-galleria")
    _foto(p, "chat-foto-2-in-analisi.png", intera=False)
    p.wait_for_selector(".bolla--matter")
    assert ANALISI in p.inner_text(".bolla--matter")
    _foto(p, "chat-foto-3-analisi.png", intera=False)
    assert p.locator(".pensa").count() == 0 and not p.is_disabled("#invia") and not p.is_disabled("#btn-foto")
    # la richiesta: il contratto dell'Analisi foto esistente (campo «immagine», token dell'account)
    assert len(visione) == 1
    req = visione[0]
    assert req.method == "POST" and "lang=it" in req.url
    assert req.headers.get("x-token") == s["tok"]["pro"]
    assert b'name="immagine"' in (req.post_data_buffer or b"")
    # il modello ha ricevuto la foto (ricostruita) come immagine, una volta sola (Sonnet per il Pro)
    assert [v["model"] for v in modello["viste"]] == [GW._MODEL_SONNET]
    blocco = modello["viste"][0]["messages"][0]["content"][0]
    assert blocco["type"] == "image" and blocco["source"]["media_type"] == "image/jpeg"
    assert _conteggio_foto(s) == 1
    _senza_scroll_orizzontale(p)
    assert errori == []
    ctx.close()


def test_galleria_senza_capture_e_il_testo_scritto_resta_nel_campo(browser, s, modello):  # noqa: F811
    ctx, p, errori, visione, _ = _pagina(browser, s, "pro", "pro")
    p.fill("#domanda", "È cotta bene?")
    fc = _scegli(p, "#btn-galleria", _file("dalla-galleria.png", "image/png",
                                          (lambda b: (Image.new("RGB", (40, 30), (9, 9, 9)).save(b, "PNG"),
                                                      b.getvalue())[1])(io.BytesIO())))
    assert fc.element.get_attribute("capture") is None
    p.wait_for_selector(".bolla--matter")
    # limite dichiarato: /v1/vision non riceve una domanda scritta, il testo resta nel campo e lo si dice
    assert p.input_value("#domanda") == "È cotta bene?"
    assert "il testo che hai scritto resta nel campo" in p.inner_text("#media-msg")
    assert b"cotta bene" not in (visione[0].post_data_buffer or b"")
    # la domanda mandata dopo porta con sé l'analisi (storia della conversazione)
    corpi = []
    p.on("request", lambda r: corpi.append(r.post_data) if r.url.split("?")[0].endswith("/chiedi/stream") else None)
    p.click("#invia")
    p.wait_for_function("document.querySelectorAll('.bolla--matter').length >= 2")
    assert p.is_hidden("#media-msg")                          # l'avviso sul testo se ne va quando il testo parte
    storia = json.loads(corpi[0])["history"]
    assert storia == [{"q": "[Foto mandata all'Analisi foto]", "r": ANALISI}]
    assert errori == []
    ctx.close()


def test_bottoni_raggiungibili_da_tastiera_con_etichette_e_tocco_di_44px(browser, s, modello):  # noqa: F811
    ctx, p, errori, visione, _ = _pagina(browser, s, "pro", "pro")
    for sel, etichetta, nome in (("#btn-foto", "Scatta", "Scatta una foto da analizzare"),
                                 ("#btn-galleria", "Galleria", "Scegli dalla galleria una foto da analizzare")):
        b = p.locator(sel)
        assert b.inner_text().strip() == etichetta and b.get_attribute("aria-label") == nome
        box = b.bounding_box()
        assert box["width"] >= 44 and box["height"] >= 44, (sel, box)
    # da tastiera: Tab fino al bottone, Invio apre la scelta della foto
    p.focus("#domanda")
    p.keyboard.press("Shift+Tab")
    assert p.evaluate("document.activeElement.id") == "btn-galleria"
    p.keyboard.press("Shift+Tab")
    assert p.evaluate("document.activeElement.id") == "btn-foto"
    p.keyboard.press("Tab")
    assert p.evaluate("document.activeElement.id") == "btn-galleria"
    with p.expect_file_chooser() as fc:
        p.keyboard.press("Enter")
    fc.value.set_files(_file())
    p.wait_for_selector(".bolla--matter")
    # le etichette in inglese e spagnolo
    for lang, scatta, galleria in (("en", "Take photo", "Gallery"), ("es", "Hacer foto", "Galería")):
        p.goto(s["base"] + "/chiedi-nuovo?lang=" + lang)
        assert p.inner_text("#btn-foto").strip() == scatta and p.inner_text("#btn-galleria").strip() == galleria
        assert scatta in p.get_attribute("#btn-foto", "aria-label")
        assert galleria.lower() in p.get_attribute("#btn-galleria", "aria-label").lower()
    assert errori == []
    ctx.close()


# ═════════ non abbonato: messaggio chiaro, nessuna richiesta a vuoto ═════════

@pytest.mark.parametrize("chi, piano", [(None, None), ("free", "free")], ids=["senza_accesso", "piano_gratuito"])
def test_non_abbonato_legge_il_messaggio_e_niente_parte(browser, s, modello, chi, piano):  # noqa: F811
    ctx, p, errori, visione, scelte = _pagina(browser, s, chi, piano)
    for sel in ("#btn-foto", "#btn-galleria"):
        p.click(sel)
        p.wait_for_selector("#media-msg:not([hidden])")
        assert SOLO_ABBONATI in p.inner_text("#media-msg")
    p.wait_for_timeout(300)
    assert scelte == [] and visione == [] and modello["viste"] == []
    assert p.locator(".bolla").count() == 0
    # senza accesso: «Sei abbonato? Accedi» apre il foglio di accesso già esistente
    if chi is None:
        p.click("#media-msg a")
        p.wait_for_selector(".ms-scrim:not([hidden]) .ms-email")
    else:
        assert p.locator("#media-msg a").count() == 0
    assert errori == []
    ctx.close()


def test_messaggio_per_non_abbonati_in_inglese_e_spagnolo(browser, s, modello):  # noqa: F811
    ctx, p, errori, visione, _ = _pagina(browser, s, "free", "free")
    for lang, atteso in (("en", "Photo analysis is for subscribers."), ("es", "El análisis de fotos es para suscriptores.")):
        p.goto(s["base"] + "/chiedi-nuovo?lang=" + lang)
        p.click("#btn-foto")
        p.wait_for_selector("#media-msg:not([hidden])")
        assert atteso in p.inner_text("#media-msg")
    assert visione == [] and errori == []
    ctx.close()


# ═════════ stati: errore dell'utente, limite, servizio giù, sessione scaduta, HEIC ═════════

def test_errore_dell_utente_messaggio_del_server_com_e(browser, s, modello):  # noqa: F811
    ctx, p, errori, visione, _ = _pagina(browser, s, "pro", "pro")
    _scegli(p, "#btn-foto", _file("non-foto.jpg", "image/jpeg", b"questo non e' un'immagine " * 20))
    p.wait_for_selector(".bolla--errore")
    import preparazione_foto as PF
    testo = p.inner_text(".bolla--errore")
    assert PF.MESSAGGI["non_immagine"]["it"] in testo
    assert p.locator(".bolla--errore-retry").count() == 0        # rimandare la stessa foto non serve
    assert modello["viste"] == [] and _conteggio_foto(s) == 0
    assert errori == []
    ctx.close()


def test_limite_raggiunto_dice_fra_quanto_e_quante_ne_tornano(browser, s, modello):  # noqa: F811
    c = s["nuova"]()
    cur = c.cursor()
    cur.execute("INSERT INTO locale_limiti (chiave, finestra, conteggio) VALUES "
                "(%s, to_timestamp(floor(extract(epoch FROM now()) / 86400) * 86400), 30)",
                (API.CHIAVE_LIMITE_FOTO + str(s["tok"]["pro_id"]),))
    c.commit()
    c.close()
    ctx, p, errori, visione, _ = _pagina(browser, s, "pro", "pro")
    _scegli(p, "#btn-foto", _file())
    p.wait_for_selector(".bolla--errore")
    testo = p.inner_text(".bolla--errore")
    assert "Hai usato le 30 analisi foto di oggi: il conteggio si azzera fra circa" in testo
    assert "Poi ne avrai di nuovo 30." in testo
    assert modello["viste"] == [] and _conteggio_foto(s) == 30
    assert errori == []
    ctx.close()


def test_servizio_giu_503_riprova_e_foto_rimborsata(browser, s, modello):  # noqa: F811
    modello["copione"] = [ValueError("Anthropic API 529: finto"), ValueError("Anthropic API 529: finto"), ANALISI]
    ctx, p, errori, visione, _ = _pagina(browser, s, "pro", "pro")
    _scegli(p, "#btn-foto", _file())
    p.wait_for_selector(".bolla--errore")
    testo = p.inner_text(".bolla--errore")
    assert "Riprova tra poco" in testo and "Questa foto non è stata conteggiata" in testo and "RIF-PROVA" in testo
    assert _conteggio_foto(s) == 0                           # rimborsata dal server
    # «Riprova» rimanda la STESSA foto, senza una seconda bolla dell'utente
    p.click(".bolla--errore-retry")
    p.wait_for_selector(".bolla--matter")
    assert ANALISI in p.inner_text(".bolla--matter")
    assert p.locator(".bolla--utente").count() == 1 and p.locator(".bolla--errore").count() == 0
    assert len(visione) == 2 and _conteggio_foto(s) == 1
    assert errori == []
    ctx.close()


def test_sessione_scaduta_apre_l_accesso_senza_rimandare_da_sola(browser, s, modello):  # noqa: F811
    ctx, p, errori, visione, _ = _pagina(browser, s)
    ctx.add_init_script("localStorage.setItem('matter_token', %s); localStorage.setItem('matter_piano', 'pro');"
                        % json.dumps(s["tok"]["scaduto"]))
    p.goto(s["base"] + "/chiedi-nuovo?lang=it")
    _scegli(p, "#btn-foto", _file())
    p.wait_for_selector(".bolla--errore")
    assert "La sessione è scaduta" in p.inner_text(".bolla--errore")
    p.wait_for_selector(".ms-scrim:not([hidden]) .ms-email")
    p.wait_for_timeout(300)
    assert len(visione) == 1 and modello["viste"] == []
    assert errori == []
    ctx.close()


def test_heic_fermato_prima_dell_invio_col_messaggio_chiaro(browser, s, modello):  # noqa: F811
    ctx, p, errori, visione, _ = _pagina(browser, s, "pro", "pro")
    _scegli(p, "#btn-galleria", _file("IMG_0001.HEIC", "image/heic", b"\x00\x00\x00\x18ftypheic" + b"\x00" * 64))
    p.wait_for_selector("#media-msg:not([hidden])")
    assert "Questa foto è in HEIC" in p.inner_text("#media-msg")
    p.wait_for_timeout(300)
    assert visione == [] and p.locator(".bolla").count() == 0
    assert errori == []
    ctx.close()


# ═════════ testo, voce e invio restano come prima ═════════

def test_testo_e_invio_funzionano_come_prima(browser, s, modello):  # noqa: F811
    ctx, p, errori, visione, _ = _pagina(browser, s, "pro", "pro")
    assert p.is_visible("#btn-mic") and p.is_visible("#invia") and p.is_visible("#domanda")
    # la riga delle foto non stringe il campo: la riga del campo è la stessa di prima
    assert p.locator("#form #btn-foto").count() == 0
    assert p.locator("#domanda").bounding_box()["width"] >= 200
    p.fill("#domanda", "Perché la ganache si separa?")
    p.press("#domanda", "Enter")
    p.wait_for_function("document.querySelector('.bolla--matter') && "
                        "document.querySelector('.bolla--matter').innerText.indexOf('Risposta simulata.') >= 0")
    assert visione == []
    _senza_scroll_orizzontale(p)
    assert errori == []
    ctx.close()


# ═════════ giro di correzione 02/01: rete appesa, molte foto, piano dopo il 403 ═════════

TEMPO_SCADUTO = ("L'analisi della foto non è arrivata: la connessione sembra interrotta. Controlla la rete e tocca "
                 "«Riprova».")


def test_rete_appesa_dopo_150_secondi_la_chat_torna_libera_e_riprova_rimanda_la_foto(browser, s, modello):  # noqa: F811
    """P2-1: /v1/vision non risponde e non dà errore (Wi-Fi senza internet). Orologio finto di Playwright: a 149 s
    ancora in attesa, a 150 s la richiesta si interrompe, puntini via, campo e invio liberi, messaggio chiaro con
    «Riprova». «Riprova» rimanda la stessa foto (il server vero risponde), nessuna seconda bolla dell'utente, una sola
    foto conteggiata (la prima non è mai arrivata al server)."""
    ctx, p, errori, visione, _ = _pagina(browser, s, "pro", "pro")
    p.clock.install()
    p.reload()
    appese = []

    def instrada(route):
        if not appese:
            appese.append(route)                              # la prima: mai una risposta, mai un errore
        else:
            route.continue_()
    p.route("**/v1/vision*", instrada)
    _scegli(p, "#btn-foto", _file())
    p.wait_for_selector(".pensa")
    p.clock.run_for(149_000)
    assert p.locator(".pensa").count() == 1 and p.is_disabled("#domanda") and p.is_disabled("#invia")
    p.clock.run_for(2_000)
    p.wait_for_selector(".bolla--errore")
    assert TEMPO_SCADUTO in p.inner_text(".bolla--errore")
    assert p.locator(".pensa").count() == 0
    assert not p.is_disabled("#domanda") and not p.is_disabled("#invia") and not p.is_disabled("#btn-foto")
    p.click(".bolla--errore-retry")
    p.wait_for_selector(".bolla--matter")
    assert ANALISI in p.inner_text(".bolla--matter")
    assert p.locator(".bolla--utente").count() == 1 and p.locator(".bolla--errore").count() == 0
    assert len(visione) == 2 and len(modello["viste"]) == 1 and _conteggio_foto(s) == 1
    assert errori == []
    ctx.close()


def _jpeg_grande(lato=(3000, 2000), colore=(150, 90, 40)):
    buf = io.BytesIO()
    Image.new("RGB", lato, colore).save(buf, "JPEG", quality=80)
    return buf.getvalue()


def test_molte_foto_miniature_ridotte_e_nessun_url_resta_vivo(browser, s, modello):  # noqa: F811
    """P2-2: otto foto 3000×2000 di fila. Ogni URL.createObjectURL ha il suo revokeObjectURL; ogni bolla mostra una
    miniatura JPEG (data:) con il lato lungo di 440 px, non la foto intera decodificata."""
    ctx, p, errori, visione, _ = _pagina(browser, s)
    ctx.add_init_script("""
      localStorage.setItem('matter_token', %s); localStorage.setItem('matter_piano', 'pro');
      window.__url = {creati: 0, revocati: 0, vivi: new Set()};
      const c = URL.createObjectURL.bind(URL), r = URL.revokeObjectURL.bind(URL);
      URL.createObjectURL = function(o){ const u = c(o); window.__url.creati++; window.__url.vivi.add(u); return u; };
      URL.revokeObjectURL = function(u){ window.__url.revocati++; window.__url.vivi.delete(u); return r(u); };
    """ % json.dumps(s["tok"]["pro"]))
    p.goto(s["base"] + "/chiedi-nuovo?lang=it")
    dati = _jpeg_grande()
    for i in range(8):
        _scegli(p, "#btn-foto" if i % 2 == 0 else "#btn-galleria", _file("scatto-%d.jpg" % i, "image/jpeg", dati))
        p.wait_for_function("document.querySelectorAll('.bolla--matter').length >= %d" % (i + 1))
    p.wait_for_function("document.querySelectorAll('.bolla--utente img.bolla-foto:not([hidden])').length === 8")
    u = p.evaluate("({creati: window.__url.creati, revocati: window.__url.revocati, vivi: window.__url.vivi.size})")
    assert u == {"creati": 8, "revocati": 8, "vivi": 0}
    foto = p.evaluate("""Array.from(document.querySelectorAll('.bolla--utente img.bolla-foto')).map(function(i){
      return {src: i.src.slice(0, 23), w: i.naturalWidth, h: i.naturalHeight, vis: i.getBoundingClientRect().height > 0};
    })""")
    assert foto == [{"src": "data:image/jpeg;base64,", "w": 440, "h": 293, "vis": True}] * 8
    assert len(visione) == 8 and _conteggio_foto(s) == 8
    _senza_scroll_orizzontale(p)
    assert errori == []
    ctx.close()


def test_403_del_server_aggiorna_il_piano_e_i_bottoni_mostrano_il_messaggio(browser, s, modello):  # noqa: F811
    """P2-4: «pro» rimasto in memoria ma l'account è gratuito. Il primo scatto riceve 403; da lì il piano salvato è
    «free» e il tocco su «Scatta» o «Galleria» mostra subito il messaggio, senza aprire la fotocamera."""
    ctx, p, errori, visione, scelte = _pagina(browser, s, "free", "pro")
    _scegli(p, "#btn-foto", _file())
    p.wait_for_selector(".bolla--errore")
    assert SOLO_ABBONATI in p.inner_text(".bolla--errore")
    assert p.evaluate("localStorage.getItem('matter_piano')") == "free"
    n = len(scelte)
    for sel in ("#btn-foto", "#btn-galleria"):
        p.click(sel)
        p.wait_for_selector("#media-msg:not([hidden])")
        assert SOLO_ABBONATI in p.inner_text("#media-msg")
    p.wait_for_timeout(300)
    assert len(scelte) == n and len(visione) == 1 and modello["viste"] == []
    assert errori == []
    ctx.close()
