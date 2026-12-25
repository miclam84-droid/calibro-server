"""PR food-cost-piatto — food cost di un piatto per tutti (pilastro «food cost», decisione del 23/12).

Il giro in produzione del 23/12 (passo 8): un utente nuovo non arrivava a un numero. Nessun
calcolatore dedicato; nel Menu le grammature scritte nella voce erano ignorate («serve una
preparazione profilata con le dosi»).

Qui, senza browser e senza database:
1. il motore (motore.food_cost_piatto): casi fatti a mano, arrotondamento metà-in-su, scarto,
   unità €/kg €/l €/pezzo, porzioni, IVA inclusa/esclusa, totale parziale dichiarato;
2. la forma di prima ({nome, grammi, prezzo_kg} + prezzo_vendita) dà gli stessi numeri di prima;
3. valori impossibili rifiutati con un messaggio (IT/EN/ES), come negli altri calcolatori;
4. /calcola con il food cost nelle tre lingue, senza AI;
5. le grammature scritte a mano (food_cost_testo) e il food cost del Menu che le usa, riga per
   riga, con «prezzo mancante» e totale parziale dichiarato;
6. pagina, collegamenti (home, Calcolatori, Quaderno) e testi nelle tre lingue.
Il percorso completo nel browser è in tests/test_food_cost_piatto_playwright.py."""
import math
import os
import re

import flask
import pytest

import motore as M
import regole_uniche as R
from food_cost_testo import grammature_da_testo, ha_grammature
from js_funzioni import RADICE, leggi

NAN, INF = float("nan"), float("inf")


def _fc(ingr, **kw):
    return M.esegui("food_cost_piatto", dict({"ingredienti": ingr}, **kw), "it")


# ── 1. casi fatti a mano ────────────────────────────────────────────────────────

SPAGHETTI = [  # il piatto del giro del 23/12, con prezzi d'esempio scritti dall'utente
    {"nome": "spaghetti", "quantita": 100, "prezzo": 1.20, "unita_prezzo": "kg"},   # 0,12
    {"nome": "pomodoro", "quantita": 150, "prezzo": 2.00, "unita_prezzo": "kg"},    # 0,30
    {"nome": "olio extravergine d'oliva", "quantita": 10, "prezzo": 9.00},          # 0,09
    {"nome": "basilico", "quantita": 3, "prezzo": 20.00},                           # 0,06
    {"nome": "sale", "quantita": 2, "prezzo": 0.50},                                # 0,001
]


def test_caso_a_mano_spaghetti_iva_inclusa():
    r = _fc(SPAGHETTI, porzioni=1, prezzo_vendita=10, iva_inclusa=True, iva_perc=10)
    assert "errore" not in r, r
    assert [v["costo"] for v in r["voci"]] == [0.12, 0.3, 0.09, 0.06, 0.001]
    assert r["costo_totale"] == 0.57 and r["costo_porzione"] == 0.57       # 0,571 → 0,57
    assert r["prezzo_netto"] == 9.09                                         # 10 ÷ 1,10
    assert r["food_cost_perc"] == 6.3                                        # 0,571 ÷ 9,0909 = 6,28%
    assert r["margine_lordo"] == 8.52                                        # 9,0909 − 0,571
    assert r["parziale"] is False and r["righe_contate"] == 5
    assert "DPR 633/1972" in r["fonte"] and "n. 121" in r["fonte"]
    assert r["dentro_bersaglio"] is True and r["bersaglio_max"] == R.FOOD_COST_SOGLIA_ALTA


def test_caso_a_mano_porzioni_pezzi_litri_iva_esclusa():
    r = _fc([{"nome": "limone", "quantita": 2, "prezzo": 0.30, "unita_prezzo": "pz"},     # 0,60
             {"nome": "latte", "quantita": 250, "prezzo": 1.20, "unita_prezzo": "l"}],    # 0,30
            porzioni=3, prezzo_vendita=3, iva_inclusa=False)
    assert r["costo_totale"] == 0.9 and r["costo_porzione"] == 0.3 and r["porzioni"] == 3
    assert r["prezzo_netto"] == 3.0 and r["food_cost_perc"] == 10.0 and r["margine_lordo"] == 2.7
    assert "3 porzioni" in r["spiegazione"] and "€0.30 a porzione" in r["spiegazione"]


