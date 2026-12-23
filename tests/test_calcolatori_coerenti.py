"""C3 «Calcolatori coerenti»: una sola regola per ogni calcolo.

Prima (audit 19/12, AUDIT-DATI-FUNZIONI.md §3): per lo stesso impasto (4 h a 24 °C che passa a 16 °C)
l'app dava quattro tempi diversi a seconda della pagina: 6,9 h (meteo, Q10 = 2), 8,0 h (calcolatore,
×2 ogni 8 °C), 9,8 h (scheda, +25% ogni 2 °C), 10,6 h (sbalzo e planner, «Hamelman ×3 ogni 9 °C»).
Dopo: tutti i punti d'ingresso del codice chiamano regole_uniche.tempo_lievitazione → 8,0 h.
Più un test per ciascuna voce CAL02, CAL04, CAL05, CAL06, CAL07, CAL08 del registro del 14/12.
Niente rete, niente database di produzione."""
import os
import re

import pytest

import motore as M
import motore_caffe
import motore_cocktail
import motore_panificazione as P
import meteo_lievitazione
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
def meteo_a(monkeypatch):
    def _imposta(temp):
        monkeypatch.setattr(meteo_lievitazione, "_meteo_corrente",
                            lambda lat, lon: {"temp": float(temp), "umidita": 55, "weather_code": 0})
    return _imposta


# ════════════════════════════════════════════════════════════════════════════
# 1. COERENZA: stesso impasto, tutti i punti d'ingresso, stesso tempo
# ════════════════════════════════════════════════════════════════════════════

CASI = [(4.0, 24.0, 16.0), (8.0, 22.0, 26.0), (3.0, 24.0, 18.0), (5.0, 20.0, 30.0), (6.0, 12.0, 32.0)]


def _tempi_da_tutti(client, meteo_a, ore, t0, t1):
    """Il tempo per lo stesso impasto, chiesto a ogni punto d'ingresso. Arrotondato al decimo (come in pagina)."""
    out = {}
    out["regola_unica"] = round(R.tempo_lievitazione(ore, t0, t1)["tempo_h"], 1)
    # calcolatore della pagina Calcolatori e strumento della chat (stessa funzione: motore.esegui)
    out["motore.esegui"] = M.esegui("q10_fermentazione", {"tempo_base_h": ore, "temp_ref_c": t0,
                                                         "temp_reale_c": t1})["tempo_previsto_h"]
    out["POST /calcola"] = client.post("/calcola", json={"calcolo": "q10_fermentazione", "parametri": {
        "tempo_base_h": ore, "temp_ref_c": t0, "temp_reale_c": t1}}).get_json()["tempo_previsto_h"]
    # sbalzo di temperatura (pagina Panificazione)
    out["sbalzo"] = P.ricalcola_sbalzo(t0, t1, ore)["ore_rimanenti_ricalcolate"]
    out["POST /v1/motore/panificazione/sbalzo"] = client.post("/v1/motore/panificazione/sbalzo", json={
        "temp_originale": t0, "temp_nuova": t1, "ore_rimanenti": ore}).get_json()["ore_rimanenti_ricalcolate"]
    # lievitazione col meteo (Open-Meteo finto alla temperatura t1)
    meteo_a(t1)
    out["meteo"] = round(meteo_lievitazione.adatta_lievitazione(40.85, 14.27, ore, t_riferimento=t0)
                         ["risultato"]["tempo_adattato_ore"], 1)
    if t0 == R.T_RIFERIMENTO_C:   # la rotta usa sempre il riferimento di 24 °C
        d = client.get(f"/v1/lievitazione-meteo?lat=40.85&lon=14.27&tempo_base={ore}").get_json()
        out["GET /v1/lievitazione-meteo"] = round(d["risultato"]["tempo_adattato_ore"], 1)
    return out


@pytest.mark.parametrize("ore,t0,t1", CASI)
def test_stesso_impasto_stesso_tempo_da_ogni_punto_d_ingresso(client, meteo_a, ore, t0, t1):
    tempi = _tempi_da_tutti(client, meteo_a, ore, t0, t1)
    assert len(set(tempi.values())) == 1, tempi


