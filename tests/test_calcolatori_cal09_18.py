"""C3, seconda parte: voci CAL09-CAL18 del registro del 14/12, Brix → grado potenziale (OIV), la chat
allineata alla regola unica del lievito e la lingua dei calcolatori.

Ogni test controlla una cosa che il codice di prima (ramo calcolatori-coerenti, PR #832) sbagliava.
Niente rete, niente database di produzione, niente AI."""
import os
import re

import pytest

import motore as M
import motore_cocktail
import motore_gelato
import motore_panificazione as P
import regole_uniche as R

RADICE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _leggi(rel):
    with open(os.path.join(RADICE, rel), encoding="utf-8") as f:
        return f.read()


@pytest.fixture(scope="module")
def client():
    os.environ.setdefault("ADMIN_SECRET", "chiave-di-prova")
    from app import app
    app.config["TESTING"] = True
    return app.test_client()


@pytest.fixture
def senza_ai(monkeypatch):
    """Qualunque traduzione dal vivo o chiamata AI fa fallire il test."""
    import ai_gateway
    import traduzioni

    def vietato(*a, **k):
        raise AssertionError("chiamata AI/traduzione dal vivo nei calcolatori")
    monkeypatch.setattr(traduzioni, "traduci_dict_dal_vivo", vietato)
    monkeypatch.setattr(traduzioni, "traduci", vietato)
    monkeypatch.setattr(ai_gateway, "route_fast", vietato)


SOUR = {"spirit_vol": 50, "spirit_abv": 40, "agrume_vol": 25, "agrume_acid_perc": 6,
        "sciroppo_vol": 20, "sciroppo_brix": 65}


# ════════════════════════════════════════════════════════════════════════════
# CAL09 — valori impossibili rifiutati, valori insoliti segnalati
# ════════════════════════════════════════════════════════════════════════════

# Gli esempi dell'audit del 14/12, più i loro simili.
IMPOSSIBILI = [
    ("estrazione_caffe", {"dose_g": 18, "bevanda_g": 288, "tds_perc": 50}),          # resa 800%
    ("estrazione_caffe", {"dose_g": 18, "bevanda_g": 288, "tds_perc": 120}),         # TDS oltre 100
    ("idratazione_pane", {"farina_g": 1000, "acqua_g": -50}),                        # idratazione −5%
    ("diluizione", {"ingredienti": [{"nome": "x", "vol_ml": 60, "abv_perc": 400}], "dil_perc": 20}),  # 168%
    ("bilanciamento_sour", dict(SOUR, spirit_abv=400)),
    ("pareggia_acidita", {"vol_ml": 100, "acido_cur_perc": 6, "acido_tgt_perc": 160}),
    ("resa_calo_peso", {"peso_crudo_g": 1000, "costo_kg": 12, "calo_perc": 100}),
    ("brix_to_abv", {"brix": 120}),
    ("conversione_teglie", {"base1_cm": -30, "alt1_cm": 40, "base2_cm": 20, "alt2_cm": 30}),
]


@pytest.mark.parametrize("nome,par", IMPOSSIBILI)
def test_cal09_valori_impossibili_nessun_conto(nome, par):
    r = M.esegui(nome, par)
    assert "errore" in r, (nome, r)
    assert not any(k in r for k in ("ey_perc", "abv_finale_perc", "idratazione_perc", "peso_finito_g"))


def test_cal09_resa_oltre_100_spiegata():
    r = M.esegui("estrazione_caffe", {"dose_g": 18, "bevanda_g": 288, "tds_perc": 50})
    assert "oltre il 100%" in r["errore"]


@pytest.mark.parametrize("nome,par,campo", [
    ("idratazione_pane", {"farina_g": 100, "acqua_g": 800}, "idratazione_perc"),
    ("resa_calo_peso", {"peso_crudo_g": 1000, "costo_kg": 12, "calo_perc": 99.9}, "peso_finito_g"),
    ("estrazione_caffe", {"dose_g": 18, "bevanda_g": 300, "tds_perc": 2}, "ey_perc"),        # resa 33%
    ("bilanciamento_sour", dict(SOUR, agrume_acid_perc=12), "abv_finale_perc"),
])
def test_cal09_valori_insoliti_conto_fatto_con_avviso_dichiarato(nome, par, campo):
    r = M.esegui(nome, par)
    assert campo in r and "errore" not in r
    assert r.get("avvisi") and all("Soglia di mestiere" in a for a in r["avvisi"]), r


