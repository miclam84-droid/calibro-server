"""Quarantena delle ricette segnalate (revisore 20/12, punto A1).

Una ricetta della lista data/ricette_quarantena.json non deve uscire da nessun canale pubblico,
nemmeno interrogando direttamente l'endpoint della singola ricetta (→ 404). Una ricetta non in
lista si comporta come prima. Se la lista non si legge, l'app non parte (fail-closed).

Niente database né rete: un db finto applica davvero il frammento SQL di esclusione
(id NOT IN (...)) che le query ricevono, quindi se una query perde il filtro la ricetta
in quarantena ricompare nella risposta e il test fallisce.
"""
import ast
import json
import pathlib
import re
import sqlite3
import subprocess
import sys

import flask
import pytest

import ricette_quarantena as Q

RADICE = pathlib.Path(__file__).resolve().parent.parent

# Una ricetta vera in quarantena e una vera fuori quarantena (dal registro 19/12).
QID, QNOME = "ric-gen-carnitas-di-maiale-confit", "Carnitas di maiale confit"
VID, VNOME = "ric-cls-frittura-di-paranza", "Frittura di Paranza"


def _riga(rid, nome, **extra):
    r = {"id": rid, "nome": nome, "disciplina": "cucina", "descrizione": "desc " + nome,
         "ingredienti": [{"nome": "maiale", "quantita": "1", "unita": "kg"}],
         "fenomeni": ["Reazione di Maillard"], "tecniche": ["tec-frittura"],
         "numeri": {"temperatura": "180°C"}, "punto_critico": "punto critico " + nome,
         "abbinamenti": {}, "vino_birra": None, "scheda_en": "", "scheda_es": "",
         "procedimento": [{"n": 1, "testo": "passo di " + nome, "numero_chiave": None}],
         "immagine": "", "immagine_autore": "", "immagine_url_fonte": "", "tempo_prep": 10,
         "tempo_cottura": 10, "difficolta": "media", "porzioni": "4", "applicazioni": [],
         "twist_di": None, "nome_en": nome, "nome_es": nome, "procedimento_en": [],
         "procedimento_es": [], "applicazioni_en": [], "applicazioni_es": [],
         "punto_critico_en": "", "punto_critico_es": "", "esperimento": "", "limite": "",
         "esperimento_en": "", "esperimento_es": "", "limite_en": "", "limite_es": "",
         "twist": "", "twist_en": "", "twist_es": "", "recipe_type": "madre",
         "parent_recipe_id": None, "variante_di": None, "portata": "secondo", "n": 1}
    r.update(extra)
    return r


class _Risultato(list):
    def fetchall(self):
        return list(self)

    def fetchone(self):
        return self[0] if self else None


class DbFinto:
    """Tabella ricette in memoria. Per le query su ricette applica il frammento
    «id NOT IN ('a','b')» che trova nell'SQL, il filtro «id=?» / «id<>?» e il COUNT per
    disciplina. I filtri per nome NON sono simulati: il db restituisce un superinsieme,
    quindi una ricetta in quarantena può sparire solo grazie al frammento di esclusione."""

    def __init__(self, righe):
        self.righe = righe
        self.sql = []

    def execute(self, sql, params=()):
        self.sql.append(sql)
        if not re.search(r"(FROM|JOIN)\s+ricette(?![_a-z])", sql):
            return _Risultato()
        m = re.search(r"\bid NOT IN \(([^)]*)\)", sql)
        escluse = set(re.findall(r"'([^']*)'", m.group(1))) if m else set()
        righe = [r for r in self.righe if r["id"] not in escluse]
        params = tuple(params or ())
        if re.search(r"\bid\s*<>\s*(\?|%s)", sql):
            righe = [r for r in righe if r["id"] != params[0]]
        elif re.search(r"WHERE\s+\(?\s*id\s*=\s*(\?|%s)", sql) and params:
            righe = [r for r in righe if r["id"] == params[0]
                     or (len(params) > 1 and r["nome"].lower() == str(params[1]).lower())]
        if "GROUP BY disciplina" in sql:
            conta = {}
            for r in righe:
                conta[r["disciplina"]] = conta.get(r["disciplina"], 0) + 1
            return _Risultato({"disciplina": d, "n": n} for d, n in conta.items())
        if "count(*)" in sql.lower():
            return _Risultato([{"n": len(righe)}])
        return _Risultato(dict(r) for r in righe)


def _db():
    return DbFinto([_riga(QID, QNOME), _riga(VID, VNOME)])


def _client(bp):
    app = flask.Flask(__name__)
    app.register_blueprint(bp)
    return app.test_client()


def _testo(resp):
    return resp.get_data(as_text=True)


def _assente(testo):
    assert QID not in testo and QNOME not in testo, "ricetta in quarantena esposta"


# ---------------------------------------------------------------- lista e helper

def test_lista_quarantena_dal_registro():
    doc = json.loads((RADICE / "data" / "ricette_quarantena.json").read_text(encoding="utf-8"))
    ids = [v["id"] for v in doc["ids"]]
    assert len(ids) == len(set(ids)) == 159
    assert QID in ids and VID not in ids  # paranza: unica riga del registro già verificata
    assert Q.ids_in_quarantena() == frozenset(ids)
    assert all(v["nome"].strip() and v["motivo"] for v in doc["ids"])


