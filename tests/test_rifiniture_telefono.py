"""Rifiniture visibili da telefono (giro del 22/12, docs/sprint6/giro-telefono-22-12/RAPPORTO.md).

Prima:
1. frasi difensive o gergali sullo schermo: «il motore deterministico» (calcolatori),
   «Niente dati finti» (quaderno), «Non invento una pagina» (404), «(le schede con titolo
   identico stanno in una voce sola)» (scienza), «Pannello onesto» (nutrizione), «endpoint
   /v1/famiglie» e «onesti» (famiglie), «mai inventato», «(L1)», «fonte: grafo Matter»
   (scheda ingrediente);
2. scheda ingrediente: nomi chimici grezzi («dl 3 amino 3 carboxypropyl dimethylsulfonium
   chloride», «cis 3 hexenol», «p isopropylbenzyl alcohol»), gruppo «Ancora in costruzione»,
   link «Chiedi a Matter pomodoro →»;
3. landing: logo e pulsante «Entra» attaccati ai bordi del telefono; pulsante del piano Pro
   col tema serale a 1,7:1 di contrasto.
Dopo: testi neutri nelle tre lingue, nomi grezzi nascosti (nessuna traduzione, dati intatti),
«Chiedi a Matter sul pomodoro →», margini laterali di 22 px, contrasto del pulsante >= 4,5:1.

Parte statica e node (sempre, anche in CI) + parte nel browser vero (Playwright a 412x915,
saltata se Chromium non c'è). Template VERI serviti da Flask, API finte."""
import json
import re
import threading

import flask
import pytest

from js_funzioni import RADICE, esegui, estrai_funzione, leggi

LAB = "templates/lab-esperimento.html"

# ── 1. frasi tolte dai template ─────────────────────────────────────────────────

FRASI_TOLTE = [
    ("templates/banco-calcolatori.html", "il motore deterministico"),
    ("templates/banco-calcolatori.html", "the deterministic engine"),
    ("templates/banco-calcolatori.html", "el motor determinista"),
    ("templates/banco-calcolatori.html", "<b>deterministici</b>"),
    ("templates/banco-calcolatori.html", "<b>deterministic</b>"),
    ("templates/banco-calcolatori.html", "<b>deterministas</b>"),
    ("templates/quaderno-nuovo.html", "Niente dati finti"),
    ("templates/quaderno-nuovo.html", "No fake data"),
    ("templates/quaderno-nuovo.html", "Nada de datos falsos"),
    ("templates/errore-404.html", "Non invento una pagina"),
    ("templates/errore-404.html", "I don't invent a page"),
    ("templates/errore-404.html", "No invento una página"),
    ("templates/scienza.html", "titolo identico"),
    ("templates/scienza.html", "identical title"),
    ("templates/scienza.html", "título idéntico"),
    ("templates/nutrizione.html", "Pannello onesto"),
    ("templates/nutrizione.html", "Honest panel"),
    ("templates/nutrizione.html", "Panel honesto"),
    ("templates/nutrizione.html", "realmente presenti sul nodo"),
    ("templates/nutrizione.html", "actually present on the node"),
    ("templates/nutrizione.html", "non si inventa uno zero"),
    ("routes/nutrizionale.py", "Pannello onesto"),
    ("templates/famiglie.html", "endpoint <code>/v1/famiglie</code>"),
    ("templates/famiglie.html", "onesti."),
    ("templates/famiglie.html", "mai inventata"),
    ("templates/famiglie.html", "Interrogo il grafo"),
    (LAB, "mai inventato"),
    (LAB, "never invented"),
    (LAB, "nunca inventado"),
    (LAB, "(L1)"),
    (LAB, "fonte: grafo Matter"),
    (LAB, "source: Matter graph"),
    (LAB, "Ancora in costruzione"),
    (LAB, "Still in progress"),
    (LAB, "Aún en construcción"),
    (LAB, 'it:"Chiedi a Matter "+_nl+" →"'),
]


@pytest.mark.parametrize("file,frase", FRASI_TOLTE)
def test_frase_difensiva_o_gergale_tolta(file, frase):
    assert frase not in leggi(file), (file, frase)


