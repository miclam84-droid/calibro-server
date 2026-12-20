"""Audit design 19/12, punto 12 — elenco /scienza.

Prima: 355 schede in una pagina sola (49.000 px su mobile), categorie doppie «Caffe 23» e
«Caffetteria 1», doppioni visibili (Tamping ×2, Temperaggio del cioccolato ×2).
Dopo: ricerca per titolo, filtro per disciplina, 30 voci alla volta con «Mostra altre»;
caffe/caffetteria unite in visualizzazione; titoli identici (senza accenti e maiuscole) in una
voce sola che porta alla scheda più completa, con le altre raggiungibili. Senza JavaScript la
pagina mostra l'elenco alfabetico completo. Le funzioni sono quelle VERE del template, eseguite
con node. Nessuna scrittura: il dato delle schede non cambia."""
import pytest

import db
from js_funzioni import esegui, estrai_funzione, leggi

T = "templates/scienza.html"


def _js():
    t = leggi(T)
    return "".join(estrai_funzione(t, "function " + n + "(") + ";\n"
                   for n in ("catScienza", "normTitolo", "vociScienza", "vocePer", "filtraVoci"))


SCHEDE = [
    {"slug": "tec-tamping", "nome": "Tamping (pressatura)", "categoria": "caffe",
     "stato_editoriale": "", "principio": "Corto."},
    {"slug": "tec-tamping-pressatura", "nome": "Tamping (pressatura)", "categoria": "caffe",
     "stato_editoriale": "ai_verified", "principio": "Più lungo e verificato."},
    {"slug": "tec-moka", "nome": "Moka", "categoria": "caffetteria", "stato_editoriale": "", "principio": ""},
    {"slug": "fen-aw", "nome": "Attività acqua (Aw)", "categoria": "trasversale", "stato_editoriale": "", "principio": "a"},
    {"slug": "fen-attivita-acqua", "nome": "Attivita dell'acqua (Aw)", "categoria": "trasversale",
     "stato_editoriale": "", "principio": "b"},
    {"slug": "x-1", "nome": "Crème brûlée", "categoria": "Pasticceria", "stato_editoriale": "", "principio": "x"},
    {"slug": "x-2", "nome": "CREME BRULEE", "categoria": "pasticceria", "stato_editoriale": "", "principio": "xy"},
]


def _corri(corpo):
    return esegui(_js(), "var S = %s;\n%s" % (__import__("json").dumps(SCHEDE), corpo), {})


def test_categorie_caffe_unite_in_caffetteria():
    e = _corri("esito(['caffe','Caffè','caffetteria','CAFFETERIA','bar','',null].map(catScienza));")
    assert e == ["caffetteria"] * 4 + ["bar", "altro", "altro"]


def test_titolo_normalizzato_senza_accenti_e_maiuscole():
    e = _corri("esito([normTitolo('Attività dell\\'acqua (Aw)'), normTitolo('Crème  Brûlée!')]);")
    assert e == ["attivita dell acqua aw", "creme brulee"]


def test_doppioni_solo_a_titolo_identico_e_voce_alla_scheda_piu_completa():
    e = _corri("var v = vociScienza(S); esito(v.map(function(x){ return [x.s.slug, x.altre.map(function(a){return a.slug;}), x.cat]; }));")
    voci = {r[0]: r for r in e}
    # Tamping: vince la scheda con stato editoriale; l'altra resta raggiungibile
    assert voci["tec-tamping-pressatura"][1] == ["tec-tamping"]
    assert "tec-tamping" not in voci
    assert voci["tec-tamping-pressatura"][2] == "caffetteria"
    # stesso stato (vuoto): vince l'anteprima più lunga; accenti e maiuscole non contano
    assert voci["x-2"][1] == ["x-1"]
    # «Attività acqua» e «Attivita dell'acqua» NON sono lo stesso titolo: restano due voci
    assert voci["fen-aw"][1] == [] and voci["fen-attivita-acqua"][1] == []
    assert len(e) == 5          # 7 schede → 5 voci; nessuna scheda sparisce
    tutte = sum(([r[0]] + r[1] for r in e), [])
    assert sorted(tutte) == sorted(s["slug"] for s in SCHEDE)


def test_ricerca_per_parole_del_titolo_e_filtro_disciplina():
    e = _corri(
        "var v = vociScienza(S); function sl(l){ return l.map(function(x){return x.s.slug;}).sort(); }\n"
        "esito({acqua: sl(filtraVoci(v, 'attivita acqua', '', null)),"
        " accento: sl(filtraVoci(v, 'CRÈME', '', null)),"
        " caff: sl(filtraVoci(v, '', 'caffetteria', null)),"
        " caffMoka: sl(filtraVoci(v, 'moka', 'caffetteria', null)),"
        " niente: sl(filtraVoci(v, 'moka', 'trasversale', null)),"
        " tema: sl(filtraVoci(v, '', '', ['acqua'])),"
        " tutte: filtraVoci(v, '  ', '', null).length});")
    assert e["acqua"] == ["fen-attivita-acqua", "fen-aw"]
    assert e["accento"] == ["x-2"]
    assert e["caff"] == ["tec-moka", "tec-tamping-pressatura"]
    assert e["caffMoka"] == ["tec-moka"] and e["niente"] == []
    assert e["tema"] == ["fen-attivita-acqua", "fen-aw"]
    assert e["tutte"] == 5