def test_lista_corrisponde_al_registro():
    """La lista è congelata e verificabile: coincide uno a uno con le ricette che nel registro
    (data/registro_ricette.csv) hanno almeno una riga non «verificata»."""
    import csv
    righe = list(csv.DictReader((RADICE / "data" / "registro_ricette.csv").open(encoding="utf-8")))
    aperte = {r["id"] for r in righe if r["stato"] != "verificata"}
    tutte = {r["id"] for r in righe}
    doc = json.loads((RADICE / "data" / "ricette_quarantena.json").read_text(encoding="utf-8"))
    ids = [v["id"] for v in doc["ids"]]
    assert len(ids) == len(set(ids)) == len(aperte) == 159          # 159 distinti, nessun doppione
    assert set(ids) == aperte                                         # uno a uno con il registro
    assert not (tutte - aperte) & set(ids)                            # nessuna ricetta tutta verificata
    assert "ric-cls-frittura-di-paranza" not in ids                   # unica riga, verificata (gruppo 01)
    assert "ric-fig-ceviche-di-tonno" in ids                          # C4p verificata, ma riga nuova aperta (C2n)
    for v in doc["ids"]:                                              # il motivo elenca le righe aperte
        codici = [r["codice"] for r in righe if r["id"] == v["id"] and r["stato"] != "verificata"]
        assert all(c in v["motivo"] for c in codici)


def test_nessuna_tabella_ricette_costruita_dinamicamente():
    """La guardia statica cerca «FROM/JOIN ricette» nel testo: una query con il nome della
    tabella costruito a runtime le sfuggirebbe. Qui si controlla che, fuori dagli endpoint
    admin, gli unici FROM/JOIN dinamici siano quelli noti, e che nessuno possa puntare a ricette."""
    pat = re.compile(r"(FROM|JOIN)\s+(\{|\"\s*\+|'\s*\+|%s\b)")
    noti = {"cancellazione_account.py"}  # DELETE su tabelle utente da una lista fissa
    trovati = set()
    for p in sorted(RADICE.rglob("*.py")):
        rel = p.relative_to(RADICE).as_posix()
        if rel.startswith(("tests/", "routes/admin", "scripts/", ".")) or "migrate" in rel:
            continue
        if pat.search(p.read_text(encoding="utf-8", errors="ignore")):
            trovati.add(rel)
    assert trovati <= noti, f"FROM/JOIN dinamici non censiti: {trovati - noti}"
    src = (RADICE / "cancellazione_account.py").read_text(encoding="utf-8")
    assert not re.search(r"[\"']ricette[\"']", src)  # la tabella ricette non è tra quelle toccate


def test_nessun_file_servito_contiene_ricette_in_quarantena():
    """Strade che non passano dal database: file statici, template e dati del repo."""
    ids = Q.ids_in_quarantena()
    esenti = {"data/ricette_quarantena.json", "data/registro_ricette.csv"}
    for cartella in ("static", "templates", "data"):
        for p in sorted((RADICE / cartella).rglob("*")):
            rel = p.relative_to(RADICE).as_posix()
            if not p.is_file() or rel in esenti or p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".ico", ".woff", ".woff2", ".pdf"):
                continue
            testo = p.read_text(encoding="utf-8", errors="ignore")
            presenti = [i for i in ids if re.search(r"(?<![a-z0-9-])" + re.escape(i) + r"(?![a-z0-9-])", testo)]
            assert not presenti, f"{rel} contiene ricette in quarantena: {presenti[:5]}"


def test_helper():
    assert not Q.ricetta_visibile(QID) and Q.ricetta_visibile(VID)
    assert Q.ricetta_visibile(None) and Q.ricetta_visibile("")
    assert Q.nome_in_quarantena("  carnitas DI maiale confit ") and not Q.nome_in_quarantena(VNOME)
    assert Q.filtra_ricette([{"id": QID}, {"id": VID}]) == [{"id": VID}]
    with pytest.raises(ValueError):
        Q.sql_escludi("id; DROP TABLE ricette")


def test_frammento_sql_valido_e_corretto():
    """Il frammento gira davvero su un motore SQL (sqlite in memoria) e toglie solo le
    ricette in quarantena."""
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE ricette (id TEXT, nome TEXT)")
    db.executemany("INSERT INTO ricette VALUES (?,?)", [(QID, QNOME), (VID, VNOME)])
    righe = db.execute("SELECT id FROM ricette WHERE " + Q.sql_escludi("id")).fetchall()
    assert righe == [(VID,)]
    assert "%" not in Q.sql_escludi("id")  # sicuro dentro query psycopg2 con parametri


def test_db_finto_senza_filtro_restituisce_la_ricetta():
    """Controllo del controllo: senza frammento il db finto restituisce anche la ricetta in
    quarantena (altrimenti i test qui sotto passerebbero per finta)."""
    ids = [r["id"] for r in _db().execute("SELECT id FROM ricette").fetchall()]
    assert QID in ids and VID in ids


# ---------------------------------------------------------------- fail-closed

@pytest.mark.parametrize("contenuto", [None, "{rotto", '{"ids": "x"}', '{"ids": [{"id": "Ric Con Spazi"}]}',
                                       '{"altro": []}', '{"ids": [{"id": "a\'b"}]}',
                                       '{"ids": [{"id": "ric-a", "nome": 5}]}', '{"ids": ["ric-a"]}'])
def test_lista_illeggibile_solleva(tmp_path, contenuto):
    f = tmp_path / "q.json"
    if contenuto is not None:
        f.write_text(contenuto, encoding="utf-8")
    with pytest.raises(Q.QuarantenaNonDisponibile):
        Q.carica_documento(f)
    with pytest.raises(Q.QuarantenaNonDisponibile):
        Q.carica(f)


def test_id_e_nomi_da_una_sola_lettura(tmp_path, monkeypatch):
    """Il documento si legge e si valida UNA volta: id e nomi vengono dalla stessa lettura."""
    f = tmp_path / "q.json"
    f.write_text('{"ids": [{"id": "ric-a", "nome": " Pizza D\'Autore "}, {"id": "ric-b"}]}', encoding="utf-8")
    letture = []
    originale = pathlib.Path.read_text

    def conta(self, *a, **k):
        letture.append(self)
        return originale(self, *a, **k)

    monkeypatch.setattr(pathlib.Path, "read_text", conta)
    ids, nomi = Q.carica_documento(f)
    assert len(letture) == 1
    assert ids == frozenset({"ric-a", "ric-b"}) and nomi == frozenset({"pizza d'autore"})
    assert not hasattr(Q, "carica_nomi")  # niente più seconda lettura indipendente


