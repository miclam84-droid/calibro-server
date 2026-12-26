"""Planner, collaudo 22/12 (docs collaudo-pausa, P-1, P-2, P-4).

Prima (master ec96cde):
- P-1: `onchange="_pl.mese=…"` e `oninput="_pl.no_ripeti=…"` puntano a una variabile chiusa nel
  modulo: errore JS `_pl is not defined` a ogni modifica; scelto luglio e 12 giorni, il server
  riceveva il mese corrente e 5. «↻ Rigenera» azzerava budget ed esclusioni.
- P-2: «Escludi ingredienti» confrontava solo i nomi: con «crostacei» escluso restavano
  «Ceviche di gamberi» e «Jiaozi ai Gamberetti».
- P-4: «Ottimizza con Matter» apriva la chat VUOTA (scriveva sessionStorage.matter_ctx, che la
  chat non legge).
Dopo: mese e cursore arrivano al server; esclusione col motore allergeni (ingredienti + nome) a
tre stati (secondo giro, revisore 23/12: tests/test_planner_allergeni_tre_stati.py) e una riga
col conteggio; «Ottimizza» porta il menu nel campo della chat
(ponte chiedi-ponte.js, invia=false) senza inviarlo.
Parte senza browser (sempre, anche in CI) + parte nel browser vero (Playwright, saltata senza
Chromium). Dati FINTI scritti qui, nessun Postgres, nessuna rete, nessuna AI."""
import json
import re
import threading

import flask
import pytest

from js_funzioni import RADICE, leggi
from routes.allergeni import analizza_allergeni

# ── dati finti realistici (ingredienti come nel DB: lista di dict) ─────────────

def _r(rid, nome, *ingr):
    return (rid, nome, json.dumps([{"nome": i, "quantita": 100, "unita": "g"} for i in ingr]), 4)


RICETTE = {
    "primo": [
        _r("p-ceviche", "Ceviche di gamberi", "gamberi", "lime", "cipolla rossa", "coriandolo", "sale"),
        # crostacei SOLO nel nome: gli ingredienti non li nominano
        _r("p-jiaozi", "Jiaozi ai Gamberetti", "farina", "acqua", "zenzero", "cipollotto"),
        _r("p-paella", "Paella", "riso", "frutti di mare", "zafferano", "piselli"),           # crostacei POSSIBILI
        _r("p-bibimbap", "Bibimbap", "riso", "manzo", "zorbaflex", "zucchine", "uovo"),          # informazione insufficiente
        _r("p-pomodoro", "Spaghetti al pomodoro", "spaghetti", "pomodori pelati", "olio extravergine di oliva",
           "basilico", "sale"),
        _r("p-vongole", "Spaghetti alle vongole", "spaghetti", "vongole", "aglio", "prezzemolo",
           "olio extravergine di oliva"),
    ],
    "secondo": [
        _r("s-fritto", "Fritto misto", "calamari", "gamberi", "farina", "olio di semi", "sale"),
        _r("s-mazzancolle", "Mazzancolle alla griglia", "mazzancolle", "aglio", "prezzemolo", "sale"),
        _r("s-pollo", "Pollo arrosto", "pollo", "rosmarino", "aglio", "olio extravergine di oliva", "sale"),
        _r("s-bisque", "Vellutata di mare", "carapace", "panna", "cognac", "burro"),             # informazione insufficiente
        _r("s-porchetta", "Porchetta", "maiale", "finocchietto", "aglio", "sale", "pepe nero"),
    ],
    "contorno": [
        _r("c-patate", "Patate al forno", "patate", "rosmarino", "olio extravergine di oliva", "sale"),
        _r("c-insalata", "Insalata mista", "lattuga", "pomodori", "carote", "olio extravergine di oliva", "sale"),
        _r("c-vuoto", "Insalata di gamberi", "", "lattuga", "gamberi"),                         # un nome vuoto
    ],
}
TUTTE = {r[0]: r for lst in RICETTE.values() for r in lst}


class _Cursore:
    def __init__(self):
        self.righe = []

    def execute(self, sql, params=None):
        if "portata = %s" in sql:
            self.righe = list(RICETTE.get(params[0], []))
        elif "ANY(%s)" in sql:
            self.righe = [TUTTE[i][:3] for i in params[0] if i in TUTTE]
        else:
            self.righe = []

    def fetchall(self):
        return self.righe

    def close(self):
        pass


class _Conn:
    def cursor(self):
        return _Cursore()

    def close(self):
        pass