def test_cal09_valori_normali_nessun_avviso():
    assert "avvisi" not in M.esegui("idratazione_pane", {"farina_g": 1000, "acqua_g": 650})
    assert "avvisi" not in M.esegui("estrazione_caffe", {"dose_g": 15, "bevanda_g": 250, "tds_perc": 1.35})


def test_cal09_messaggio_nella_lingua_chiesta(client):
    par = {"farina_g": 1000, "acqua_g": -50}
    en = client.post("/calcola", json={"calcolo": "idratazione_pane", "parametri": par, "lang": "en"}).get_json()
    es = client.post("/calcola", json={"calcolo": "idratazione_pane", "parametri": par, "lang": "es"}).get_json()
    assert en["errore"] == "«Water» can't be negative."
    assert es["errore"] == "«Agua» no puede ser negativo."


# ════════════════════════════════════════════════════════════════════════════
# CAL10 — nessuna correzione silenziosa (cocktail e planner)
# ════════════════════════════════════════════════════════════════════════════

def test_cal10_cocktail_non_tronca_il_volume(client):
    r = motore_cocktail.progetta_cocktail(90.5, 22, "stirred", 40)
    assert r["proporzioni"]["volume_finale"] == "90.5ml"
    d = client.post("/v1/motore/cocktail", json={"volume_finale_ml": 90.5, "gradazione_voluta": 22,
                                                 "tecnica": "stirred", "gradazione_ingredienti": 40}).get_json()
    assert d["proporzioni"]["volume_finale"] == "90.5ml"


def test_cal10_cocktail_non_alza_la_gradazione_del_distillato():
    r = motore_cocktail.progetta_cocktail(90, 2, "built", 3)
    assert "a 3%" in r["proporzioni"]["parte_alcolica"]        # prima diventava 5% in silenzio


@pytest.mark.parametrize("vol,grad,gi", [(5000, 22, 40), (5, 22, 40), (90, 120, 40), (90, 22, 0), (90, 22, 150)])
def test_cal10_cocktail_fuori_limite_messaggio(vol, grad, gi):
    r = motore_cocktail.progetta_cocktail(vol, grad, "stirred", gi, lang="it")
    assert "errore" in r and "proporzioni" not in r


@pytest.mark.parametrize("campo,valore", [("n_panetti", 300), ("n_panetti", 6.5), ("n_panetti", 0),
                                          ("peso_panetto", 5000), ("temp_ambiente", 50),
                                          ("ore_lievitazione", 200), ("idratazione", 130)])
def test_cal10_planner_fuori_limite_messaggio_non_correzione(campo, valore):
    par = dict(tipo="pane", n_panetti=6, peso_panetto=280)
    par[campo] = valore
    r = P.progetta(**par)
    assert "errore" in r and "dosi" not in r, (campo, valore, r)


def test_cal10_planner_rotta_non_tronca(client):
    d = client.post("/v1/motore/panificazione", json={"tipo": "pane", "n_panetti": 6.5, "peso_panetto": 280}).get_json()
    assert "errore" in d and "intero" in d["errore"]
    d = client.post("/v1/motore/panificazione", json={"tipo": "pane", "n_panetti": 300, "peso_panetto": 280,
                                                       "lang": "en"}).get_json()
    assert d["errore"].startswith("«Dough balls» must be between 1 and 200")


def test_cal10_limiti_dichiarati_in_un_solo_posto():
    for f in ("motore_panificazione.py", "motore_cocktail.py"):
        testo = _leggi(f)
        assert not re.search(r"max\(\s*\d+(\.\d+)?\s*,\s*min\(", testo), f


# ════════════════════════════════════════════════════════════════════════════
# CAL11 — sour: tre numeri veri, nessun verdetto senza fonte
# ════════════════════════════════════════════════════════════════════════════