def test_caso_a_mano_scarto():
    # 200 g usati, scarto 60% (carciofi puliti): si comprano 200 ÷ 0,4 = 500 g → 500 g × 4 €/kg = 2,00 €
    r = _fc([{"nome": "carciofi", "quantita": 200, "prezzo": 4, "scarto_perc": 60}], prezzo_vendita=8,
            iva_inclusa=False)
    v = r["voci"][0]
    assert v["costo"] == 2.0 and v["quantita_acquistata"] == 500.0 and v["scarto_perc"] == 60
    assert r["food_cost_perc"] == 25.0 and r["margine_lordo"] == 6.0


def test_scarto_zero_o_vuoto_non_cambia_niente():
    a = _fc([{"nome": "x", "quantita": 100, "prezzo": 10}])
    b = _fc([{"nome": "x", "quantita": 100, "prezzo": 10, "scarto_perc": ""}])
    c = _fc([{"nome": "x", "quantita": 100, "prezzo": 10, "scarto_perc": 0}])
    assert a["costo_totale"] == b["costo_totale"] == c["costo_totale"] == 1.0
    assert "quantita_acquistata" not in c["voci"][0]


def test_arrotondamento_meta_in_su_come_a_mano():
    # 2,675 € : round() di Python darebbe 2,67 (binario); a mano è 2,68
    assert round(2.675, 2) == 2.67 and M._arr(2.675, 2) == 2.68
    r = _fc([{"nome": "x", "quantita": 1000, "prezzo": 2.675}])
    assert r["costo_totale"] == 2.68 and r["costo_porzione"] == 2.68
    # il food cost % si calcola sui valori NON arrotondati: 1 € in 3 porzioni a 1 € l'una
    r = _fc([{"nome": "x", "quantita": 1000, "prezzo": 1}], porzioni=3, prezzo_vendita=1, iva_inclusa=False)
    assert r["costo_porzione"] == 0.33 and r["food_cost_perc"] == 33.3 and r["margine_lordo"] == 0.67
    # metà in su anche sulla percentuale: 0,1245 € su 1 € = 12,45% → 12,5
    r = _fc([{"nome": "x", "quantita": 1000, "prezzo": 0.1245}], prezzo_vendita=1, iva_inclusa=False)
    assert r["food_cost_perc"] == 12.5
    # rumore dei float: 2,30 ÷ 8 × 100 in binario è 28,749999999999996; a mano è 28,75 → 28,8
    assert 2.3 / 8 * 100 < 28.75 and M._arr(2.3 / 8 * 100, 1) == 28.8
    r = _fc([{"nome": "carciofi", "quantita": 200, "prezzo": 4, "scarto_perc": 60},
             {"nome": "limone", "quantita": 1, "prezzo": 0.3, "unita_prezzo": "pz"}], prezzo_vendita=8, iva_inclusa=False)
    assert r["costo_porzione"] == 2.3 and r["food_cost_perc"] == 28.8 and r["margine_lordo"] == 5.7


def test_iva_inclusa_senza_aliquota_usa_quella_dichiarata():
    r = _fc([{"nome": "x", "quantita": 1000, "prezzo": 3.3}], prezzo_vendita=11, iva_inclusa=True)
    assert r["iva_perc"] == R.IVA_SOMMINISTRAZIONE_PERC == 10.0
    assert r["prezzo_netto"] == 10.0 and r["food_cost_perc"] == 33.0
    # aliquota diversa scelta dall'utente (es. 22%)
    r = _fc([{"nome": "x", "quantita": 1000, "prezzo": 3}], prezzo_vendita=12.2, iva_inclusa=True, iva_perc=22)
    assert r["prezzo_netto"] == 10.0 and r["food_cost_perc"] == 30.0


def test_soglie_solo_come_riferimento_operativo():
    r = _fc([{"nome": "x", "quantita": 1000, "prezzo": 4}], prezzo_vendita=10, iva_inclusa=False)
    assert r["food_cost_perc"] == 40.0 and r["dentro_bersaglio"] is False and "alto" in r["interpretazione"]
    assert "riferimento operativo" in r["nota"] and "non una soglia universale" in r["nota"]


# ── 1b. totale parziale: mai un prezzo inventato ────────────────────────────────