@pytest.fixture
def client(monkeypatch):
    import psycopg2
    import routes.api as api
    monkeypatch.setattr(psycopg2, "connect", lambda *a, **k: _Conn())
    monkeypatch.setattr(api, "_release_conn", lambda c: None)
    monkeypatch.setattr(api, "_carica_prezzi_cache", lambda: {})
    monkeypatch.setattr(api, "_carica_prezzi_utente", lambda: {})
    app = flask.Flask(__name__)
    app.register_blueprint(api.bp)
    return app.test_client()


def _genera(client, **corpo):
    base = {"giorni": 30, "slot": ["primo", "secondo", "contorno"], "no_ripeti_giorni": 1, "mese": 7}
    base.update(corpo)
    j = client.post("/v1/planner/genera", json=base).get_json()
    assert "errore" not in j, j
    return j


def _piatti(j):
    return [sp for g in j["calendario"] for sp in g["slot_piatti"]]


def _ingr(rid):
    return [i["nome"] for i in json.loads(TUTTE[rid][2])]


# ── P-2: esclusioni col motore allergeni ────────────────────────────────────────

def test_mappa_dei_14_allergeni_ue():
    from routes.planner_esclusioni import TERMINI_ALLERGENE, prepara
    attesi = {"glutine": 1, "crostacei": 2, "uova": 3, "pesce": 4, "arachidi": 5, "soia": 6, "latte": 7,
              "frutta a guscio": 8, "sedano": 9, "senape": 10, "sesamo": 11, "solfiti": 12, "lupini": 13,
              "molluschi": 14}
    for parola, aid in attesi.items():
        assert TERMINI_ALLERGENE[parola] == aid, parola
    assert set(TERMINI_ALLERGENE.values()) == set(range(1, 15))
    ids, testo = prepara(["Crostacei", " ", "", "senza glutine", "maiale", "Arachidi."])
    assert ids == {1, 2, 5} and testo == ["maiale"]


def test_senza_esclusione_i_piatti_con_crostacei_ci_sono(client):
    """Controllo dei dati finti: senza esclusione il pool intero entra nel menu."""
    nomi = {sp["nome"] for sp in _piatti(_genera(client))}
    assert {"Ceviche di gamberi", "Jiaozi ai Gamberetti", "Fritto misto", "Paella", "Bibimbap"} <= nomi


CERTI = {"p-ceviche", "p-jiaozi", "s-fritto", "s-mazzancolle", "c-vuoto"}   # ingredienti o nome
NON_VERIFICATI = {"p-paella": "possibile",            # «frutti di mare»: crostacei possibili
                  "p-bibimbap": "dati_insufficienti",  # «zorbaflex» (inventato) non riconosciuto
                  # ramo allergeni-misti-mare: «Vellutata di mare» senza specie negli ingredienti
                  # («carapace» non riconosciuto) → crostacei POSSIBILI dal nome (prima: solo dati insufficienti)
                  "s-bisque": "possibile"}


@pytest.mark.parametrize("ripetizione", range(5))
def test_crostacei_esclusi_davvero(client, ripetizione):
    """Modalità normale (default): fuori i certi; i non verificati restano, segnati."""
    j = _genera(client, escludi_ingredienti=["crostacei"])
    piatti = _piatti(j)
    assert piatti, "il menu non deve restare vuoto: ci sono piatti senza crostacei"
    for sp in piatti:
        rid, nome = sp["ricetta_id"], sp["nome"]
        assert not re.search(r"gamber|mazzancoll|scamp|crostace", nome.lower()), nome
        assert not any(re.search(r"gamber|mazzancoll", i) for i in _ingr(rid)), nome
        a = analizza_allergeni(_ingr(rid), nome)
        assert 2 not in a["allergeni"], nome                                 # certo: mai nel menu
        dubbio = 2 in [p["id"] for p in a["possibili"]] or bool(a["informazione_insufficiente"])
        if dubbio:
            assert sp["allergeni_stato"] == "non_verificata", nome
            assert sp["allergeni_verifica"]["causa"] == NON_VERIFICATI[rid], nome
        else:
            assert "allergeni_stato" not in sp and "allergeni_verifica" not in sp, nome
    usati = {sp["ricetta_id"] for sp in piatti}
    assert not usati & CERTI
    ea = j["meta_config"]["esclusione_allergeni"]
    assert ea["allergeni"] == [{"id": 2, "nome": "Crostacei", "en": "Crustaceans", "es": "Crustáceos"}]
    assert ea["modalita_rigorosa"] is False
    assert ea["esclusi_allergene_certo"] == len(CERTI) == ea["piatti_esclusi"]
    assert ea["non_verificati"] == 3 and ea["non_verificati_esclusi"] == 0
    # ramo allergeni-misti-mare: «Vellutata di mare» passa da dati insufficienti a possibile
    assert ea["non_verificati_per_possibile_presenza"] == 2
    assert ea["non_verificati_per_dati_insufficienti"] == 1