def test_il_caso_dell_audit_fa_8_ore_ovunque_e_spariscono_6_9_9_8_10_6(client, meteo_a):
    tempi = _tempi_da_tutti(client, meteo_a, 4.0, 24.0, 16.0)
    assert set(tempi.values()) == {8.0}, tempi
    assert not ({6.9, 7.0, 9.8, 10.6} & set(tempi.values()))


def test_il_planner_usa_la_stessa_regola_per_la_dose_di_lievito():
    # stesso impasto e stessa dose: se a 24 °C lievita in 4 h, a 16 °C lo stesso lievito basta per 8 h.
    for ore, t0, t1 in CASI:
        t_nuovo = R.tempo_lievitazione(ore, t0, t1)["tempo_h"]
        assert P._lievito_per_temperatura(t0, ore) == P._lievito_per_temperatura(t1, t_nuovo), (ore, t0, t1)


def test_nessuna_altra_formula_di_lievitazione_nel_codice():
    """Le vecchie regole (×3/9, ×2/8, Q10 = 2) non esistono più in nessun file servito o importato."""
    vietate = [r"3\.0\s*\*\*\s*\(", r"2\s*\*\*\s*\(\s*\(", r"Math\.pow\(\s*2\s*,\s*\(", r"\bQ10\s*=\s*2",
               r"Q10\s*\*\*"]
    # static/matter.js ha un Math.pow(2, …) per i batteri nella zona di pericolo: fuori tema (non è
    # lievitazione, bonifica 19/12 A.1). Il suo calcolatore di lievitazione è controllato dal test dopo.
    file_ = ["motore.py", "motore_panificazione.py", "meteo_lievitazione.py",
             "static/matter-motori.js", "templates/banco-calcolatori.html",
             "templates/banco-panificazione-nuovo.html", "templates/index.html"]
    for f in file_:
        testo = _leggi(f)
        for v in vietate:
            assert not re.search(v, testo), (f, v)


def test_la_vecchia_interfaccia_chiede_al_server_e_non_fa_il_conto():
    js = _leggi("static/matter.js")
    corpo = js[js.index("function calcQ10()"):js.index("function calcPH()")]
    assert "/calcola" in corpo and "q10_fermentazione" in corpo
    assert "Math.pow" not in corpo
    assert "raddoppia ogni ~10" not in js


def test_regole_esposte_alle_pagine_sono_quelle_del_modulo(client):
    d = client.get("/v1/regole-calcolo").get_json()
    c = d["costanti"]
    assert c["lievitazione_valida_da_c"] == R.VALIDO_DA_C and c["lievitazione_valida_a_c"] == R.VALIDO_A_C
    assert c["ctmi"] == {"t_min": 2.84, "t_opt": 32.27, "t_max": 45.39}
    assert c["diluizione_tecnica"] == R.DILUIZIONE_TECNICA
    for k in ("lievitazione", "lievito", "idratazione", "caffe", "diluizione", "vino"):
        assert set(d[k]) == {"it", "en", "es"}, k
    assert "Salvadó" in d["lievitazione"]["it"] and "12" in d["lievitazione"]["it"]


def test_parametri_ctmi_e_caso_numerico():
    # Salvadó et al. 2011, tab. 3 (media di 10 ceppi di S. cerevisiae)
    assert (R.CTMI_T_MIN, R.CTMI_T_OPT, R.CTMI_T_MAX) == (2.84, 32.27, 45.39)
    assert round(R.tempo_lievitazione(4, 24, 16)["tempo_h"], 2) == 7.99
    assert round(R.tempo_lievitazione(4, 24, 30)["tempo_h"], 1) == 3.2   # vicino all'ottimo la curva si appiattisce


# ════════════════════════════════════════════════════════════════════════════
# 2. CAL04 — una sola regola di temperatura, con limiti di validità
# ════════════════════════════════════════════════════════════════════════════