def test_riga_senza_prezzo_resta_fuori_e_il_totale_e_parziale():
    r = _fc([{"nome": "spaghetti", "quantita": 100, "prezzo": 1.2},
             {"nome": "guanciale", "quantita": 40},                       # prezzo mancante
             {"nome": "pecorino", "prezzo": 9}],                          # quantità mancante
            prezzo_vendita=10, iva_inclusa=False)
    assert r["parziale"] is True and r["righe_contate"] == 1 and r["righe_totali"] == 3
    assert r["ingredienti_senza_prezzo"] == 1 and r["ingredienti_senza_quantita"] == 1
    assert [v["mancante"] for v in r["voci"][1:]] == ["prezzo", "quantita"]
    assert r["voci"][1]["costo"] is None and "prezzo mancante" in r["voci"][1]["nota"]
    assert r["costo_totale"] == 0.12
    # niente food cost «vero» né giudizio a soglie su un costo parziale: solo un minimo, dichiarato
    assert "food_cost_perc" not in r and "margine_lordo" not in r and "dentro_bersaglio" not in r
    assert r["food_cost_perc_minimo"] == 1.2 and r["margine_massimo"] == 9.88
    assert "almeno 1.2%" in r["interpretazione"] and "PARZIALE" in r["spiegazione"]


def test_nessun_prezzo_inventato_dai_riferimenti():
    # il motore del calcolatore non conosce prezzi di riferimento: senza prezzo, niente costo
    r = _fc([{"nome": "spaghetti", "quantita": 100}, {"nome": "pomodoro", "quantita": 150}])
    assert r["costo_totale"] == 0.0 and all(v["costo"] is None for v in r["voci"]) and r["parziale"]


# ── 2. la forma di prima dà gli stessi numeri ──────────────────────────────────

def test_forma_di_prima_invariata():
    r = M.esegui("food_cost_piatto", {"ingredienti": [{"nome": "a", "grammi": 120, "prezzo_kg": 8.5},
                                                      {"nome": "b", "grammi": "30", "prezzo_kg": "2,4"}],
                                      "prezzo_vendita": 12})
    # 120 g × 8,5 = 1,02 ; 30 g × 2,4 = 0,072 → 1,092 → 1,09 ; 1,092/12 = 9,1%
    assert r["costo_totale"] == 1.09 and r["food_cost_perc"] == 9.1 and r["margine_lordo"] == 10.91
    assert r["voci"][0]["prezzo_kg"] == 8.5 and r["voci"][0]["grammi"] == 120
    assert "iva_inclusa" not in r and "prezzo_netto" not in r      # IVA non dichiarata: prezzo com'è
    # chiamata posizionale di chat e adattatori
    r2 = M.food_cost_piatto([{"nome": "a", "grammi": 120, "prezzo_kg": 8.5}], 12)
    assert r2["food_cost_perc"] == 8.5 and r2["costo_totale"] == 1.02


# ── 3. valori impossibili ──────────────────────────────────────────────────────

@pytest.mark.parametrize("ingr,extra", [
    ([{"nome": "x", "quantita": -100, "prezzo": 3}], {}),
    ([{"nome": "x", "quantita": 100, "prezzo": -3}], {}),
    ([{"nome": "x", "quantita": 100, "prezzo": 3, "scarto_perc": -1}], {}),
    ([{"nome": "x", "quantita": 100, "prezzo": 3, "scarto_perc": 100}], {}),
    ([{"nome": "x", "quantita": 100, "prezzo": 3, "scarto_perc": 130}], {}),
    ([{"nome": "x", "quantita": NAN, "prezzo": 3}], {}),
    ([{"nome": "x", "quantita": 100, "prezzo": INF}], {}),
    ([{"nome": "x", "quantita": 100, "prezzo": 3, "scarto_perc": "nan"}], {}),
    ([{"nome": "x", "quantita": "cento", "prezzo": 3}], {}),
    ([{"nome": "x", "quantita": 100, "prezzo": 3, "unita_prezzo": "oz"}], {}),
    ([{"nome": "x", "quantita": 100, "prezzo": 3}], {"porzioni": 0}),
    ([{"nome": "x", "quantita": 100, "prezzo": 3}], {"porzioni": -2}),
    ([{"nome": "x", "quantita": 100, "prezzo": 3}], {"porzioni": NAN}),
    ([{"nome": "x", "quantita": 100, "prezzo": 3}], {"prezzo_vendita": 0}),
    ([{"nome": "x", "quantita": 100, "prezzo": 3}], {"prezzo_vendita": -5}),
    ([{"nome": "x", "quantita": 100, "prezzo": 3}], {"prezzo_vendita": 10, "iva_inclusa": True, "iva_perc": 150}),
    ([{"nome": "x", "quantita": 100, "prezzo": 3}], {"prezzo_vendita": 10, "iva_inclusa": True, "iva_perc": -1}),
    ([{"nome": "x", "quantita": 100, "prezzo": 3}], {"prezzo_vendita": 10, "iva_inclusa": True, "iva_perc": INF}),
])
def test_valori_impossibili_rifiutati(ingr, extra):
    r = _fc(ingr, **extra)
    assert r.get("errore"), r
    assert "costo_totale" not in r


