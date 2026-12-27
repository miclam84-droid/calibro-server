"""Contratto con Cifra dopo la PR #794: nessun verde implicito sulle rotte che Cifra usa davvero.

Fonte: risposta di Cifra del 25/12 (codice di produzione Cifra, commit 9034b11).
Cifra chiama /v1/sicurezza, /v1/sicurezza/batch, /v1/ricetta/{id}, /v1/ricetta/{id}/sicurezza,
/v1/cifra/ricette (e /v1/ricette come lista). Il suo parser:
  - riconosce il «non valutabile» SOLO con valutabile === false oppure con la stringa esatta
    "non_valutabile" (matter.py:profilo_non_valutabile); qualunque altra forma = valutabile;
  - mostra «🟢 Si conserva fino a N giorni» quando shelf_life_giorni e' un numero, anche con
    zona di pericolo o flag sconosciuto; classi «ok» (verde) per shelf life > 3, pH < 4,6 e Aw;
  - legge l'Aw sulle chiavi aw / water_activity / attivita_acqua / aw_stimata.
Questi test emulano quelle regole e verificano che, dopo la #794, nessuna risposta dia a Cifra
un numero di giorni, un'Aw o un pH stimati da Matter, o un metodo di conservazione; e che ogni
profilo porti ENTRAMBI i segnali che Cifra riconosce (valutabile false e "non_valutabile").
Niente DB e nessuna chiave vera: letture finte via monkeypatch.
"""
import re
from aiuto_decoratore_finto import ponte_finto  # D0 M3

import flask
import pytest

import routes.cifra as cifra

CHIAVE = "chiave-solo-test"
CHIAVI_AW_CIFRA = ("aw", "water_activity", "attivita_acqua", "aw_stimata")
GIORNI = re.compile(r"\d+\s*(giorn|gg\b|days?\b|d[ií]as?\b)", re.IGNORECASE)

INPUT_SICUREZZA = [
    {},
    {"nome": "Pizza in teglia", "disciplina": "pizzeria"},
    {"nome": "Marmellata", "brix": 70},                       # prima: Aw stimata 0,839 («ok»)
    {"nome": "Pane", "idratazione": 70},                      # prima: Aw stimata 0,978
    {"nome": "Crema", "aw": 0.84, "ph": 4.5, "temperatura": 4},
    {"nome": "Gelato", "brix": 30, "temperatura": 0},
    {"nome": "Surgelato", "temperatura": -18},
    {"nome": "Salsa", "ph": 3.0, "temperatura": 25},
    {"nome": "Sciroppo", "aw": 0.3, "ph": 3.0, "temperatura": 2},
]


def _app(bp):
    app = flask.Flask(__name__)
    app.register_blueprint(bp)
    return app.test_client()


def _post(monkeypatch, path, body):
    monkeypatch.setenv("MATTER_SERVICE_KEY", CHIAVE)
    ponte_finto(monkeypatch)   # D0 M3: corpo della rotta, autorizzazione senza database
    r = _app(cifra.bp).post(path, json=body, headers={"Authorization": "Bearer " + CHIAVE})
    assert r.status_code == 200
    return r.get_json()


def _stringhe(v):
    if isinstance(v, str):
        yield v
    elif isinstance(v, dict):
        for x in v.values():
            yield from _stringhe(x)
    elif isinstance(v, list):
        for x in v:
            yield from _stringhe(x)