@pytest.mark.parametrize("t1", [-40, 4, 11.9, 32.1, 90])
def test_cal04_fuori_12_32_nessun_numero_da_nessuna_parte(client, meteo_a, t1):
    assert R.tempo_lievitazione(2, 24, t1)["tempo_h"] is None
    r = M.esegui("q10_fermentazione", {"tempo_base_h": 2, "temp_ref_c": 24, "temp_reale_c": t1})
    assert r["tempo_previsto_h"] is None and r["valido"] is False and "12–32" in r["spiegazione"]
    assert P.ricalcola_sbalzo(24, t1, 2)["ore_rimanenti_ricalcolate"] is None
    assert client.post("/v1/motore/panificazione/sbalzo", json={"temp_originale": 24, "temp_nuova": t1,
                       "ore_rimanenti": 2}).get_json()["ore_rimanenti_ricalcolate"] is None
    meteo_a(t1)
    m = meteo_lievitazione.adatta_lievitazione(40.85, 14.27, 2)
    assert m["risultato"]["tempo_adattato_ore"] is None and m["risultato"]["valido"] is False


def test_cal04_bordi_dell_intervallo_inclusi():
    assert R.tempo_lievitazione(4, 24, 12)["valido"] and R.tempo_lievitazione(4, 24, 32)["valido"]
    assert not R.tempo_lievitazione(4, 11.99, 20)["valido"]


def test_cal04_planner_fuori_intervallo_non_inventa_il_lievito():
    r = P.progetta("pane", 6, 280, temp_ambiente=8, adesso="2026-12-14T10:00")
    assert r["dosi"]["lievito_fresco"] is None and r["lievito_valido"] is False
    assert "non calcolo il lievito" in r["note"]


def test_cal04_nessuna_attribuzione_a_hamelman():
    for f in ("motore_panificazione.py", "templates/banco-panificazione-nuovo.html",
              "templates/banco-calcolatori.html"):
        assert "Hamelman" not in _leggi(f), f
    assert "idratazione/Q10" not in _leggi("templates/banco-calcolatori.html")


def test_cal04_frigo_dichiarato_come_stima():
    r = P.progetta("pane", 6, 280, ore_lievitazione=24, adesso="2026-12-14T10:00")
    assert r["frigo"] and "stima di mestiere" in r["note"] and "10 volte" in r["note"]
    # il frigo conta: il lievito non è quello di 24 h tutte a temperatura ambiente, né quello di 4 h sole
    tutto_ambiente = P._lievito_per_temperatura(22, 24)
    solo_ambiente = P._lievito_per_temperatura(22, 4)
    assert tutto_ambiente < r["dosi"]["lievito_pct"] < solo_ambiente


# ════════════════════════════════════════════════════════════════════════════
# 3. CAL02 — lievito con i prefermenti e con il lievito madre
# ════════════════════════════════════════════════════════════════════════════

def _pane(metodo):
    return P.progetta("pane", 10, 500, metodo=metodo, temp_ambiente=22, ore_lievitazione=8, adesso="2026-12-14T10:00")


def test_cal02_lievito_madre_senza_lievito_di_birra():
    r = _pane("madre")
    assert r["dosi"]["lievito_fresco"] == 0 and r["prefermento"]["lievito"] == 0
    assert "non si aggiunge lievito di birra" in r["note"]


@pytest.mark.parametrize("metodo", ["biga", "poolish"])
def test_cal02_prefermento_niente_lievito_sommato(metodo):
    diretto = _pane("diretto")["dosi"]["lievito_fresco"]
    r = _pane(metodo)
    # prima: 11,25 g nell'impasto + 14,69 g nella biga. Ora l'impasto finale non riceve un numero sommato.
    assert r["dosi"]["lievito_fresco"] is None
    assert "da decidere al banco" in r["dosi"]["lievito_nota"]
    pre = r["prefermento"]
    assert 0 < pre["lievito"] < diretto
    # il lievito del prefermento viene dalla STESSA regola, con le ore e la temperatura del prefermento
    ore, t = P.PREFERMENTO_ORE_T[metodo]
    assert pre["lievito_pct"] == R.dose_lievito_pct([(ore, t)])["pct"]