@pytest.mark.parametrize("lang,parola", [("it", "Scarto"), ("en", "waste"), ("es", "desperdicio")])
def test_messaggi_dei_controlli_nelle_tre_lingue(lang, parola):
    r = M.esegui("food_cost_piatto", {"ingredienti": [{"nome": "x", "quantita": 1, "prezzo": 1, "scarto_perc": 100}]}, lang)
    assert parola.lower() in r["errore"].lower()
    r = M.esegui("food_cost_piatto", {"ingredienti": [{"nome": "x", "quantita": 1, "prezzo": 1}], "porzioni": 0}, lang)
    assert {"it": "Porzioni", "en": "Portions", "es": "Porciones"}[lang] in r["errore"]


# ── 4. /calcola, tre lingue, niente AI ─────────────────────────────────────────

@pytest.fixture(scope="module")
def client():
    os.environ.setdefault("ADMIN_SECRET", "chiave-di-prova")
    from app import app
    app.config["TESTING"] = True
    return app.test_client()


@pytest.mark.parametrize("lang,attesi", [
    ("it", ("Food cost almeno", "prezzo mancante", "IVA 10% scorporata")),
    ("en", ("Food cost at least", "price missing", "VAT 10% taken out")),
    ("es", ("Food cost de al menos", "falta el precio", "IVA 10% descontado")),
])
def test_calcola_nelle_tre_lingue_senza_ai(client, monkeypatch, lang, attesi):
    import traduzioni
    monkeypatch.setattr(traduzioni, "traduci_dict_dal_vivo", lambda *a, **k: pytest.fail("traduzione AI"))
    r = client.post("/calcola", json={"calcolo": "food_cost_piatto", "lang": lang, "parametri": {
        "ingredienti": [{"nome": "spaghetti", "quantita": 100, "prezzo": 1.2, "unita_prezzo": "kg"},
                        {"nome": "basilico", "quantita": 3, "prezzo": None, "unita_prezzo": "kg"}],
        "porzioni": 1, "prezzo_vendita": 11, "iva_inclusa": True, "iva_perc": 10}})
    d = r.get_json()
    assert r.status_code == 200 and d["lingua"] == lang
    assert attesi[0] in d["interpretazione"] and attesi[1] in d["voci"][1]["nota"] and attesi[2] in d["fonte"]
    assert d["food_cost_perc_minimo"] == 1.2 and d["prezzo_netto"] == 10.0


def test_regole_pubbliche_dicono_le_formule_e_la_fonte_iva(client):
    d = client.get("/v1/regole-calcolo").get_json()
    assert "÷ (1 − scarto%)" in d["food_cost"]["it"] and "DPR 633/1972" in d["food_cost"]["it"]
    assert "waste%" in d["food_cost"]["en"] and "desperdicio%" in d["food_cost"]["es"]
    assert d["costanti"]["iva_somministrazione_perc"] == 10.0


# ── 5. grammature scritte a mano e food cost del Menu ──────────────────────────

def test_grammature_della_voce_del_giro():
    t = "spaghetti 100 g, pomodoro 150 g, olio extravergine d'oliva 10 g, basilico 3 g, sale 2 g"
    assert grammature_da_testo(t) == [
        {"nome": "spaghetti", "quantita": 100.0, "unita": "g"},
        {"nome": "pomodoro", "quantita": 150.0, "unita": "g"},
        {"nome": "olio extravergine d'oliva", "quantita": 10.0, "unita": "g"},
        {"nome": "basilico", "quantita": 3.0, "unita": "g"},
        {"nome": "sale", "quantita": 2.0, "unita": "g"}]


