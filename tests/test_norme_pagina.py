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
    """(voci in vigore, ordinanze scadute, abrogate o non in vigore): id per sezione."""
    i_s = html.find('<details class="scadute"')
    i_a = html.find('<details class="abrogate"')
    fine_attive = min([i for i in (i_s, i_a) if i >= 0] or [len(html)])
    rx = r'<article class="voce[^"]*" id="v-([^"]+)"'
    attive = re.findall(rx, html[:fine_attive])
    scadute = re.findall(rx, html[i_s:]) if i_s >= 0 else []
    abrogate = re.findall(rx, html[i_a:i_s if i_s > i_a else len(html)]) if i_a >= 0 else []
    return attive, scadute, abrogate


def _voce(html, vid):
    m = re.search(r'<article class="voce[^"]*" id="v-%s".*?</article>' % re.escape(vid), html, re.S)
    assert m, vid
    return m.group(0)


def _per_paese(*paesi):
    return {v["id"] for v in N.carica()["voci"] if v["paese"] in paesi}


def _vigenti(*paesi):
    """Voci che stanno nell'elenco principale (non abrogate, non proposte, non scadute al 27/12)."""
    return {v["id"] for v in N.carica()["voci"] if v["paese"] in paesi
            and v["stato_vigenza"] not in ("abrogato", "proposta", "scaduta")}


def _abrogate(*paesi):
    return {v["id"] for v in N.carica()["voci"] if v["paese"] in paesi
            and v["stato_vigenza"] in ("abrogato", "proposta")}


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
    attive, scadute, abrogate = _sezioni(_html(client, "?lang=it"))
    assert set(attive) | set(scadute) | set(abrogate) == _per_paese("IT", "UE")
    assert set(attive) == _vigenti("IT", "UE") and set(abrogate) == _abrogate("IT", "UE")
    assert "ue-reg-852-2004" in attive and "it-l-75-2026" in attive


def test_predefinito_spagnolo_spagna(client):
    attive, scadute, abrogate = _sezioni(_html(client, "?lang=es"))
    assert set(attive) == _vigenti("ES", "UE") and scadute == []
    assert set(abrogate) == {"ES-13", "ES-14", "ES-15", "ES-16"}


def test_inglese_chiede_il_paese(client):
    html = _html(client, "?lang=en")
    assert _sezioni(html) == ([], [], [])
    assert 'id="scegli-paese"' in html and "Choose a country to see its rules." in html
    assert '<option value="" selected data-i18n="f_scegli">Choose…</option>' in html
    for paese, attese in (("GB", _vigenti("GB")), ("IE", _vigenti("IE", "UE")), ("US", _vigenti("US"))):
        attive = _sezioni(_html(client, "?lang=en&paese=" + paese))[0]
        assert set(attive) == attese, paese


# ── filtri ─────────────────────────────────────────────────────────────────────

def test_filtro_tema(client):
    attive, scadute, _ = _sezioni(_html(client, "?lang=it&paese=IT&tema=uova"))
    assert set(attive) == {"it-er-ord-71-2026", "it-cam-guida-ristorazione-scolastica-2012"}
    assert set(scadute) == {"it-com-ostellato-ord-26-2025", "it-com-rimini-2023"}


def test_filtro_regione_aggiunge_le_nazionali(client):
    attive = _sezioni(_html(client, "?lang=it&paese=IT&area=Campania"))[0]
    voci = {v["id"]: v for v in N.carica()["voci"]}
    assert "it-cam-dd-110-2018" in attive and "it-com-napoli-epatite-2026" in attive  # comune campano
    assert "ue-reg-852-2004" in attive and "it-l-75-2026" in attive                    # UE e nazionali
    assert not [i for i in attive if voci[i]["area"] and not voci[i]["area"].startswith("Campania")]
    assert "it-pie-dd-583-2018" not in attive


def test_filtro_solo_nazionali(client):
    attive = _sezioni(_html(client, "?lang=it&paese=IT&area=_nazionali"))[0]
    voci = {v["id"]: v for v in N.carica()["voci"]}
    assert attive and all(voci[i]["area"] is None for i in attive)