def test_cal02_poolish_non_piu_allo_0_8():
    pre = _pane("poolish")["prefermento"]
    assert pre["lievito_pct"] != 0.8 and pre["lievito_pct"] < 0.3


# ════════════════════════════════════════════════════════════════════════════
# 4. CAL05 — vino
# ════════════════════════════════════════════════════════════════════════════

def test_cal05_frigo_niente_minuti_inventati():
    r = M.esegui("temperatura_servizio_vino", {"tipo_vino": "bianco", "temp_attuale_c": 20, "metodo": "frigo"})
    assert r["minuti"] is None and "ore" in r["interpretazione"]          # prima: 30 min


def test_cal05_per_scaldare_non_usa_la_velocita_del_metodo():
    r = M.esegui("temperatura_servizio_vino", {"tipo_vino": "rosso_strutturato", "temp_attuale_c": 8, "metodo": "frigo"})
    assert r["minuti"] is None and "30 min" not in r["interpretazione"] + r["leva_azione"]
    assert "termometro" in r["leva_azione"]


@pytest.mark.parametrize("t", [300, 41, -6, -40])
def test_cal05_temperature_impossibili_rifiutate(t):
    r = M.esegui("temperatura_servizio_vino", {"tipo_vino": "bianco", "temp_attuale_c": t})
    assert "errore" in r


def test_cal05_la_finestra_confronta_la_temperatura_attuale():
    caldo = M.esegui("temperatura_servizio_vino", {"tipo_vino": "bianco", "temp_attuale_c": 20})
    giusto = M.esegui("temperatura_servizio_vino", {"tipo_vino": "bianco", "temp_attuale_c": 10})
    assert caldo["valore_corrente"] == 20 and caldo["dentro_bersaglio"] is False   # prima: sempre True
    assert giusto["dentro_bersaglio"] is True
    sec = M.esegui("temperatura_servizio_vino", {"tipo_vino": "bianco", "temp_attuale_c": 20, "metodo": "secchiello"})
    assert sec["minuti"] == 10 and "stima" in sec["interpretazione"]


# ════════════════════════════════════════════════════════════════════════════
# 5. CAL06 — idratazione: un solo giudizio
# ════════════════════════════════════════════════════════════════════════════

def test_cal06_a_55_un_solo_giudizio():
    r = M.esegui("idratazione_pane", {"farina_g": 1000, "acqua_g": 550})
    testo = " ".join(str(v) for v in r.values())
    assert r["fascia"] == "bassa"
    assert "media-alta" not in testo and "molto bassa" not in testo
    assert "dentro_bersaglio" not in r and "zona" not in r


def test_cal06_niente_uguale_esatto():
    a = M.esegui("idratazione_pane", {"farina_g": 1000, "acqua_g": 650})
    b = M.esegui("idratazione_pane", {"farina_g": 1000, "acqua_g": 650.5})
    assert a["fascia"] == b["fascia"] == "media"
    assert R.fascia_idratazione(59.99) == "bassa" and R.fascia_idratazione(60) == "media"


def test_cal06_niente_pane_in_cassetta_e_focaccia_non_fuori_bersaglio():
    r = M.esegui("idratazione_pane", {"farina_g": 1000, "acqua_g": 800})
    assert "cassetta" not in str(r) and r["fascia"] == "molto alta" and "dentro_bersaglio" not in r
    assert "cassetta" not in _leggi("motore.py")


# ════════════════════════════════════════════════════════════════════════════
# 6. CAL07 — diluizione: una tabella, nessun giudizio a soglie, nessuna attribuzione
# ════════════════════════════════════════════════════════════════════════════