def test_cal11_zucchero_in_g_per_100_ml_non_brix_e_niente_verdetto():
    r = M.esegui("bilanciamento_sour", SOUR)
    assert "brix_finale" not in r and "verdetto" not in r
    assert "equilibrio —" not in r["spiegazione"]
    vf = (50 + 25 + 20) * (1 + R.DILUIZIONE_TECNICA["shaken"] / 100)
    atteso = 20 * R.densita_sciroppo(65) * 0.65 / vf * 100
    assert r["zucchero_g_100ml"] == round(atteso, 1)
    assert "USDA" in r["fonte"] and "g/100 ml" in r["nota"]


def test_cal11_densita_sciroppo_dalla_tabella_usda():
    # righe della tabella USDA AMS Appendix XV (peso specifico 20/20 °C), × densità dell'acqua a 20 °C
    assert abs(R.densita_sciroppo(50) - 1.23202 * 0.99820) < 1e-9
    assert abs(R.densita_sciroppo(65) - 1.31905 * 0.99820) < 1e-9
    assert abs(R.densita_sciroppo(66.7) / 0.99820 - 1.32945) < 0.0005     # riga 66,7 interpolata


# ════════════════════════════════════════════════════════════════════════════
# CAL12 — napoletana dal disciplinare STG; temperatura dell'acqua con il prefermento
# ════════════════════════════════════════════════════════════════════════════

def test_cal12_napoletana_dal_disciplinare_stg():
    tp = P.TIPI["pizza_napoletana"]
    assert tp["idratazione"] == 55.6 and tp["W"] == "220-380" and tp["temp_finale"] == 25.0
    assert tp["sale"] == 2.8
    r = P.progetta("pizza_napoletana", 6, 250)
    assert "55.6%" in r["obiettivo"] and "97/2010" in r["fonte_parametri"]
    assert r["temp_finale_impasto"] == 25.0


def test_cal12_chat_e_planner_stessa_napoletana():
    import grounding_bar_bakery as G
    f = G.FORMULE_PANE["pizza napoletana"]
    assert "W 220-380" in f["formula"] and "acqua 55.6%" in f["formula"] and "0.17%" in f["formula"]
    assert "97/2010" in f["nota"] and "8-24h" not in f["nota"] and "W260-320" not in f["formula"]


def test_cal12_temperatura_acqua_con_il_prefermento():
    assert R.temp_acqua(24, 20, 22) == 24 * 3 - 20 - 22 - 6
    assert R.temp_acqua(24, 20, 22, 18) == 24 * 4 - 20 - 22 - 18 - 6
    diretto = P.progetta("pane", 6, 280, metodo="diretto", temp_ambiente=22, temp_farina=20)
    biga = P.progetta("pane", 6, 280, metodo="biga", temp_ambiente=22, temp_farina=20)
    assert diretto["temperatura_acqua"] == R.temp_acqua(24, 20, 22)
    assert biga["temperatura_acqua"] == R.temp_acqua(24, 20, 22, P.PREFERMENTO_ORE_T["biga"][1])
    assert "stima" in R.NOTA_TEMP_ACQUA.lower() or "mestiere" in R.NOTA_TEMP_ACQUA


# ════════════════════════════════════════════════════════════════════════════
# CAL13 — densità e calo
# ════════════════════════════════════════════════════════════════════════════

def test_cal13_niente_pezzi_di_parola(client):
    import routes.misura_quantita as Q
    assert Q._cerca(Q.DENSITA, "ginger beer") == (None, None)       # prima: gin, 0,94
    assert Q._cerca(Q.DENSITA, "latte di cocco") == (None, None)    # prima: latte
    assert Q._cerca(Q.DENSITA, "sciroppo") == (None, None)          # prima: il primo sciroppo
    assert Q._cerca(Q.DENSITA, "olio extravergine")[0] == "olio"
    assert Q._cerca(Q.DENSITA, "rum scuro")[0] == "rum"
    assert Q._cerca(Q.CALO, "arrosto di vitello", legami=set())[0] == "arrosto"
    r = client.get("/v1/converti-quantita?valore=100&da=ml&a=g&ingrediente=ginger%20beer")
    assert r.status_code == 404