def test_filtro_solo_ue(client):
    attive = _sezioni(_html(client, "?lang=it&paese=UE"))[0]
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
    a1 = _sezioni(_html(client, "?lang=es&paese=ES&area=Campania"))[0]
    assert set(a1) == _vigenti("ES", "UE")


# ── voci: link, badge, sintesi ─────────────────────────────────────────────────

@pytest.mark.parametrize("q", ["?lang=it", "?lang=es", "?lang=en&paese=GB", "?lang=en&paese=IE",
                               "?lang=en&paese=US", "?lang=it&paese=UE"])
def test_ogni_voce_mostrata_ha_link_https_alla_fonte(client, q):
    html = _html(client, q)
    attive, scadute, abrogate = _sezioni(html)
    assert attive
    voci = {v["id"]: v for v in N.carica()["voci"]}
    for vid in attive + scadute + abrogate:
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
            if v["stato_vigenza"] in ("abrogato", "proposta"):
                assert "b-obbligo" not in blocco and "o-legge" not in blocco, v["id"]
            elif v["obbligo"] != "ORDINANZA TEMPORANEA":
                assert ">%s</span>" % N.OBBLIGO_NOME[v["obbligo"]]["it"] in blocco
            if v["stato_vigenza"] != "in_vigore" and v["stato_vigenza"] != "scaduta":
                assert "o-legge" not in blocco, v["id"]         # mai il badge verde se la vigenza non è certa


def test_ordinanze_scadute_separate_e_marcate(client):
    html = _html(client, "?lang=it")
    attive, scadute, _ = _sezioni(html)
    assert set(scadute) == {"it-com-ostellato-ord-26-2025", "it-com-rimini-2023"}
    assert not set(scadute) & set(attive)
    assert '<span class="badge b-obbligo o-scaduta">Ordinanza scaduta il 30/09/2025</span>' in _voce(html, "it-com-ostellato-ord-26-2025")
    assert "Ordinanza scaduta il 31/05/2024" in _voce(html, "it-com-rimini-2023")
    assert "Ordinanze scadute</span> (2)" in html
    assert "Order expired on 2025-09-30" in _html(client, "?lang=en&paese=IT")


def test_la_scadenza_segue_la_data_di_oggi(client, monkeypatch):
    monkeypatch.setattr(N, "oggi", lambda: datetime.date(2027, 5, 31))
    attive = _sezioni(_html(client, "?lang=it&tema=uova&paese=IT"))[0]
    assert "it-er-ord-71-2026" in attive                                  # ultimo giorno: ancora valida
    monkeypatch.setattr(N, "oggi", lambda: datetime.date(2027, 6, 1))
    html = _html(client, "?lang=it&tema=uova&paese=IT")
    attive, scadute, _ = _sezioni(html)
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


# ── revisione interna PR #868: vigenza, UE fuori dall'Italia, limiti, escaping, titoli ─────

def test_abrogate_in_sezione_separata_con_atto_abrogante(client):
    es = _html(client, "?lang=es")
    attive, _, abrogate = _sezioni(es)
    for vid in ("ES-13", "ES-14", "ES-15", "ES-16"):
        assert vid in abrogate and vid not in attive
    assert '<details class="abrogate" id="abrogate">' in es
    b = _voce(es, "ES-14")
    assert '<span class="badge b-vigenza v-abrogato">Derogada por RD 1021/2022' in b
    assert "Ley</span>" not in b and "o-legge" not in b
    assert "Derogada por RD 109/2010" in _voce(es, "ES-16")
    gb = _html(client, "?lang=en&paese=GB")
    assert "GB-03" in _sezioni(gb)[2] and "GB-03" not in _sezioni(gb)[0]
    assert "Repealed by Food Safety and Hygiene (England) Regulations 2013" in _voce(gb, "GB-03")
    it = _html(client, "?lang=it&paese=ES")
    assert "Abrogata da RD 1021/2022" in _voce(it, "ES-13")
    assert "Abrogate o non in vigore</span> (4)" in it