def test_senza_lista_l_app_non_parte(tmp_path):
    """Con il file della lista spostato, l'import di ricette_quarantena (che app.py fa
    all'avvio, senza try) fallisce: l'app non parte invece di mostrare tutto."""
    codice = ("import pathlib, ricette_quarantena as Q\n")
    # copia del modulo in una radice finta senza data/ricette_quarantena.json
    (tmp_path / "ricette_quarantena.py").write_text(
        (RADICE / "ricette_quarantena.py").read_text(encoding="utf-8"), encoding="utf-8")
    r = subprocess.run([sys.executable, "-c", codice], cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode != 0 and "QuarantenaNonDisponibile" in r.stderr


def test_app_importa_la_quarantena_senza_try():
    src = (RADICE / "app.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    top = [n for n in tree.body if isinstance(n, ast.Import)
           and any(a.name == "ricette_quarantena" for a in n.names)]
    assert top, "app.py deve importare ricette_quarantena a livello di modulo (fuori da try)"


# ---------------------------------------------------------------- copertura statica

# Guardia statica per SINGOLA query (revisore 20/12 sera, punto B): l'analisi sta in
# tests/guardia_quarantena.py e decide query per query, non funzione per funzione.
# Resta un controllo statico euristico, affiancato dalle prove di comportamento qui sotto.
from guardia_quarantena import analizza_sorgente  # noqa: E402

# Query su ricette lasciate senza filtro, con il motivo. Chiave: (file, funzione, frammento
# dell'SQL normalizzato). Ogni voce deve corrispondere a UNA sola query reale.
_SENZA_FILTRO = {
    ("routes/chat.py", "_stats_grafo", "SELECT COUNT(*) n FROM ricette"):
        "conteggio interno, nessuna ricetta restituita",
    ("routes/pwa.py", "health_check", "SELECT count(*) as n FROM ricette"):
        "conteggio di monitoraggio (DB vuoto?), nessuna ricetta",
    ("routes/api.py", "_costo_litro_preparazione", "SELECT ingredienti FROM ricette WHERE id=%s"):
        "calcolo interno di un prezzo EUR/l, non espone la ricetta",
    ("routes/criteri.py", "criteri_preparazione_derivata", "SELECT 1 FROM ricette WHERE id=%s"):
        "solo controllo di esistenza; scrittura admin",
    ("routes/criteri.py", "criteri_prep_fenomeni", "SELECT fenomeni FROM ricette WHERE id=%s"):
        "4 ricette oleo saccharum, nessuna in quarantena (test sotto); scrittura admin",
}


def _scansione_repo():
    query, orfane = [], []
    for p in sorted(RADICE.rglob("*.py")):
        rel = p.relative_to(RADICE).as_posix()
        if rel.startswith(("tests/", "routes/admin", "scripts/", ".")) or "migrate" in rel:
            continue
        src = p.read_text(encoding="utf-8", errors="ignore")
        if "ricette" not in src:
            continue
        q, o = analizza_sorgente(src)
        query += [dict(x, file=rel) for x in q]
        orfane += [dict(x, file=rel) for x in o]
    return query, orfane


def _eccezione(q):
    trovate = [k for k in _SENZA_FILTRO if k[0] == q["file"] and k[1] == q["funzione"] and k[2] in q["sql"]]
    return trovate[0] if trovate else None


def test_ogni_query_pubblica_su_ricette_e_filtrata():
    query, orfane = _scansione_repo()
    assert len(query) >= 30  # la scansione trova davvero le query (33 al 20/12)
    scoperte = [(q["file"], q["funzione"], q["riga"], q["sql"][:80]) for q in query
                if not q["protetta"] and not _eccezione(q)]
    assert not scoperte, f"query su ricette senza quarantena: {scoperte}"
    # stringhe SQL su ricette che non arrivano a una execute riconosciuta
    assert not orfane, f"SQL su ricette usato fuori da una execute riconosciuta: {orfane}"
    # ogni eccezione corrisponde a una e una sola query reale non protetta (niente voci morte
    # né voci che coprono più di una query)
    for k in _SENZA_FILTRO:
        corrispondenti = [q for q in query if _eccezione(q) == k]
        assert len(corrispondenti) == 1, (k, corrispondenti)
        assert not corrispondenti[0]["protetta"], f"eccezione inutile, la query è già protetta: {k}"


def _esiti(src):
    q, o = analizza_sorgente(src)
    assert not o, o
    return {x["riga"]: x["protetta"] for x in q}


def test_guardia_due_query_una_filtrata_una_no():
    src = (
        "def f(db, n):\n"
        "    a = db.execute('SELECT id FROM ricette WHERE nome=? AND ' + sql_escludi('id'), (n,))\n"
        "    b = db.execute('SELECT id FROM ricette WHERE disciplina=?', (n,))\n"
    )
    assert _esiti(src) == {2: True, 3: False}


def test_guardia_controllo_su_un_altro_id_non_protegge():
    src = (
        "def f(db, rid, altro):\n"
        "    if not ricetta_visibile(altro):\n"
        "        return None\n"
        "    return db.execute('SELECT * FROM ricette WHERE id=%s', (rid,))\n"
        "\n"
        "def g(db, rid):\n"
        "    if not ricetta_visibile(rid):\n"
        "        return None\n"
        "    return db.execute('SELECT * FROM ricette WHERE id=%s', (rid,))\n"
        "\n"
        "def h(db, rid):\n"
        "    if not ricetta_visibile(rid):\n"
        "        return None\n"
        "    rid = rid + 'x'\n"
        "    return db.execute('SELECT * FROM ricette WHERE id=%s', (rid,))\n"
        "\n"
        "def k(db, rid, cond):\n"
        "    if cond:\n"
        "        if not ricetta_visibile(rid):\n"
        "            return None\n"
        "    return db.execute('SELECT * FROM ricette WHERE id=%s', (rid,))\n"
        "\n"
        "def m(db, r):\n"
        "    if r and ricetta_visibile(r.get('padre')):\n"
        "        db.execute('SELECT * FROM ricette WHERE id=?', (r['padre'],))\n"
        "    db.execute('SELECT * FROM ricette WHERE id=?', (r['padre'],))\n"
        "\n"
        "def n(db, rid):\n"
        "    if not ricetta_visibile(rid):\n"
        "        return None\n"
        "    return db.execute('SELECT * FROM ricette WHERE nome=%s', (rid,))\n"
    )
    esiti = _esiti(src)
    assert esiti[4] is False    # f: controllato «altro», interrogato «rid»
    assert esiti[9] is True     # g: stesso id
    assert esiti[15] is False   # h: rid riassegnato dopo il controllo
    assert esiti[21] is False   # k: il controllo sta in un ramo che non contiene la query
    assert esiti[25] is True    # m: dentro «if ... and ricetta_visibile(r.get('padre'))»
    assert esiti[26] is False   # m: stessa query fuori dall'if
    assert esiti[31] is False   # n: la query non cerca per id: il controllo non dice niente


def test_guardia_piu_query_sql_escludi_su_una_sola():
    src = (
        "def f(db, n):\n"
        "    filtro = ' AND ' + sql_escludi('id')\n"
        "    a = db.execute('SELECT id FROM ricette WHERE nome=?' + filtro, (n,))\n"
        "    b = db.execute('SELECT id FROM ricette WHERE nome<>?', (n,))\n"
        "    c = db.execute('SELECT nome FROM ricette JOIN tecniche t ON t.id=1 WHERE ' + sql_escludi('id'))\n"
        "    d = db.execute('SELECT nome FROM ricette WHERE x=1 AND ' + sql_escludi('ricetta_id'))\n"
    )
    # c: con un JOIN, «id» senza alias non è attribuibile con certezza a ricette -> non protetta
    #    (quarto giro: fail-closed; prima risultava protetta)
    # d: sql_escludi su una colonna che non è l'id della ricetta -> non protegge
    assert _esiti(src) == {3: True, 4: False, 5: False, 6: False}


def test_guardia_alias_fstring_variabili_concatenazioni():
    src = (
        "def f(db, n, campi, cond):\n"
        "    db.execute(f'SELECT r.id FROM ricette r WHERE r.nome=? AND {sql_escludi(\"r.id\")}', (n,))\n"   # 2 alias + f-string
        "    db.execute(f'SELECT r.id FROM ricette r WHERE {campi}=?', (n,))\n"                          # 3 f-string senza filtro
        "    db.execute('SELECT x.a FROM tecniche x JOIN ricette AS r2 ON r2.id=x.r WHERE ' + sql_escludi('r2.id'))\n"  # 4 JOIN + alias
        "    db.execute('SELECT x.a FROM tecniche x JOIN ricette AS r2 ON r2.id=x.r')\n"                 # 5 JOIN senza filtro
        "    sql = 'SELECT id FROM ricette'\n"
        "    sql += ' WHERE ' + sql_escludi('id')\n"
        "    db.execute(sql)\n"                                                                          # 8 variabile + aggiunta
        "    sql2 = 'SELECT id FROM ricette'\n"
        "    if cond:\n"
        "        sql2 += ' WHERE ' + sql_escludi('id')\n"
        "    db.execute(sql2)\n"                                                                         # 12 aggiunta solo in un ramo
        "    sql3 = 'SELECT id FROM ricette WHERE ' + sql_escludi('id')\n"
        "    sql3 = 'SELECT id FROM ricette'\n"
        "    db.execute(sql3)\n"                                                                         # 15 riassegnata: ambigua
        "    w = [sql_escludi('id')]\n"
        "    if n:\n"
        "        w.append('nome=?')\n"
        "    db.execute('SELECT id FROM ricette WHERE ' + ' AND '.join(w))\n"                           # 19 join di una lista
        "    db.execute('SELECT id FROM ricette WHERE ' + (sql_escludi('id') if cond else '1=1'))\n"   # 20 filtro in un solo ramo
        "    db.execute('SELECT id FROM ' + 'ricette WHERE ' + sql_escludi('id'))\n"                    # 21 tabella spezzata
        "    db.execute('SELECT id FROM ricette_pubbliche')\n"                                          # 22 altra tabella: ignorata
    )
    assert _esiti(src) == {2: True, 3: False, 4: True, 5: False, 8: True, 12: False,
                           15: False, 19: True, 20: False, 21: True}


def test_guardia_parametro_del_segnaposto_giusto():
    """Quarto giro, punto 1: conta il parametro legato al segnaposto della condizione sull'id,
    non un parametro qualsiasi della execute. Nel dubbio: non protetta."""
    src = (
        "def a(db, ricetta_id, proprietario_id):\n"
        "    if not ricetta_visibile(proprietario_id):\n"
        "        return None\n"
        "    db.execute('SELECT * FROM ricette WHERE id=%s AND proprietario_id=%s', (ricetta_id, proprietario_id))\n"   # 4
        "    db.execute('SELECT * FROM ricette WHERE proprietario_id=%s AND id=%s', (ricetta_id, proprietario_id))\n"   # 5
        "\n"
        "def b(db, ricetta_id, proprietario_id):\n"
        "    if not ricetta_visibile(ricetta_id):\n"
        "        return None\n"
        "    db.execute('SELECT * FROM ricette WHERE id=%s AND proprietario_id=%s', (ricetta_id, proprietario_id))\n"   # 10
        "    db.execute('SELECT * FROM ricette WHERE proprietario_id=%s AND id=%s', (proprietario_id, ricetta_id))\n"   # 11
        "    db.execute('SELECT * FROM ricette WHERE proprietario_id=%s AND id=%s', (ricetta_id, proprietario_id))\n"   # 12
        "    db.execute('SELECT * FROM ricette WHERE nome LIKE %s AND id=%s', ('%x%', ricetta_id))\n"                   # 13
        "    db.execute(\"SELECT * FROM ricette WHERE nome LIKE 'a%%' AND id=%s\", (ricetta_id,))\n"                   # 14
        "\n"
        "def c(db, x, y):\n"
        "    if not ricetta_visibile(x):\n"
        "        return None\n"
        "    db.execute('SELECT * FROM ricette WHERE id=%s AND id=%s', (x, y))\n"          # 19 seconda condizione su y
        "    if not ricetta_visibile(y):\n"
        "        return None\n"
        "    db.execute('SELECT * FROM ricette WHERE id=%s AND id=%s', (x, y))\n"          # 22 entrambe controllate
        "    db.execute('SELECT * FROM ricette WHERE id=%s OR id=%s', (x, y))\n"           # 23 OR
        "\n"
        "def d(db, rid, params, cond):\n"
        "    if not ricetta_visibile(rid):\n"
        "        return None\n"
        "    db.execute('SELECT * FROM ricette WHERE id=%s AND nome=%s', (rid,))\n"                     # 28 conteggio diverso
        "    db.execute('SELECT * FROM ricette WHERE id=%s', params)\n"                                 # 29 parametri non letterali
        "    db.execute('SELECT * FROM ricette WHERE id=%s', (*params,))\n"                             # 30 Starred
        "    db.execute('SELECT * FROM ricette WHERE nome=? AND id=%s', ('a', rid))\n"                  # 31 segnaposti misti
        "    db.execute(\"SELECT * FROM ricette WHERE nome='?' AND id=?\", (rid,))\n"                    # 32 ? in un letterale
        "    db.execute(f'SELECT * FROM ricette WHERE {cond} AND id=%s', (rid,))\n"                     # 33 pezzo ignoto
        "    db.execute('SELECT * FROM ricette WHERE id=%(r)s', {'r': rid})\n"                         # 34 segnaposti con nome
        "    db.execute('SELECT * FROM ricette WHERE id<>%s', (rid,))\n"                                # 35 non è id=
        "    db.execute('SELECT * FROM ricette WHERE NOT id=%s', (rid,))\n"                             # 36 negata
        "    db.execute('SELECT * FROM ricette WHERE nome IN (SELECT nome FROM ricette WHERE id=%s)', (rid,))\n"  # 37 sottoquery
        "    q = 'SELECT * FROM ricette WHERE id=%s'\n"
        "    db.execute(q, (rid,))\n"                                                                   # 39 variabile, una assegnazione
        "    q2 = 'SELECT * FROM ricette WHERE nome=%s'\n"
        "    q2 += ' AND id=%s'\n"
        "    db.execute(q2, (rid, rid))\n"                                                              # 42 aggiunte: non contabile
    )
    esiti = _esiti(src)
    assert esiti[4] is False    # esempio del revisore: controllato proprietario_id, cercato ricetta_id
    assert esiti[5] is True     # qui al segnaposto dell'id va proprietario_id, che è proprio il valore controllato
    assert esiti[10] is True
    assert esiti[11] is True    # ordine rispettato: il secondo segnaposto è l'id
    assert esiti[12] is False   # stesso controllo, ma al segnaposto dell'id va proprietario_id
    assert esiti[13] is True    # un LIKE prima: l'id è il secondo segnaposto
    assert esiti[14] is True    # %% non è un segnaposto
    assert esiti[19] is False   # due condizioni sull'id: la seconda (y) non è controllata
    assert esiti[22] is True    # entrambe controllate
    assert esiti[23] is False   # OR: la ricerca per id non limita il risultato
    for riga in (28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 42):
        assert esiti[riga] is False, riga
    assert esiti[39] is True


def test_guardia_alias_della_tabella_ricette():
    """Quarto giro, punto 2: sql_escludi("alias.id") protegge solo se alias è il nome dato a
    ricette in quella query; «id» senza alias solo se ricette è l'unica tabella."""
    src = (
        "def f(db, x):\n"
        "    db.execute('SELECT r.nome FROM ricette r JOIN utenti u ON u.id=r.autore WHERE ' + sql_escludi('u.id'))\n"   # 2
        "    db.execute('SELECT r.nome FROM ricette r JOIN utenti u ON u.id=r.autore WHERE ' + sql_escludi('r.id'))\n"   # 3
        "    db.execute('SELECT r.nome FROM ricette r JOIN utenti u ON u.id=r.autore WHERE ' + sql_escludi('id'))\n"     # 4
        "    db.execute('SELECT 1 FROM ricette AS rr WHERE ' + sql_escludi('rr.id'))\n"                                 # 5
        "    db.execute('SELECT 1 FROM ricette AS rr WHERE ' + sql_escludi('r.id'))\n"                                  # 6
        "    db.execute('SELECT 1 FROM utenti u, ricette r WHERE ' + sql_escludi('u.id'))\n"                            # 7 elenco
        "    db.execute('SELECT 1 FROM utenti u, ricette r WHERE ' + sql_escludi('r.id'))\n"                            # 8
        "    db.execute('SELECT 1 FROM ricette a JOIN ricette b ON b.id=a.padre WHERE ' + sql_escludi('a.id'))\n"       # 9
        "    db.execute('SELECT 1 FROM ricette a JOIN ricette b ON b.id=a.padre WHERE ' + sql_escludi('a.id') + ' AND ' + sql_escludi('b.id'))\n"  # 10
        "    db.execute('SELECT * FROM ricette WHERE nome IN (SELECT nome FROM altre) AND ' + sql_escludi('id'))\n"     # 11
        "    if not ricetta_visibile(x):\n"
        "        return None\n"
        "    db.execute('SELECT r.nome FROM ricette r JOIN utenti u ON u.id=r.autore WHERE u.id=%s', (x,))\n"           # 14
        "    db.execute('SELECT r.nome FROM ricette r JOIN utenti u ON u.id=r.autore WHERE r.id=%s', (x,))\n"           # 15
        "    db.execute('SELECT r.nome FROM ricette r JOIN utenti u ON u.id=r.autore WHERE id=%s', (x,))\n"             # 16
    )
    assert _esiti(src) == {2: False, 3: True, 4: False, 5: True, 6: False, 7: False, 8: True,
                           9: False, 10: True, 11: False, 14: False, 15: True, 16: False}


def test_guardia_filtro_davvero_nella_where():
    """Il filtro conta solo se vale per tutta la WHERE: un OR fuori da parentesi, il filtro dentro
    un OR, il filtro nella lista del SELECT, un commento o un pezzo ignoto fuori da parentesi
    rendono la query NON protetta."""
    src = (
        "def f(db, cond):\n"
        "    db.execute('SELECT id FROM ricette WHERE nome=? OR disciplina=? AND ' + sql_escludi('id'), ('a', 'b'))\n"   # 2
        "    db.execute('SELECT id FROM ricette WHERE (nome=? OR disciplina=?) AND ' + sql_escludi('id'), ('a', 'b'))\n" # 3
        "    db.execute('SELECT id FROM ricette WHERE (nome=? OR ' + sql_escludi('id') + ')', ('a',))\n"                 # 4
        "    db.execute('SELECT id, ' + sql_escludi('id') + ' AS ok FROM ricette')\n"                                    # 5
        "    db.execute('SELECT id FROM ricette WHERE 1=1 -- ' + sql_escludi('id'))\n"                                   # 6
        "    db.execute(f'SELECT id FROM ricette WHERE {cond} AND {sql_escludi(\"id\")}')\n"                              # 7
        "    db.execute(f'SELECT id FROM ricette WHERE ({cond}) AND {sql_escludi(\"id\")}')\n"                            # 8
    )
    assert _esiti(src) == {2: False, 3: True, 4: False, 5: False, 6: False, 7: False, 8: True}


def test_guardia_sql_su_ricette_fuori_da_una_execute():
    """Una stringa SQL su ricette che non arriva a una execute riconosciuta (passata a un'altra
    funzione, restituita) è segnalata come orfana; le docstring no."""
    src = (
        "def f(db):\n"
        "    \"\"\"Legge con SELECT * FROM ricette (docstring: ignorata).\"\"\"\n"
        "    return leggi('SELECT * FROM ricette')\n"
    )
    q, o = analizza_sorgente(src)
    assert q == [] and [x["riga"] for x in o] == [3]


def test_eccezioni_davvero_innocue():
    doc = json.loads((RADICE / "data" / "ricette_quarantena.json").read_text(encoding="utf-8"))
    import routes.criteri as criteri
    assert not set(criteri._PREP_FENOMENI) & {v["id"] for v in doc["ids"]}


# ---------------------------------------------------------------- canali (db finto)

def test_ricettario_canonico_e_discipline(monkeypatch):
    import routes.ricettario as R
    db = _db()
    monkeypatch.setattr(R, "carica_grafo", lambda: db)
    c = _client(R.bp_ricettario)
    r = c.get("/v1/ricettario/canonico")
    assert r.status_code == 200
    _assente(_testo(r))
    assert VID in _testo(r)
    r = c.get("/v1/ricettario/canonico?q=carnitas")
    _assente(_testo(r))
    r = c.get("/v1/ricettario/discipline")
    assert r.get_json()["totale_ricette"] == 1


def test_ricetta_completa_404_madre_e_collegate(monkeypatch):
    import routes.ricettario as R
    figlia = _riga("ric-fig-figlia-di-prova", "Figlia di prova", recipe_type="figlia",
                   parent_recipe_id=QID, variante_di=QNOME, procedimento=[], punto_critico="")
    db = DbFinto([_riga(QID, QNOME), _riga(VID, VNOME), figlia])
    monkeypatch.setattr(R, "carica_grafo", lambda: db)
    c = _client(R.bp_ricettario)
    r = c.get(f"/v1/ricetta/{QID}/completa")
    assert r.status_code == 404
    _assente(_testo(r))
    r = c.get("/v1/ricetta/ric-fig-figlia-di-prova/completa")  # madre in quarantena: niente eredità
    assert r.status_code == 200
    _assente(_testo(r))
    r = c.get(f"/v1/ricetta/{VID}/completa")  # collegate: stesso fenomeno, ma non la ricetta in quarantena
    assert r.status_code == 200
    _assente(_testo(r))
    assert VNOME in _testo(r)


def test_lista_ricette_preparazione_tecnica(monkeypatch):
    import db as D
    import routes.api as A
    db = _db()
    monkeypatch.setattr(D, "carica_grafo", lambda: db)
    c = _client(A.bp)
    for url in ("/v1/ricette", "/v1/ricette?disc=cucina", "/v1/ricette?solo_pubbliche=1"):
        r = c.get(url)
        _assente(_testo(r))
    assert VID in _testo(c.get("/v1/ricette"))
    r = c.get("/v1/preparazione/" + QNOME)
    _assente(_testo(r))


def test_singola_ricetta_404_senza_toccare_il_db(monkeypatch):
    """food-cost, sicurezza, twist, immagine, allergeni: la ricetta in quarantena risponde 404
    prima ancora di leggere il database."""
    import db as D
    import routes.api as A
    import routes.allergeni as AL
    import routes.immagini_ricette as IM

    def _vietato(*a, **k):
        raise AssertionError("la quarantena deve rispondere prima del database")
    monkeypatch.setattr(D, "carica_grafo", _vietato)
    monkeypatch.setattr(IM, "_get_conn", _vietato)
    monkeypatch.setattr(IM, "DATABASE_URL", "postgres://finto")
    monkeypatch.setattr(A, "DATABASE_URL", "postgres://finto")
    import psycopg2
    monkeypatch.setattr(psycopg2, "connect", _vietato)
    for bp, metodo, url in ((A.bp, "get", f"/v1/ricetta/{QID}/food-cost"),
                            (A.bp, "get", f"/v1/ricetta/{QID}/sicurezza"),
                            (A.bp, "post", f"/v1/ricetta/{QID}/twist"),
                            (IM.bp_img, "get", f"/v1/ricetta/{QID}/immagine"),
                            (AL.bp_allergeni, "get", f"/v1/ricetta/{QID}/allergeni")):
        c = _client(bp)
        r = c.post(url, json={"modifica": "rendi vegano"}) if metodo == "post" else c.get(url)
        assert r.status_code == 404, url
        _assente(_testo(r))


def test_cerca_e_scheda_ingrediente(monkeypatch):
    import db as D
    import routes.misc as M
    db = _db()
    monkeypatch.setattr(D, "carica_grafo", lambda: db)
    monkeypatch.setattr(M, "carica_grafo", lambda: db, raising=False)
    c = _client(M.bp)
    for q in ("carnitas", "carnitas di maiale confit", "maiale"):
        r = c.get("/v1/cerca?q=" + q)
        _assente(_testo(r))
    sql_ricette = [s for s in db.sql if re.search(r"FROM\s+ricette", s)]
    assert sql_ricette and all("NOT IN" in s for s in sql_ricette)


def test_chat_trail_lab():
    import knowledge_trails as KT
    import routes.chat as CH
    db = _db()
    blocco = CH._contesto_ricette_abbinamenti(db, "come faccio le carnitas di maiale?")
    _assente(blocco)
    db2 = _db()
    trail = KT.costruisci_trail(db2, "maiale")
    _assente(json.dumps(trail, ensure_ascii=False))
    assert any("NOT IN" in s for s in db2.sql if "FROM ricette" in s)


def test_lab_esperimento(monkeypatch):
    import db as D
    import routes.lab_esperimento as L
    import routes.misc as M
    db = DbFinto([_riga(QID, QNOME)])
    monkeypatch.setattr(D, "carica_grafo", lambda: db)
    monkeypatch.setattr(M, "_risolvi_ingrediente", lambda *a, **k: None)
    assert L._esiste(QNOME) is False


class _CursoreFeed:
    """Cursore su sqlite in memoria con la tabella ricette_pubbliche: il filtro di quarantena
    nella WHERE del feed viene eseguito DAVVERO (non simulato). Traduce %s -> ? e registra l'SQL."""

    def __init__(self, righe):
        self.db = sqlite3.connect(":memory:")
        self.db.execute("""CREATE TABLE ricette_pubbliche (
            id INTEGER PRIMARY KEY, device_id TEXT, autore_nome TEXT, autore_postazione TEXT,
            ricetta_id TEXT, nome TEXT, dati TEXT, lingua TEXT DEFAULT 'it',
            dal_team BOOLEAN DEFAULT FALSE, creato_il TEXT)""")
        for (pid, autore, post, nome, dati, team, creato, rid) in righe:
            self.db.execute("INSERT INTO ricette_pubbliche (id, device_id, autore_nome, autore_postazione, "
                            "ricetta_id, nome, dati, lingua, dal_team, creato_il) VALUES (?,?,?,?,?,?,?,?,?,?)",
                            (pid, "dev", autore, post, rid, nome, json.dumps(dati), "it", team, creato))
        self.sql = []
        self._c = None

    def execute(self, sql, params=()):
        self.sql.append(sql)
        self._c = self.db.execute(sql.replace("%s", "?"), tuple(params or ()))

    def fetchall(self):
        return [tuple(r) for r in self._c.fetchall()]

    def fetchone(self):
        r = self._c.fetchone()
        return tuple(r) if r else None

    def close(self):
        pass


class _ConnFeed:
    def __init__(self, cur):
        self.cur = cur

    def cursor(self):
        return self.cur

    def commit(self):
        pass


def _client_feed(monkeypatch, righe):
    import routes.community as CO
    cur = _CursoreFeed(righe)
    monkeypatch.setattr(CO, "_ensure_tabelle", lambda: None)
    monkeypatch.setattr(CO, "_get_conn", lambda: _ConnFeed(cur))
    monkeypatch.setattr(CO, "_release_conn", lambda c: None)
    return _client(CO.bp_community), cur


def test_vetrina_feed_e_clona(monkeypatch):
    righe = [
        (1, "Team Matter Lab", "", QNOME, {"nome": QNOME}, True, "2026-12-06", QID),
        (2, "Team Matter Lab", "", QNOME, {"nome": QNOME}, True, "2026-12-05", None),  # copia vecchia senza id
        (3, "Team Matter Lab", "", VNOME, {"nome": VNOME}, True, "2026-12-04", VID),
        (4, "Utente", "", "La mia carnitas", {"nome": "La mia carnitas"}, False, "2026-12-03", ""),
        (5, "Utente", "", "Copia carnitas", {"nome": "Copia carnitas"}, False, "2026-12-02", QID),  # origine in quarantena
        (6, "Utente", "", QNOME, {"nome": QNOME}, False, "2026-12-01", "mia-ricetta-1"),  # stesso nome, ricetta sua
        (7, "Team Matter Lab", "", None, {}, True, "2026-11-30", None),  # copia del team senza nome né id: visibile come prima
    ]
    c, cur = _client_feed(monkeypatch, righe)
    feed = c.get("/v1/community/feed").get_json()["ricette"]
    # 1-2: copie del team in quarantena (per id e per nome); 5: pubblicazione di un utente che
    # dichiara come origine una ricetta in quarantena -> non mostrata. 4 e 6 restano: per gli
    # utenti conta solo l'origine dichiarata, non il nome. 7: nome e id NULL -> visibile.
    assert [x["id"] for x in feed] == [3, 4, 6, 7]
    for id_pub in (1, 2, 5):
        r = c.post("/v1/community/clona", json={"id_pubblica": id_pub},
                   headers={"X-Device-Id": "12345678-1234-1234-1234-123456789abc"})
        assert r.status_code == 404
    # nessuna scrittura sulle pubblicazioni: il feed e i cloni rifiutati non fanno UPDATE/DELETE
    assert not [s for s in cur.sql if re.search(r"\b(UPDATE|DELETE)\b", s)]
    # i dati restano tutti nella tabella
    assert cur.db.execute("SELECT count(*) FROM ricette_pubbliche").fetchone()[0] == 7


def test_vetrina_paginazione_senza_buchi(monkeypatch):
    """Il filtro sta prima di LIMIT/OFFSET: con 25 pubblicazioni visibili mescolate a 8 in
    quarantena, la pagina 1 ha 20 visibili e la pagina 2 le altre 5, senza salti né doppioni."""
    righe, visibili = [], []
    for i in range(1, 34):
        creato = f"2026-12-{(34 - i):02d} 12:00"  # ordine decrescente = ordine di inserimento
        if i % 4 == 0:  # 8 in quarantena, alternate: per id (utente) e per nome (team)
            if i % 8 == 0:
                righe.append((i, "Utente", "", f"copia {i}", {}, False, creato, QID))
            else:
                righe.append((i, "Team Matter Lab", "", QNOME, {}, True, creato, None))
        else:
            righe.append((i, "Utente", "", f"ricetta {i}", {}, False, creato, f"mia-{i}"))
            visibili.append(i)
    assert len(visibili) == 25
    c, _ = _client_feed(monkeypatch, righe)
    p1 = [x["id"] for x in c.get("/v1/community/feed?offset=0").get_json()["ricette"]]
    p2 = [x["id"] for x in c.get("/v1/community/feed?offset=20").get_json()["ricette"]]
    assert len(p1) == 20 and len(p2) == 5
    assert p1 + p2 == visibili  # tutte, nell'ordine, nessuna saltata o ripetuta


def test_feed_filtro_sql_gira_su_postgres_vero():
    """Lo stesso SQL del feed su Postgres (se disponibile in locale): sintassi e semantica
    di NULL, COALESCE e BOOLEAN come in produzione."""
    psycopg2 = pytest.importorskip("psycopg2")
    try:
        conn = psycopg2.connect(host="/tmp/pgprova2", port=5499, user="postgres", dbname="postgres",
                                connect_timeout=2)
    except Exception:
        pytest.skip("Postgres locale non disponibile")
    src = (RADICE / "routes" / "community.py").read_text(encoding="utf-8")
    blocco = src[src.index("def feed():"):src.index("def profilo():")]
    assert blocco.index("ricetta_id IS NULL OR") < blocco.index("LIMIT 20 OFFSET")
    import routes.community as CO

    class _Cur:
        def __init__(self, c):
            self.c = c

        def execute(self, sql, params=()):
            self.c.execute(sql, params)

        def fetchall(self):
            return self.c.fetchall()

        def close(self):
            pass

    try:
        cur = conn.cursor()
        cur.execute("""CREATE TEMP TABLE ricette_pubbliche (id SERIAL PRIMARY KEY, device_id TEXT,
            autore_nome TEXT, autore_postazione TEXT, ricetta_id TEXT, nome TEXT, dati JSONB,
            lingua TEXT DEFAULT 'it', dal_team BOOLEAN DEFAULT FALSE, creato_il TIMESTAMP DEFAULT NOW())""")
        for (rid, nome, team) in [(QID, "x", False), (None, QNOME, True), (VID, VNOME, True),
                                  (None, None, True), ("", "Pizza d'autore", False), (None, None, None)]:
            cur.execute("INSERT INTO ricette_pubbliche (autore_nome, ricetta_id, nome, dati, dal_team) "
                        "VALUES ('a', %s, %s, '{}', %s)", (rid, nome, team))
        import flask
        app = flask.Flask(__name__)
        app.register_blueprint(CO.bp_community)
        CO_get, CO_rel, CO_ens = CO._get_conn, CO._release_conn, CO._ensure_tabelle

        class _Conn:
            def cursor(self_inner):
                return _Cur(cur)

        CO._get_conn, CO._release_conn, CO._ensure_tabelle = (lambda: _Conn()), (lambda c: None), (lambda: None)
        try:
            out = app.test_client().get("/v1/community/feed").get_json()["ricette"]
        finally:
            CO._get_conn, CO._release_conn, CO._ensure_tabelle = CO_get, CO_rel, CO_ens
        nomi = sorted((x["nome"] or "") for x in out)
        assert nomi == sorted(["", "", VNOME, "Pizza d'autore"])  # QID e la copia per nome escluse
    finally:
        conn.rollback(); conn.close()


def test_popola_feed_esclude_la_quarantena():
    src = (RADICE / "routes" / "community.py").read_text(encoding="utf-8")
    blocco = src[src.index("def admin_popola_feed"):]
    m = re.search(r"FROM ricette(?![_a-z])", blocco)
    blocco = blocco[:m.end() + 80]
    assert "sql_escludi" in blocco


def test_card_preparazione_non_mostra_ricetta_in_quarantena():
    src = (RADICE / "routes" / "criteri.py").read_text(encoding="utf-8")
    blocco = src[src.index("def preparazione_card"):]
    i = blocco.index("FROM ricette WHERE id=%s")
    assert "ricetta_visibile(rid)" in blocco[:i]