def test_cal07_shakerato_del_calcolatore_cocktail_non_e_troppo_diluito_per_l_altro():
    dil = motore_cocktail.TECNICHE["shaken"]["diluizione"]
    assert dil == R.DILUIZIONE_TECNICA["shaken"]
    r = M.esegui("diluizione", {"ingredienti": [{"nome": "rum", "vol_ml": 60, "abv_perc": 40}], "dil_perc": dil})
    assert "interpretazione" not in r and "dentro_bersaglio" not in r
    assert "Non esiste una diluizione ideale unica" in r["nota"]


def test_cal07_tutte_le_tecniche_dalla_tabella_unica():
    for tec, t in motore_cocktail.TECNICHE.items():
        assert t["diluizione"] == R.DILUIZIONE_TECNICA[tec]
    # il sour usa lo shakerato della tabella, non un 25% a parte
    import inspect
    assert inspect.signature(M.bilanciamento_sour).parameters["dil_perc"].default is None
    r = M.bilanciamento_sour(50, 40, 25, 6, 20, 65)
    assert r["vol_finale_ml"] == round(95 * (1 + R.DILUIZIONE_TECNICA["shaken"] / 100), 1)


def test_cal07_niente_numeri_paralleli_per_la_chat_ne_attribuzioni():
    import grounding_bar_bakery as G
    for parola, par in G.DILUIZIONE_TECNICA.items():
        assert par["valore"] == R.diluizione_tecnica(G._TECNICA_PAROLA[parola])
    testo_g = _leggi("grounding_bar_bakery.py")
    assert "35-42" not in testo_g and "Formula Arnold" not in testo_g and "stirred 20-25" not in testo_g
    assert "~22-25%" not in _leggi("routes/chat.py")
    assert '"diluizione": "20-25%"' not in _leggi("builder.py")
    for f in ("data/mappa_sezioni.json", "templates/banco-cocktail-nuovo.html", "motore_cocktail.py",
              "templates/banco-calcolatori.html"):
        assert "Arnold" not in _leggi(f), f


# ════════════════════════════════════════════════════════════════════════════
# 7. CAL08 — caffè
# ════════════════════════════════════════════════════════════════════════════

def test_cal08_un_filtro_normale_non_e_piu_debole():
    r = M.esegui("estrazione_caffe", {"dose_g": 15, "bevanda_g": 250, "tds_perc": 1.35, "metodo": "filtro"})
    assert "debole" not in r["interpretazione"].lower()          # prima: «debole» per ogni filtro (soglia 7%)
    assert r["interpretazione"] == "Sovraestratto, forza nel box SCA."


def test_cal08_espresso_nessuna_soglia_di_forza():
    r = M.esegui("estrazione_caffe", {"dose_g": 18, "bevanda_g": 36, "tds_perc": 9, "metodo": "espresso"})
    assert "debole" not in r["interpretazione"] and "forte" not in r["interpretazione"]
    assert "non ha una soglia standard" in r["fonte"]


def test_cal08_un_solo_consiglio_e_una_sola_definizione_di_rapporto():
    for tds in (1.0, 1.25, 1.6):
        for bev in (200, 288, 400):
            r = M.esegui("estrazione_caffe", {"dose_g": 18, "bevanda_g": bev, "tds_perc": tds})
            assert "diagnostica" not in r and isinstance(r["leva_azione"], str)
            assert r["leva_azione"].count(".") == 1                     # una frase, una leva
            assert "bevanda in tazza" in r["ratio"]
    assert "Coffee Standards" in r["fonte"]


def test_cal08_il_motore_caffe_non_contraddice_il_suo_standard():
    out = motore_caffe.progetta_caffe("filtro", 18)
    assert out["tds_previsto"]["dentro_box_sca"] is True               # prima, con 1:16: «sopra il box SCA»
    assert (motore_caffe.TDS_MIN, motore_caffe.TDS_MAX) == (R.TDS_FILTRO_MIN, R.TDS_FILTRO_MAX)


# ════════════════════════════════════════════════════════════════════════════
# 8. Testi: niente gergo interno, niente frasi difensive
# ════════════════════════════════════════════════════════════════════════════

