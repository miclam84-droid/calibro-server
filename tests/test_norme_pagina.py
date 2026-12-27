"""Pagina «Norme» (HACCP), rotta GET /norme: sola lettura da file statico, IT/EN/ES.

Controlla: 200 nelle tre lingue; paese predefinito (it -> Italia + UE, es -> Spagna, en -> scelta);
filtri paese, regione, tema; ogni voce mostrata ha un link https alla fonte; badge di obbligo e di
verifica; ordinanze scadute separate e marcate; sintesi nella lingua dell'interfaccia solo dove
il dato c'è; avviso «non consulenza legale» e data della raccolta; parametri sconosciuti mai
ripetuti; nessun accesso al database; rotta solo GET e fuori dal perimetro Cifra (guardia
url_map invariata). Parte nel browser vero (Playwright 412×915) saltata senza Chromium."""
import datetime
import html as html_mod
import re
import threading

import flask
import pytest

from routes import norme as N

OGGI = datetime.date(2026, 12, 27)


@pytest.fixture(autouse=True)
def _oggi_fisso(monkeypatch):
    monkeypatch.setattr(N, "oggi", lambda: OGGI)


def _app():
    import os
    radice = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    app = flask.Flask("norme_prova", root_path=radice, static_folder="static")
    app.register_blueprint(N.bp_norme)
    return app


@pytest.fixture(scope="module")
def client():
    return _app().test_client()


def _html(client, q=""):
    r = client.get("/norme" + q)
    assert r.status_code == 200, q
    return r.get_data(as_text=True)


def _sezioni(html):
    """(id delle voci attive, id delle voci scadute)."""
    i = html.find('<details class="scadute"')
    attive = html if i < 0 else html[:i]
    scadute = "" if i < 0 else html[i:]
    rx = r'<article class="voce[^"]*" id="v-([^"]+)"'
    return re.findall(rx, attive), re.findall(rx, scadute)


def _voce(html, vid):
    m = re.search(r'<article class="voce[^"]*" id="v-%s".*?</article>' % re.escape(vid), html, re.S)
    assert m, vid
    return m.group(0)


def _per_paese(*paesi):
    return {v["id"] for v in N.carica()["voci"] if v["paese"] in paesi}


# ── 200 e lingua ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("lang", ["it", "en", "es"])
def test_rotta_200_nelle_tre_lingue(client, lang):
    r = client.get("/norme?lang=" + lang)
    assert r.status_code == 200
    assert r.headers["Content-Type"] == "text/html; charset=utf-8"
    html = r.get_data(as_text=True)
    testo = html_mod.unescape(html)
    assert '<html lang="%s">' % lang in html
    assert "<title>%s</title>" % N.T["titolo_pagina"][lang] in html
    assert N.T["avviso_t"][lang] in testo and N.T["avviso"][lang] in testo
    assert '/static/i18n-nuovo.js' in html and "window.I18N_DICT" in html


def test_avviso_legale_e_data_della_raccolta(client):
    html = _html(client, "?lang=it")
    assert "Informazione di orientamento, non consulenza legale." in html
    assert "ASL (servizio SIAN)" in html
    assert "Raccolta aggiornata al</span> <time>27/12/2026</time>" in html
    assert html.index('id="avviso"') < html.index('id="lista"')
    assert "<time>2026-12-27</time>" in _html(client, "?lang=en")


def test_senza_lang_vale_italiano(client):
    html = _html(client)
    assert '<html lang="it">' in html
    assert set(_sezioni(html)[0]) <= _per_paese("IT", "UE")


# ── paese predefinito ──────────────────────────────────────────────────────────

def test_predefinito_italiano_italia_piu_ue(client):
    attive, scadute = _sezioni(_html(client, "?lang=it"))
    assert set(attive) | set(scadute) == _per_paese("IT", "UE")
    assert "ue-reg-852-2004" in attive and "it-l-75-2026" in attive


def test_predefinito_spagnolo_spagna(client):
    attive, scadute = _sezioni(_html(client, "?lang=es"))
    assert set(attive) == _per_paese("ES") and scadute == []


def test_inglese_chiede_il_paese(client):
    html = _html(client, "?lang=en")
    assert _sezioni(html) == ([], [])
    assert 'id="scegli-paese"' in html and "Choose a country to see its rules." in html
    assert '<option value="" selected data-i18n="f_scegli">Choose…</option>' in html
    for paese in ("GB", "IE", "US"):
        attive, _ = _sezioni(_html(client, "?lang=en&paese=" + paese))
        assert set(attive) == _per_paese(paese)


