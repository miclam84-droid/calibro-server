"""Contenimento delle rotte di sicurezza alimentare (decisione del revisore, 19/12 notte).

Il revisore: una rotta che assegna pH, aw e durata dalle parole nel nome (pizza in teglia
→ 10 giorni a temperatura ambiente) non e' affidabile; inaccettabili anche i 180 giorni in
frigo frutto del solo punteggio e il semaforo verde quando mancano i dati.

Regola che questi test fissano: nessuna rotta di Matter restituisce una durata in giorni,
un rischio "basso" o un semaforo verde. I campi restano presenti (i client vecchi non si
rompono) ma valgono null, con `valutabile: false`, un motivo e un'avvertenza. Lo 0 °C resta 0.

Niente DB: le letture sono finte (monkeypatch). Nessuna chiave vera.
"""
import re
from aiuto_decoratore_finto import ponte_finto  # D0 M3

import flask
import pytest

import routes.api as api
import routes.cifra as cifra
import routes.misc as misc

CHIAVE = "chiave-solo-test"
CAMPI_CONTRATTO = (
    "ph_stimato", "aw_stimata", "temperatura_conservazione_max_c", "shelf_life_giorni",
    "metodo_conservazione", "zona_pericolo", "flag_rischio", "note_sicurezza",
)
RASSICURANTI = {"basso", "verde", "ok", "sicuro"}


def _app(bp):
    app = flask.Flask(__name__)
    app.register_blueprint(bp)
    return app.test_client()


def _non_valutabile(d):
    """Il profilo non deve contenere nessun giudizio rassicurante."""
    for k in CAMPI_CONTRATTO:
        assert k in d, "campo del contratto sparito: %s" % k
    assert d["valutabile"] is False
    assert d["motivo"] and d["avvertenza"] and d["disclaimer"]
    assert d["shelf_life_giorni"] is None
    assert d["metodo_conservazione"] is None
    assert d["flag_rischio"] not in RASSICURANTI and d["flag_rischio"] is not None
    assert not re.search(r"\d+\s*giorn", d["note_sicurezza"] or "")   # nessuna durata nel testo


# ── 1. Rotta pubblica per nome: /v1/ricetta/<testo>/sicurezza (routes/api.py) ──

class _CurFinto:
    def __init__(self, riga): self.riga = riga
    def execute(self, *a, **k): pass
    def fetchone(self): return self.riga
    def close(self): pass


class _ConnFinta:
    def __init__(self, riga): self.riga = riga
    def cursor(self): return _CurFinto(self.riga)
    def close(self): pass


def _ricetta_finta(monkeypatch, riga):
    import psycopg2
    monkeypatch.setattr(psycopg2, "connect", lambda *a, **k: _ConnFinta(riga))
    monkeypatch.setattr(api, "_release_conn", lambda *a, **k: None)


@pytest.mark.parametrize("riga", [
    ("Pizza in teglia", "pizzeria", "farina, acqua, pomodoro, mozzarella", "pizza"),
    ("Melanzane sott'olio", "cucina", "melanzane, olio, aglio", "contorno"),
    ("Tiramisù", "pasticceria", "mascarpone, uova, caffè", "dolce"),
    ("Tartare di manzo", "cucina", "manzo", "secondo"),
])
def test_rotta_per_nome_non_assegna_valori(monkeypatch, riga):
    _ricetta_finta(monkeypatch, riga)
    r = _app(api.bp).get("/v1/ricetta/r-abc/sicurezza")
    assert r.status_code == 200
    d = r.get_json()
    _non_valutabile(d)
    assert d["ph_stimato"] is None
    assert d["aw_stimata"] is None
    assert d["temperatura_conservazione_max_c"] is None
    assert d["zona_pericolo"] is None


def test_rotta_per_nome_pizza_in_teglia_niente_dieci_giorni(monkeypatch):
    """Il caso del revisore: prima 10 giorni, aw 0,6, ambiente, rischio basso."""
    _ricetta_finta(monkeypatch, ("Pizza in teglia", "pizzeria", "", "pizza"))
    d = _app(api.bp).get("/v1/ricetta/r-pizza/sicurezza").get_json()
    assert d["shelf_life_giorni"] != 10
    assert d["aw_stimata"] != 0.6
    assert d["flag_rischio"] != "basso"
    assert "ambiente" not in str(d["metodo_conservazione"] or "").lower()


