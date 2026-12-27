"""#853, verdetto del revisore 25/12: «NASCONDERE. Non correggere con spiegazioni improvvisate.»

Tre perche' scritti a mano da /admin/amplia-contrasto escono dalla visualizzazione (pagine e
API pubbliche) finche' non ci saranno fonti: piccante/dolce (TRPV1), amaro/grasso (secrezione
biliare), umami/acido (non spiega il vettore). Lista esplicita con motivo in routes/criteri.py
(PERCHE_CONTRASTO_NASCOSTI). Il quarto (grasso/acido) e ogni altro perche' restano come prima;
la relazione di contrasto resta elencata con la sua origine. Il DB non si tocca."""
import contextlib
import glob
import json
import os
import re

import flask
import pytest

import db
import routes.criteri as criteri
from js_funzioni import RADICE, leggi

FONTE_MANO = "dataset Matter Lab (vettori estesi)"
ADMIN = leggi("routes/admin.py")
# i quattro vettori come li scrive /admin/amplia-contrasto (letti dal sorgente, non ricopiati)
_AMPLIA = ADMIN.split("def admin_amplia_contrasto", 1)[1].split("\n@bp.route", 1)[0]
VETTORI = dict(re.findall(r'\("\w+", "\w+", "(\w+)",\s*"([^"]+)"\)', _AMPLIA))
NASCOSTI = ["piccante_bilancia_dolce", "amaro_pulisce_grasso", "umami_esalta_sapidita"]
VISIBILE = "grasso_taglia_acido"


def _arco(tipo, con_tipo=True):
    d = {"fonte": FONTE_MANO, "perche": VETTORI[tipo]}
    if con_tipo:
        d["tipo"] = tipo
    return d


def test_lista_esplicita_con_motivo_e_testi_uguali_all_admin():
    assert set(VETTORI) == set(NASCOSTI) | {VISIBILE}
    assert sorted(criteri.PERCHE_CONTRASTO_NASCOSTI) == sorted(NASCOSTI)
    for tipo, voce in criteri.PERCHE_CONTRASTO_NASCOSTI.items():
        assert voce["motivo"].strip()
        assert voce["testo"] == VETTORI[tipo]            # stesso testo scritto negli archi
    assert "TRPV1" in VETTORI["piccante_bilancia_dolce"]
    assert "biliare" in VETTORI["amaro_pulisce_grasso"]


@pytest.mark.parametrize("tipo", NASCOSTI)
def test_riconosciuto_per_tipo_e_per_testo(tipo):
    assert criteri.perche_contrasto_nascosto(_arco(tipo))
    assert criteri.perche_contrasto_nascosto(_arco(tipo, con_tipo=False))
    assert criteri.perche_contrasto_nascosto(testo="  " + VETTORI[tipo].upper() + " ")


def test_gli_altri_perche_non_sono_nascosti():
    assert not criteri.perche_contrasto_nascosto(_arco(VISIBILE))
    assert not criteri.perche_contrasto_nascosto({"perche": "qualunque altro testo"})
    assert not criteri.perche_contrasto_nascosto({})
    assert not criteri.perche_contrasto_nascosto(None)


class _Cur:
    def __init__(self, righe):
        self.righe = righe

    def execute(self, sql, params=()):
        self.sql = sql

    def fetchall(self):
        return self.righe


def test_contrasto_nasconde_i_tre_e_lascia_il_resto():
    cur = _Cur([
        ("cacao", [_arco("amaro_pulisce_grasso")]),
        ("limone", [_arco("umami_esalta_sapidita"), _arco(VISIBILE)]),   # due archi: resta il visibile
        ("miele", [json.dumps(_arco("piccante_bilancia_dolce", con_tipo=False))]),
        ("panna", [_arco(VISIBILE)]),
    ])
    out = {r["ingrediente"]: r for r in criteri._contrasto(cur, "ing-x")}
    assert list(out) == ["cacao", "limone", "miele", "panna"]          # nessuna relazione tolta
    testo = json.dumps(out, ensure_ascii=False)
    for tipo in NASCOSTI:
        assert VETTORI[tipo] not in testo
    assert "TRPV1" not in testo and "biliare" not in testo
    for nome in ("cacao", "miele"):
        ev = out[nome]["evidenza"]
        assert ev["origine"] == "a_mano" and ev["perche_nascosto"] is True
        assert "perche_a_mano" not in ev
        assert "spiegazione ritirata" in out[nome]["perche"]
    assert out["limone"]["evidenza"]["perche_a_mano"] == VETTORI[VISIBILE]
    assert "perche_nascosto" not in out["limone"]["evidenza"]
    assert out["panna"]["evidenza"]["perche_a_mano"] == VETTORI[VISIBILE]
    assert out["panna"]["perche"].endswith(VETTORI[VISIBILE])


# ---------- API pubbliche: /v1/criteri e /v1/grafo-ego ----------

