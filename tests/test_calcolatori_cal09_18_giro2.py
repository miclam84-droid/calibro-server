"""#836 secondo giro (revisione completa del 23/12): densità solo saccarosio, OIV limitato al mosto,
napoletana con il riferimento STG originale, provenienza di PAC/POD, planner 5-40 °C contro CTMI 12-32 °C,
NaN e infinito in tutte le validazioni, etichette di food cost e scalatore."""
import math
import os

import pytest

import motore as M
import motore_gelato
import motore_panificazione as P
import regole_uniche as R

NAN, INF = float("nan"), float("inf")


@pytest.fixture(scope="module")
def client():
    os.environ.setdefault("ADMIN_SECRET", "chiave-di-prova")
    from app import app
    app.config["TESTING"] = True
    return app.test_client()


# ── 1. densità: solo saccarosio puro ─────────────────────────────────────────
@pytest.mark.parametrize("nome", ["sciroppo di zucchero 1:1 con miele", "sciroppo di zucchero invertito",
                                  "sciroppo di zucchero di canna 1:1", "sciroppo di zucchero e glucosio 1:1"])
def test_1_preparazioni_con_altri_zuccheri_non_prendono_la_densita_del_saccarosio(client, nome):
    r = client.get("/v1/converti-quantita", query_string={"valore": 100, "da": "ml", "a": "g", "ingrediente": nome})
    assert r.status_code == 404, (nome, r.get_json())


def test_1_sciroppo_puro_dichiara_solo_saccarosio(client):
    d = client.get("/v1/converti-quantita", query_string={"valore": 100, "da": "ml", "a": "g",
                                                          "ingrediente": "sciroppo di zucchero 1:1"}).get_json()
    assert "solo saccarosio" in d["nota"] and "USDA" in d["provenienza"]["fonte"]
    miele = client.get("/v1/converti-quantita", query_string={"valore": 100, "da": "ml", "a": "g",
                                                              "ingrediente": "miele"}).get_json()
    assert "USDA" not in miele["provenienza"]["fonte"] and "solo saccarosio" not in miele["nota"]
    sour = M.esegui("bilanciamento_sour", {"spirit_vol": 50, "spirit_abv": 40, "agrume_vol": 25,
                                           "agrume_acid_perc": 6, "sciroppo_vol": 20, "sciroppo_brix": 65})
    assert "solo saccarosio" in sour["nota"]


# ── 2. OIV: mosto d'uva e condizioni dichiarate ──────────────────────────────
def test_2_oiv_limiti_in_pagina(client):
    r = M.esegui("brix_to_abv", {"brix": 22})
    for frase in ("solo per il mosto d'uva", "non per succhi", "sciroppi", "20 °C", "Tabella I", "tutti gli zuccheri"):
        assert frase in r["nota"], frase
    d = client.get("/v1/regole-calcolo").get_json()["brix"]
    assert "non sciroppi" in d["it"] and "temperatura del rifrattometro" in d["it"]
    assert "not syrups" in d["en"] and "no jarabes" in d["es"]


# ── 3. napoletana: riferimento STG originale, conversione derivata, stima fuori condizioni ──
@pytest.mark.parametrize("ore,t", [(6, 25), (7, 25), (8, 25), (7, 22.5), (7, 27.5)])
def test_3_napoletana_nelle_condizioni_stg_mostra_3_g_per_litro(ore, t):
    r = P.progetta("pizza_napoletana", 6, 250, metodo="diretto", ore_lievitazione=ore, temp_ambiente=t)
    assert r["lievito_riferimento"] == "disciplinare_stg"
    assert r["dosi"]["lievito_fresco"] == round(r["dosi"]["acqua"] / 1000 * 3, 2)
    assert r["dosi"]["lievito_pct"] is None                       # nessuna percentuale «esatta»
    n = r["dosi"]["lievito_nota"]
    assert "3 g di lievito di birra per litro d'acqua" in n and "0.15-0.17%" in n and "conversione derivata" in n


@pytest.mark.parametrize("ore,t", [(8, 22), (8, 18), (5, 25), (10, 25)])
def test_3_napoletana_fuori_condizioni_stima_dichiarata(ore, t):
    r = P.progetta("pizza_napoletana", 6, 250, metodo="diretto", ore_lievitazione=ore, temp_ambiente=t)
    assert r["lievito_riferimento"] == "stima_regola_unica"
    assert r["dosi"]["lievito_pct"] is not None
    assert "stima di mestiere della regola unica, non il valore del disciplinare" in r["note"]