@pytest.mark.parametrize("testo,atteso", [
    ("100g di farina", [{"nome": "farina", "quantita": 100.0, "unita": "g"}]),
    ("burro: 50 g", [{"nome": "burro", "quantita": 50.0, "unita": "g"}]),
    ("zucchero 1,5 kg", [{"nome": "zucchero", "quantita": 1.5, "unita": "kg"}]),   # virgola decimale
    ("2 pz uova", [{"nome": "uova", "quantita": 2.0, "unita": "pz"}]),
    ("gin 5 cl; latte 250 ml\nacqua 1 l", [{"nome": "gin", "quantita": 5.0, "unita": "cl"},
                                           {"nome": "latte", "quantita": 250.0, "unita": "ml"},
                                           {"nome": "acqua", "quantita": 1.0, "unita": "l"}]),
    ("farina 00 100 g", [{"nome": "farina 00", "quantita": 100.0, "unita": "g"}]),
    ("pomodoro, basilico", [{"nome": "pomodoro"}, {"nome": "basilico"}]),      # nessuna dose inventata
    ("", []),
])
def test_grammature_forme_diverse(testo, atteso):
    assert grammature_da_testo(testo) == atteso


def test_ha_grammature():
    assert not ha_grammature([{"nome": "pomodoro"}]) and ha_grammature([{"nome": "x", "quantita": 10}])


def _app_menu(monkeypatch, prezzi_utente=None, cache=None):
    import routes.api as api
    monkeypatch.setattr(api, "_carica_prezzi_cache", lambda: dict(cache or {}))
    monkeypatch.setattr(api, "_carica_prezzi_utente", lambda: dict(prezzi_utente or {}))
    app = flask.Flask("menu_fc_prova")
    app.add_url_rule("/v1/menu/food-cost", "fc", api.menu_food_cost, methods=["POST"])
    return app.test_client()


VOCE_GIRO = {"nome": "Spaghetti al pomodoro", "ingredienti": [],
             "descrizione": "spaghetti 100 g, pomodoro 150 g, olio extravergine d'oliva 10 g, basilico 3 g, sale 2 g"}


def test_menu_legge_le_grammature_della_descrizione(monkeypatch):
    c = _app_menu(monkeypatch)
    v = c.post("/v1/menu/food-cost", json={"voci": [VOCE_GIRO]}).get_json()["voci"][0]
    assert v["grammature_da_descrizione"] is True and v["stato"] == "calcolato"
    # prezzi di riferimento statici (routes/api.py _PREZZI_FC), dichiarati «riferimento»:
    # spaghetti 1,20 · pomodoro 1,20 · olio extravergine 7,50 · basilico 12,00 · sale 0,50 (€/kg)
    assert [r["costo"] for r in v["righe"]] == [0.12, 0.18, 0.075, 0.036, 0.001]
    assert v["costo"] == 0.41 and v["fonte"] == "riferimento" and v["parziale"] is False


def test_menu_riga_senza_prezzo_dichiarata_e_totale_parziale(monkeypatch):
    c = _app_menu(monkeypatch)
    voce = {"nome": "Prova", "descrizione": "spaghetti 100 g, ingrediente inesistente 50 g, katsuobushi 5 g"}
    v = c.post("/v1/menu/food-cost", json={"voci": [voce]}).get_json()["voci"][0]
    assert [r["mancante"] for r in v["righe"]] == [None, "prezzo", "prezzo"]
    # 1 riga su 3 col prezzo: sotto la soglia di onestà (≥ 2 righe e ≥ 50%) niente costo del piatto…
    assert v["costo"] is None and v["stato"] == "prezzi_insufficienti"
    # …ma il totale parziale delle sole righe con prezzo è dichiarato come tale
    assert v["costo_parziale"] == 0.12 and v["parziale"] is True and v["righe_con_costo"] == 1


def test_menu_usa_il_tuo_listino(monkeypatch):
    c = _app_menu(monkeypatch, prezzi_utente={"spaghetti": 2.0, "pomodoro": 3.0})
    v = c.post("/v1/menu/food-cost", json={"voci": [VOCE_GIRO]}).get_json()["voci"][0]
    assert v["righe"][0]["fonte"] == "tuo" and v["righe"][0]["costo"] == 0.2 and v["fonte"] == "misto"


def test_menu_dosi_delle_preparazioni_vincono_sulla_descrizione(monkeypatch):
    c = _app_menu(monkeypatch)
    voce = {"nome": "Risotto", "descrizione": "riso 999 g",
            "ingredienti": [{"nome": "riso", "quantita": 320, "unita": "g"}, {"nome": "burro", "quantita": 40, "unita": "g"}]}
    v = c.post("/v1/menu/food-cost", json={"voci": [voce]}).get_json()["voci"][0]
    assert v["grammature_da_descrizione"] is False and v["righe"][0]["quantita"] == 320