# ── filtri ─────────────────────────────────────────────────────────────────────

def test_filtro_tema(client):
    attive, scadute = _sezioni(_html(client, "?lang=it&paese=IT&tema=uova"))
    assert set(attive) == {"it-er-ord-71-2026", "it-cam-guida-ristorazione-scolastica-2012"}
    assert set(scadute) == {"it-com-ostellato-ord-26-2025", "it-com-rimini-2023"}


def test_filtro_regione_aggiunge_le_nazionali(client):
    attive, _ = _sezioni(_html(client, "?lang=it&paese=IT&area=Campania"))
    voci = {v["id"]: v for v in N.carica()["voci"]}
    assert "it-cam-dd-110-2018" in attive and "it-com-napoli-epatite-2026" in attive  # comune campano
    assert "ue-reg-852-2004" in attive and "it-l-75-2026" in attive                    # UE e nazionali
    assert not [i for i in attive if voci[i]["area"] and not voci[i]["area"].startswith("Campania")]
    assert "it-pie-dd-583-2018" not in attive


def test_filtro_solo_nazionali(client):
    attive, _ = _sezioni(_html(client, "?lang=it&paese=IT&area=_nazionali"))
    voci = {v["id"]: v for v in N.carica()["voci"]}
    assert attive and all(voci[i]["area"] is None for i in attive)


def test_filtro_solo_ue(client):
    attive, _ = _sezioni(_html(client, "?lang=it&paese=UE"))
    assert set(attive) == _per_paese("UE")


def test_conteggio_dalla_stessa_fonte(client):
    for q in ("?lang=it", "?lang=es", "?lang=it&paese=IT&tema=uova", "?lang=en&paese=US&area=California"):
        html = _html(client, q)
        n = int(re.search(r'id="conta"[^>]*><b>(\d+)</b>', html).group(1))
        assert n == len(_sezioni(html)[0]), q


def test_parametri_sconosciuti_ignorati_e_mai_ripetuti(client):
    html = _html(client, '?lang="><script>x</script>&paese=<b>&area=Narnia&tema=<i>x')
    assert "<script>x" not in html and "Narnia" not in html and "<b>&" not in html
    assert '<html lang="it">' in html
    assert set(_sezioni(html)[0]) <= _per_paese("IT", "UE")
    # regione di un altro paese: ignorata
    a1, _ = _sezioni(_html(client, "?lang=es&paese=ES&area=Campania"))
    assert set(a1) == _per_paese("ES")


# ── voci: link, badge, sintesi ─────────────────────────────────────────────────

@pytest.mark.parametrize("q", ["?lang=it", "?lang=es", "?lang=en&paese=GB", "?lang=en&paese=IE",
                               "?lang=en&paese=US", "?lang=it&paese=UE"])
def test_ogni_voce_mostrata_ha_link_https_alla_fonte(client, q):
    html = _html(client, q)
    attive, scadute = _sezioni(html)
    assert attive
    voci = {v["id"]: v for v in N.carica()["voci"]}
    for vid in attive + scadute:
        blocco = _voce(html, vid)
        link = re.findall(r'<a class="fonte" href="([^"]+)"', blocco)
        assert len(link) == 1 and link[0].startswith("https://"), vid
        assert link[0] == voci[vid]["url"].replace("&", "&amp;"), vid
        assert 'rel="noopener noreferrer"' in blocco


def test_badge_di_obbligo_e_verifica(client):
    it = _html(client, "?lang=it")
    b = _voce(it, "ue-reg-852-2004")
    assert '<span class="badge b-obbligo o-legge">Legge</span>' in b
    assert '<span class="badge b-stato s-VERIFICATO">Verificato su fonte ufficiale</span>' in b
    b = _voce(it, "it-bas-dgr-1288-2011")
    assert '<span class="badge b-stato s-SOLO_FONTE_SECONDARIA">Solo fonte secondaria</span>' in b
    b = _voce(it, "it-tos-dgr-540-2024")
    assert "Testo letto su copia non ufficiale" in b
    b = _voce(it, "it-er-ord-71-2026")
    assert '<span class="badge b-obbligo o-ordinanza">Ordinanza temporanea (fino al 31/05/2027)</span>' in b
    b = _voce(it, "it-com-napoli-epatite-2026")
    assert "Ordinanza temporanea (scadenza non indicata)" in b and "Solo fonte secondaria" in b
    assert "stato attuale e revoca non verificati" in b          # vigenza mostrata così com'è
    es = _html(client, "?lang=es")
    assert '<span class="badge b-obbligo o-legge">Ley</span>' in _voce(es, "ES-01")
    assert "Verificado en fuente oficial" in _voce(es, "ES-01")
    us = _html(client, "?lang=en&paese=US")
    linee = [v["id"] for v in N.carica()["voci"] if v["paese"] == "US" and v["obbligo"] == "LINEA GUIDA UFFICIALE"]
    assert linee and all("Official guidance</span>" in _voce(us, i) for i in linee)