# ── 2. Profilo per Cifra: /v1/sicurezza, /v1/sicurezza/batch (routes/cifra.py) ──

def _post(path, body, monkeypatch):
    monkeypatch.setenv("MATTER_SERVICE_KEY", CHIAVE)
    ponte_finto(monkeypatch)   # D0 M3: corpo della rotta, autorizzazione senza database
    return _app(cifra.bp).post(path, json=body, headers={"Authorization": "Bearer " + CHIAVE})


def test_frigo_180_giorni_sparisce(monkeypatch):
    """aw 0,84 + pH 4,5 a 4 °C: prima 180 giorni senza avvisi."""
    r = _post("/v1/sicurezza", {"aw": 0.84, "ph": 4.5, "temperatura": 4}, monkeypatch)
    assert r.status_code == 200
    d = r.get_json()
    _non_valutabile(d)
    assert d["shelf_life_giorni"] != 180
    # i dati inviati dal client restano visibili come tali
    assert d["aw_stimata"] == 0.84 and d["ph_stimato"] == 4.5
    assert d["temperatura_conservazione_max_c"] == 4.0


def test_input_vuoto_non_diventa_quattro_giorni(monkeypatch):
    """Body vuoto: prima «4 giorni» a 4 °C inventati, nessun avviso."""
    d = _post("/v1/sicurezza", {}, monkeypatch).get_json()
    _non_valutabile(d)
    assert d["temperatura_conservazione_max_c"] is None   # niente 4 °C inventati
    assert d["zona_pericolo"] is None
    assert d["aw_stimata"] is None and d["ph_stimato"] is None


def test_temperatura_zero_resta_zero(monkeypatch):
    d = _post("/v1/sicurezza", {"aw": 0.97, "ph": 6.5, "temperatura": 0}, monkeypatch).get_json()
    assert d["temperatura_conservazione_max_c"] == 0.0
    assert d["zona_pericolo"] is False
    _non_valutabile(d)


def test_temperatura_zero_via_get(monkeypatch):
    monkeypatch.setenv("MATTER_SERVICE_KEY", CHIAVE)
    ponte_finto(monkeypatch)   # D0 M3: corpo della rotta, autorizzazione senza database
    r = _app(cifra.bp).get("/v1/sicurezza?temperatura=0&aw=0.97",
                           headers={"Authorization": "Bearer " + CHIAVE})
    assert r.get_json()["temperatura_conservazione_max_c"] == 0.0


def test_ambiente_incoerente_niente_180_giorni(monkeypatch):
    """pH 3,4 + aw 0,55 a 25 °C: prima 180 giorni E «zona di pericolo» insieme."""
    d = _post("/v1/sicurezza", {"aw": 0.55, "ph": 3.4, "temperatura": 25}, monkeypatch).get_json()
    _non_valutabile(d)
    assert d["zona_pericolo"] is True     # resta: e' solo il confronto della temperatura 4-60 °C


def test_batch_solo_nomi_non_valutabile(monkeypatch):
    d = _post("/v1/sicurezza/batch", {"nomi": ["Panna fresca", "Cornetto"]}, monkeypatch).get_json()
    assert d["totale"] == 2
    for p in d["profili"].values():
        _non_valutabile(p)
        assert p["temperatura_conservazione_max_c"] is None


def test_batch_temperatura_zero(monkeypatch):
    d = _post("/v1/sicurezza/batch",
              {"articoli": [{"nome": "Gelato base", "brix": 30, "temperatura": 0}]},
              monkeypatch).get_json()
    p = d["profili"]["Gelato base"]
    assert p["temperatura_conservazione_max_c"] == 0.0
    _non_valutabile(p)


# ── 3. Profilo di un esperimento del quaderno: /v1/ricetta/<int>/sicurezza (routes/cifra.py) ──