def test_cal13_sciroppo_con_il_rapporto_e_la_fonte(client):
    import routes.misura_quantita as Q
    assert "sciroppo di zucchero" not in Q.DENSITA
    assert Q.DENSITA["sciroppo di zucchero 1:1"] == round(R.densita_sciroppo(50), 2) == 1.23
    assert Q.DENSITA["sciroppo di zucchero 2:1"] == round(R.densita_sciroppo(200 / 3), 2) == 1.33
    d = client.get("/v1/converti-quantita?valore=100&da=ml&a=g&ingrediente=sciroppo%20di%20zucchero%202:1").get_json()
    assert d["valore_out"] == 133.0 and "USDA" in d["provenienza"]["fonte"]
    r = client.get("/v1/converti-quantita?valore=100&da=ml&a=g&ingrediente=sciroppo%20di%20zucchero")
    assert r.status_code == 404 and "1:1" in r.get_json()["errore"]


def test_cal13_calo_senza_segno_doppio():
    html = _leggi("templates/banco-conversioni.html")
    assert "Math.abs(j.variazione_pct)" in html and "segno+esc(j.variazione_pct)" not in html


# ════════════════════════════════════════════════════════════════════════════
# CAL14 — glucosio del gelato
# ════════════════════════════════════════════════════════════════════════════

def test_cal14_pac_del_glucosio_coerente_col_suo_de():
    g = motore_gelato.ZUCCHERI["sciroppo_glucosio"]
    assert g["pac"] == R.pac_glucosio(g["de"]) == 76.0
    # il modello ritrova il destrosio della tabella: 190
    assert R.pac_glucosio(100) == motore_gelato.ZUCCHERI["destrosio"]["pac"] == 190
    assert "DE~60" not in _leggi("motore_gelato.py")
    r = motore_gelato.progetta_gelato(mix_zuccheri={"saccarosio": 0.7, "sciroppo_glucosio": 0.3})
    assert "non verificata" in r["mix_zuccheri"]["nota"]


# ════════════════════════════════════════════════════════════════════════════
# CAL15 — food cost: una scala sola
# ════════════════════════════════════════════════════════════════════════════

@pytest.mark.parametrize("pct", [20, 29.9, 30, 33, 34, 34.9, 35, 40])
def test_cal15_finestra_e_giudizio_dalla_stessa_scala(pct):
    r = M.esegui("food_cost_piatto", {"ingredienti": [{"nome": "x", "grammi": 1000, "prezzo_kg": pct}],
                                      "prezzo_vendita": 100})
    assert r["food_cost_perc"] == pct
    alto = pct >= R.FOOD_COST_SOGLIA_ALTA
    assert r["dentro_bersaglio"] is (not alto)
    assert ("alto" in r["interpretazione"]) is alto
    assert r["bersaglio_max"] == R.FOOD_COST_SOGLIA_ALTA and "stima di mestiere" in r["nota"]


def test_cal15_resa_calo_stessa_scala():
    r = M.esegui("resa_calo_peso", {"peso_crudo_g": 1000, "costo_kg": 34, "calo_perc": 0,
                                    "prezzo_vendita": 10, "porzioni": 10})
    assert r["food_cost_perc"] == 34.0 and r["food_cost_giudizio"] == "medio"


# ════════════════════════════════════════════════════════════════════════════
# CAL16 — teglie tonde e spessore dichiarato
# ════════════════════════════════════════════════════════════════════════════

def test_cal16_teglia_tonda_e_spessore():
    import math
    r = M.esegui("conversione_teglie", {"forma1": "tonda", "base1_cm": 28, "forma2": "rettangolare",
                                        "base2_cm": 20, "alt2_cm": 30})
    assert r["area_partenza_cm2"] == round(math.pi * 14 ** 2, 1)
    assert r["coefficiente"] == round(600 / (math.pi * 196), 3)
    assert "spessore" in r["nota"]
    r2 = M.esegui("conversione_teglie", {"base1_cm": 30, "alt1_cm": 40, "base2_cm": 20, "alt2_cm": 30})
    assert r2["coefficiente"] == 0.5 and "spessore" in r2["nota"]


# ════════════════════════════════════════════════════════════════════════════
# CAL17 — scalatore: lievito fresco dalla regola unica
# ════════════════════════════════════════════════════════════════════════════