def _voce(testo, chiave):
    """Riga del dizionario data-i18n: chiave:{it:"…", en:"…", es:"…"} (anche su più righe)."""
    m = re.search(r"\b%s\s*:\s*\{(.*?)\}\s*,?\s*\n" % re.escape(chiave), testo, re.S)
    assert m, chiave
    return m.group(1)


@pytest.mark.parametrize("file,chiave,attesi", [
    ("templates/banco-calcolatori.html", "kind",
     ("Calcolatori · le formule del mestiere", "Calculators · the formulas of the trade",
      "Calculadoras · las fórmulas del oficio")),
    ("templates/banco-calcolatori.html", "footer",
     ("Stessi dati, stesso risultato", "Same inputs, same result", "Mismos datos, mismo resultado")),
    ("templates/quaderno-nuovo.html", "footer",
     ("restano separati da quelli degli altri", "stay separate from everyone else's",
      "se mantienen separadas de las de los demás")),
    ("templates/errore-404.html", "p",
     ("Cerca un ingrediente o torna alla home.", "Search for an ingredient or go back to the home page.",
      "Busca un ingrediente o vuelve al inicio.")),
    ("templates/nutrizione.html", "src",
     ("Valori salvati per questo ingrediente", "Values stored for this ingredient",
      "Valores guardados para este ingrediente")),
    ("templates/nutrizione.html", "footer",
     ("Come leggere il pannello.", "How to read the panel.", "Cómo leer el panel.")),
])
def test_testo_nuovo_nelle_tre_lingue(file, chiave, attesi):
    riga = _voce(leggi(file), chiave)
    for lingua, atteso in zip(("it:", "en:", "es:"), attesi):
        assert lingua in riga and atteso in riga, (chiave, lingua, atteso)


def test_testo_statico_uguale_al_dizionario_italiano():
    """Il testo scritto nell'HTML (prima che parta l'i18n) e' quello nuovo, non il vecchio."""
    assert ">Calcolatori · le formule del mestiere<" in leggi("templates/banco-calcolatori.html")
    assert "Cerca un ingrediente o torna alla home.</p>" in leggi("templates/errore-404.html")
    assert "Valori salvati per questo ingrediente, ognuno con la sua fonte.</span>" in leggi("templates/nutrizione.html")
    assert "restano separati da quelli degli altri.\n" in leggi("templates/quaderno-nuovo.html")
    nut = leggi("templates/nutrizione.html")
    assert "<b>Come leggere il pannello.</b>" in nut[nut.index('<footer data-i18n-html="footer">'):nut.index("</footer>")]


def test_avvertenza_allergeni_resta():
    """Il testo neutro non toglie l'avvertenza: gli allergeni li verifica il professionista."""
    import routes.nutrizionale as nz
    assert "Reg. UE 1169/2011" in nz._NOTA and "verifica" in nz._NOTA
    assert "il professionista li verifica e li conferma" in leggi("templates/nutrizione.html")


# ── 2. scheda ingrediente: funzioni vere eseguite con node ─────────────────────

GREZZI = ["dl 3 amino 3 carboxypropyl dimethylsulfonium chloride", "cis 3 hexenol",
          "p isopropylbenzyl alcohol", "1 octen 3 one", "e e 3 5 octadien 2 one",
          "6 methyl 3 5 heptadien 2 one", "2 6 6 trimethyl 1 2 cyclohexen 1 carboxaldehyde"]
LEGGIBILI = ["beta ionone", "beta damascenone", "isoamyl propionate", "butyl alcohol",
             "1-octen-3-olo", "2,3-pentandione", "vanillina"]


def _aiuti():
    t = leggi(LAB)
    femm = re.search(r"var _FEMM = \{[^}]*\};", t).group(0)
    return femm + "\n" + "\n".join(estrai_funzione(t, "function %s(" % n) for n in
                                   ("_sul", "_molGrezza", "_molLeggibili", "_molInComune", "_percheLeggibile"))


def test_nomi_grezzi_riconosciuti_e_nomi_leggibili_tenuti():
    e = esegui(_aiuti(), "esito({g: %s.map(_molGrezza), l: %s.map(_molGrezza)});"
               % (json.dumps(GREZZI), json.dumps(LEGGIBILI)), {"status": 200, "corpo": {}})
    assert e["g"] == [True] * len(GREZZI), list(zip(GREZZI, e["g"]))
    assert e["l"] == [False] * len(LEGGIBILI), list(zip(LEGGIBILI, e["l"]))


