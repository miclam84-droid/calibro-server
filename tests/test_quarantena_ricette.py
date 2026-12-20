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
                                       '{"altro": []}', '{"ids": [{"id": "a\'b"}]}'])
def test_lista_illeggibile_solleva(tmp_path, contenuto):
    f = tmp_path / "q.json"
    if contenuto is not None:
        f.write_text(contenuto, encoding="utf-8")
    with pytest.raises(Q.QuarantenaNonDisponibile):
        Q.carica(f)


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

# Query su ricette lasciate senza filtro, con il motivo. Ogni altra query su ricette nei file
# non-admin deve avere sql_escludi accanto, o un controllo ricetta_visibile prima nella funzione.
_SENZA_FILTRO = {
    ("routes/chat.py", "_stats_grafo"): "conteggio interno, nessuna ricetta restituita",
    ("routes/pwa.py", "health_check"): "conteggio di monitoraggio (DB vuoto?), nessuna ricetta",
    ("routes/api.py", "_costo_litro_preparazione"): "calcolo interno di un prezzo EUR/l, non espone la ricetta",
    ("routes/criteri.py", "criteri_preparazione_derivata"): "solo controllo di esistenza; scrittura admin",
    ("routes/criteri.py", "criteri_prep_fenomeni"): "4 ricette oleo saccharum, nessuna in quarantena; scrittura admin",
}


def _occorrenze():
    pat = re.compile(r"(FROM|JOIN)\s+ricette(?![_a-z])")
    out = []
    for p in sorted(RADICE.rglob("*.py")):
        rel = p.relative_to(RADICE).as_posix()
        if rel.startswith(("tests/", "routes/admin", "scripts/", ".")) or "migrate" in rel:
            continue
        src = p.read_text(encoding="utf-8", errors="ignore")
        if not pat.search(src):
            continue
        righe = src.split("\n")
        albero = ast.parse(src)
        funz = [(n.lineno, n.end_lineno, n.name) for n in ast.walk(albero)
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        # SQL messo in una variabile (SEL = "... FROM ricette") e filtrato dove viene eseguito
        assegnazioni = [(n.lineno, n.end_lineno) for n in ast.walk(albero) if isinstance(n, ast.Assign)]
        for i, riga in enumerate(righe, 1):
            if pat.search(riga):
                dentro = [f for f in funz if f[0] <= i <= f[1]]
                esterna = max(dentro, key=lambda f: f[1] - f[0]) if dentro else (1, len(righe), "<modulo>")
                vicino = "\n".join(righe[max(0, i - 4):i + 3])
                prima = "\n".join(righe[esterna[0] - 1:i])
                corpo = "\n".join(righe[esterna[0] - 1:esterna[1]])
                in_variabile = any(a <= i <= b for a, b in assegnazioni)
                ok = ("sql_escludi" in vicino or "ricetta_visibile(" in prima
                      or (in_variabile and "sql_escludi" in corpo))
                out.append((rel, esterna[2], i, ok))
    return out


def test_ogni_query_pubblica_su_ricette_e_filtrata():
    occ = _occorrenze()
    assert len(occ) >= 25  # la scansione trova davvero le query
    scoperte = [(f, fn, i) for f, fn, i, ok in occ if not ok and (f, fn) not in _SENZA_FILTRO]
    assert not scoperte, f"query su ricette senza quarantena: {scoperte}"
    # e l'elenco delle eccezioni non contiene voci morte
    presenti = {(f, fn) for f, fn, _, _ in occ}
    assert set(_SENZA_FILTRO) <= presenti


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
    def __init__(self, righe):
        self.righe = righe
        self.ultimo = None
        self.sql = []

    def execute(self, sql, params=()):
        self.sql.append(sql)
        self.ultimo = (sql, params)

    def fetchall(self):
        return self.righe

    def fetchone(self):
        sql, params = self.ultimo
        if "FROM ricette_pubbliche WHERE id=" in sql:
            for r in self.righe:
                if r[0] == params[0]:
                    return (r[3], r[4], r[7], r[5])
        return None

    def close(self):
        pass


class _ConnFeed:
    def __init__(self, cur):
        self.cur = cur

    def cursor(self):
        return self.cur

    def commit(self):
        pass


def test_vetrina_feed_e_clona(monkeypatch):
    import routes.community as CO
    righe = [
        (1, "Team Matter Lab", "", QNOME, {"nome": QNOME}, True, "2026-12-01", QID),
        (2, "Team Matter Lab", "", QNOME, {"nome": QNOME}, True, "2026-12-01", None),  # copia vecchia senza id
        (3, "Team Matter Lab", "", VNOME, {"nome": VNOME}, True, "2026-12-01", VID),
        (4, "Utente", "", "La mia carnitas", {"nome": "La mia carnitas"}, False, "2026-12-01", ""),
        (5, "Utente", "", "Copia carnitas", {"nome": "Copia carnitas"}, False, "2026-12-01", QID),  # origine in quarantena
        (6, "Utente", "", QNOME, {"nome": QNOME}, False, "2026-12-01", "mia-ricetta-1"),  # stesso nome, ricetta sua
    ]
    cur = _CursoreFeed(righe)
    monkeypatch.setattr(CO, "_ensure_tabelle", lambda: None)
    monkeypatch.setattr(CO, "_get_conn", lambda: _ConnFeed(cur))
    monkeypatch.setattr(CO, "_release_conn", lambda c: None)
    c = _client(CO.bp_community)
    feed = c.get("/v1/community/feed").get_json()["ricette"]
    # 1-2: copie del team in quarantena (per id e per nome); 5: pubblicazione di un utente che
    # dichiara come origine una ricetta in quarantena -> non mostrata. 4 e 6 restano: per gli
    # utenti conta solo l'origine dichiarata, non il nome.
    assert [x["id"] for x in feed] == [3, 4, 6]
    for id_pub in (1, 2, 5):
        r = c.post("/v1/community/clona", json={"id_pubblica": id_pub},
                   headers={"X-Device-Id": "12345678-1234-1234-1234-123456789abc"})
        assert r.status_code == 404
    # nessuna scrittura sulle pubblicazioni: il feed e i cloni rifiutati non fanno UPDATE/DELETE
    assert not [s for s in cur.sql if re.search(r"\b(UPDATE|DELETE)\b", s)]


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