def test_vigenza_controversa_non_e_legge_verde(client):
    html = _html(client, "?lang=it&paese=IT&tema=temperature")
    attive = _sezioni(html)[0]
    assert "it-dpr-327-1980-art31" in attive
    b = _voce(html, "it-dpr-327-1980-art31")
    assert '<span class="badge b-vigenza v-vigenza_controversa">Vigenza controversa</span>' in b
    assert "o-legge" not in b
    # il testo della vigenza è visibile fuori dal riquadro chiuso
    prima_dei_dettagli = b[:b.index('<details class="v-det"')]
    assert "sopravvivenza dell&#39;art. 31 controversa" in prima_dei_dettagli
    assert "Disputed whether still in force" in _voce(_html(client, "?lang=en&paese=IT"), "it-dpr-327-1980-art31")
    assert "Vigencia controvertida" in _voce(_html(client, "?lang=es&paese=IT"), "it-dpr-327-1980-art31")


def test_vigenza_da_verificare_e_revoca_non_verificata(client):
    html = _html(client, "?lang=it")
    b = _voce(html, "it-om-12-05-1992")
    assert '<span class="badge b-vigenza v-vigenza_da_verificare">Vigenza da verificare</span>' in b
    assert "o-legge" not in b
    for vid in ("it-com-napoli-epatite-2026", "it-com-piano-sorrento-ord-33-2026"):
        assert '<span class="badge b-vigenza v-revoca_non_verificata">Possibile revoca non verificata</span>' in _voce(html, vid)
    assert "In-force status not verified" in _voce(_html(client, "?lang=en&paese=IT"), "it-om-12-05-1992")
    assert "Posible revocación no verificada" in _voce(_html(client, "?lang=es&paese=IT"), "it-com-napoli-epatite-2026")


def test_disegno_di_legge_sardegna_non_tra_le_norme_in_vigore(client):
    html = _html(client, "?lang=it&paese=IT&area=Sardegna")
    attive, _, abrogate = _sezioni(html)
    assert "it-sar-dgr-4-14-2005" in abrogate and "it-sar-dgr-4-14-2005" not in attive
    b = _voce(html, "it-sar-dgr-4-14-2005")
    assert "Proposta di legge (iter non verificato)" in b and "b-obbligo" not in b
    assert "Bill (progress not verified)" in _voce(_html(client, "?lang=en&paese=IT&area=Sardegna"), "it-sar-dgr-4-14-2005")


@pytest.mark.parametrize("paese,con_ue", [("ES", True), ("IE", True), ("IT", True), ("GB", False), ("US", False)])
def test_voci_ue_nei_paesi_ue(client, paese, con_ue):
    attive = set(_sezioni(_html(client, "?lang=en&paese=" + paese))[0])
    ue = _per_paese("UE")
    assert (ue <= attive) if con_ue else not (ue & attive), paese


def test_ue_anche_con_regione_spagnola(client):
    attive = set(_sezioni(_html(client, "?lang=es&paese=ES&area=Andaluc%C3%ADa"))[0])
    assert "ue-reg-852-2004" in attive and "ES-19" in attive and "ES-17" not in attive


@pytest.mark.parametrize("lang,frase", [
    ("it", "Campania (Regione e ASL), obbligo per i ristoranti di usare solo uova pastorizzate"),
    ("en", "Campania (Region and local health authorities), requirement for restaurants"),
    ("es", "Campania (Región y ASL), obligación para los restaurantes"),
])
def test_limiti_non_trovato_dichiarati(client, lang, frase):
    html = html_mod.unescape(_html(client, "?lang=%s&paese=IT" % lang))
    lim = html[html.index('id="limiti"'):]
    assert frase in lim
    assert "195/CSR" in lim and ("Sardegna" in lim or "Sardinia" in lim or "Cerdeña" in lim)


def test_lead_non_promette_completezza(client):
    for lang, parola in (("it", "non completa"), ("en", "not complete"), ("es", "no completa")):
        assert parola in html_mod.unescape(_html(client, "?lang=" + lang))


def test_titoli_in_en_es_atto_ufficiale_in_evidenza(client):
    en = _voce(_html(client, "?lang=en&paese=GB"), "GB-02")
    h2 = re.search(r'<h2 class="v-titolo">(.*?)</h2>', en, re.S).group(1)
    assert 'class="fonte"' in h2 and "Food Safety and Hygiene (England) Regulations 2013" in h2
    assert '<p class="v-titolo-it" lang="it"><span>Italian title:</span> Inghilterra: freddo' in en
    it = _voce(_html(client, "?lang=it&paese=GB"), "GB-02")
    assert '<h2 class="v-titolo" lang="it">Inghilterra: freddo' in it and "v-titolo-it" not in it