def test_badge_corrispondono_ai_dati_per_ogni_voce(client):
    for q in ("?lang=it", "?lang=it&paese=ES", "?lang=it&paese=GB", "?lang=it&paese=IE", "?lang=it&paese=US"):
        html = _html(client, q)
        for v in N.carica()["voci"]:
            if "v-" + v["id"] + '"' not in html:
                continue
            blocco = _voce(html, v["id"])
            assert 'data-obbligo="%s" data-stato="%s"' % (v["obbligo"], v["stato_verifica"]) in blocco
            assert N.STATO_NOME[v["stato_verifica"]]["it"] in blocco
            if v["obbligo"] != "ORDINANZA TEMPORANEA":
                assert ">%s</span>" % N.OBBLIGO_NOME[v["obbligo"]]["it"] in blocco


def test_ordinanze_scadute_separate_e_marcate(client):
    html = _html(client, "?lang=it")
    attive, scadute = _sezioni(html)
    assert set(scadute) == {"it-com-ostellato-ord-26-2025", "it-com-rimini-2023"}
    assert not set(scadute) & set(attive)
    assert '<span class="badge b-obbligo o-scaduta">Ordinanza scaduta il 30/09/2025</span>' in _voce(html, "it-com-ostellato-ord-26-2025")
    assert "Ordinanza scaduta il 31/05/2024" in _voce(html, "it-com-rimini-2023")
    assert "Ordinanze scadute</span> (2)" in html
    assert "Order expired on 2025-09-30" in _html(client, "?lang=en&paese=IT")


def test_la_scadenza_segue_la_data_di_oggi(client, monkeypatch):
    monkeypatch.setattr(N, "oggi", lambda: datetime.date(2027, 5, 31))
    attive, _ = _sezioni(_html(client, "?lang=it&tema=uova&paese=IT"))
    assert "it-er-ord-71-2026" in attive                                  # ultimo giorno: ancora valida
    monkeypatch.setattr(N, "oggi", lambda: datetime.date(2027, 6, 1))
    html = _html(client, "?lang=it&tema=uova&paese=IT")
    attive, scadute = _sezioni(html)
    assert "it-er-ord-71-2026" in scadute and "it-er-ord-71-2026" not in attive
    assert "Ordinanza scaduta il 31/05/2027" in _voce(html, "it-er-ord-71-2026")


def test_sintesi_nella_lingua_dell_interfaccia_solo_se_esiste(client):
    voci = {v["id"]: v for v in N.carica()["voci"]}
    es = _voce(_html(client, "?lang=es"), "ES-01")
    assert '<p class="v-sintesi" lang="es">' in es and "Huevo crudo solo si" in es
    assert "Resumen disponible solo en italiano." not in es
    it = _voce(_html(client, "?lang=it&paese=ES"), "ES-01")
    assert '<p class="v-sintesi" lang="it">' in it and "Uovo crudo solo se" in it
    assert "Sintesi in spagnolo" in it                                    # testo locale a richiesta
    gb_id = next(i for i, v in voci.items() if v["paese"] == "GB")
    gb = _voce(_html(client, "?lang=en&paese=GB"), gb_id)
    assert '<p class="v-sintesi" lang="en">' in gb
    ita = _voce(_html(client, "?lang=en&paese=IT"), "ue-reg-852-2004")
    assert '<p class="v-sintesi" lang="it">' in ita and "Summary available in Italian only." in ita
    esgb = _voce(_html(client, "?lang=es&paese=GB"), gb_id)
    assert '<p class="v-sintesi" lang="it">' in esgb and "Resumen en inglés" in esgb


def test_nessun_testo_inglese_o_spagnolo_inventato_per_le_voci_italiane(client):
    """CONT-23: EN ed ES solo dove la colonna è compilata. Le voci IT/UE hanno solo l'italiano."""
    html = _html(client, "?lang=es&paese=IT")
    for v in N.carica()["voci"]:
        if v["paese"] in ("IT", "UE"):
            blocco = _voce(html, v["id"])
            assert 'lang="es"' not in blocco and 'lang="en"' not in blocco, v["id"]


