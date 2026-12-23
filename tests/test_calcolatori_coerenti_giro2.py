"""C3, #832 secondo giro (revisione del 23/12):
1. elenco dei chiamanti della regola unica (e nessun altro);
2. fuori 12-32 °C, o con dati non validi (testo, negativi, NaN, infinito), ogni chiamante risponde con un
   messaggio, mai un'eccezione, un 500 o un numero «apparentemente valido»;
3. nessuna formula vecchia nascosta (AST/grep) e dati restituiti compatibili con pagine e chat;
4. /v1/regole-calcolo con schema stabile e nessuna informazione interna;
5. CTMI dichiarato come modello operativo di riferimento; verifica numerica v(24)/v(16) con il codice."""
import ast
import math
import os
import re

import pytest

import motore as M
import motore_panificazione as P
import meteo_lievitazione
import regole_uniche as R

RADICE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAN, INF = float("nan"), float("inf")


def _leggi(rel):
    with open(os.path.join(RADICE, rel), encoding="utf-8") as f:
        return f.read()


def _file_py():
    for dirpath, dirs, files in os.walk(RADICE):
        dirs[:] = [d for d in dirs if d not in ("tests", ".git", "node_modules", "__pycache__", "venv", ".venv")]
        for f in files:
            if f.endswith(".py"):
                yield os.path.relpath(os.path.join(dirpath, f), RADICE)


@pytest.fixture(scope="module")
def client():
    os.environ.setdefault("ADMIN_SECRET", "chiave-di-prova")
    from app import app
    app.config["TESTING"] = True
    return app.test_client()


# ── 1. chiamanti ────────────────────────────────────────────────────────────
CHIAMANTI_ATTESI = {
    ("meteo_lievitazione.py", "tempo_lievitazione"),       # GET/POST /v1/lievitazione-meteo
    ("motore.py", "tempo_lievitazione"),                   # calcolatore /calcola e chat (q10_fermentazione)
    ("motore_panificazione.py", "tempo_lievitazione"),     # ricalcola_sbalzo
    ("motore_panificazione.py", "dose_lievito_pct"),       # planner: diretto, frigo, prefermenti
    ("grounding_bar_bakery.py", "dose_lievito_pct"),       # #836: dosi dei metodi nel contesto della chat
}


def test_1_chiamanti_della_regola_unica_sono_solo_questi():
    trovati = set()
    for f in _file_py():
        if f == "regole_uniche.py":
            continue
        for n in ast.walk(ast.parse(_leggi(f))):
            if isinstance(n, ast.Attribute) and n.attr in ("tempo_lievitazione", "dose_lievito_pct",
                                                            "ore_equivalenti_24", "fattore_tempo"):
                trovati.add((f, n.attr))
    assert trovati == CHIAMANTI_ATTESI, trovati


# ── 2. fuori intervallo e dati non validi ─────────────────────────────────────
@pytest.mark.parametrize("t", [4, 11.9, 32.1, 40])
def test_2_calcolatore_fuori_intervallo(client, t):
    d = client.post("/calcola", json={"calcolo": "q10_fermentazione", "parametri": {
        "tempo_base_h": 4, "temp_ref_c": 24, "temp_reale_c": t}})
    assert d.status_code == 200 and d.get_json()["tempo_previsto_h"] is None
    assert "12–32" in d.get_json()["spiegazione"]


@pytest.mark.parametrize("par", [{"tempo_base_h": 4, "temp_ref_c": 24, "temp_reale_c": "abc"},
                                 {"tempo_base_h": -4, "temp_ref_c": 24, "temp_reale_c": 16},
                                 {"tempo_base_h": NAN, "temp_ref_c": 24, "temp_reale_c": 16},
                                 {"tempo_base_h": INF, "temp_ref_c": 24, "temp_reale_c": 16},
                                 {"tempo_base_h": 4, "temp_ref_c": NAN, "temp_reale_c": 16},
                                 {"tempo_base_h": 4, "temp_ref_c": 24, "temp_reale_c": INF},
                                 {"tempo_base_h": 0, "temp_ref_c": 24, "temp_reale_c": 16}])
def test_2_calcolatore_validazione_prima_del_modello(par):
    r = M.esegui("q10_fermentazione", par)
    assert r.get("errore") and "tempo_previsto_h" not in r, r


@pytest.mark.parametrize("t", [5, 35])
def test_2_sbalzo_fuori_intervallo_200_senza_numero(client, t):
    d = client.post("/v1/motore/panificazione/sbalzo", json={"temp_originale": 24, "temp_nuova": t, "ore_rimanenti": 4})
    assert d.status_code == 200 and d.get_json()["ore_rimanenti_ricalcolate"] is None


@pytest.mark.parametrize("corpo", [{"temp_originale": 24, "temp_nuova": "abc", "ore_rimanenti": 4},
                                   {"temp_originale": 24, "temp_nuova": 20, "ore_rimanenti": "x"},
                                   {"temp_originale": 24, "temp_nuova": 20, "ore_rimanenti": 0},
                                   {"temp_originale": 24, "temp_nuova": 20, "ore_rimanenti": -3}])
