"""HACCP T2: schermata «Oggi» (/haccp/oggi) nel browser vero, telefono 412×915 (TEST-4).

Pagina e API vere servite da Flask (werkzeug in un thread), Postgres usa e getta (ambiente di
tests/test_haccp_t2_registri.py). Niente rete esterna. Prove: criterio A1 (una temperatura in AL
MASSIMO 3 tocchi dal punto, contati), esito automatico, fuori limite → non conformità guidata e
chiusa; IT/EN/ES; niente scorrimento orizzontale; ogni elemento toccabile ≥ 44 px; consulente senza
moduli; soglia senza fonte dichiarata in pagina; PDF scaricato con l'impronta del registro.
Senza Playwright/Chromium o PostgreSQL i test si saltano.
"""
import json
import threading

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from haccp_t2_ambiente import pg_haccp, sql  # noqa: E402,F401
from test_haccp_t2_registri import (CALDO, FREEZER, FRIGO, MERCI, SESS, amb, base)  # noqa: E402,F401
from app import app as APP  # noqa: E402

TEL = {"viewport": {"width": 412, "height": 915}, "is_mobile": True, "has_touch": True}
TITOLI = {"it": "Oggi", "en": "Today", "es": "Hoy"}
ESITO_ENTRO = {"it": "entro il limite del piano", "en": "within the plan limit", "es": "dentro del límite del plan"}


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:
            pytest.skip("Chromium non disponibile: %s" % e)
        yield b
        b.close()