@pytest.mark.parametrize("f", ["templates/banco-calcolatori.html", "templates/banco-panificazione-nuovo.html",
                               "templates/banco-cocktail-nuovo.html"])
def test_testi_senza_gergo(f):
    html = _leggi(f)
    for parola in ("motore deterministico", "il motore determin", "deterministic engine", "motor determinista",
                   "Mirino", "Il motore ha risposto", "The engine", "El motor ", "formule verificate",
                   "verified formulas", "Leva d'azione"):
        assert parola not in html, (f, parola)


def test_le_pagine_prendono_le_regole_dal_server():
    for f in ("templates/banco-calcolatori.html", "templates/banco-panificazione-nuovo.html",
              "templates/banco-cocktail-nuovo.html"):
        html = _leggi(f)
        assert "/v1/regole-calcolo" in html, f
        assert "12–32" not in html and "12 e 32" not in html, f      # i numeri delle regole non sono copiati


# ════════════════════════════════════════════════════════════════════════════
# 9. La scheda fen-temperatura-impasto (la quarta regola, nel database): SQL proposto, provato su
#    un Postgres locale usa-e-getta. Nessun accesso al database di produzione.
# ════════════════════════════════════════════════════════════════════════════

from test_cancella_account import pg  # noqa: E402,F401  (fixture: Postgres locale usa-e-getta)

VECCHIO = ("La temperatura finale governa la velocità di tutto (Q10: +2°C = +25% di fermentazione) · si centra "
           "regolando l'acqua, con la formula DDT · finestra 24-26°C, mai oltre 28°C · il potere vero è la riproducibilità")


def _db_con_scheda(pg, testo):
    psycopg2 = pg["psycopg2"]
    pg["n"] += 1
    nome = f"c3_{pg['n']}"
    base = {k: pg[k] for k in ("host", "port", "user")}
    adm = psycopg2.connect(dbname="postgres", **base); adm.autocommit = True
    adm.cursor().execute(f"CREATE DATABASE {nome}"); adm.close()
    c = psycopg2.connect(dbname=nome, **base); c.autocommit = True
    cur = c.cursor()
    cur.execute("CREATE TABLE nodes (id TEXT PRIMARY KEY, type TEXT, name TEXT, domain TEXT, data JSONB DEFAULT '{}')")
    import json
    cur.execute("INSERT INTO nodes (id, type, name, data) VALUES ('fen-temperatura-impasto','Fenomeno','DDT',%s::jsonb)",
                (json.dumps({"numero_bersaglio": testo, "altro": "invariato"}),))
    return c


def _numero(c):
    cur = c.cursor()
    cur.execute("SELECT data->>'numero_bersaglio', data->>'altro' FROM nodes WHERE id='fen-temperatura-impasto'")
    return cur.fetchone()


def test_sql_scheda_dryrun_non_salva_e_comando_vero_allinea(pg):
    c = _db_con_scheda(pg, VECCHIO)
    with pytest.raises(Exception) as e:
        c.cursor().execute(_leggi("sql/C3_fen_temperatura_impasto_DRYRUN.sql"))
    assert "C3 DRY-RUN riuscito, NIENTE salvato" in str(e.value)
    assert _numero(c)[0] == VECCHIO
    c.cursor().execute(_leggi("sql/C3_fen_temperatura_impasto.sql"))
    nuovo, altro = _numero(c)
    assert "+25%" not in nuovo and "4 h a 24 °C diventano circa 8 h a 16 °C" in nuovo and altro == "invariato"
    # il numero scritto nella scheda è quello della regola unica
    assert round(R.tempo_lievitazione(4, 24, 16)["tempo_h"]) == 8
    # rieseguito, si ferma sull'impronta e non tocca niente
    with pytest.raises(Exception) as e2:
        c.cursor().execute(_leggi("sql/C3_fen_temperatura_impasto.sql"))
    assert "impronta inattesa" in str(e2.value)
    assert _numero(c)[0] == nuovo