VOCE_CATTIVA = {
    "id": "zz-prova", "paese": "IT", "area": "Campania<script>alert(3)</script>", "ambito": "regionale",
    "tema": "uova", "titolo": "Titolo <script>alert(1)</script> & \"virgolette\"",
    "atto": "Atto <b>grassetto</b> & co", "data": "2026-01-01", "articoli": "art. <i>1</i>",
    "sintesi": "Sintesi <script>alert(2)</script> con <2 h & 5 °C", "sintesi_lingua_locale": None,
    "lingua_locale": None, "obbligo": "LEGGE", "scadenza": None, "vigenza": "vigenza <img src=x onerror=y>",
    "stato_vigenza": "vigenza_da_verificare", "abrogato_da": None,
    "url": "https://example.com/a?b=1&c=\"2\"", "stato_verifica": "VERIFICATO", "nota_verifica": "nota <u>x</u>",
}


@pytest.mark.parametrize("lang", ["it", "en", "es"])
def test_dati_sempre_con_escape(client, monkeypatch, lang):
    """Un campo dati con < & " non viene mai interpretato come HTML (nessun |safe sui dati)."""
    dati = {"versione": 1, "aggiornato_il": "2026-12-27", "voci": [VOCE_CATTIVA]}
    monkeypatch.setattr(N, "carica", lambda: dati)
    html = _html(client, "?lang=%s&paese=IT" % lang)
    for crudo in ("<script>alert", "<b>grassetto", "<i>1</i>", "<img src=x", "<u>x</u>", "<2 h", 'c="2"'):
        assert crudo not in html, crudo
    assert "Sintesi &lt;script&gt;alert(2)&lt;/script&gt; con &lt;2 h &amp; 5 °C" in html
    assert "Atto &lt;b&gt;grassetto&lt;/b&gt; &amp; co" in html


def test_nessun_safe_nei_template_della_pagina():
    import os
    radice = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for nome in ("norme.html", "norme-voce.html"):
        with open(os.path.join(radice, "templates", nome), encoding="utf-8") as f:
            t = f.read()
        assert "|safe" not in t.replace(" ", "") and "Markup(" not in t, nome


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
    """UI-2: nessun collegamento alla pagina senza l'ok del titolare. Il 28/12 il titolare ha
    autorizzato il link dalla home (riga «Altri strumenti», tests/test_termini_norme.py): solo lì."""
    import glob
    import os
    radice = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    autorizzati = {"home-nuova.html"}
    for f in glob.glob(os.path.join(radice, "templates", "*.html")) + glob.glob(os.path.join(radice, "static", "*.js")):
        nome = os.path.basename(f)
        if nome.startswith("norme"):
            continue
        with open(f, encoding="utf-8") as h:
            n = len(re.findall(r"""href=["']/norme|['"]/norme\?lang=""", h.read()))
        assert n == (2 if nome in autorizzati else 0), (f, n)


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
    assert pg.locator("#lista article.voce").count() == len(_vigenti("ES", "UE"))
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


# ── ritocchi del revisore esterno (27/12 sera) e della verifica interna della #868 ────────

CAMPANIA = {
    "it": "Campania (Regione e ASL), obbligo per i ristoranti di usare solo uova pastorizzate: nessuna disposizione "
          "specifica individuata nella ricerca effettuata (27/12/2026); verifica da completare.",
    "en": "Campania (Region and local health authorities), requirement for restaurants to use only pasteurised eggs: "
          "nothing specific identified in the search carried out (27/12/2026); verification still to be completed.",
    "es": "Campania (Región y ASL), obligación para los restaurantes de usar solo huevo pasteurizado: ninguna "
          "disposición específica identificada en la búsqueda realizada (27/12/2026); verificación pendiente de completar.",
}
ASSENZA = re.compile(r"non è stato trovato|non sono stati (trovati|identificati)|nessun atto|was not found|were not "
                     r"(found|identified)|no .{0,30}act .{0,40}was found|no se ha encontrado|no se han (encontrado|identificado)", re.I)


def _limiti(html):
    html = html_mod.unescape(html)
    sez = html[html.index('id="limiti"'):]
    return re.findall(r"<li>(.*?)</li>", sez[:sez.index("</section>")], re.S)