def test_crostacei_modalita_rigorosa(client):
    j = _genera(client, escludi_ingredienti=["crostacei"], modalita_rigorosa=True)
    usati = {sp["ricetta_id"] for sp in _piatti(j)}
    assert usati and usati <= {"p-pomodoro", "p-vongole", "s-pollo", "s-porchetta", "c-patate", "c-insalata"}
    assert not any(sp.get("allergeni_stato") for sp in _piatti(j))
    ea = j["meta_config"]["esclusione_allergeni"]
    assert ea["modalita_rigorosa"] is True
    assert ea["non_verificati_esclusi"] == 3 and ea["piatti_esclusi"] == len(CERTI) + 3


def test_informazione_insufficiente_resta_ma_non_verificata():
    from routes.planner_esclusioni import motivo_esclusione, valuta
    assert motivo_esclusione("Bibimbap", _ingr("p-bibimbap"), {2}, []) is None
    assert motivo_esclusione("Bibimbap", _ingr("p-bibimbap"), {2}, [], rigorosa=True) == "non_verificata"
    assert valuta("Paella", _ingr("p-paella"), {2}, [])[1]["causa"] == "possibile"
    assert motivo_esclusione("Jiaozi ai Gamberetti", _ingr("p-jiaozi"), {2}, []) == "allergene"
    assert motivo_esclusione("Pollo arrosto", _ingr("s-pollo"), {2}, []) is None
    # piatto senza ingredienti: il motore non sa giudicare -> non verificato
    stato, ver = valuta("Piatto misterioso", [], {5}, [])
    assert stato == "non_verificata" and ver["ingredienti"] == [{"ingrediente": "Piatto misterioso",
                                                                  "tipo": "solo_nome"}]


def test_esclusione_di_testo_singolare_plurale_e_nome_vuoto():
    from routes.planner_esclusioni import motivo_esclusione
    # «gamberi» non è un allergene UE: confronto di testo, ora anche sul nome e su «gamberetti»
    assert motivo_esclusione("Jiaozi ai Gamberetti", _ingr("p-jiaozi"), set(), ["gamberi"]) == "testo"
    assert motivo_esclusione("Porchetta", _ingr("s-porchetta"), set(), ["maiale"]) == "testo"
    # prima un ingrediente col nome vuoto faceva escludere la ricetta («"" in e» sempre vero)
    assert motivo_esclusione("Patate al forno", ["", "patate", "sale"], set(), ["maiale"]) is None


def test_rigenera_e_altre_parole_restano(client):
    j = _genera(client, escludi_ingredienti=["maiale", "crostacei"])
    nomi = {sp["nome"] for sp in _piatti(j)}
    assert "Porchetta" not in nomi and "Ceviche di gamberi" not in nomi
    assert j["meta_config"]["piatti_esclusi_per_testo"] >= 1


def test_piatto_fisso_con_allergene_escluso_ignorato(client):
    j = _genera(client, giorni=3, escludi_ingredienti=["crostacei"],
                lock={"1": {"primo": "p-ceviche"}, "2": {"primo": "p-pomodoro"}})
    g1 = j["calendario"][0]["slot_piatti"][0]
    g2 = j["calendario"][1]["slot_piatti"][0]
    assert g1["ricetta_id"] != "p-ceviche" and not g1.get("locked")
    assert g2["ricetta_id"] == "p-pomodoro" and g2.get("locked")
    assert j["meta_config"]["esclusione_allergeni"]["fissi_ignorati"] == 1


def test_mese_e_cursore_letti_dal_server(client):
    j = _genera(client, mese=7, no_ripeti_giorni=12)
    assert j["meta_config"]["stagione"] == "estate" and j["meta_config"]["no_ripeti_giorni"] == 12


# ── statico ──────────────────────────────────────────────────────────────────────

def test_nessun_attributo_html_scrive_in_pl():
    js = leggi("static/matter-planner.js")
    attributi = re.findall(r'on[a-z]+="([^"]*)"', js)
    assert attributi
    assert not [a for a in attributi if re.search(r"(^|[^\w.])_pl\.", a)], attributi