def test_3_napoletana_biga_e_altri_tipi_invariati():
    assert P.progetta("pizza_napoletana", 6, 250, metodo="biga", ore_lievitazione=7,
                      temp_ambiente=25)["lievito_riferimento"] is None
    assert P.progetta("pane", 6, 280, ore_lievitazione=7, temp_ambiente=25)["lievito_riferimento"] is None


def test_3_costanti_e_chat_senza_percentuale_esatta(client):
    assert R.NAPOLETANA_LIEVITO_G_PER_LITRO == 3.0 and R.NAPOLETANA_LIEVITO_PCT_DERIVATO == (0.15, 0.17)
    assert not hasattr(R, "NAPOLETANA_LIEVITO_PCT")
    c = client.get("/v1/regole-calcolo").get_json()["costanti"]["napoletana_stg"]
    assert c["lievito_g_per_litro_acqua"] == 3.0 and c["lievito_pct_derivato"] == [0.15, 0.17]
    import grounding_bar_bakery as G
    f = G.FORMULE_PANE["pizza napoletana"]["formula"]
    assert "3 g per litro d'acqua" in f and "0.15-0.17%" in f and "conversione derivata" in f


# ── 4. PAC/POD: provenienza dichiarata ───────────────────────────────────────
def test_4_provenienza_di_ogni_valore():
    classi = {motore_gelato.DEFINIZIONE, motore_gelato.DERIVAZIONE, motore_gelato.NON_VERIFICATO}
    for nome, z in motore_gelato.ZUCCHERI.items():
        assert set(z["provenienza"]) == {"pac", "pod"}, nome
        assert all(any(v.startswith(c) for c in classi) for v in z["provenienza"].values()), nome
        if nome != "saccarosio":
            assert z["provenienza"]["pod"] == motore_gelato.NON_VERIFICATO, nome   # POD mai consolidato
    for nome in ("destrosio", "zucchero_invertito", "miele"):
        assert motore_gelato.ZUCCHERI[nome]["pac"] == round(100 * R.M_SACCAROSIO / R.M_DESTROSIO) == 190


def test_4_provenienza_nel_risultato():
    r = motore_gelato.progetta_gelato(mix_zuccheri={"saccarosio": 0.7, "sciroppo_glucosio": 0.3})
    assert r["mix_zuccheri"]["provenienza"]["sciroppo_glucosio"]["pod"] == "non verificato"
    assert "non consolidat" in r["mix_zuccheri"]["nota"] and "derivazione teorica" in r["mix_zuccheri"]["nota"]


# ── 5. planner 5-40 °C, CTMI 12-32 °C ────────────────────────────────────────
@pytest.mark.parametrize("metodo", ["diretto", "biga", "poolish"])
@pytest.mark.parametrize("t", [5, 8, 11.9, 32.5, 40])
def test_5_temperatura_accettata_dal_planner_ma_fuori_ctmi(metodo, t):
    r = P.progetta("pane", 6, 280, metodo=metodo, temp_ambiente=t, ore_lievitazione=8)
    assert "errore" not in r and r["dosi"]["lievito_fresco"] is None and r["dosi"]["lievito_pct"] is None
    if metodo == "diretto":
        assert r["note"].startswith("Stima non disponibile a questa temperatura")


def test_5_napoletana_fuori_ctmi_nessun_numero_ne_stg_ne_stima():
    r = P.progetta("pizza_napoletana", 6, 250, ore_lievitazione=7, temp_ambiente=8)
    assert r["dosi"]["lievito_fresco"] is None and r["lievito_riferimento"] is None
    assert "Stima non disponibile a questa temperatura" in r["note"]