def test_perche_riscritto_senza_nomi_grezzi():
    casi = [
        "condivide composti caratterizzanti — beta damascenone, p isopropylbenzyl alcohol, "
        "isoamyl propionate (e altri, 71 in tutto)",
        "condivide composti caratterizzanti — dl 3 amino 3 carboxypropyl dimethylsulfonium chloride, "
        "6 methyl 3 5 heptadien 2 one, 2 pentyl acetate (e altri, 74 in tutto)",
        "condivide composti caratterizzanti — 12 composti",
        "condivide composti caratterizzanti — beta ionone, cis 3 hexenol",
        "condividono il composto X",
    ]
    e = esegui(_aiuti(), "esito(%s.map(_percheLeggibile));" % json.dumps(casi), {"status": 200, "corpo": {}})
    assert e == [
        "71 molecole in comune · firma: beta damascenone, isoamyl propionate",
        "74 molecole in comune",
        "12 molecole in comune",
        "2 molecole in comune · firma: beta ionone",
        "condividono il composto X",          # formato diverso: passa com'e'
    ], e


def test_chiedi_a_matter_con_preposizione():
    e = esegui(_aiuti(), "esito(['Pomodoro','cipolla','aglio','carne','Basilico'].map(_sul));",
               {"status": 200, "corpo": {}})
    assert e == ["sul pomodoro", "sulla cipolla", "sull'aglio", "sulla carne", "sul basilico"], e
    assert 'it:"Chiedi a Matter "+esc(_sul(nome))+" →"' in leggi(LAB)


# ── 3. nel browser vero (Playwright, 412x915) ──────────────────────────────────

sync_api = pytest.importorskip("playwright.sync_api")

VIEW = {"width": 412, "height": 915}
FENOMENO = {"nome": "Diluizione", "causalita": {"acceleranti": [{"fattore": "ghiaccio piccolo"}]}}


def _prot(i, causa=True):
    return {"id": "prot-%d" % i, "nome": "Sugo prova %d" % i, "ipotesi": "Voglio ottenere un sugo denso",
            "bersaglio": {"valore": "90", "unita": "°C"},
            "fenomeni": [FENOMENO if causa else {"nome": "Riduzione"}],
            "reagenti": [{"nome": "pomodoro", "quantita": 500, "unita": "g"}]}


PROT = [_prot(1), _prot(2), _prot(3, causa=False)]
API = {
    "/v1/ingrediente/pomodoro": {"nome": "pomodoro", "categoria": "ortaggio"},
    "/v1/ingrediente/pomodoro/protocolli": {"esperimenti": PROT, "n_esperimenti": 3},
    "/v1/abbina-esteso/pomodoro": {"verificati": [
        {"ingrediente": "cognac", "robustezza": "debole",
         "perche": "condivide composti caratterizzanti — beta damascenone, p isopropylbenzyl alcohol, "
                   "isoamyl propionate (e altri, 71 in tutto)"},
        {"ingrediente": "tè verde", "robustezza": "debole",
         "perche": "condivide composti caratterizzanti — cis 3 hexenol, beta ionone, "
                   "dl 3 amino 3 carboxypropyl dimethylsulfonium chloride (e altri, 79 in tutto)"}],
        "esplorativi": [{"ingrediente": "basilico", "forza": "forte"}]},
    "/v1/laboratorio/sostituisci/pomodoro": {"sostituti": [
        {"ingrediente": "orata", "robustezza": "moderato", "composti_condivisi": 78,
         "composti_caratterizzanti": ["1 octen 3 one", "e e 3 5 octadien 2 one", "isobutyraldehyde"]}]},
    "/v1/composti/pomodoro": {"composti": [
        {"nome": "1-octen-3-olo", "aroma": "fungo, terroso"},
        {"nome": "dl 3 amino 3 carboxypropyl dimethylsulfonium chloride", "aroma": "cavolo cotto"},
        {"nome": "cis 3 hexenol", "aroma": ""}], "nota": "Fonte di prova"},
}
for _p in PROT:
    API["/v1/protocollo/" + _p["id"]] = _p