def test_menu_senza_dosi_resta_senza_grammature(monkeypatch):
    c = _app_menu(monkeypatch)
    j = c.post("/v1/menu/food-cost", json={"voci": [{"nome": "Margherita", "descrizione": "pomodoro, mozzarella"},
                                                    "non una voce"]}).get_json()
    assert j["n_voci"] == 1 and j["voci"][0]["stato"] == "senza_grammature" and j["voci"][0]["costo"] is None


def test_planner_invariato_dal_dettaglio_per_riga():
    import routes.api as api
    fc = api._food_cost_da_ingredienti([{"nome": "riso", "quantita": 320, "unita": "g"},
                                        {"nome": "burro", "quantita": 40, "unita": "g"}], 4, {}, {})
    # 0,32 × 2,80 + 0,04 × 5,50 = 0,896 + 0,22 = 1,116 ÷ 4 = 0,279 → 0,28 (come prima)
    assert fc["costo_porzione"] == 0.28 and fc["validi"] == 2 and fc["mancanti"] == 0 and len(fc["righe"]) == 2


# ── 6. pagina, collegamenti, testi ─────────────────────────────────────────────

def test_pagina_servita(client):
    r = client.get("/banco/food-cost")
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "Food cost di un piatto" in html and "/calcola" in html
    assert "/v1/listino" in html and "/v1/quaderno2/salva" in html and "no-store" in r.headers["Cache-Control"]


def test_home_e_calcolatori_portano_al_food_cost():
    home = leggi("templates/home-nuova.html")
    assert re.search(r'<a class="c4 c4-largo" href="/banco/food-cost"><span class="c4-n" data-i18n="c4_fc">', home)
    calc = leggi("templates/banco-calcolatori.html")
    assert 'href="/banco/food-cost" id="card-food-cost"' in calc and "food cost di un piatto" in calc
    assert "m[1]==='food_cost_piatto'" in calc


def test_quaderno_riapre_il_calcolo():
    q = leggi("templates/quaderno-nuovo.html")
    assert "'food_cost_piatto':" in q and "/banco/food-cost?ric=" in q and "function fcPiattoDa" in q


def test_menu_manda_la_descrizione_e_porta_al_calcolatore():
    js = leggi("static/menu-nuovo.js")
    assert 'descrizione: v.descrizione || ""' in js and '"/banco/food-cost#d="' in js
    assert "serve una preparazione profilata con le dosi\"" not in js


@pytest.mark.parametrize("file", ["templates/banco-food-cost.html"])
def test_testi_della_pagina_nelle_tre_lingue(file):
    html = leggi(file)
    blocco = html[html.index("window.I18N_DICT"):html.index("</script>", html.index("window.I18N_DICT"))]
    chiavi = re.findall(r"^\s{2}(\w+):\{", blocco, re.M)
    assert len(chiavi) > 20
    for k in chiavi:
        riga = blocco[blocco.index("  %s:{" % k):]
        riga = riga[:riga.index("},\n") if "},\n" in riga else len(riga)]
        for lingua in ("it:", "en:", "es:"):
            assert lingua in riga, (k, lingua)
    js = html[html.index("var T = {"):html.index("function L(o, kv)")]
    for k, corpo in re.findall(r"^\s{2}(\w+):(\{.*?\}),?$", js, re.M):
        for lingua in ("it:", "en:", "es:"):
            assert lingua in corpo, (k, lingua)
    # data-i18n usati nella pagina: tutti nel dizionario
    for k in set(re.findall(r'data-i18n(?:-html|-ph|-aria)?="(\w+)"', html)):
        assert k in chiavi, k


# ── 7. riserva del revisore 25/12: il 10% IVA non è un'aliquota universale ─────
# «Il 10% IVA non deve essere interpretato come aliquota universale: deve essere sempre
# modificabile e dichiarata in relazione alla tipologia di operazione.»

IVA_TESTI = {  # lingua → pezzi che devono esserci accanto all'IVA (pagina e risultato)
    "it": ("tipica della somministrazione", "DPR 633/1972", "dipende dal tipo di operazione", "consulente"),
    "en": ("typical", "DPR 633/1972", "depends on the kind of transaction", "accountant"),
    "es": ("típico del servicio de comidas y bebidas", "DPR 633/1972", "depende de la operación", "asesor"),
}