class _CurSql:
    """Cursore finto: righe dei contrasti alla query dei contrasti, vuoto altrove."""
    def __init__(self, contrasti, nodo=None):
        self.contrasti, self.nodo, self.sql = contrasti, nodo, ""

    def execute(self, sql, params=()):
        self.sql = sql

    def fetchone(self):
        return self.nodo if self.nodo is not None else (1,)

    def fetchall(self):
        if "abbinamento_contrasto" in self.sql or "e.relation FROM edges" in self.sql:
            return self.contrasti
        return []

    def close(self):
        pass


class _Conn:
    def __init__(self, cur):
        self._cur = cur

    def cursor(self):
        return self._cur

    def close(self):
        pass


def test_api_criteri_non_mostra_i_tre(monkeypatch):
    righe = [("cacao", [_arco("amaro_pulisce_grasso")]), ("miele", [_arco("piccante_bilancia_dolce")]),
             ("parmigiano", [_arco("umami_esalta_sapidita")]), ("panna", [_arco(VISIBILE)])]

    @contextlib.contextmanager
    def conn():
        yield _Conn(_CurSql(righe))

    monkeypatch.setattr(criteri, "DATABASE_URL", "postgres://finto")
    monkeypatch.setattr(criteri, "connessione", conn)
    monkeypatch.setattr(criteri, "_risolvi_nodo", lambda cur, x: ("ing-x", x))
    for f in ("_struttura_gusto", "_tradizione", "_base_aromatica"):
        monkeypatch.setattr(criteri, f, lambda *a, **k: [])
    app = flask.Flask("t")
    app.register_blueprint(criteri.bp)
    for lang in ("it", "en", "es"):
        r = app.test_client().get("/v1/criteri/pomodoro?lang=" + lang)
        testo = r.get_data(as_text=True)
        assert r.status_code == 200
        dati = json.loads(testo)
        nomi = [x["ingrediente"] for x in dati["relazioni"] if x["criterio"] == "contrasto"]
        assert sorted(nomi) == ["cacao", "miele", "panna", "parmigiano"]
        for tipo in NASCOSTI:
            assert VETTORI[tipo] not in dati.__repr__() and "TRPV1" not in testo
        assert "biliare" not in testo and "glutammico" not in testo
        assert "resetta il palato" in testo                     # il perche' rimasto si vede


def test_api_grafo_ego_non_mostra_i_tre(monkeypatch):
    import routes.api as api
    righe = [("cacao", _arco("amaro_pulisce_grasso"), "abbinamento_contrasto"),
             ("miele", _arco("piccante_bilancia_dolce"), "abbinamento_contrasto"),
             ("parmigiano", _arco("umami_esalta_sapidita", con_tipo=False), "abbinamento_contrasto"),
             ("panna", _arco(VISIBILE), "abbinamento_contrasto")]
    cur = _CurSql(righe, nodo=("ing-x", {"abbinamenti": [
        {"ingrediente": "zucchero", "perche": VETTORI["piccante_bilancia_dolce"]}]}))
    monkeypatch.setattr(db, "_get_conn", lambda: _Conn(cur))
    monkeypatch.setattr(db, "_release_conn", lambda c: None)
    monkeypatch.setattr(api, "_pulisci_abbinamenti", lambda lista, **k: lista)
    app = flask.Flask("t")
    app.register_blueprint(api.bp)
    r = app.test_client().get("/v1/grafo-ego/pomodoro")
    testo = r.get_data(as_text=True)
    assert r.status_code == 200, testo
    vicini = {v["nome"]: v for v in r.get_json()["vicini"]}
    assert {"cacao", "miele", "parmigiano", "panna", "zucchero"} <= set(vicini)
    assert "TRPV1" not in testo and "biliare" not in testo and "glutammico" not in testo
    for nome in ("cacao", "miele", "parmigiano"):
        assert vicini[nome]["perche"] == "contrasto da verificare al banco"
    assert vicini["zucchero"]["perche"] == ""
    assert vicini["panna"]["perche"] == VETTORI[VISIBILE][:100]


# ---------- pagine: nessun testo fisso, nessun altro posto che li riscriva ----------

def test_nessuna_pagina_ne_script_contiene_i_tre_testi():
    file = glob.glob(os.path.join(RADICE, "templates", "**", "*.html"), recursive=True) + \
        glob.glob(os.path.join(RADICE, "static", "**", "*.js"), recursive=True)
    assert file
    for p in file:
        with open(p, encoding="utf-8", errors="ignore") as f:
            s = f.read()
        for tipo in NASCOSTI:
            assert VETTORI[tipo] not in s, (p, tipo)


def test_i_tre_testi_solo_nell_admin_e_nella_lista():
    """Guardia permanente: se un altro modulo li ricopia (o li manda a una pagina), il test lo dice."""
    dove = set()
    for p in glob.glob(os.path.join(RADICE, "**", "*.py"), recursive=True):
        if os.sep + "tests" + os.sep in p or os.sep + "." in p:
            continue
        with open(p, encoding="utf-8", errors="ignore") as f:
            s = " ".join(f.read().split())
        if any(" ".join(VETTORI[t].split()) in s.replace('" "', "") for t in NASCOSTI):
            dove.add(os.path.relpath(p, RADICE))
    assert dove == {os.path.join("routes", "admin.py"), os.path.join("routes", "criteri.py")}, dove