def _esperimento_finto(monkeypatch, riga):
    ponte_finto(monkeypatch, sempre=True)   # D0 M3: prima _auth_cifra → "u-test"
    monkeypatch.setattr(cifra, "DATABASE_URL", "postgres://finto")
    monkeypatch.setattr(cifra, "_get_conn", lambda: _ConnFinta(riga))
    monkeypatch.setattr(cifra, "_release_conn", lambda *a, **k: None)


def test_esperimento_temperatura_zero_resta_zero(monkeypatch):
    _esperimento_finto(monkeypatch, (7, "Crema", "pasticceria", 6.5, 20, None, 0, None, None, None))
    d = _app(cifra.bp).get("/v1/ricetta/7/sicurezza").get_json()
    assert d["temperatura_conservazione_max_c"] == 0.0
    _non_valutabile(d)


def test_esperimento_senza_temperatura_non_inventa_quattro(monkeypatch):
    _esperimento_finto(monkeypatch, (8, "Sciroppo", "bar", 3.0, 65, None, None, None, None, None))
    d = _app(cifra.bp).get("/v1/ricetta/8/sicurezza").get_json()
    assert d["temperatura_conservazione_max_c"] is None
    _non_valutabile(d)


# ── 4. Ingrediente per Cifra: /v1/cifra/ingrediente/<id> (routes/misc.py) ──

class _DbGrafoFinto:
    def __init__(self, righe): self.righe = righe
    def execute(self, *a, **k): return self
    def fetchall(self): return self.righe


def test_shelf_mancante_non_diventa_verde(monkeypatch):
    """Prima: shelf life assente = 999 giorni = semaforo «verde»."""
    import db
    monkeypatch.setattr(db, "carica_grafo",
                        lambda: _DbGrafoFinto([("ing-x", "Ingrediente X", {"yield": 100})]))
    monkeypatch.setenv("MATTER_SERVICE_KEY", CHIAVE)        # D0 M0: rotta con credenziali
    ponte_finto(monkeypatch)   # D0 M3: corpo della rotta, autorizzazione senza database
    r = _app(misc.bp).get("/v1/cifra/ingrediente/ing-x", headers={"Authorization": "Bearer " + CHIAVE})
    assert r.status_code == 200
    d = r.get_json()
    assert d["semaforo_haccp"] != "verde"
    assert d["semaforo_haccp"] == "non_valutabile"
    assert d["shelf_life_giorni"] is None          # niente 999
    assert d["shelf_life_motivo"]


def test_shelf_presente_comportamento_invariato(monkeypatch):
    """Fuori perimetro (proposta nella PR): con shelf life presente il semaforo resta com'era."""
    import db
    dato = {"operativo": {"yield": 90, "shelf_life_giorni": 2}}
    monkeypatch.setattr(db, "carica_grafo",
                        lambda: _DbGrafoFinto([("ing-y", "Panna", dato)]))
    monkeypatch.setenv("MATTER_SERVICE_KEY", CHIAVE)        # D0 M0: rotta con credenziali
    ponte_finto(monkeypatch)   # D0 M3: corpo della rotta, autorizzazione senza database
    d = _app(misc.bp).get("/v1/cifra/ingrediente/ing-y",
                          headers={"Authorization": "Bearer " + CHIAVE}).get_json()
    assert d["shelf_life_giorni"] == 2 and d["semaforo_haccp"] == "rosso"


# ── 5. Invariante sulla funzione condivisa ──

@pytest.mark.parametrize("kw", [
    {}, {"temperatura": None}, {"temperatura": 0}, {"temperatura": -18},
    {"aw": 0.84, "ph": 4.5, "temperatura": 4}, {"brix": 70, "temperatura": 20},
    {"idratazione": 70, "temperatura": 25}, {"aw": 0.3, "ph": 3.0, "temperatura": 2},
])
def test_profilo_mai_durata_ne_verde(kw):
    from cifra_utils import _calcola_profilo_sicurezza
    d = _calcola_profilo_sicurezza(**kw)
    _non_valutabile(d)