@pytest.fixture(scope="module")
def server():
    from werkzeug.serving import make_server
    from routes.lab_esperimento import bp_lab
    from routes.pwa import bp as bp_pwa
    app = flask.Flask("rifiniture_prova", root_path=RADICE, template_folder="templates", static_folder="static")
    app.register_blueprint(bp_lab)
    app.register_blueprint(bp_pwa)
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


def _pagina(browser, server, ora):
    ctx = browser.new_context(viewport=VIEW, device_scale_factor=2, is_mobile=True, has_touch=True,
                              locale="it-IT")
    # il tema dipende dall'ora (scuro dalle 19 alle 7): la fissiamo
    ctx.add_init_script("Date.prototype.getHours = function(){ return %d; };" % ora)
    pg = ctx.new_page()
    pg.set_default_timeout(8000)

    def instrada(route):
        req = route.request
        url = req.url
        if req.method != "GET":
            return route.abort()
        if not url.startswith(server):
            return route.abort()                       # niente rete esterna
        chiave = url[len(server):].split("?")[0]
        if chiave == "/" or chiave.startswith("/lab/") or chiave.startswith("/static/") or chiave == "/manifest.json":
            return route.continue_()
        corpo = API.get(chiave)
        if corpo is None:
            return route.fulfill(status=404, content_type="application/json", body="{}")
        return route.fulfill(status=200, content_type="application/json", body=json.dumps(corpo))

    pg.route("**/*", instrada)
    return ctx, pg


CONTRASTO_JS = """(sel) => {
  const el = document.querySelector(sel);
  const rgb = s => s.match(/[\\d.]+/g).slice(0, 3).map(Number);
  const lum = c => { const v = c.map(x => { x /= 255; return x <= 0.03928 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4); });
                     return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]; };
  const cs = getComputedStyle(el);
  const a = lum(rgb(cs.color)), b = lum(rgb(cs.backgroundColor));
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
}"""


@pytest.mark.parametrize("ora,tema", [(11, "light"), (21, "dark")])
def test_landing_margini_e_contrasto_pulsante_pro(browser, server, ora, tema):
    ctx, pg = _pagina(browser, server, ora)
    try:
        pg.goto(server + "/")
        assert pg.evaluate("document.documentElement.getAttribute('data-theme')") == tema
        logo = pg.evaluate("document.querySelector('.lhead .lmark').getBoundingClientRect().left")
        btn = pg.evaluate("document.querySelector('.lhead a.lbtn').getBoundingClientRect().right")
        larg = pg.evaluate("document.documentElement.clientWidth")
        assert logo >= 16, ("logo a sinistra", logo)
        assert larg - btn >= 16, ("pulsante a destra", larg - btn)
        assert pg.evaluate("document.documentElement.scrollWidth") <= larg
        rapporto = pg.evaluate(CONTRASTO_JS, ".plan.pro .lbtn")
        assert rapporto >= 4.5, (tema, round(rapporto, 2))
    finally:
        ctx.close()


def test_scheda_ingrediente_senza_nomi_grezzi_e_senza_cantiere(browser, server):
    ctx, pg = _pagina(browser, server, 11)
    try:
        pg.goto(server + "/lab/pomodoro")
        pg.wait_for_selector("button.esp")
        pg.wait_for_selector("#abbinamenti-slot .sost-card")
        pg.wait_for_selector("#sostituti-slot .sost-card")
        testo = pg.inner_text("body")
        for g in GREZZI[:2] + ["p isopropylbenzyl alcohol", "e e 3 5 octadien 2 one", "1 octen 3 one"]:
            assert g not in testo, g
        assert "71 molecole in comune · firma: beta damascenone, isoamyl propionate" in testo
        assert "79 molecole in comune · firma: beta ionone" in testo
        assert "78 molecole in comune · firma: isobutyraldehyde" in testo
        assert "1-octen-3-olo" in testo and "cavolo cotto" in testo   # nota tenuta, nome grezzo no
        assert "Chiedi a Matter sul pomodoro →" in testo
        assert "Chiedi a Matter pomodoro" not in testo
        assert "Ancora in costruzione" not in testo and "in costruzione" not in testo
        assert "Mostra le altre ricette (1) →" in testo               # la card resta raggiungibile
        assert "mai inventato" not in testo and "(L1)" not in testo
    finally:
        ctx.close()