@pytest.fixture
def srv(amb):  # noqa: F811
    from werkzeug.serving import make_server
    server = make_server("127.0.0.1", 0, APP.wsgi_app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield "http://127.0.0.1:%d" % server.server_port, amb
    server.shutdown()


def _telefono(browser, base_url, lingua="it", token=None):
    ctx = browser.new_context(**TEL, accept_downloads=True)
    init = "localStorage.setItem('matter_lang', %s);" % json.dumps(lingua)
    if token:
        init += "localStorage.setItem('matter_token', %s);" % json.dumps(token)
    ctx.add_init_script(init)
    p = ctx.new_page()
    p.set_default_timeout(30000)
    reg = {"errori": [], "url": [], "post": []}
    p.on("pageerror", lambda e: reg["errori"].append(str(e)))
    p.on("request", lambda r: (reg["url"].append(r.url), r.method == "POST" and reg["post"].append(r.url)))
    p.route("**/*", lambda route: route.continue_() if route.request.url.startswith(base_url) else route.abort())
    return ctx, p, reg


def _controlli_telefono(p):
    assert p.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1")
    piccoli = p.evaluate("""() => Array.from(document.querySelectorAll('a, button, select, input, textarea'))
        .filter(e => e.offsetParent !== null && e.type !== 'radio')
        .map(e => { const r = e.getBoundingClientRect(); return {t: e.textContent || e.id, h: r.height, w: r.width}; })
        .filter(x => x.h < 44 || x.w < 44)""")
    assert piccoli == [], piccoli


@pytest.mark.parametrize("lingua", ["it", "en", "es"])
def test_a1_temperatura_in_tre_tocchi_al_massimo(browser, srv, lingua):
    url, nuova = srv
    ctx, p, reg = _telefono(browser, url, lingua, SESS[3])
    p.goto(url + "/haccp/oggi")
    p.wait_for_selector("#ho-p-%d" % FRIGO)
    assert p.text_content("h1").strip() == TITOLI[lingua]
    _controlli_telefono(p)
    tocchi = 0
    p.tap("#ho-v-%d" % FRIGO); tocchi += 1                    # 1: il campo del punto (tastiera numerica)
    assert p.evaluate("document.activeElement.id") == "ho-v-%d" % FRIGO
    assert p.get_attribute("#ho-v-%d" % FRIGO, "inputmode") == "decimal"
    p.keyboard.type("3,5")                                     # scrivere il valore non è un tocco dell'interfaccia
    p.tap("#ho-reg-%d" % FRIGO); tocchi += 1                  # 2: Registra
    p.wait_for_function("document.querySelector('#ho-msg') && !document.querySelector('#ho-msg').hidden "
                        "&& document.querySelector('#ho-msg').textContent.length > 0")
    assert tocchi <= 3
    assert ESITO_ENTRO[lingua] in p.text_content("#ho-msg")
    assert sql(nuova, "SELECT valore::text, esito, membro_id FROM haccp_registrazione") == [("3.5", "entro_limite", 3)]
    assert len(reg["post"]) == 1                                # un solo invio
    p.wait_for_selector("#ho-p-%d .ho-reg" % FRIGO)
    _controlli_telefono(p)
    assert reg["errori"] == [] and all(u.startswith(url) for u in reg["url"])
    ctx.close()


def test_a1_freezer_negativo_in_tre_tocchi_e_fuori_limite_guidato(browser, srv):
    url, nuova = srv
    ctx, p, reg = _telefono(browser, url, "it", SESS[3])
    p.goto(url + "/haccp/oggi")
    p.wait_for_selector("#ho-v-%d" % FREEZER)
    assert p.input_value("#ho-v-%d" % FREEZER) == "-"          # il segno meno è già scritto, visibile
    p.tap("#ho-v-%d" % FREEZER)                                # 1
    p.keyboard.press("End")
    p.keyboard.type("12")
    p.tap("#ho-reg-%d" % FREEZER)                              # 2
    p.wait_for_selector("[id^=ho-nc-chiudi-]")                 # fuori limite: la non conformità si apre guidata
    assert "fuori limite" in p.text_content("#ho-msg")
    assert sql(nuova, "SELECT valore::text, esito FROM haccp_registrazione") == [("-12.0", "fuori_limite")]
    nc = sql(nuova, "SELECT id FROM haccp_nc")[0][0]
    _controlli_telefono(p)
    p.fill("#ho-nc-azione-%d" % nc, "Spostato tutto nel freezer 2, chiamato il tecnico")
    p.select_option("#ho-nc-decisione-%d" % nc, "bloccato")
    p.fill("#ho-nc-quantita-%d" % nc, "4 kg")
    p.tap("#ho-nc-chiudi-%d" % nc)
    p.wait_for_function("document.querySelector('#ho-msg').textContent.indexOf('chiusa') >= 0")
    assert sql(nuova, "SELECT decisione_prodotto, quantita, membro_id FROM haccp_nc_chiusura") == [("bloccato", "4 kg", 3)]
    p.wait_for_selector("#ho-nc-%d" % nc, state="detached")
    assert p.query_selector("#ho-nc-elenco") is None
    assert reg["errori"] == []
    ctx.close()


def test_soglia_senza_fonte_lo_dice_e_numero_sbagliato_non_parte(browser, srv):
    url, nuova = srv
    ctx, p, reg = _telefono(browser, url, "it", SESS[3])
    p.goto(url + "/haccp/oggi")
    p.wait_for_selector("#ho-senza-fonte-%d" % MERCI)
    assert "da stabilire dall'OSA, con convalida" in p.text_content("#ho-senza-fonte-%d" % MERCI)
    assert "CF-03" in p.text_content("#ho-p-%d" % FRIGO) and "DPR 26.3.1980" in p.text_content("#ho-p-%d" % FRIGO)
    assert "Scelta dell'OSA" in p.text_content("#ho-p-%d" % CALDO)
    p.fill("#ho-v-%d" % FRIGO, "3,55")
    p.tap("#ho-reg-%d" % FRIGO)
    p.wait_for_selector("#ho-msg.err")
    assert reg["post"] == [] and sql(nuova, "SELECT count(*) FROM haccp_registrazione")[0][0] == 0
    ctx.close()


def test_consulente_vede_ma_non_ha_moduli(browser, srv):
    url, _nuova = srv
    ctx, p, reg = _telefono(browser, url, "it", SESS[5])
    p.goto(url + "/haccp/oggi")
    p.wait_for_selector("#ho-p-%d" % FRIGO)
    assert p.query_selector("#ho-v-%d" % FRIGO) is None and p.query_selector("#ho-reg-%d" % FRIGO) is None
    assert p.query_selector("#ho-config") is None and p.query_selector("#ho-controfirma-si") is None
    assert "sola lettura" in p.text_content("#ho-vista")
    assert p.query_selector("#ho-pdf") is not None
    _controlli_telefono(p)
    ctx.close()


def test_titolare_configura_un_punto_con_voce_della_libreria(browser, srv):
    url, nuova = srv
    ctx, p, reg = _telefono(browser, url, "it", SESS[1])
    p.goto(url + "/haccp/oggi")
    p.wait_for_selector("#ho-cfg-s-CF-03")
    _controlli_telefono(p)
    # P1 #876: CF-09 (obbligo del produttore) e CF-04 (obbligato non indicato) sono riferimenti, non «LEGGE»
    assert p.query_selector("#ho-cfg-s-CF-09") is None and p.query_selector("#ho-cfg-s-rif-CF-09") is not None
    assert "Riferimento da adottare come scelta dell'OSA" in p.text_content("label[for]:has(#ho-cfg-s-rif-CF-09), "
                                                                           "#ho-config")
    p.fill("#ho-cfg-nome", "Frigo creme")
    p.check("#ho-cfg-s-CF-03")
    p.tap("#ho-cfg-salva")
    p.wait_for_function("document.querySelector('#ho-msg').textContent === 'Fatto.'")
    assert sql(nuova, "SELECT nome, libreria_voce, soglia_max::text, soglia_da, misura FROM haccp_punto WHERE id = 9") == \
        [("Frigo creme", "CF-03", "4.0", 1, "prodotto")]
    p.wait_for_selector("#ho-p-9")            # la pagina si è ridisegnata dopo il salvataggio (niente corsa col modulo)
    p.wait_for_selector("#ho-cfg-s-rif-CF-04")
    p.fill("#ho-cfg-nome", "Frigo arrosti")
    p.check("#ho-cfg-s-rif-CF-04")
    p.fill("#ho-cfg-mot", "arrosti freddi, riferimento del piano")
    p.evaluate("document.querySelector('#ho-msg').textContent = ''")
    p.tap("#ho-cfg-salva")
    p.wait_for_function("document.querySelector('#ho-msg').textContent === 'Fatto.'")
    assert sql(nuova, "SELECT soglia_origine, libreria_voce, soglia_max::text FROM haccp_punto WHERE id = 10") == \
        [("riferimento_osa", "CF-04", "10.0")]
    assert reg["errori"] == []
    ctx.close()


def test_a1_dalla_home_con_due_locali_in_tre_tocchi(browser, srv):
    """A1 misurato dalla home /haccp/oggi (nessun locale ricordato, l'operatore è in due locali):
    1 «Apri» il locale, 2 il campo, 3 Registra. La schermata chiede la temperatura del PRODOTTO."""
    url, nuova = srv
    sql(nuova, "INSERT INTO locale_membro (locale_id, user_id, ruolo) VALUES (2, 3, 'operatore')")
    ctx, p, reg = _telefono(browser, url, "it", SESS[3])
    p.goto(url + "/haccp/oggi")
    p.wait_for_selector("#ho-apri-1")
    _controlli_telefono(p)
    tocchi = 0
    p.tap("#ho-apri-1"); tocchi += 1                          # 1: il locale
    p.wait_for_selector("#ho-v-%d" % FRIGO)
    assert "PRODOTTO" in p.text_content("#ho-misura-%d" % FRIGO) and "non il display" in p.text_content("#ho-misura-%d" % FRIGO)
    assert "PRODOTTO" in p.get_attribute("#ho-v-%d" % FRIGO, "placeholder")
    assert "vale per: «" in p.text_content("#ho-fonte-%d" % FRIGO)
    p.tap("#ho-v-%d" % FRIGO); tocchi += 1                    # 2: il campo
    p.keyboard.type("3,5")
    p.tap("#ho-reg-%d" % FRIGO); tocchi += 1                  # 3: Registra
    p.wait_for_function("document.querySelector('#ho-msg') && !document.querySelector('#ho-msg').hidden "
                        "&& document.querySelector('#ho-msg').textContent.length > 0")
    assert tocchi <= 3 and "entro il limite del piano" in p.text_content("#ho-msg")
    assert sql(nuova, "SELECT valore::text, misura FROM haccp_registrazione") == [("3.5", "prodotto")]
    _controlli_telefono(p)
    assert reg["errori"] == []
    ctx.close()


def test_verificatore_verifica_la_chiusura_di_una_nc(browser, srv):
    url, nuova = srv
    from test_haccp_t2_registri import _post, reg as registra
    nc = registra(3, FRIGO, valore=9.0).get_json()["nc"]["id"]
    _post("/v1/locali/1/haccp/nc/%d/chiudi" % nc, 3, {"azione_correttiva": "spostato", "decisione_prodotto": "nessun_prodotto"})
    ctx, p, reg = _telefono(browser, url, "it", SESS[4])
    p.goto(url + "/haccp/oggi")
    p.wait_for_selector("#ho-ver-%d" % nc)
    _controlli_telefono(p)
    p.fill("#ho-ver-nota-%d" % nc, "controllato il frigo 2")
    p.tap("#ho-ver-%d" % nc)
    p.wait_for_function("document.querySelector('#ho-msg').textContent.indexOf('verificata') >= 0")
    assert sql(nuova, "SELECT membro_id, nota FROM haccp_nc_verifica") == [(4, "controllato il frigo 2")]
    assert reg["errori"] == []
    ctx.close()


def test_locale_chiuso_l_ex_titolare_scarica_il_pdf(browser, srv):
    url, nuova = srv
    from test_haccp_t2_registri import _post, reg as registra
    registra(3, FRIGO, valore=3.0)
    assert _post("/v1/locali/1/chiudi", 1, {"conferma_nome": "Forno A"}).status_code == 200
    ctx, p, reg = _telefono(browser, url, "it", SESS[1])
    p.goto(url + "/haccp/oggi")
    p.wait_for_selector("#ho-chiusi #ho-pdf-c1")
    _controlli_telefono(p)
    assert "5 anni" in p.text_content("#ho-chiusi")
    with p.expect_download() as dl:
        p.tap("#ho-pdf-c1")
    assert open(dl.value.path(), "rb").read()[:5] == b"%PDF-"
    assert reg["errori"] == [] and reg["post"] == []
    ctx.close()


def test_verificatore_controfirma_e_scarica_il_pdf(browser, srv):
    url, nuova = srv
    from test_haccp_t2_registri import reg as registra
    registra(3, FRIGO, valore=3.0)
    ctx, p, reg = _telefono(browser, url, "it", SESS[4])
    p.goto(url + "/haccp/oggi")
    p.wait_for_selector("#ho-controfirma-si")
    _controlli_telefono(p)
    p.tap("#ho-controfirma-si")
    p.wait_for_function("document.querySelector('#ho-controfirma').textContent.indexOf('Controfirmato da') >= 0")
    assert sql(nuova, "SELECT n_registrazioni, membro_id FROM haccp_controfirma") == [(1, 4)]
    with p.expect_download() as dl:
        p.tap("#ho-pdf")
    dati = open(dl.value.path(), "rb").read()
    imp = sql(nuova, "SELECT impronta FROM haccp_controfirma")[0][0]
    assert dati[:5] == b"%PDF-" and imp.encode() in dati
    assert reg["errori"] == []
    ctx.close()


# ── secondo giro #876, P1: scheda di configurazione, ogni riferimento con le sue condizioni ──
CONDIZIONI = {
    "it": ("vigenza da confermare", "si misura: «prodotto durante il trasporto»", "obbligato: chi trasporta la merce",
           "fonte: «DPR 26.3.1980 n. 327", "che Matter non chiama obbligo di legge"),
    "en": ("in force: to be confirmed", "measured on: «prodotto durante il trasporto»",
           "who is bound: whoever transports the goods", "source: «DPR 26.3.1980 n. 327",
           "which Matter does not call a legal requirement"),
    "es": ("vigencia por confirmar", "se mide: «prodotto durante il trasporto»",
           "obligado: quien transporta la mercancía", "fuente: «DPR 26.3.1980 n. 327",
           "que Matter no llama obligación legal"),
}


@pytest.mark.parametrize("lingua", ["it", "en", "es"])
def test_configurazione_riferimenti_con_vigenza_alimento_misura_obbligato_e_fonte(browser, srv, lingua):
    import re
    url, _nuova = srv
    ctx, p, reg = _telefono(browser, url, lingua, SESS[1])
    p.goto(url + "/haccp/oggi")
    p.wait_for_selector("#ho-cfg-tipo")
    p.select_option("#ho-cfg-tipo", "ricevimento_merci")
    p.wait_for_selector("#ho-cfg-riferimenti")
    righe = [t.strip() for t in p.eval_on_selector_all("#ho-cfg-riferimenti p", "ns => ns.map(n => n.textContent)")][1:]
    rm = {r[2:7]: r for r in righe if r[2:4] == "RM"}
    assert sorted(rm) == ["RM-01", "RM-02", "RM-03", "RM-04", "RM-05", "RM-06", "RM-07"], righe
    for vid in ("RM-01", "RM-02", "RM-03", "RM-04", "RM-05"):
        for pezzo in CONDIZIONI[lingua]:
            assert pezzo in rm[vid], (vid, pezzo, rm[vid])
    assert "«latte pastorizzato in confezione»" in rm["RM-01"]
    testo = p.text_content("#ho-config")
    assert "LEGGE" not in testo and "; LEGGE)" not in testo
    # banco caldo: MC-01 (DPR, vigenza da confermare) mai come obbligo; MC-02 linea guida delle mense
    p.select_option("#ho-cfg-tipo", "banco_caldo")
    p.wait_for_function("document.querySelector('#ho-cfg-riferimenti') && "
                        "document.querySelector('#ho-cfg-riferimenti').textContent.indexOf('MC-01') >= 0")
    mc = p.text_content("#ho-cfg-riferimenti")
    assert CONDIZIONI[lingua][0] in mc and CONDIZIONI[lingua][4] in mc and "LEGGE" not in mc
    # nessun codice della libreria in pagina senza le sue condizioni (vigenza e fonte nella stessa riga)
    for riga in p.eval_on_selector_all("#ho-config p, #ho-config label", "ns => ns.map(n => n.textContent)"):
        if re.search(r"\b(CF|RM|MC|AB|OF)-\d{2} «", riga):
            assert re.search({"it": r"vigenza (verificata|da confermare|non applicabile)",
                              "en": r"in force: (verified|to be confirmed|not applicable)",
                              "es": r"vigencia (verificada|por confirmar|no aplicable)"}[lingua], riga), riga
            assert CONDIZIONI[lingua][3].split(":")[0] + ": «" in riga, riga
    # la scheda del punto (frigo CF-03) dice la stessa cosa nella stessa lingua
    assert CONDIZIONI[lingua][4] in p.text_content("#ho-fonte-%d" % FRIGO)
    assert CONDIZIONI[lingua][0] in p.text_content("#ho-fonte-%d" % FRIGO)
    _controlli_telefono(p)
    assert reg["errori"] == []
    ctx.close()


def test_chi_ha_chiuso_vede_che_verifica_un_altro_anche_dopo_cambio_di_ruolo(browser, srv):
    """Secondo giro #876, P2: in pagina «Hai chiuso tu…» si decide sulla PERSONA, non sulla riga di
    appartenenza (cambio di ruolo = riga nuova): niente pulsante di verifica per chi ha chiuso."""
    from test_haccp_t2_registri import _post, reg
    url, nuova = srv
    nc = reg(3, FRIGO, valore=9.0).get_json()["nc"]["id"]
    assert _post("/v1/locali/1/haccp/nc/%d/chiudi" % nc, 3, {"azione_correttiva": "spostato", "decisione_prodotto": "smaltito",
                                                             "quantita": "1 kg"}).status_code == 200
    mid = sql(nuova, "SELECT id FROM locale_membro WHERE locale_id = 1 AND user_id = 3 AND stato = 'attivo'")[0][0]
    assert _post("/v1/locali/1/membri/%d/ruolo" % mid, 1, {"ruolo": "verificatore"}).status_code == 200
    for sess, propria in ((SESS[3], True), (SESS[4], False)):
        ctx, p, reg_ = _telefono(browser, url, "it", sess)
        p.goto(url + "/haccp/oggi")
        p.wait_for_selector("#ho-nc-verifica")
        assert ("Hai chiuso tu questa non conformità" in p.text_content("#ho-nc-verifica")) is propria
        assert (p.query_selector("#ho-ver-%d" % nc) is None) is propria
        assert reg_["errori"] == []
        ctx.close()