def test_cal17_scalatore_lievito_fresco_dalla_regola():
    r = M.esegui("scalatore_impasto", {"peso_totale_g": 1000})
    g = r["grammature"]
    assert "lievito" not in g and "lievito_fresco" in g
    assert g["lievito_fresco"] == round(r["farina_g"] * R.LIEVITO_BASE_PCT / 100, 1)
    assert "FRESCO" in r["nota"] and "secco" in r["nota"]


# ════════════════════════════════════════════════════════════════════════════
# CAL18 — diciture di autorità
# ════════════════════════════════════════════════════════════════════════════

def test_cal18_niente_formule_verificate():
    assert "formule fisiche/chimiche verificate" not in _leggi("routes/chat.py")
    assert "verificate" not in _leggi("templates/banco-calcolatori.html")


# ════════════════════════════════════════════════════════════════════════════
# Brix → grado alcolico potenziale: tabella OIV
# ════════════════════════════════════════════════════════════════════════════

def test_brix_dalla_tabella_oiv_non_da_0_59():
    r = M.esegui("brix_to_abv", {"brix": 22})
    assert r["abv_potenziale_perc"] == 12.8 and r["zuccheri_g_l"] == 214.7    # OIV: 214,7 g/l, 12,76% vol
    assert "efficienza" not in r and "dentro_bersaglio" not in r and "interpretazione" not in r
    assert "OIV-MA-AS2-02" in r["fonte"] and "20 °C" in r["nota"] and "potenziale" in r["nota"]


@pytest.mark.parametrize("brix,abv_oiv", [(15.5, 8.42), (22.3, 12.97), (10.0, 4.89), (30.0, 18.36)])
def test_brix_interpolazione_coincide_con_le_righe_a_0_1(brix, abv_oiv):
    # righe a 0,1 °Bx della Tabella II OIV-MA-AS2-02 (lette sul PDF il 23/12/2026)
    assert abs(R.alcol_potenziale_oiv(brix)["abv"] - abv_oiv) <= 0.01


@pytest.mark.parametrize("brix", [5, 9.9, 30.1, 40])
def test_brix_fuori_dalla_tabella_nessun_numero(brix):
    r = M.esegui("brix_to_abv", {"brix": brix})
    assert "errore" in r and "abv_potenziale_perc" not in r


# ════════════════════════════════════════════════════════════════════════════
# Chat: i numeri di lievitazione vengono dalla regola unica
# ════════════════════════════════════════════════════════════════════════════

def test_chat_lievito_dei_prefermenti_dalla_regola_unica():
    import grounding_bar_bakery as G
    m = G.METODI_LIEVITAZIONE
    assert "1% lievito su biga" not in m["biga"]["lievito"] and "0.1% a 12-15h" not in m["poolish"]["lievito"]

    def tra(testo, x):
        a, b = (float(v) for v in re.match(r"([\d.]+)-([\d.]+)%", testo).groups())
        return a - 0.005 <= x <= b + 0.005
    # la dose del planner (biga 17 h a 18 °C, poolish 14 h a 20 °C) cade nell'intervallo detto alla chat
    for metodo, chiave in (("biga", "biga"), ("poolish", "poolish")):
        ore, t = P.PREFERMENTO_ORE_T[metodo]
        assert tra(m[chiave]["lievito"], R.dose_lievito_pct([(ore, t)])["pct"]), m[chiave]
    assert tra(m["diretta"]["lievito"], R.dose_lievito_pct([(3, 24)])["pct"])
    piano = P._piano_fermentazione(24, 48, "diretto")[1]
    assert tra(m["freddo"]["lievito"], R.dose_lievito_pct(piano)["pct"])


def test_chat_niente_attribuzione_a_hamelman():
    assert "Hamelman" not in _leggi("grounding_bar_bakery.py")


def test_chat_comportamento_invariato_tranne_i_numeri():
    import grounding_bar_bakery as G
    note = G.grounding_per_richiesta("una biga per la ciabatta", "panificazione")
    assert any(n.startswith("LIEVITAZIONE BIGA: 16-18h a 18°C, ") for n in note)
    assert any(n.startswith("FORMULA CIABATTA: ") for n in note)


# ════════════════════════════════════════════════════════════════════════════
# Lingua: i calcolatori rispondono in EN/ES senza AI
# ════════════════════════════════════════════════════════════════════════════