def test_ottimizza_usa_il_ponte_senza_invio():
    t = leggi("templates/planner-nuovo.html")
    assert '<script src="/static/chiedi-ponte.js' in t
    assert "MatterPonte.vai(ctx.testo, false)" in t
    assert "setItem('matter_ctx'" not in t                     # chiave che la chat non legge
    assert "/chiedi-nuovo?q=" not in t and "?q=" not in leggi("static/matter-planner.js")


# ── nel browser vero ─────────────────────────────────────────────────────────────

def _risposta_finta():
    nomi = [("primo", "Spaghetti al pomodoro"), ("secondo", "Pollo arrosto"), ("contorno", "Patate al forno"),
            ("primo", "Spaghetti alle vongole"), ("secondo", "Porchetta"), ("contorno", "Insalata mista")]
    cal = []
    for g in range(1, 31):
        sp = []
        for k in range(3):
            portata, nome = nomi[(g % 2) * 3 + k]
            sp.append({"slot_index": k + 1, "portata": portata, "ricetta_id": nome, "nome": nome,
                       "food_cost_teorico": 1.25, "food_cost_parziale": True})
        cal.append({"giorno_index": g, "data_target": "2027-07-%02d" % g, "slot_piatti": sp,
                    "food_cost_giorno": 3.75, "food_cost_giorno_parziale": True})
    return {"planner_id": "plan_finto", "calendario": cal,
            "meta_config": {"durata_giorni": 30, "slot": ["primo", "secondo", "contorno"], "stagione": "estate",
                            "no_ripeti_giorni": 12, "esclusi_ingredienti": ["crostacei"],
                            "esclusione_allergeni": {"allergeni": [{"id": 2, "nome": "Crostacei",
                                                                     "en": "Crustaceans", "es": "Crustáceos"}],
                                                     "modalita_rigorosa": False, "esclusi_allergene_certo": 14,
                                                     "non_verificati": 9,
                                                     "non_verificati_per_possibile_presenza": 2,
                                                     "non_verificati_per_dati_insufficienti": 7,
                                                     "non_verificati_esclusi": 0, "piatti_esclusi": 14,
                                                     "fissi_ignorati": 0}},
            "analisi": {"n_piatti_totali": 90, "piatti_unici": 6, "food_cost_medio_giorno_eur": 3.75,
                        "food_cost_totale_periodo_eur": 112.5, "food_cost_piatti_con_prezzo": 90,
                        "food_cost_piatti_senza_prezzo": 0, "food_cost_piatti_parziali": 90,
                        "food_cost_fonte": "finta"}}


@pytest.fixture(scope="module")
def server():
    from werkzeug.serving import make_server
    from routes.chat_nuovo import bp_chat_nuovo
    from routes.planner_nuovo import bp_planner_nuovo
    app = flask.Flask("planner_prova", root_path=RADICE, template_folder="templates", static_folder="static")
    app.register_blueprint(bp_planner_nuovo)
    app.register_blueprint(bp_chat_nuovo)
    srv = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield "http://127.0.0.1:%d" % srv.server_port
    srv.shutdown()


@pytest.fixture(scope="module")
def browser():
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:  # Chromium non installato
            pytest.skip("Chromium non disponibile: %s" % e)
        yield b
        b.close()


def _pagina(browser, server, corpi, altre_post):
    ctx = browser.new_context(viewport={"width": 412, "height": 915}, locale="it-IT")
    pg = ctx.new_page()
    pg.set_default_timeout(8000)
    errori = []
    pg.on("pageerror", lambda e: errori.append(str(e)))

    def instrada(route):
        r = route.request
        u = r.url
        if not u.startswith(server):
            return route.abort()                                   # niente rete esterna (font compresi)
        p = u[len(server):]
        if r.method == "POST" and p.startswith("/v1/planner/genera"):
            corpi.append(json.loads(r.post_data or "{}"))         # API finta che registra la POST
            return route.fulfill(status=200, content_type="application/json", body=json.dumps(_risposta_finta()))
        if r.method != "GET":
            altre_post.append(p)
            return route.abort()                                   # nessun'altra POST esce dal browser
        return route.continue_()
    pg.route("**/*", instrada)
    return ctx, pg, errori