def test_2_sbalzo_dati_non_validi_400_con_messaggio(client, corpo):
    d = client.post("/v1/motore/panificazione/sbalzo", json=corpo)
    assert d.status_code == 400 and d.get_json()["errore"]


@pytest.mark.parametrize("args", [(24, NAN, 4), (INF, 20, 4), (24, 20, NAN), (24, 20, INF)])
def test_2_sbalzo_nan_infinito(args):
    r = P.ricalcola_sbalzo(*args)
    assert r.get("errore") and r.get("ore_rimanenti_ricalcolate") is None


@pytest.mark.parametrize("t", [5, 35])
def test_2_meteo_fuori_intervallo(client, monkeypatch, t):
    monkeypatch.setattr(meteo_lievitazione, "_meteo_corrente",
                        lambda lat, lon: {"temp": float(t), "umidita": 50, "weather_code": 0})
    d = client.get("/v1/lievitazione-meteo?lat=40.85&lon=14.27&tempo_base=4")
    assert d.status_code == 200 and d.get_json()["risultato"]["tempo_adattato_ore"] is None


@pytest.mark.parametrize("tb", ["-4", "0", "nan", "inf", "abc"])
def test_2_meteo_tempo_non_valido_400(client, monkeypatch, tb):
    monkeypatch.setattr(meteo_lievitazione, "_meteo_corrente",
                        lambda lat, lon: {"temp": 20.0, "umidita": 50, "weather_code": 0})
    d = client.get(f"/v1/lievitazione-meteo?lat=40.85&lon=14.27&tempo_base={tb}")
    assert d.status_code == 400 and d.get_json()["errore"]


@pytest.mark.parametrize("metodo", ["diretto", "biga", "poolish", "madre"])
@pytest.mark.parametrize("t,ore", [(8, 8), (35, 8), (8, 48), (35, 48)])    # 48 h: diretto con frigo
def test_2_planner_fuori_intervallo_nessun_crash_nessun_numero_inventato(metodo, t, ore):
    r = P.progetta("pane", 6, 280, metodo=metodo, temp_ambiente=t, ore_lievitazione=ore)
    assert "errore" not in r
    assert r["dosi"]["lievito_fresco"] == (0.0 if metodo == "madre" else None)
    if metodo == "diretto":
        assert "12 e 32" in r["note"]


def test_2_prefermento_fuori_intervallo_da_decidere_non_crash(monkeypatch):
    monkeypatch.setitem(P.PREFERMENTO_ORE_T, "biga", (17.0, 5.0))
    r = P.progetta("pane", 6, 280, metodo="biga")
    assert r["prefermento"]["lievito"] is None and "da decidere al banco" in r["prefermento"]["lievito_nota"]


def test_2_planner_rotta_dati_non_numerici_400(client):
    d = client.post("/v1/motore/panificazione", json={"tipo": "pane", "n_panetti": 6, "peso_panetto": 280,
                                                      "temp_ambiente": "abc"})
    assert d.status_code == 400 and "numer" in d.get_json()["errore"]   # #836: «non è un numero» dal motore


def test_2_regola_unica_non_solleva_mai():
    for args in [("x", 24, 16), (None, 24, 16), (-1, 24, 16), (4, "x", 16), (4, 24, None), (NAN, 24, 16),
                 (INF, 24, 16), (4, NAN, 16), (4, 24, INF)]:
        r = R.tempo_lievitazione(*args)
        assert r["tempo_h"] is None and r["valido"] is False, args
    for fasi in [[("x", 24)], [(4, "x")], [(-2, 24)], [(4, 5)], [(NAN, 24)], [(INF, 24)], [(4, NAN)]]:
        assert R.dose_lievito_pct(fasi)["pct"] is None, fasi


# ── 3. nessuna formula vecchia, dati compatibili ──────────────────────────────
def test_3_nessuna_potenza_di_2_3_10_con_esponente_diviso_nel_codice_python():
    """Le vecchie regole erano tutte «base ** (Δ/k)» (×2 ogni 8 °C, ×3 ogni 9 °C, Q10 = 2 ogni 10 °C)."""
    vietati = []
    for f in _file_py():
        for n in ast.walk(ast.parse(_leggi(f))):
            if (isinstance(n, ast.BinOp) and isinstance(n.op, ast.Pow) and isinstance(n.left, ast.Constant)
                    and n.left.value in (2, 2.0, 3, 3.0, 10, 10.0)
                    and any(isinstance(m, ast.BinOp) and isinstance(m.op, ast.Div) for m in ast.walk(n.right))):
                vietati.append((f, n.lineno))
    assert not vietati, vietati


