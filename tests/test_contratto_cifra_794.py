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
    monkeypatch.setattr(cifra, "_auth_cifra", lambda: "u-test")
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