def _numero(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def verdi_impliciti_per_cifra(p, aw_inviata=None, ph_inviato=None):
    """Ritorna l'elenco dei motivi per cui il parser di Cifra potrebbe mostrare verde/«ok»."""
    motivi = []
    if p.get("contratto") != "matter-cifra/v0":
        motivi.append("contratto assente o diverso da matter-cifra/v0")
    if p.get("valutabile") is not False:
        motivi.append("valutabile non e' esattamente false")
    if p.get("flag_rischio") != "non_valutabile":
        motivi.append("flag_rischio non e' esattamente 'non_valutabile'")
    if _numero(p.get("shelf_life_giorni")):
        motivi.append("shelf_life_giorni numerico (🟢 Si conserva fino a N giorni)")
    if p.get("metodo_conservazione") is not None:
        motivi.append("metodo_conservazione presente")
    for k in CHIAVI_AW_CIFRA:
        v = p.get(k)
        if _numero(v) and v != aw_inviata:
            motivi.append("Aw stimata da Matter in %s=%s" % (k, v))
    ph = p.get("ph_stimato")
    if _numero(ph) and (ph_inviato is None or float(ph) != float(ph_inviato)):
        motivi.append("pH stimato da Matter: %s" % ph)
    for s in _stringhe(p):
        if GIORNI.search(s):
            motivi.append("durata in giorni nel testo: %r" % s[:60])
    return motivi


@pytest.mark.parametrize("body", INPUT_SICUREZZA)
def test_sicurezza_post_nessun_verde_implicito(monkeypatch, body):
    p = _post(monkeypatch, "/v1/sicurezza", body)
    assert verdi_impliciti_per_cifra(p, body.get("aw"), body.get("ph")) == []


def test_sicurezza_get_nessun_verde_implicito(monkeypatch):
    monkeypatch.setenv("MATTER_SERVICE_KEY", CHIAVE)
    ponte_finto(monkeypatch)   # D0 M3: corpo della rotta, autorizzazione senza database
    p = _app(cifra.bp).get("/v1/sicurezza?brix=70&temperatura=4",
                           headers={"Authorization": "Bearer " + CHIAVE}).get_json()
    assert verdi_impliciti_per_cifra(p) == []
    assert p["aw_stimata"] is None          # niente Aw dalla formula sul Brix


def test_sicurezza_batch_nomi_e_articoli(monkeypatch):
    d = _post(monkeypatch, "/v1/sicurezza/batch", {"nomi": ["Panna fresca", "Cornetto"]})
    for p in d["profili"].values():
        assert verdi_impliciti_per_cifra(p) == []
    arts = [dict(b, nome=b.get("nome") or "Senza nome") for b in INPUT_SICUREZZA]
    d = _post(monkeypatch, "/v1/sicurezza/batch", {"articoli": arts})
    assert d["totale"] == len({a["nome"] for a in arts})
    for a in arts:
        assert verdi_impliciti_per_cifra(d["profili"][a["nome"]], a.get("aw"), a.get("ph")) == []


class _Cur:
    def __init__(self, righe): self.righe = righe
    def execute(self, *a, **k): pass
    def fetchone(self): return self.righe[0] if self.righe else None
    def fetchall(self): return self.righe
    def close(self): pass


class _Conn:
    def __init__(self, righe): self.righe = righe
    def cursor(self): return _Cur(self.righe)


def _db_finto(monkeypatch, righe):
    ponte_finto(monkeypatch, sempre=True)   # D0 M3: prima _auth_cifra → "u-test"
    monkeypatch.setattr(cifra, "DATABASE_URL", "postgres://finto")
    monkeypatch.setattr(cifra, "_get_conn", lambda: _Conn(righe))
    monkeypatch.setattr(cifra, "_release_conn", lambda *a, **k: None)


@pytest.mark.parametrize("riga", [
    (7, "Marmellata", "pasticceria", None, 70, None, None, None, None, None),   # solo Brix
    (8, "Pane", "bakery", None, None, None, None, 70, None, None),              # solo idratazione
    (9, "Crema", "pasticceria", 6.5, 20, None, 4, None, None, None),
    (10, "Sciroppo", "bar", 3.0, 65, None, 0, None, None, None),
])
def test_ricetta_id_sicurezza_nessun_verde_implicito(monkeypatch, riga):
    _db_finto(monkeypatch, [riga])
    p = _app(cifra.bp).get("/v1/ricetta/%d/sicurezza" % riga[0]).get_json()
    # questa rotta non riceve mai un'Aw: aw_stimata deve restare null; il pH e' quello salvato
    assert verdi_impliciti_per_cifra(p, aw_inviata=None, ph_inviato=riga[3]) == []
    assert p["aw_stimata"] is None


def test_ricetta_id_solo_dati_salvati_niente_sicurezza(monkeypatch):
    riga = (7, "Marmellata", "pasticceria", [], [], 3.2, 70, None, None, None, None, None, None,
            "2026-12-25")
    _db_finto(monkeypatch, [riga])
    d = _app(cifra.bp).get("/v1/ricetta/7").get_json()
    chiavi = set(d) | set(d["misure_fisiche"])
    assert not chiavi & {"shelf_life_giorni", "semaforo_haccp", "zona_pericolo", "flag_rischio",
                         "metodo_conservazione", *CHIAVI_AW_CIFRA}
    assert d["misure_fisiche"]["ph"] == 3.2           # il dato salvato dall'utente, non una stima
    assert not any(GIORNI.search(s) for s in _stringhe(d))


def test_cifra_ricette_solo_elenco(monkeypatch):
    _db_finto(monkeypatch, [(7, "Marmellata", "pasticceria", "2026-12-25")])
    d = _app(cifra.bp).get("/v1/cifra/ricette").get_json()
    assert d == [{"id": 7, "nome": "Marmellata", "disciplina": "pasticceria", "ts": "2026-12-25"}]


# ══ Contratto matter-cifra/v0, parte A, aggiunte Δ1-Δ6 (bozza 25/12) ══════════════════════

V0 = "matter-cifra/v0"
VIETATE = re.compile(r"conform|a norma|certificat|sostitu|complian|certified|replace|sustitu",
                     re.IGNORECASE)


def _client(monkeypatch):
    monkeypatch.setenv("MATTER_SERVICE_KEY", CHIAVE)
    ponte_finto(monkeypatch)   # D0 M3: corpo della rotta, autorizzazione senza database
    return _app(cifra.bp)


AUTH = {"Authorization": "Bearer " + CHIAVE}


def _testo3(t):
    assert isinstance(t, dict) and set(t) == {"it", "en", "es"}
    assert all(isinstance(v, str) and len(v) > 20 for v in t.values())


def test_delta1_versione_su_risposte_valide(monkeypatch):
    c = _client(monkeypatch)
    for r in (c.post("/v1/sicurezza", json={"ph": 4.2}, headers=AUTH),
              c.get("/v1/sicurezza?ph=4.2", headers=AUTH),
              c.post("/v1/sicurezza/batch", json={"nomi": ["Panna"]}, headers=AUTH)):
        assert r.status_code == 200
        assert r.headers["X-Matter-Contratto"] == V0 and r.get_json()["contratto"] == V0
    assert r.get_json()["profili"]["Panna"]["contratto"] == V0
    _db_finto(monkeypatch, [(9, "Crema", "pasticceria", 6.5, 20, None, 4, None, None, None)])
    r = _app(cifra.bp).get("/v1/ricetta/9/sicurezza")
    assert r.headers["X-Matter-Contratto"] == V0 and r.get_json()["contratto"] == V0


def test_delta1_delta5_errori_con_versione_e_codice(monkeypatch):
    c = _client(monkeypatch)
    r = c.post("/v1/sicurezza", json={})                      # niente chiave
    assert r.status_code == 401
    j = r.get_json()
    assert r.headers["X-Matter-Contratto"] == V0 and j["contratto"] == V0
    assert j["codice"] == "autenticazione_richiesta" and j["rif"] is None and j["errore"]
    r = c.post("/v1/sicurezza/batch", json={}, headers={"Authorization": "Bearer sbagliata"})
    assert r.status_code == 401 and r.get_json()["codice"] == "autenticazione_richiesta"
    ponte_finto(monkeypatch, user_id=None, sempre=True)   # D0 M3: prima _auth_cifra → None
    r = _app(cifra.bp).get("/v1/ricetta/9/sicurezza")
    assert r.status_code == 401 and r.get_json()["codice"] == "autenticazione_richiesta"
    _db_finto(monkeypatch, [])
    r = _app(cifra.bp).get("/v1/ricetta/9/sicurezza")
    assert r.status_code == 404 and r.get_json()["codice"] == "non_trovato"
    assert r.headers["X-Matter-Contratto"] == V0
    monkeypatch.setattr(cifra, "DATABASE_URL", "")
    r = _app(cifra.bp).get("/v1/ricetta/9/sicurezza")
    assert r.status_code == 503 and r.get_json()["codice"] == "servizio_non_disponibile"


def test_delta5_errore_interno_senza_testo_tecnico(monkeypatch):
    def _rotto():
        raise RuntimeError('relation "esperimenti" does not exist; utente@esempio.it')
    _db_finto(monkeypatch, [])
    monkeypatch.setattr(cifra, "_get_conn", _rotto)
    r = _app(cifra.bp).get("/v1/ricetta/9/sicurezza", headers={"Accept-Language": "en-GB"})
    assert r.status_code == 500 and r.headers["X-Matter-Contratto"] == V0
    j = r.get_json()
    assert j["codice"] == "errore_interno" and re.fullmatch(r"[0-9A-F]{8}", j["rif"])
    assert j["rif"] in j["errore"] and "internal problem" in j["errore"]
    assert "esperimenti" not in r.get_data(as_text=True) and "@" not in r.get_data(as_text=True)


@pytest.mark.parametrize("body", [
    {"ph": "abc"}, {"aw": "molto"}, {"temperatura": "freddo"}, {"brix": True}, {"ph": [4]},
    {"aw": {"v": 0.9}}, {"aw": 1.5}, {"aw": -0.1}, {"brix": 120}, {"idratazione": -5},
    {"temperatura": -300}, {"temperatura_conservazione_c": "x"}, {"nome": 5},
], ids=lambda b: "-".join("%s=%r" % kv for kv in b.items()))
def test_delta4_ingressi_non_validi_400(monkeypatch, body):
    r = _client(monkeypatch).post("/v1/sicurezza", json=body, headers=AUTH)
    assert r.status_code == 400, r.get_data(as_text=True)
    j = r.get_json()
    assert j["codice"] == "ingresso_non_valido" and j["contratto"] == V0 and j["errore"]
    assert "Traceback" not in j["errore"] and "float" not in j["errore"]


@pytest.mark.parametrize("testo", ['{"ph": NaN}', '{"aw": Infinity}', '{"temperatura": -Infinity}'])
def test_delta4_nan_infinito_400(monkeypatch, testo):
    r = _client(monkeypatch).post("/v1/sicurezza", data=testo, headers=dict(AUTH, **{"Content-Type": "application/json"}))
    assert r.status_code == 400 and r.get_json()["codice"] == "ingresso_non_valido"
    assert "finito" in r.get_json()["errore"]


def test_delta4_get_testo_non_diventa_none_in_silenzio(monkeypatch):
    c = _client(monkeypatch)
    r = c.get("/v1/sicurezza?ph=abc", headers=AUTH)
    assert r.status_code == 400 and r.get_json()["codice"] == "ingresso_non_valido"
    r = c.get("/v1/sicurezza?ph=nan&lang=en", headers=AUTH)
    assert r.status_code == 400 and "finite" in r.get_json()["errore"]


def test_delta4_corpo_e_batch_non_validi(monkeypatch):
    c = _client(monkeypatch)
    for path, kw in (("/v1/sicurezza", {"json": [1, 2]}),
                     ("/v1/sicurezza", {"data": "{non json", "content_type": "application/json"}),
                     ("/v1/sicurezza/batch", {"json": {"articoli": "Panna"}}),
                     ("/v1/sicurezza/batch", {"json": {"nomi": "Panna"}}),
                     ("/v1/sicurezza/batch", {"json": {"articoli": [7]}}),
                     ("/v1/sicurezza/batch", {"json": {"articoli": [{"nome": "Panna", "aw": "x"}]}}),
                     ("/v1/sicurezza/batch", {"json": {"articoli": [{"nome": "A", "ph": 4}, {"nome": "B", "ph": float("nan")}]}})):
        if "json" in kw and isinstance(kw["json"], dict):
            import json as _j
            kw = {"data": _j.dumps(kw["json"]), "content_type": "application/json"}
        r = c.post(path, headers=AUTH, **kw)
        assert r.status_code == 400, (path, kw, r.get_data(as_text=True))
        assert r.get_json()["codice"] == "ingresso_non_valido"


def test_delta4_valori_validi_e_vuoti_restano_200(monkeypatch):
    c = _client(monkeypatch)
    d = c.post("/v1/sicurezza", json={"ph": "4,5", "aw": "0.84", "temperatura": "", "brix": None},
               headers=AUTH).get_json()
    assert d["ph_stimato"] == 4.5 and d["aw_stimata"] == 0.84
    assert d["temperatura_conservazione_max_c"] is None
    r = c.post("/v1/sicurezza", headers=AUTH)                     # nessun corpo: profilo di soli null
    assert r.status_code == 200 and r.get_json()["valutabile"] is False
    d = c.post("/v1/sicurezza", json={"ph": 0, "temperatura": 0}, headers=AUTH).get_json()
    assert d["ph_stimato"] == 0.0 and d["temperatura_conservazione_max_c"] == 0.0   # 0 resta 0


def test_delta2_motivo_avvertenza_testo3_e_delta6_disclaimer(monkeypatch):
    c = _client(monkeypatch)
    profili = [c.post("/v1/sicurezza", json={"brix": 60}, headers=AUTH).get_json()]
    profili += list(c.post("/v1/sicurezza/batch", json={"nomi": ["Panna"]}, headers=AUTH)
                    .get_json()["profili"].values())
    _db_finto(monkeypatch, [(9, "Crema", "pasticceria", 6.5, 20, None, 4, None, None, None)])
    profili.append(_app(cifra.bp).get("/v1/ricetta/9/sicurezza").get_json())
    for p in profili:
        _testo3(p["motivo"])
        _testo3(p["avvertenza"])
        assert isinstance(p["disclaimer"], str) and "orientativ" not in p["disclaimer"].lower()
        for s in _stringhe(p):                                   # V3: parole vietate
            assert not VIETATE.search(s), s