@pytest.mark.parametrize("lang", ["it", "en", "es"])
def test_campania_nessuna_disposizione_individuata_non_assenza(client, lang):
    lim = _limiti(_html(client, "?lang=%s&paese=IT" % lang))
    assert any(l.startswith(CAMPANIA[lang]) for l in lim), lim
    for l in lim:
        assert not ASSENZA.search(l), l


@pytest.mark.parametrize("lang", ["it", "en", "es"])
@pytest.mark.parametrize("paese", ["IT", "GB", "IE"])
def test_tutti_i_limiti_non_trovato_con_la_formula(client, lang, paese):
    """Sardegna, 195/CSR, altre Regioni, laboratori; Galles/Irlanda del Nord (PPDS); importi in Irlanda:
    stessa formula, mai una frase che faccia intendere che la norma non esista."""
    lim = _limiti(_html(client, "?lang=%s&paese=%s" % (lang, paese)))
    con_formula = [l for l in lim if N.NT[lang] in l]
    attese = {"IT": 5, "GB": 1, "IE": 1}[paese]
    assert len(con_formula) == attese, lim
    for l in lim:
        assert not ASSENZA.search(l), l
    if paese == "IT":
        testo = " ".join(con_formula)
        assert "195/CSR" in testo and ("Sardegna" in testo or "Sardinia" in testo or "Cerdeña" in testo)


def _dd(blocco, etichetta):
    m = re.search(r'<dt data-i18n="[^"]+">%s</dt><dd>(.*?)</dd>' % re.escape(etichetta), blocco, re.S)
    return html_mod.unescape(m.group(1)) if m else None


def test_scheda_dell_atto_nella_voce(client):
    html = _html(client, "?lang=it&paese=IT&tema=sanzioni")
    b = _voce(html, "it-l-75-2026")
    det = b[b.index('<details class="v-det"'):]
    assert "Scheda dell&#39;atto" in det
    assert _dd(det, "Pubblicazione") == "14/05/2026" and _dd(det, "Entrata in vigore") == "29/05/2026"
    assert _dd(det, "Dove si applica") == "Italia (nazionale)"
    assert "517-sexies" in _dd(det, "A chi si applica")
    assert _dd(det, "Modificato da") == "non indicato"
    b = _voce(_html(client, "?lang=it&paese=IT"), "it-dlgs-231-2017")
    assert _dd(b, "Modificato da") == "L. 75/2026, art. 9 (art. 3, 8, 9, 13, 27) (dal 29/05/2026)"
    assert _dd(b, "A chi si applica") == "non indicato" and _dd(b, "Pubblicazione") == "non indicato"
    assert "Scadenza" not in b                    # scadenza solo dove prevista (ordinanze)
    es = _html(client, "?lang=es&paese=ES")
    assert _dd(_voce(es, "ES-02"), "Deroga, sustituye o modifica") == "RD 1420/2006 (desde 22/12/2022)"
    assert _dd(_voce(es, "ES-09"), "Modificado por") == "RD 1021/2022 (desde 22/12/2022)"
    assert _dd(_voce(es, "ES-14"), "Derogado por") == "RD 1021/2022 (desde 22/12/2022)"
    us = _html(client, "?lang=en&paese=US")
    assert _dd(_voce(us, "US-08"), "Superseded by") == "FDA Food Code 2026"


@pytest.mark.parametrize("vid,area", [("it-er-ord-71-2026", "Emilia-Romagna"),
                                      ("it-com-rimini-2023", "Emilia-Romagna"),
                                      ("it-com-ostellato-ord-26-2025", "Emilia-Romagna"),
                                      ("it-com-piano-sorrento-ord-33-2026", "Campania"),
                                      ("it-com-napoli-epatite-2026", "Campania")])