def test_limiti_dichiarati(client):
    assert "Lette solo 3 Comunità autonome su 17" in _html(client, "?lang=it&paese=ES")
    assert "Natasha" in _html(client, "?lang=en&paese=GB")
    assert "becomes law only where" in _html(client, "?lang=en&paese=US")


# ── sola lettura, perimetro ───────────────────────────────────────────────────

def test_nessun_accesso_al_database(client, monkeypatch):
    import db

    def vietato(*a, **k):
        raise AssertionError("la pagina Norme non deve aprire il database")
    monkeypatch.setattr(db, "_get_conn", vietato)
    assert client.get("/norme?lang=it").status_code == 200


def test_solo_get(client):
    assert client.post("/norme").status_code == 405


def test_rotta_nell_app_vera_solo_get_e_fuori_dal_perimetro_cifra():
    from app import app as APP
    regole = [r for r in APP.url_map.iter_rules() if r.rule == "/norme"]
    assert len(regole) == 1 and regole[0].endpoint == "norme.norme"
    assert regole[0].methods <= {"GET", "HEAD", "OPTIONS"}
    assert not re.match(r"^/v1/(cifra|sicurezza|ricetta)(/|$)", regole[0].rule)
    assert APP.test_client().get("/norme?lang=es").status_code == 200


def test_nessun_link_visibile_aggiunto_altrove():
    """UI-2: nessun collegamento alla pagina da home o menu senza l'ok del titolare."""
    import glob
    import os
    radice = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for f in glob.glob(os.path.join(radice, "templates", "*.html")) + glob.glob(os.path.join(radice, "static", "*.js")):
        if os.path.basename(f).startswith("norme"):
            continue
        with open(f, encoding="utf-8") as h:
            assert 'href="/norme' not in h.read(), f


# ── nel browser vero ───────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def browser_srv():
    sync_api = pytest.importorskip("playwright.sync_api")
    from werkzeug.serving import make_server
    srv = make_server("127.0.0.1", 0, _app(), threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % srv.server_port
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:  # Chromium non installato
            srv.shutdown()
            pytest.skip("Chromium non disponibile: %s" % e)
        yield b, base
        b.close()
    srv.shutdown()


def _pagina(browser_srv, locale="it-IT"):
    b, base = browser_srv
    ctx = b.new_context(viewport={"width": 412, "height": 915}, locale=locale)
    pg = ctx.new_page()
    pg.set_default_timeout(8000)
    pg.route("**/*", lambda r: r.continue_() if r.request.method == "GET"
             and r.request.url.startswith(base) else r.abort())
    return ctx, pg, base


@pytest.mark.parametrize("q", ["?lang=it", "?lang=en", "?lang=es", "?lang=it&paese=IT&tema=uova",
                               "?lang=en&paese=US"])
def test_telefono_senza_scroll_orizzontale(browser_srv, q):
    ctx, pg, base = _pagina(browser_srv)
    pg.goto(base + "/norme" + q)
    pg.evaluate("document.querySelectorAll('details').forEach(d => d.open = true)")
    assert not pg.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth")
    ctx.close()


def test_filtro_si_applica_al_cambio(browser_srv):
    ctx, pg, base = _pagina(browser_srv)
    pg.goto(base + "/norme?lang=it")
    with pg.expect_navigation():
        pg.select_option("#f-tema", "uova")
    assert "tema=uova" in pg.url
    assert pg.locator("#lista article.voce").count() == 2
    with pg.expect_navigation():
        pg.select_option("#f-paese", "ES")
    assert "paese=ES" in pg.url and "tema=uova" not in pg.url        # cambiando paese il tema si azzera
    assert pg.locator("#lista article.voce").count() == len(_per_paese("ES"))
    ctx.close()


def test_lingua_del_dispositivo_e_bottone_lingua(browser_srv):
    ctx, pg, base = _pagina(browser_srv, locale="es-ES")
    pg.goto(base + "/norme")                       # niente ?lang: lingua del dispositivo = es
    pg.wait_for_url("**/norme?lang=es")
    assert pg.locator("html").get_attribute("lang") == "es"
    assert pg.locator("#f-paese").input_value() == "ES"
    with pg.expect_navigation():
        pg.click("#lang-switch")                   # es -> it
    assert "lang=it" in pg.url
    assert pg.locator("h1").inner_text() == "Norme"
    assert pg.locator("#f-paese").input_value() == "IT"
    ctx.close()