def _blocco_iva_fonte(html):
    i = html.index("  iva_fonte:{")
    return html[i:html.index("},\n", i)]


@pytest.mark.parametrize("lang", ["it", "en", "es"])
def test_pagina_dichiara_10_tipico_non_universale(lang):
    html = leggi("templates/banco-food-cost.html")
    blocco = _blocco_iva_fonte(html)
    testo = re.search(r'\b%s:"([^"]+)"' % lang, blocco).group(1)
    for pezzo in IVA_TESTI[lang] + ("10%", "n. 121" if lang != "en" else "no. 121"):
        assert pezzo in testo, (lang, pezzo)
    # nessuna aliquota diversa elencata senza fonte: l'unico numero percentuale è il 10%
    assert re.findall(r"\d+\s?%", testo) == ["10%"]
    if lang == "it":   # il testo IT è anche quello scritto nell'HTML (prima del cambio lingua)
        assert 'data-i18n="iva_fonte">' + testo + "</p>" in html


@pytest.mark.parametrize("lang", ["it", "en", "es"])
def test_risultato_dichiara_10_tipico_non_universale(client, lang):
    r = client.post("/calcola", json={"calcolo": "food_cost_piatto", "lang": lang, "parametri": {
        "ingredienti": [{"nome": "x", "quantita": 1000, "prezzo": 3}],
        "porzioni": 1, "prezzo_vendita": 12.2, "iva_inclusa": True, "iva_perc": 22}})
    d = r.get_json()
    assert r.status_code == 200
    for pezzo in IVA_TESTI[lang]:
        assert pezzo in d["fonte"], (lang, pezzo)
    # l'aliquota usata è quella scritta dall'utente (22), il 10% resta solo «proposto»
    assert d["iva_perc"] == 22 and d["prezzo_netto"] == 10.0
    assert ("22%" in d["fonte"]) and ("10%" in d["fonte"])


def test_regole_pubbliche_dichiarano_iva_non_universale(client):
    d = client.get("/v1/regole-calcolo").get_json()
    assert "non universale" in d["food_cost"]["it"] and "consulente" in d["food_cost"]["it"]
    assert "not universal" in d["food_cost"]["en"] and "accountant" in d["food_cost"]["en"]
    assert "no universal" in d["food_cost"]["es"] and "asesor" in d["food_cost"]["es"]


@pytest.mark.parametrize("iva,netto,fc", [
    (10, 10.0, 30.0),       # 11 ÷ 1,10
    (22, 9.02, 33.3),       # 11 ÷ 1,22 = 9,016…
    (4, 10.58, 28.4),       # 11 ÷ 1,04 = 10,576…
    (0, 11.0, 27.3),        # aliquota zero: il prezzo resta quello
])
def test_aliquota_scelta_cambia_il_risultato(iva, netto, fc):
    r = _fc([{"nome": "x", "quantita": 1000, "prezzo": 3}], prezzo_vendita=11, iva_inclusa=True, iva_perc=iva)
    assert r["iva_perc"] == iva and r["prezzo_netto"] == netto and r["food_cost_perc"] == fc
    assert r["margine_lordo"] == round(netto - 3, 2)


def test_aliquota_modificabile_nella_pagina_e_nel_salvataggio():
    html = leggi("templates/banco-food-cost.html")
    campo = re.search(r'<input id="iva_perc"[^>]*>', html).group(0)
    assert "readonly" not in campo and "disabled" not in campo and 'value="10"' in campo
    # il valore scritto va al calcolo, nel Quaderno e torna quando si riapre
    assert "iva_perc: (pv.valore!=null && ivaSi) ? iva.valore : null" in html
    assert "iva_perc: ultimo.parametri.iva_perc}" in html
    assert "if(si.iva_perc!=null) $('iva_perc').value = fmtIn(si.iva_perc);" in html


def test_menu_non_impone_aliquota():
    # il Menu calcola solo il costo (nessun prezzo netto, nessuna IVA): l'aliquota si sceglie nel
    # calcolatore, dove il link del Menu porta righe e prezzo ma non un'aliquota fissa
    js = leggi("static/menu-nuovo.js")
    assert not re.search(r"\biva\b|iva_perc|\bvat\b", js, re.I)