def _fino_al_calendario(pg, server):
    pg.goto(server + "/planner-nuovo")
    pg.wait_for_selector("#pl-mese")
    pg.select_option("#pl-mese", "7")
    pg.click(".pl-avanti")
    pg.wait_for_selector("input.pl-range")
    pg.locator("input.pl-range").fill("12")
    pg.fill("#pl-escludi", "crostacei")
    etichetta = pg.text_content("#pl-ripeti-v")
    pg.click(".pl-progetta")
    pg.wait_for_selector(".pl-giorno")
    return etichetta


def test_mese_e_cursore_inviati_nessun_errore_js(browser, server):
    corpi, altre = [], []
    ctx, pg, errori = _pagina(browser, server, corpi, altre)
    etichetta = _fino_al_calendario(pg, server)
    assert errori == [], errori                                    # prima: «_pl is not defined»
    assert etichetta == "12 giorni"
    assert len(corpi) == 1
    assert corpi[0]["mese"] == 7 and corpi[0]["no_ripeti_giorni"] == 12, corpi[0]
    assert corpi[0]["escludi_ingredienti"] == ["crostacei"]
    assert corpi[0]["modalita_rigorosa"] is False                  # interruttore spento di default
    # il riquadro col numero dei piatti esclusi e non verificati
    riga = pg.inner_text(".pl-cal-allergeni")
    assert "crostacei" in riga and "14 piatti esclusi" in riga and "9 piatti non verificati" in riga, riga
    # «↻ Rigenera» non perde mese, cursore né esclusioni
    pg.click(".pl-genera-btn")
    pg.wait_for_function("document.querySelectorAll('.pl-giorno').length > 0")
    assert len(corpi) == 2
    assert corpi[1]["mese"] == 7 and corpi[1]["no_ripeti_giorni"] == 12
    assert corpi[1]["escludi_ingredienti"] == ["crostacei"], corpi[1]
    assert corpi[1]["modalita_rigorosa"] is False
    assert errori == [] and altre == []
    ctx.close()


def test_ottimizza_porta_il_menu_nel_campo_senza_inviarlo(browser, server):
    corpi, altre = [], []
    ctx, pg, errori = _pagina(browser, server, corpi, altre)
    _fino_al_calendario(pg, server)
    pg.click(".pl-ottimizza-btn")
    pg.wait_for_url("**/chiedi-nuovo")
    pg.wait_for_selector("#domanda")
    pg.wait_for_timeout(600)                                       # tempo per un eventuale invio automatico
    campo = pg.input_value("#domanda")
    assert "menu di 30 giorni" in campo and "Luglio" in campo, campo
    for nome in ("Spaghetti al pomodoro", "Pollo arrosto", "Patate al forno", "Porchetta"):
        assert nome in campo, (nome, campo)
    assert "Esclusi: crostacei" in campo and "€3,75" in campo
    assert len(campo) <= 1200
    assert "?q=" not in pg.url
    assert not [p for p in altre if p.startswith("/chiedi")], altre    # nessuna domanda inviata da sola
    assert pg.evaluate("sessionStorage.getItem('matter_chiedi_seme')") is None   # letto una volta, poi cancellato
    assert pg.query_selector(".bolla") is None                    # nessuna bolla: niente è partito
    assert errori == [], errori
    ctx.close()


def test_testo_per_la_chat_entro_il_limite_con_tanti_piatti(browser, server):
    corpi, altre = [], []
    ctx, pg, errori = _pagina(browser, server, corpi, altre)
    _fino_al_calendario(pg, server)
    # 60 giorni con nomi lunghi: il testo resta entro 1200 caratteri e dice quanti piatti mancano
    lungo = pg.evaluate("""() => {
      var cal = [];
      for (var g = 1; g <= 60; g++) cal.push({giorno_index: g, slot_piatti: [
        {portata: 'primo', nome: 'Primo piatto dal nome piuttosto lungo numero ' + g},
        {portata: 'secondo', nome: 'Secondo piatto dal nome piuttosto lungo numero ' + g}]});
      return cal;
    }""")
    testo = pg.evaluate("c => window._plTestoChat({calendario: c, analisi: {}})", lungo)
    assert len(testo) <= 1200, len(testo)
    assert "Primo piatto dal nome piuttosto lungo numero 1" in testo
    assert "Secondo piatto dal nome piuttosto lungo numero 1" in testo
    assert re.search(r"\(e altri \d+\)", testo), testo
    assert testo.endswith("Come lo miglioro per varietà, stagionalità e food cost?")
    assert errori == []
    ctx.close()