PAGINA = {
    "idratazione_pane": {"farina_g": 1000, "acqua_g": 650},
    "conversione_teglie": {"forma1": "rettangolare", "base1_cm": 30, "alt1_cm": 40, "forma2": "tonda",
                           "base2_cm": 26, "alt2_cm": None},
    "bilanciamento_sour": SOUR,
    "pareggia_acidita": {"vol_ml": 100, "acido_cur_perc": 5, "acido_tgt_perc": 6},
    "estrazione_caffe": {"metodo": "filtro", "dose_g": 18, "bevanda_g": 288, "tds_perc": 1.3},
    "q10_fermentazione": {"tempo_base_h": 8, "temp_ref_c": 22, "temp_reale_c": 26},
    "temperatura_servizio_vino": {"tipo_vino": "bianco", "temp_attuale_c": 20, "metodo": "secchiello"},
    "brix_to_abv": {"brix": 22},
    "resa_calo_peso": {"peso_crudo_g": 1000, "costo_kg": 12, "calo_perc": 25},
}
PAROLE_ITALIANE = re.compile(r"\b(della|dello|nella|nel|il|gli|che|con|di|è|più|stima di mestiere|fonte)\b")


@pytest.mark.parametrize("lang", ["en", "es"])
@pytest.mark.parametrize("nome", list(PAGINA))
def test_lingua_risultati_della_pagina_senza_italiano_e_senza_ai(client, senza_ai, nome, lang):
    d = client.post("/calcola", json={"calcolo": nome, "parametri": PAGINA[nome], "lang": lang}).get_json()
    assert "errore" not in d, d
    assert d["lingua"] == lang
    for campo in ("interpretazione", "leva_azione", "spiegazione", "nota", "fonte", "direzione", "fascia"):
        testo = d.get(campo)
        if not isinstance(testo, str):
            continue
        # i nomi propri delle fonti (titoli, autori) restano come sono: li tolgo prima del controllo
        pulito = re.sub(r"«[^»]*»|Salvadó[^,;)]*|Rosso[^,;)]*", "", testo)
        if lang == "en":
            assert not PAROLE_ITALIANE.search(pulito), (nome, campo, testo)
        else:
            assert not re.search(r"\b(della|dello|nella|nel|il|gli|che|più|stima di mestiere)\b", pulito), (nome, campo, testo)


def test_lingua_italiano_invariato_per_la_lievitazione(client):
    d = client.post("/calcola", json={"calcolo": "q10_fermentazione", "parametri": {
        "tempo_base_h": 4, "temp_ref_c": 24, "temp_reale_c": 16}}).get_json()
    assert d["spiegazione"] == ("A 16°C (8°C più freddo del riferimento — lievitazione più lenta), "
                                "la lievitazione dura circa 8 h invece di 4 h a 24°C.")


def test_lingua_la_pagina_la_manda_e_ricalcola_al_cambio():
    html = _leggi("templates/banco-calcolatori.html")
    assert "lang:(window._lang||'it')" in html
    assert "if(ultimoRisultato) calcola();" in html


def test_regole_nuove_esposte_alle_pagine(client):
    d = client.get("/v1/regole-calcolo").get_json()
    for k in ("sour", "brix", "teglie", "food_cost", "controlli"):
        assert set(d[k]) == {"it", "en", "es"}, k
    assert "OIV-MA-AS2-02" in d["brix"]["it"]
    assert d["costanti"]["oiv_brix"] == [10.0, 30.0]
    assert d["costanti"]["napoletana_stg"]["idratazione"] == 55.6


# ════════════════════════════════════════════════════════════════════════════
# Dati nel database: solo un elenco in sola lettura, per un lotto separato
# ════════════════════════════════════════════════════════════════════════════

def test_elenco_dati_db_solo_lettura():
    sql = _leggi("sql/C3_dati_calcolatori_ELENCO_SOLA_LETTURA.sql")
    codice = "\n".join(l.split("--", 1)[0] for l in sql.splitlines())
    assert "BEGIN TRANSACTION READ ONLY;" in codice and codice.strip().endswith("ROLLBACK;")
    assert not re.search(r"\b(UPDATE|DELETE|INSERT|ALTER|DROP|TRUNCATE|CREATE|GRANT|COMMIT)\b", codice, re.I)