def test_3_nel_javascript_solo_le_potenze_fuori_tema():
    """static/matter.js: resta il raddoppio dei batteri a 37 °C (sicurezza, non lievitazione)."""
    for rel in ("static/matter.js", "static/matter-motori.js", "templates/banco-calcolatori.html",
                "templates/banco-panificazione-nuovo.html", "templates/index.html"):
        if not os.path.exists(os.path.join(RADICE, rel)):
            continue
        for riga in _leggi(rel).splitlines():
            if re.search(r"Math\.pow\(\s*(2|3)\s*,\s*\(([^)]*)\)\s*/\s*(8|9|10)\b", riga):
                assert "37 - T" in riga, (rel, riga.strip())


def test_3_planner_e_frigo_senza_costanti_proprie():
    testo = _leggi("motore_panificazione.py")
    assert not re.search(r"\b0\.11\b|1\s*/\s*9\b|3\.0\s*\*\*|Hamelman", testo)
    assert "R.FRIGO_FRAZIONE" in testo and "R.dose_lievito_pct" in testo


def test_3_dati_restituiti_compatibili_con_pagine_e_chat():
    q = M.q10_fermentazione(4, 24, 16)
    assert {"calcolo", "tempo_base_h", "temp_ref_c", "temp_reale_c", "tempo_previsto_h",
            "direzione", "spiegazione"} <= set(q)
    s = P.ricalcola_sbalzo(24, 16, 4)
    assert {"temp_originale", "temp_nuova", "variazione_velocita_pct", "azione", "spiegazione",
            "ore_rimanenti_ricalcolate"} <= set(s)
    assert q["tempo_previsto_h"] == s["ore_rimanenti_ricalcolate"] == 8.0
    r = P.progetta("pane", 6, 280)
    assert {"dosi", "temperatura_acqua", "timeline", "note", "prefermento"} <= set(r)
    assert {"farina", "acqua", "sale", "lievito_fresco", "lievito_pct"} <= set(r["dosi"])


# ── 4. /v1/regole-calcolo ────────────────────────────────────────────────────
REGOLE = {"lievitazione", "lievito", "idratazione", "caffe", "diluizione", "vino"}
COSTANTI = {"lievitazione_valida_da_c", "lievitazione_valida_a_c", "ctmi", "t_riferimento_c", "frigo_frazione",
            "lievito_base_pct", "lievito_base_ore", "diluizione_tecnica", "ey", "tds_filtro"}


def test_4_schema_stabile(client):
    r = client.get("/v1/regole-calcolo")
    assert r.status_code == 200 and r.is_json
    d = r.get_json()
    assert REGOLE | {"costanti"} <= set(d)
    for k in set(d) - {"costanti"}:
        assert set(d[k]) == {"it", "en", "es"} and all(isinstance(v, str) and v for v in d[k].values()), k
    c = d["costanti"]
    assert COSTANTI <= set(c)
    assert set(c["ctmi"]) == {"t_min", "t_opt", "t_max"} and all(isinstance(v, float) for v in c["ctmi"].values())
    assert set(c["diluizione_tecnica"]) == {"stirred", "shaken", "thrown", "built"}
    assert len(c["ey"]) == 2 and len(c["tds_filtro"]) == 2


def test_4_nessuna_informazione_interna(client):
    testo = client.get("/v1/regole-calcolo").get_data(as_text=True)
    for vietato in (".py", "/home", "def ", "SECRET", "DATABASE", "postgres", "Traceback", "regole_uniche",
                    "localhost", "railway"):
        assert vietato not in testo, vietato


# ── 5. CTMI: statuto dichiarato e verifica numerica con il codice ──────────────
def test_5_ctmi_dichiarato_modello_operativo_non_validazione(client):
    d = client.get("/v1/regole-calcolo").get_json()
    assert "modello operativo di riferimento" in d["lievitazione"]["it"]
    assert "non il gas nell'impasto" in d["lievitazione"]["it"]
    assert "operational reference model" in d["lievitazione"]["en"]
    assert "Modello operativo di riferimento" in R.FONTE_CTMI
    assert "Modello operativo di riferimento" in M.q10_fermentazione(4, 24, 16)["fonte"]


def test_5_verifica_a_mano_v24_su_v16_con_la_funzione_implementata():
    def a_mano(t, tmin=2.84, topt=32.27, tmax=45.39):   # Rosso 1993, parametri Salvadó 2011 tab. 3
        return ((t - tmax) * (t - tmin) ** 2) / ((topt - tmin) * ((topt - tmin) * (t - topt)
                                                                  - (topt - tmax) * (topt + tmin - 2 * t)))
    assert math.isclose(R.velocita_lievito(24), 0.788905, abs_tol=5e-7)
    assert math.isclose(R.velocita_lievito(16), 0.394843, abs_tol=5e-7)
    assert math.isclose(R.velocita_lievito(24), a_mano(24), rel_tol=1e-12)
    rapporto = R.velocita_lievito(24) / R.velocita_lievito(16)
    assert math.isclose(rapporto, 1.99802, abs_tol=5e-6)
    assert round(R.tempo_lievitazione(4, 24, 16)["tempo_h"], 1) == 8.0