def test_ordinanze_mostrano_a_chi_dove_e_quando(client, vid, area):
    """Ambito soggettivo, territoriale e temporale visibili fuori dal riquadro chiuso, nelle tre lingue."""
    voce = next(v for v in N.carica()["voci"] if v["id"] == vid)
    etichette = {"it": ("A chi si applica", "Dove si applica", "Entrata in vigore", "Scadenza", "non indicato"),
                 "en": ("Who it applies to", "Where it applies", "In force from", "End date", "not stated"),
                 "es": ("A quién se aplica", "Dónde se aplica", "Entrada en vigor", "Fin de vigencia", "no indicado")}
    for lang, (e_dest, e_terr, e_ent, e_sca, ni) in etichette.items():
        b = _voce(_html(client, "?lang=%s&paese=IT&area=%s" % (lang, area)), vid)
        vis = b[b.index('<dl class="v-ambito">'):b.index('<details class="v-det"')]
        assert _dd(vis, e_dest) == voce["destinatari"][lang]
        assert voce["area"] in _dd(vis, e_terr)
        assert _dd(vis, e_ent) == ni                       # non indicata nei documenti di ricerca
        atteso = N.formato_data(voce["scadenza"], lang) if voce["scadenza"] else ni
        assert _dd(vis, e_sca) == atteso


def test_ordinanza_er_scadenza_e_pubblicazione(client):
    b = _voce(_html(client, "?lang=it&paese=IT&area=Emilia-Romagna"), "it-er-ord-71-2026")
    assert _dd(b, "Scadenza") == "31/05/2027" and _dd(b, "Pubblicazione") == "01/06/2026"
    assert "solo" in _dd(b, "A chi si applica").lower()


ITALIANO = re.compile(r"\(dal |\bdal \d|modello|vincolante|non indicato|A chi si applica|Entrata in vigore|"
                      r"Modificato da|Abroga o sostituisce|Scheda dell|Comune di [A-Z][a-z]+ \(|pubblici esercizi|"
                      r"sostituit|modificat|abrogat|\bartt\.|che ha sostituito|data della")


@pytest.mark.parametrize("lang", ["en", "es"])
@pytest.mark.parametrize("q", ["&paese=ES", "&paese=GB", "&paese=US", "&paese=IE", "&paese=IT"])
def test_en_es_nessun_frammento_italiano_nei_campi_della_scheda(client, lang, q):
    """P2 #868: data dell'abrogazione formattata per lingua, nessun «(dal …)», US-01 senza
    «(modello; vincolante solo dove adottato)», etichette e valori della scheda tradotti. Il campo
    «Dove si applica» contiene il nome dell'area (dato, es. «Comune di Rimini») ed è escluso."""
    html = _html(client, "?lang=%s%s" % (lang, q))
    for m in re.finditer(r'<article class="voce.*?</article>', html, re.S):
        b = m.group(0)
        badge = re.search(r'<span class="badge b-vigenza[^"]*">(.*?)</span>', b)
        if badge:
            assert not ITALIANO.search(badge.group(1)), badge.group(1)
        h2 = re.search(r'<h2 class="v-titolo">(.*?)</h2>', b, re.S).group(1)
        if not re.search(r'data-paese="(IT|UE)"', b):           # il nome ufficiale di un atto italiano è italiano
            assert not ITALIANO.search(h2), h2
        for dl in re.findall(r'<dl class="v-ambito">(.*?)</dl>', b, re.S) + re.findall(r'<details class="v-det">(.*?)</details>', b, re.S):
            for dt, dd in re.findall(r'(<dt[^>]*>.*?</dt>)<dd[^>]*>(.*?)</dd>', dl, re.S):
                if 'data-i18n="territorio"' in dt or 'lang="it"' in dd or "nota_in_it" in dt or 'data-i18n="articoli"' in dt:
                    continue
                assert not ITALIANO.search(html_mod.unescape(re.sub(r"<[^>]+>", "", dt) + " " + dd)), (dt, dd)


def test_abrogata_con_data_per_lingua(client):
    assert "Repealed by RD 1021/2022 (from 2022-12-22)" in _voce(_html(client, "?lang=en&paese=ES"), "ES-13")
    assert "Derogada por RD 1021/2022 (desde 22/12/2022)" in _voce(_html(client, "?lang=es&paese=ES"), "ES-13")
    assert "Abrogata da RD 1021/2022 (dal 22/12/2022)" in _voce(_html(client, "?lang=it&paese=ES"), "ES-13")
    assert "Repealed by Food Safety and Hygiene (England) Regulations 2013, Sch. 9 (from 2013-12-31)" in \
        html_mod.unescape(_voce(_html(client, "?lang=en&paese=GB"), "GB-03"))