from test_cancella_account import pg  # noqa: E402,F401  (fixture: Postgres locale usa-e-getta)


def test_elenco_dati_db_trova_le_righe_dello_snapshot_e_non_scrive(pg):
    """Le righe sono quelle viste nello snapshot GET del 19/12 (docs/sprint5/dati-audit), su un
    Postgres locale usa-e-getta. Nessun accesso alla produzione."""
    import json
    psycopg2 = pg["psycopg2"]
    base = {k: pg[k] for k in ("host", "port", "user")}
    adm = psycopg2.connect(dbname="postgres", **base); adm.autocommit = True
    adm.cursor().execute("CREATE DATABASE c3_elenco"); adm.close()
    c = psycopg2.connect(dbname="c3_elenco", **base); c.autocommit = True
    cur = c.cursor()
    cur.execute("CREATE TABLE ricette (id TEXT PRIMARY KEY, nome TEXT, numeri JSONB)")
    cur.execute("CREATE TABLE quiz (id SERIAL PRIMARY KEY, fenomeno_id TEXT, tipo TEXT, domanda TEXT)")
    cur.execute("CREATE TABLE quiz_cache (node_id TEXT, lang TEXT, quiz_json TEXT)")
    cur.execute("CREATE TABLE esperimenti_pratici (fenomeno_id TEXT, testo TEXT)")
    cur.execute("CREATE TABLE nodes (id TEXT PRIMARY KEY, type TEXT, name TEXT, data JSONB DEFAULT '{}')")
    cur.execute("INSERT INTO ricette VALUES ('ric-fig-spritz','Spritz',%s), ('ric-negroni-batch','Negroni batch',%s),"
                " ('ric-pane','Pane',%s), ('ric-pizza-napoletana','Pizza napoletana',%s)",
                (json.dumps({"diluzione": "20-25%"}), json.dumps({"abv": "24%", "diluizione": "20-25%"}),
                 json.dumps({"idratazione": "70%"}), json.dumps({"DDT": "24-26 °C"})))
    cur.execute("INSERT INTO quiz (fenomeno_id, tipo, domanda) VALUES ('fen-diluizione','fenomeno','Qual è la percentuale…')")
    cur.execute("INSERT INTO quiz_cache VALUES ('fen-diluizione','it','{\"opzioni\": [\"25-28%\"]}')")
    cur.execute("INSERT INTO esperimenti_pratici VALUES ('fen-diluizione','La diluizione (circa 25-30%) trasforma…')")
    cur.execute("INSERT INTO nodes VALUES ('tec-shake','Tecnica','Shake',%s), ('tec-stir','Tecnica','Stir',%s),"
                " ('ric-iba-angel-face','Protocollo','Angel Face',%s), ('tec-raschiatura-granita','Tecnica','Granita',%s)",
                (json.dumps({"numeri": "Shake 10-15 secondi · diluizione 20-28% · T finale -4/-6°C"}),
                 json.dumps({"numeri": "Stir 20-40 secondi · diluizione 15-22%"}),
                 json.dumps({"bersaglio": {"unita": "gradazione finale; diluizione ~20–25% (dal motore cocktail)"}}),
                 json.dumps({"numeri": "Zuccheri 20-25% (troppo non ghiaccia)"})))
    sql = _leggi("sql/C3_dati_calcolatori_ELENCO_SOLA_LETTURA.sql")
    codice = "\n".join(l.split("--", 1)[0] for l in sql.splitlines())
    trovati = []
    c.autocommit = False
    for stmt in [s.strip() for s in codice.split(";") if s.strip()]:
        cur.execute(stmt)
        if cur.description:
            trovati += [r[0] for r in cur.fetchall()]
    c.rollback()
    assert {"ric-fig-spritz", "ric-negroni-batch", "tec-shake", "tec-stir", "ric-iba-angel-face",
            "ric-pizza-napoletana", "fen-diluizione"} <= set(map(str, trovati)), trovati
    assert "ric-pane" not in trovati and "tec-raschiatura-granita" not in trovati   # niente falsi positivi
    c.close()