# ── 6. NaN e infinito in tutte le validazioni ────────────────────────────────
BASE = {
    "idratazione_pane": {"farina_g": 1000, "acqua_g": 650},
    "estrazione_caffe": {"metodo": "filtro", "dose_g": 18, "bevanda_g": 288, "tds_perc": 1.3},
    "bilanciamento_sour": {"spirit_vol": 50, "spirit_abv": 40, "agrume_vol": 25, "agrume_acid_perc": 6,
                           "sciroppo_vol": 20, "sciroppo_brix": 65, "dil_perc": 38},
    "pareggia_acidita": {"vol_ml": 100, "acido_cur_perc": 5, "acido_tgt_perc": 6},
    "conversione_teglie": {"base1_cm": 30, "alt1_cm": 40, "base2_cm": 20, "alt2_cm": 30},
    "q10_fermentazione": {"tempo_base_h": 8, "temp_ref_c": 22, "temp_reale_c": 26},
    "temperatura_servizio_vino": {"tipo_vino": "bianco", "temp_attuale_c": 20, "metodo": "secchiello"},
    "brix_to_abv": {"brix": 22},
    "resa_calo_peso": {"peso_crudo_g": 1000, "costo_kg": 12, "calo_perc": 25, "prezzo_vendita": 10, "porzioni": 4},
    "scalatore_impasto": {"peso_totale_g": 1000, "percentuali": {"acqua": 65, "sale": 2}},
}
CASI_NF = [(nome, campo, v) for nome, par in BASE.items() for campo, x in par.items()
           if isinstance(x, (int, float)) for v in (NAN, INF, -INF, "nan", "inf")]


@pytest.mark.parametrize("nome,campo,v", CASI_NF)
def test_6_nan_e_infinito_in_ogni_campo_numerico(nome, campo, v):
    par = dict(BASE[nome]); par[campo] = v
    r = M.esegui(nome, par)
    assert r.get("errore"), (nome, campo, v, r)


@pytest.mark.parametrize("par", [
    {"ingredienti": [{"nome": "rum", "vol_ml": NAN, "abv_perc": 40}], "dil_perc": 20},
    {"ingredienti": [{"nome": "rum", "vol_ml": 60, "abv_perc": INF}], "dil_perc": 20},
    {"ingredienti": [{"nome": "rum", "vol_ml": 60, "abv_perc": 40}], "dil_perc": NAN},
    {"ingredienti": [{"nome": "rum", "vol_ml": 60, "abv_perc": 40}], "dil_perc": -5},
])
def test_6_diluizione_annidata_e_opzionale(par):
    assert M.esegui("diluizione", par).get("errore")


@pytest.mark.parametrize("par", [
    {"ingredienti": [{"nome": "x", "grammi": NAN, "prezzo_kg": 3}], "prezzo_vendita": 10},
    {"ingredienti": [{"nome": "x", "grammi": 100, "prezzo_kg": INF}], "prezzo_vendita": 10},
    {"ingredienti": [{"nome": "x", "grammi": 100, "prezzo_kg": 3}], "prezzo_vendita": NAN},
    {"ingredienti": [{"nome": "x", "grammi": -100, "prezzo_kg": 3}], "prezzo_vendita": 10},
    {"ingredienti": [{"nome": "x", "grammi": 100, "prezzo_kg": 3}], "prezzo_vendita": -10},
])
def test_6_food_cost_annidato_e_opzionale(par):
    assert M.esegui("food_cost_piatto", par).get("errore")


def test_6_nan_il_pane_e_un_nome_non_un_numero():
    r = M.esegui("food_cost_piatto", {"ingredienti": [{"nome": "Nan", "grammi": 100, "prezzo_kg": 3}],
                                      "prezzo_vendita": 10})
    assert r["food_cost_perc"] == 3.0


@pytest.mark.parametrize("campo", ["n_panetti", "peso_panetto", "temp_ambiente", "temp_farina",
                                   "ore_lievitazione", "idratazione"])
@pytest.mark.parametrize("v", [NAN, INF, "nan"])
def test_6_planner_nan_e_infinito(campo, v):
    par = dict(tipo="pane", n_panetti=6, peso_panetto=280); par[campo] = v
    assert P.progetta(**par).get("errore")


# ── 7. etichette di food cost e scalatore ────────────────────────────────────
def test_7_food_cost_e_scalatore_riferimenti_operativi(client):
    fc = M.esegui("food_cost_piatto", {"ingredienti": [{"nome": "x", "grammi": 100, "prezzo_kg": 30}],
                                       "prezzo_vendita": 10})
    assert "riferimento operativo" in fc["nota"] and "non una soglia universale" in fc["nota"]
    sc = M.esegui("scalatore_impasto", {"peso_totale_g": 1000})
    assert "riferimenti operativi" in sc["nota"] and "stime di mestiere" in sc["nota"]
    assert "stima di mestiere" in sc["nota"] and "la stessa della regola unica" in sc["nota"]
    d = client.get("/v1/regole-calcolo").get_json()["food_cost"]
    assert "non una soglia universale" in d["it"] and "Scalatore" in d["it"] and "not a universal" in d["en"]
