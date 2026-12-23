"""Testi tagliati a metà parola (audit design 19/12, problema 4 e correzione 5).

Prima: le rotte che servono Principi, elenco Scienza, «Cosa sapere» della scheda,
fenomeni madre e la lezione facevano `testo[:N]` e il taglio cadeva a metà parola
("tuorlo 65-", "gelato ricristalli", "fredd"), senza puntini.
Dopo: il taglio cade a fine frase, o a fine parola con «…» (testo_breve.taglia).
Niente Postgres: grafo e connessione finti in memoria."""
import json

import flask
import pytest

import db
from testo_breve import taglia

# 400 caratteri, un'unica frase lunga: il vecchio [:N] cade a metà di una parola.
LUNGO = ("Il tuorlo coagula fra 62 e 65 gradi mentre l'albume comincia prima e finisce dopo, "
         "per questo una crema inglese cotta piano resta liscia e vellutata invece di "
         "stracciarsi in grumi, e la stessa logica vale per il gelato che ricristallizza "
         "quando la temperatura sale e scende troppe volte nella vetrina del banco durante "
         "il servizio della sera, perche i cristalli piccoli si sciolgono e quelli grandi "
         "crescono a spese loro fino a sentirsi sotto i denti come sabbia fine e fredda")


def _parole(t):
    return set(t.replace("…", " ").replace(",", " ").replace(".", " ").split())


def _intero(corto, lungo=LUNGO, limite=None):
    """Il testo accorciato finisce a fine frase o con «…» dopo una parola intera."""
    assert corto, "vuoto"
    if limite is not None:
        assert len(corto) <= limite, (len(corto), limite)
    tutte = _parole(lungo)
    ultima = corto.rstrip("…").split()[-1].strip(",.;:")
    assert ultima in tutte, "parola tagliata: %r" % ultima
    assert corto.endswith("…") or corto.endswith((".", "!", "?")), corto[-20:]


# ── la funzione ────────────────────────────────────────────────────────────────

def test_testo_corto_resta_uguale():
    assert taglia("  Ciao mondo.  ", 50) == "Ciao mondo."
    assert taglia(None, 10) == ""


@pytest.mark.parametrize("limite", [20, 57, 100, 160, 250, 280, 300])
def test_taglia_a_fine_parola_con_puntini(limite):
    _intero(taglia(LUNGO, limite), limite=limite)


def test_preferisce_la_fine_frase_senza_puntini():
    t = "Prima frase abbastanza lunga da contare. Seconda frase che non entra nel limite di sicuro."
    assert taglia(t, 60) == "Prima frase abbastanza lunga da contare."


def test_frase_troppo_corta_non_basta():
    t = "Sì. Poi una frase lunghissima che continua oltre il limite senza fermarsi mai qui."
    corto = taglia(t, 40)
    assert corto.endswith("…") and len(corto) <= 40 and corto != "Sì."


def test_niente_trattino_o_virgola_prima_dei_puntini():
    corto = taglia("tuorlo 65-70 gradi, poi albume e altro ancora fino alla fine", 12)
    assert corto == "tuorlo…", corto
    corto = taglia("prima parte, seconda parte molto lunga", 14)
    assert corto == "prima parte…", corto


def test_parola_sola_piu_lunga_del_limite():
    assert taglia("a" * 50, 10) == "a" * 9 + "…"


def test_non_tocca_i_decimali():
    corto = taglia("Serve 1.5 g di sale per litro e poi molto altro testo che continua", 30)
    assert "1.5" in corto and corto.endswith("…")


# ── le rotte ────────────────────────────────────────────────────────────────────

class _Riga(dict):
    pass


class _GrafoFinto:
    def __init__(self, righe):
        self.righe = righe

    def execute(self, sql, params=()):
        righe = self.righe

        class _R:
            def fetchall(self_inner):
                return righe

            def fetchone(self_inner):
                return righe[0] if righe else None
        return _R()


def _riga(id_, nome, data):
    return _Riga(id=id_, name=nome, data=data)


@pytest.fixture
def client_misc(monkeypatch):
    from routes.misc import bp
    app = flask.Flask(__name__)
    app.register_blueprint(bp)
    return app.test_client()


def test_elenco_scienza_anteprima_a_fine_parola(client_misc, monkeypatch):
    monkeypatch.setattr(db, "carica_grafo", lambda: _GrafoFinto(
        [_riga("fen-x", "Prova", {"contenuto_strutturato": {"principio": LUNGO}, "disciplina": "gelateria"})]))
    r = client_misc.get("/v1/schede-scienza")
    assert r.status_code == 200
    s = r.get_json()["schede"][0]
    _intero(s["principio"], limite=160)


def test_scheda_cosa_sapere_e_perche_a_fine_parola():
    from routes.misc import _fenomeno_a_scheda
    d = _fenomeno_a_scheda({"contenuto_strutturato": {"spiegazione": LUNGO, "principio": LUNGO}}, "Prova", "fen-x")
    _intero(d["cosa_sapere"], limite=280)
    _intero(d["livelli"]["capisco"]["perche"], limite=300)
    assert d["principio"] == LUNGO          # il principio intero NON si accorcia


class _CursoreFinto:
    def __init__(self, righe):
        self.righe = righe

    def execute(self, *a, **k):
        pass

    def fetchall(self):
        return self.righe

    def fetchone(self):
        return (0,)

    def close(self):
        pass


class _ConnFinta:
    def __init__(self, righe):
        self.righe = righe

    def cursor(self):
        return _CursoreFinto(self.righe)

    def close(self):
        pass


def test_principi_descrizione_a_fine_parola(monkeypatch):
    import psycopg2
    import routes.api as api
    monkeypatch.setattr(psycopg2, "connect", lambda *a, **k: _ConnFinta(
        [("prin-x", "Legge di prova", {"scheda": {"descrizione": LUNGO, "formula": "x=y"}})]))
    monkeypatch.setattr(api, "_release_conn", lambda c: None)
    app = flask.Flask(__name__)
    app.register_blueprint(api.bp)
    r = app.test_client().get("/v1/principi")
    p = r.get_json()["principi"][0]
    _intero(p["descrizione"], limite=250)


def test_fenomeni_madre_principio_a_fine_parola(monkeypatch):
    import contextlib
    import routes.api as api

    @contextlib.contextmanager
    def _connessione():
        yield _ConnFinta([("fen-m", "Madre", json.dumps({"is_fenomeno_madre": True, "principio": LUNGO}))])
    monkeypatch.setattr(db, "connessione", _connessione)
    app = flask.Flask(__name__)
    app.register_blueprint(api.bp)
    r = app.test_client().get("/v1/fenomeni-madre")
    m = r.get_json()["fenomeni_madre"]
    assert m, r.get_json()
    _intero(m[0]["principio"], limite=160)