def test_us01_atto_senza_frammento_italiano(client):
    for lang in ("en", "es"):
        b = _voce(_html(client, "?lang=%s&paese=US" % lang), "US-01")
        h2 = re.search(r'<h2 class="v-titolo">(.*?)</h2>', b, re.S).group(1)
        assert ">FDA Food Code 2026</a>" in h2 and "modello" not in b.split('<p class="v-titolo-it"')[0]
    b = _voce(_html(client, "?lang=it&paese=US"), "US-01")
    assert "modello federale" in _dd(b, "A chi si applica")


def test_l75_pagina_chiusura_non_automatica(client):
    b = html_mod.unescape(_voce(_html(client, "?lang=it&paese=IT&tema=sanzioni"), "it-l-75-2026"))
    assert "La chiusura del locale non è automatica" in b and "6.000-48.000" not in b
    r = html_mod.unescape(_voce(_html(client, "?lang=it&paese=IT"), "it-dlgs-190-2006-art2"))
    assert "6.000-48.000" in r and "L. 75/2026 art. 8" in r



def _det(blocco):
    return blocco[blocco.index('<details class="v-det"'):]


@pytest.mark.parametrize("vid", ["it-com-piano-sorrento-ord-33-2026", "it-com-napoli-epatite-2026"])
def test_scadenza_non_indicata_anche_nella_scheda(client, vid):
    """Mutazione della revisione interna #869: mostra_scadenza ridotto a bool(scadenza) toglieva la riga
    dalla scheda delle ordinanze senza data. Qui si guarda solo dentro il riquadro della scheda."""
    for lang, (etich, ni) in {"it": ("Scadenza", "non indicato"), "en": ("End date", "not stated"),
                              "es": ("Fin de vigencia", "no indicado")}.items():
        det = _det(_voce(_html(client, "?lang=%s&paese=IT&area=Campania" % lang), vid))
        assert _dd(det, etich) == ni, (vid, lang)


def test_relazioni_mostrate_nella_scheda(client):
    it = _html(client, "?lang=it&paese=IT")
    det = _det(_voce(it, "it-dpr-327-1980-art31"))
    assert _dd(det, "Abrogato da") == "D.Lgs 27/2021 (dal 26/03/2021)"
    assert '<span class="badge b-vigenza v-vigenza_controversa">Vigenza controversa</span>' in _voce(it, "it-dpr-327-1980-art31")
    assert _dd(_det(_voce(it, "it-er-lr-9-2025")), "Abroga, sostituisce o modifica") == "L.R. 11/2003"
    l75 = _dd(_det(_voce(it, "it-l-75-2026")), "Abroga, sostituisce o modifica")
    assert l75 == "D.Lgs 190/2006 (art. 2) (dal 29/05/2026); D.Lgs 231/2017 (art. 3, 8, 9, 13, 27) (dal 29/05/2026)"
    es = _html(client, "?lang=es&paese=ES")
    assert _dd(_det(_voce(es, "ES-05")), "Deroga, sustituye o modifica") == \
        "RD 3484/2000 (desde 22/12/2022); RD 1420/2006 (desde 22/12/2022); RD 1254/1991 (desde 22/12/2022); RD 1376/2003 (desde 22/12/2022)"
    en = _html(client, "?lang=en&paese=IT")
    assert _dd(_det(_voce(en, "it-dlgs-190-2006-art2")), "Amended by") == "L. 75/2026, art. 8 (from 2026-05-29)"


def test_pubblicazione_della_legge_che_ha_sostituito_il_testo(client):
    for lang, etich, atteso in (("it", "Pubblicazione", "14/05/2026 — data della L. 75/2026, che ha sostituito il testo"),
                                ("en", "Published", "2026-05-14 — date of L. 75/2026, which replaced the text"),
                                ("es", "Publicación", "14/05/2026 — fecha de la L. 75/2026, que sustituyó el texto")):
        det = _det(_voce(_html(client, "?lang=%s&paese=IT" % lang), "it-dlgs-190-2006-art2"))
        assert _dd(det, etich) == atteso, lang
    det = _det(_voce(_html(client, "?lang=it&paese=IT"), "it-l-75-2026"))
    assert _dd(det, "Pubblicazione") == "14/05/2026"