def test_filtro_disciplina_dopo_il_raggruppamento_trova_la_scheda_giusta():
    """Revisore 20/12, verifica 1: due schede con lo stesso titolo in discipline diverse. Il filtro
    per disciplina deve mostrare la scheda di QUELLA disciplina, anche se senza filtro la voce
    porta alla scheda dell'altra disciplina (la più completa)."""
    schede = [
        {"slug": "tec-emulsione-cucina", "nome": "Emulsione", "categoria": "cucina",
         "stato_editoriale": "ai_verified", "principio": "Lungo e verificato, cucina."},
        {"slug": "tec-emulsione-bar", "nome": "Emulsione", "categoria": "bar",
         "stato_editoriale": "", "principio": "Corto."},
    ]
    corpo = ("var S2 = %s; var v = vociScienza(S2);\n"
             "function r(l){ return l.map(function(x){ return [x.s.slug, x.altre.map(function(a){return a.slug;}), x.cat]; }); }\n"
             "var n = {}; v.forEach(function(x){ x.cats.forEach(function(c){ n[c]=(n[c]||0)+1; }); });\n"
             "esito({tutte: r(filtraVoci(v, '', '', null)), bar: r(filtraVoci(v, '', 'bar', null)),"
             " cucina: r(filtraVoci(v, '', 'cucina', null)), barCerca: r(filtraVoci(v, 'emuls', 'bar', null)),"
             " altra: r(filtraVoci(v, '', 'pasticceria', null)), voci: v.length, perCat: n,"
             " intatta: v[0].s.slug});") % __import__("json").dumps(schede)
    e = _corri(corpo)
    assert e["tutte"] == [["tec-emulsione-cucina", ["tec-emulsione-bar"], "cucina"]]
    assert e["bar"] == [["tec-emulsione-bar", ["tec-emulsione-cucina"], "bar"]]
    assert e["cucina"] == [["tec-emulsione-cucina", ["tec-emulsione-bar"], "cucina"]]
    assert e["barCerca"] == e["bar"]
    assert e["altra"] == []
    assert e["voci"] == 1 and e["perCat"] == {"cucina": 1, "bar": 1}
    assert e["intatta"] == "tec-emulsione-cucina"   # il filtro non modifica la voce originale


def test_conteggi_schede_e_voci_distinti():
    """Revisore 20/12, verifica 2: il totale delle schede (testata) non dipende dai filtri; il
    contatore dice quante VOCI sono mostrate su quante voci filtrate."""
    t = leggi(T)
    assert "schede.length+_L({it:' schede'" in t                       # testata: totale schede, fisso
    assert "' in '+voci.length+' voci (le schede con titolo identico stanno in una voce sola)'" in t
    assert "tutte.length+_L({it:' voci'" in t                          # contatore: voci filtrate
    blocco = t[t.index("function disegna(){"):t.index("function segna(){")]
    assert "schede.length" not in blocco                                # i filtri non toccano il totale schede


def test_lista_a_pagine_da_30_con_mostra_altre():
    t = leggi(T)
    assert "var PASSO_LISTA = 30;" in t
    assert "tutte.slice(0, stato.limite)" in t
    assert "stato.limite+=PASSO_LISTA" in t
    assert "Mostra altre " in t
    # niente più indice «Salta a» che rendeva tutte le 355 schede in pagina
    assert "Salta a" not in t


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("ADMIN_SECRET", "chiave-di-prova")
    from app import app
    app.config["TESTING"] = True
    return app.test_client()


class _R:
    def __init__(self, righe):
        self.righe = righe

    def fetchall(self):
        return self.righe


class _Grafo:
    def __init__(self):
        self.query = []

    def execute(self, sql, params=()):
        s = " ".join(sql.split())
        self.query.append(s)
        assert s.upper().startswith("SELECT"), "solo letture"
        if "'Fenomeno','Tecnica'" in s and not params:
            return _R([("fen-aw", "Attività acqua (Aw)"), ("tec-moka", "Moka <b>")])
        return _R([])


def test_senza_js_elenco_completo_con_link(client, monkeypatch):
    g = _Grafo()
    monkeypatch.setattr(db, "carica_grafo", lambda: g)
    h = client.get("/scienza").get_data(as_text=True)
    assert "<noscript>" in h and 'class="ns-ul"' in h
    assert '<a href="/scienza/fen-aw">Attività acqua (Aw)</a>' in h
    assert "Moka &lt;b&gt;" in h            # nome escapato da Jinja
    assert "2 schede, in ordine alfabetico" in h
    assert all(q.upper().startswith("SELECT") for q in g.query)


def test_senza_js_solo_sull_elenco_e_db_giu_resta_la_pagina(client, monkeypatch):
    g = _Grafo()
    monkeypatch.setattr(db, "carica_grafo", lambda: g)
    h = client.get("/scienza/fen-aw").get_data(as_text=True)
    assert 'class="ns-ul"' not in h

    class _Giu:
        def execute(self, *a, **k):
            raise RuntimeError("DB giù")
    monkeypatch.setattr(db, "carica_grafo", lambda: _Giu())
    r = client.get("/scienza")
    assert r.status_code == 200 and 'class="ns-ul"' not in r.get_data(as_text=True)
