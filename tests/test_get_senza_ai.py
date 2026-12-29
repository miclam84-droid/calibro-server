"""Le pagine aperte con GET non chiamano l'AI e non scrivono nel grafo (revisione 22/12, PR «get-senza-ai»).

1. GET /lezione/<d>/<n>?lang=en|es: prima faceva fino a ~8 chiamate Haiku (traduzione della scheda +
   un nome per volta) e scriveva la traduzione AI dentro il nodo («UPDATE nodes SET data=…»).
   Ora usa solo le traduzioni già salvate; se mancano, testo italiano + nota tradotta.
2. Scansione del codice: nessuna rotta GET registrata raggiunge (anche passando da altre funzioni)
   le funzioni AI note, salvo eccezioni elencate e motivate. Nessuna rotta GET pubblica scrive in
   nodes/edges.
3. GET /v1/strumenti/<disciplina>?lang=en: solo cache delle traduzioni, mai AI dal vivo.
4. Foto (POST /v1/menu/riconosci-ingredienti): il limitatore conta ogni chiamata di riconoscimento
   (e il ripiego), non la richiesta; oltre il limite l'analisi è dichiarata parziale.

Ogni test di comportamento fallisce sul master di prima (ec96cde). Nessun Postgres, nessuna rete,
nessuna AI vera."""
import ast
import base64
import json
import os
import re
import sqlite3
import urllib.request

import flask
import pytest

import ai
import ai_gateway
import utils

RADICE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIMITE = 5   # limitatore AI per processo: 10 // 2 processi gunicorn (fissati a 2 qui sotto)
SCRITTURA = re.compile(r"^\s*(UPDATE|INSERT|DELETE|REPLACE|UPSERT|CREATE|ALTER|DROP|TRUNCATE)\b", re.I)


@pytest.fixture(autouse=True)
def _ambiente(monkeypatch):
    monkeypatch.setattr(utils, "_rate_store_ai", {})
    monkeypatch.setattr(utils, "_worker_gunicorn", lambda: 2, raising=False)
    monkeypatch.delenv("IP_PROXY_FIDATI", raising=False)
    monkeypatch.delenv("IP_FONTE", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "chiave-finta")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "chiave-finta")

    def vietato(*a, **k):
        raise AssertionError("chiamata di rete vera in un test")

    monkeypatch.setattr(urllib.request, "urlopen", vietato)
    monkeypatch.setattr(ai_gateway, "_log", lambda *a, **k: None)
    monkeypatch.setattr(ai_gateway, "_log_db", lambda *a, **k: None, raising=False)


def _h(ip="1.2.3.4", dev=None):
    h = {"X-Real-IP": ip, "X-Forwarded-For": ip}
    if dev:
        h["X-Device-Id"] = dev
    return h


# ═════════════════════════ 1) GET /lezione ═════════════════════════
IT_SCHEDA = "L'osmosi sposta l'acqua verso la zona più concentrata."


def _grafo(scheda, dati_extra=None, nomi_errore=None):
    """Grafo sqlite in memoria (stesse colonne lette da /lezione) + registro di TUTTE le query
    eseguite dopo il caricamento (sqlite3 trace)."""
    db = sqlite3.connect(":memory:", check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE nodes (id TEXT PRIMARY KEY, name TEXT, type TEXT, domain TEXT, data TEXT);
        CREATE TABLE edges (from_id TEXT, to_id TEXT, relation TEXT, data TEXT);
    """)
    dati = {"scheda": scheda, "gancio": "Perché il cetriolo perde acqua?"}
    dati.update(dati_extra or {})
    db.execute("INSERT INTO nodes VALUES (?,?,?,?,?)",
               ("fen-osmosi", "Osmosi da banco", "Fenomeno", "cucina", json.dumps(dati)))
    figli = [("err-1", "Sale troppo presto", "fallisce_come"),
             ("tec-1", "Salamoia leggera", "realizzato_da"),
             ("con-1", "Diffusione dei soluti", "unifica"),
             ("str-1", "Rifrattometro da cucina", "controllato_con")]
    for nid, nome, rel in figli:
        d = {"nomi": {"en": (nomi_errore or {}).get(nid)}} if (nomi_errore or {}).get(nid) else {}
        db.execute("INSERT INTO nodes VALUES (?,?,?,?,?)", (nid, nome, "Tecnica", "cucina", json.dumps(d)))
        db.execute("INSERT INTO edges VALUES (?,?,?,?)", ("fen-osmosi", nid, rel, "{}"))
    db.commit()
    query = []
    db.set_trace_callback(query.append)
    return db, query


class ConnPgFinta:
    """Al posto di psycopg2.connect: registra ogni query (sul master /lezione apriva una connessione
    Postgres per salvare la traduzione nel nodo)."""
    def __init__(self, registro):
        self.registro = registro

    def cursor(self, *a, **k):
        conn = self

        class C:
            def execute(self, sql, params=None):
                conn.registro.append(" ".join(str(sql).split()))

            def fetchone(self):
                return None

            def fetchall(self):
                return []

            def close(self):
                pass
        return C()

    def commit(self):
        self.registro.append("COMMIT")

    def rollback(self):
        pass

    def close(self):
        pass


@pytest.fixture
def lezione(monkeypatch):
    """Client Flask con la sola rotta /lezione. AI finta che registra ogni chiamata.
    stato['ai_risponde']: False = l'AI finta fallisce (eccezione); True = restituisce un testo."""
    import psycopg2
    import routes.lezione as lz
    stato = {"ai": [], "pg": [], "ai_risponde": False}

    def ai_finta(nome):
        def f(*a, **k):
            stato["ai"].append(nome)
            if not stato["ai_risponde"]:
                raise AssertionError("l'AI non deve essere chiamata da una GET")
            return "Osmosis moves water toward the more concentrated side."
        return f

    monkeypatch.setattr(ai, "_haiku_raw", ai_finta("_haiku_raw"))
    for nome in ("route_fast", "route_chat", "route_quality", "route_free", "route_vision"):
        monkeypatch.setattr(ai_gateway, nome, ai_finta(nome))
    # DATABASE_URL acceso: sul master è la condizione per cui /lezione salva la traduzione nel nodo
    monkeypatch.setattr(lz, "DATABASE_URL", "postgresql://finto/finto")
    monkeypatch.setattr(psycopg2, "connect", lambda *a, **k: ConnPgFinta(stato["pg"]))
    monkeypatch.setattr(lz, "_get_conn", lambda: ConnPgFinta(stato["pg"]))
    monkeypatch.setattr(lz, "_release_conn", lambda c: None)
    monkeypatch.setitem(lz._lezione_cache, "cucina", [{"id": "fen-osmosi", "nome": "Osmosi da banco"}])

    def usa_grafo(db):
        monkeypatch.setattr(lz, "carica_grafo", lambda: db)

    app = flask.Flask(__name__)
    app.register_blueprint(lz.bp)
    stato["client"] = app.test_client()
    stato["usa_grafo"] = usa_grafo
    return stato


def _scritture(query):
    return [q for q in query if SCRITTURA.match(q) or q == "COMMIT"]


@pytest.mark.parametrize("lang", ["en", "es"])
def test_lezione_in_altra_lingua_zero_chiamate_ai(lezione, lang):
    db, query = _grafo(IT_SCHEDA)
    lezione["usa_grafo"](db)
    r = lezione["client"].get(f"/lezione/cucina/0?lang={lang}")
    assert r.status_code == 200
    assert lezione["ai"] == [], f"una GET ha chiamato l'AI {len(lezione['ai'])} volte: {lezione['ai']}"


@pytest.mark.parametrize("lang", ["en", "es"])
def test_lezione_in_altra_lingua_nessuna_scrittura_anche_se_l_ai_risponde(lezione, lang):
    # AI finta che RISPONDE: sul master la traduzione finiva nel nodo con UPDATE nodes + commit
    lezione["ai_risponde"] = True
    db, query = _grafo(IT_SCHEDA)
    lezione["usa_grafo"](db)
    r = lezione["client"].get(f"/lezione/cucina/0?lang={lang}")
    assert r.status_code == 200
    assert _scritture(lezione["pg"]) == [], f"scritture su Postgres da una GET: {lezione['pg']}"
    assert _scritture(query) == [], f"scritture sul grafo da una GET: {_scritture(query)}"
    assert lezione["ai"] == []
    # il nodo nel grafo è rimasto com'era
    dati = json.loads(db.execute("SELECT data FROM nodes WHERE id='fen-osmosi'").fetchone()[0])
    assert dati["scheda"] == IT_SCHEDA


@pytest.mark.parametrize("lang,nota", [
    ("en", "Translation not yet available"),
    ("es", "Traducción aún no disponible"),
])
def test_lezione_senza_traduzione_testo_italiano_e_nota_tradotta(lezione, lang, nota):
    db, _ = _grafo({"it": IT_SCHEDA})
    lezione["usa_grafo"](db)
    d = lezione["client"].get(f"/lezione/cucina/0?lang={lang}").get_json()
    assert d["fenomeno"]["scheda"] == IT_SCHEDA
    assert d["tradotta"] is False
    assert nota in d["nota_traduzione"]
    # nomi senza traduzione salvata: restano in italiano, nessuna chiamata
    assert d["fenomeno"]["nome"] == "Osmosi da banco"
    assert d["scava"]["errori"][0]["nome"] == "Sale troppo presto"


def test_lezione_usa_la_traduzione_gia_salvata_nel_nodo(lezione):
    db, query = _grafo({"it": IT_SCHEDA, "en": "Osmosis moves water."},
                       dati_extra={"nomi": {"en": "Bench osmosis"},
                                   "i18n": {"en": {"gancio": "Why does the cucumber lose water?"}}},
                       nomi_errore={"err-1": "Salting too early"})
    lezione["usa_grafo"](db)
    d = lezione["client"].get("/lezione/cucina/0?lang=en").get_json()
    assert d["fenomeno"]["scheda"] == "Osmosis moves water."
    assert d["tradotta"] is True and d["nota_traduzione"] is None
    assert d["fenomeno"]["nome"] == "Bench osmosis"
    assert d["fenomeno"]["gancio"] == "Why does the cucumber lose water?"
    assert d["scava"]["errori"][0]["nome"] == "Salting too early"
    assert lezione["ai"] == [] and _scritture(query) == []


def test_lezione_in_italiano_invariata(lezione):
    db, query = _grafo({"it": IT_SCHEDA, "en": "Osmosis moves water."})
    lezione["usa_grafo"](db)
    d = lezione["client"].get("/lezione/cucina/0").get_json()
    assert d["fenomeno"]["scheda"] == IT_SCHEDA
    assert d["fenomeno"]["nome"] == "Osmosi da banco"
    assert d["fenomeno"]["gancio"] == "Perché il cetriolo perde acqua?"
    assert d["tradotta"] is True and d["nota_traduzione"] is None
    assert [e["nome"] for e in d["scava"]["errori"]] == ["Sale troppo presto"]
    assert lezione["ai"] == [] and _scritture(query) == []


def test_scheda_tradotta_sola_lettura_non_chiama_e_non_scrive(monkeypatch):
    chiamate = []
    monkeypatch.setattr(ai, "_haiku_raw", lambda *a, **k: chiamate.append(1) or "x")
    reg = []
    dati = {"scheda": {"it": IT_SCHEDA}}
    out = ai._scheda_tradotta("fen-osmosi", dati, "en", ConnPgFinta(reg), sola_lettura=True)
    assert out == IT_SCHEDA and chiamate == [] and reg == []
    assert dati == {"scheda": {"it": IT_SCHEDA}}          # il dizionario del nodo non cambia
    assert ai._traduci_nome("Termine mai visto", "en", sola_lettura=True) == "Termine mai visto"
    assert chiamate == []


def test_prompt_di_traduzione_invariati(monkeypatch):
    """Il modo normale (non sola lettura) resta quello di prima: stesso prompt."""
    visti = []
    monkeypatch.setattr(ai, "_haiku_raw", lambda p, max_tokens=600: visti.append((p, max_tokens)) or "")
    ai._scheda_tradotta("n", {"scheda": "Testo"}, "en", None)
    ai._traduci_nome("Termine mai visto", "es")
    assert visti[0] == ("Translate this Italian F&B technical sheet to English. Keep technical terms, "
                        "numbers, and scientific accuracy. Output ONLY the translation, no headers or "
                        "labels:\n\nTesto", 800)
    assert visti[1] == ("Traduce este término técnico italiano de F&B al español (2-5 palabras): "
                        "Termine mai visto", 20)


# ═════════════════════════ 2) scansione delle rotte GET ═════════════════════════
# Funzioni che chiamano un modello AI (ai_gateway) e funzioni di alto livello che lo fanno.
AI_GATEWAY = {"route_chat", "route_fast", "route_quality", "route_free", "route_embeddings", "route_stt",
              "route_vision", "route_moderation", "tts_openai", "_anthropic_call", "_anthropic_stream",
              "_openai_call", "_gpt_chat", "_mistral_call", "_gemini_call", "_route_vision_anthropic",
              "batch_crea", "compat_anthropic_raw", "compat_haiku_raw", "compat_mistral_raw",
              # PR chat-seguito-877: le due strade nuove verso un modello (Analisi foto, lettura schede su Claude)
              "route_analisi_foto", "_route_vision_claude"}
AI_HOST = re.compile(r"api\.openai\.com|api\.anthropic\.com|api\.mistral\.ai|generativelanguage\.googleapis")
# Chiamate SICURE per parametro esplicito: la funzione ha un ramo che chiama l'AI, ma con questo
# argomento quel ramo è spento (verificato dai test di comportamento qui sopra e altrove).
CHIAMATE_SICURE = {
    "_scheda_tradotta": ("sola_lettura", True),    # questa PR (test_scheda_tradotta_sola_lettura…)
    "_traduci_nome": ("sola_lettura", True),       # questa PR
    "traduci_molti": ("solo_cache", True),         # traduzioni.py: solo SELECT sulla cache
    "_abbina_esplorativi": ("genera", False),      # misc.py: GET = solo cache (test_pubbliche_abbina_esteso)
}
# Eccezioni MOTIVATE: rotte GET pubbliche che possono chiamare l'AI, approvate dal revisore.
ECCEZIONI_AI = {
    "/v1/menu/<mid>/equilibrio": "B2, PR #816 approvata 22/12: solo il proprietario del menu, cache per "
                                 "voce, limitatore per singola chiamata, analisi parziale dichiarata",
    "/v1/quaderno/insight": "B5, PR #816 approvata 22/12: traduce il modello di frase senza numeri, cache, "
                            "limitatore «traduzioni:» (i testi oltre il limite restano in italiano)",
}
# Le rotte /admin/* sono strumenti di Michele protetti dalla chiave admin: possono chiamare l'AI,
# ma DEVONO controllare la chiave (verificato sotto).
CONTROLLO_ADMIN = re.compile(r"_admin_ok\(|_admin_autenticato\(|_admin\(request|_admin_solo_header\(|\badmin_ok\(|"
                             r"ADMIN_SECRET|_admin_chiave_ok\(")
# Scritture nel grafo da GET pubbliche ammesse: rotte /v1/criteri/* (GET = prova a secco; scrivono
# solo con ?conferma=applica E chiave admin, controllo verificato sotto).
TABELLE_GRAFO = re.compile(r"^\s*(UPDATE|INSERT\s+INTO|DELETE\s+FROM)\s+(nodes|edges)\b", re.I)


def _file_py():
    out = []
    for d, sotto, fs in os.walk(RADICE):
        rel = os.path.relpath(d, RADICE)
        parti = rel.split(os.sep)
        if any(p in ("tests", ".git", "node_modules", "static", ".claude", "__pycache__", "docs")
               for p in parti):
            sotto[:] = []
            continue
        for f in fs:
            if f.endswith(".py") and f != "conftest.py":
                out.append(os.path.join(d, f))
    return out


def _modulo(path):
    rel = os.path.relpath(path, RADICE)[:-3]
    return rel.replace(os.sep, ".")


class _Indice:
    """Grafo delle chiamate statico e prudente: segue solo nomi che si risolvono davvero
    (funzione dello stesso modulo, `from X import f`, `import X as Y` + `Y.f`)."""

    def __init__(self):
        self.defs = {}        # (modulo, nome) -> nodo funzione (top-level)
        self.importi = {}     # modulo -> {alias: (modulo_origine, nome)}
        self.moduli = {}      # modulo -> {alias: modulo}
        self.sorgenti = {}
        self.rotte = []       # (modulo, funzione, regola, metodi)
        for path in _file_py():
            mod = _modulo(path)
            testo = open(path, encoding="utf-8").read()
            try:
                albero = ast.parse(testo)
            except SyntaxError:
                continue
            self.sorgenti[mod] = testo
            imp, mods = {}, {}
            for n in ast.walk(albero):
                if isinstance(n, ast.ImportFrom) and n.module:
                    for a in n.names:
                        imp[a.asname or a.name] = (n.module, a.name)
                elif isinstance(n, ast.Import):
                    for a in n.names:
                        mods[a.asname or a.name] = a.name
            self.importi[mod], self.moduli[mod] = imp, mods
            for n in albero.body:
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    self.defs[(mod, n.name)] = n
                    for dec in n.decorator_list:
                        if (isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute)
                                and dec.func.attr == "route" and dec.args
                                and isinstance(dec.args[0], ast.Constant)):
                            metodi = ["GET"]
                            for kw in dec.keywords:
                                if kw.arg == "methods":
                                    metodi = [m.upper() for m in ast.literal_eval(kw.value)]
                            self.rotte.append((mod, n, dec.args[0].value, metodi))

    def _risolvi(self, mod, chiamata):
        f = chiamata.func
        if isinstance(f, ast.Name):
            if (mod, f.id) in self.defs:
                return (mod, f.id)
            if f.id in self.importi.get(mod, {}):
                return self.importi[mod][f.id]
        elif isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name):
            m = self.moduli.get(mod, {}).get(f.value.id)
            if m:
                return (m, f.attr)
        return None

    @staticmethod
    def _sicura(nome, chiamata):
        regola = CHIAMATE_SICURE.get(nome)
        if not regola:
            return False
        for kw in chiamata.keywords:
            if kw.arg == regola[0] and isinstance(kw.value, ast.Constant) and kw.value.value is regola[1]:
                return True
        return False

    def raggiunge(self, mod, fn, profondita=6):
        """(chiamate_ai, scritture_grafo): catene di chiamate dalla funzione alle chiamate AI e alle
        scritture in nodes/edges, seguendo il grafo per al massimo `profondita` livelli."""
        ai_trovate, scritture, visti = [], [], set()
        pila = [(mod, fn, [f"{mod}.{fn.name}"], 0)]
        while pila:
            m, f, catena, liv = pila.pop()
            if (m, f.name, f.lineno) in visti:
                continue
            visti.add((m, f.name, f.lineno))
            for n in ast.walk(f):
                if isinstance(n, ast.Constant) and isinstance(n.value, str):
                    if AI_HOST.search(n.value):
                        ai_trovate.append(catena + ["URL di un fornitore AI"])
                    if TABELLE_GRAFO.match(n.value):
                        scritture.append(catena + [n.value.strip()[:40]])
                if not isinstance(n, ast.Call):
                    continue
                dove = self._risolvi(m, n)
                if not dove:
                    continue
                m2, nome = dove
                if self._sicura(nome, n):
                    continue
                if m2 == "ai_gateway" and nome in AI_GATEWAY:
                    ai_trovate.append(catena + [f"ai_gateway.{nome}"])
                    continue
                if liv < profondita and (m2, nome) in self.defs:
                    pila.append((m2, self.defs[(m2, nome)], catena + [f"{m2}.{nome}"], liv + 1))
        return ai_trovate, scritture

    def rotte_get(self):
        return [(m, f, r, met) for m, f, r, met in self.rotte if "GET" in met]


@pytest.fixture(scope="module")
def indice():
    return _Indice()


def test_la_scansione_trova_le_rotte(indice):
    # controllo che la scansione funzioni: le rotte registrate sono centinaia
    assert len(indice.rotte_get()) > 300
    assert any(r == "/lezione/<disciplina_nome>/<int:step>" for _, _, r, _ in indice.rotte_get())


def test_la_scansione_vede_una_chiamata_ai_quando_c_e(indice):
    # controllo del controllo: una rotta POST nota che chiama l'AI viene vista come tale
    rotta = [x for x in indice.rotte if x[2] == "/v1/menu/riconosci-ingredienti"][0]
    ai_trovate, _ = indice.raggiunge(rotta[0], rotta[1])
    assert ai_trovate, "la scansione non vede route_vision: il test non proverebbe niente"
    # e la lezione, se chiamasse _scheda_tradotta senza sola_lettura, sarebbe vista
    finta = ast.parse("def f():\n    _scheda_tradotta(1, {}, 'en', None)\n").body[0]
    indice.defs[("routes.finta", "f")] = finta
    indice.importi["routes.finta"] = {"_scheda_tradotta": ("ai", "_scheda_tradotta")}
    indice.moduli["routes.finta"] = {}
    assert indice.raggiunge("routes.finta", finta)[0]


def test_nessuna_rotta_get_chiama_l_ai(indice):
    problemi = []
    for mod, fn, regola, metodi in indice.rotte_get():
        if regola.startswith("/admin") or regola in ECCEZIONI_AI:
            continue
        ai_trovate, _ = indice.raggiunge(mod, fn)
        for catena in ai_trovate:
            problemi.append(f"{regola} ({mod}:{fn.lineno}): " + " -> ".join(catena))
    assert problemi == [], "rotte GET che chiamano l'AI:\n" + "\n".join(problemi)


def test_le_rotte_admin_get_con_ai_controllano_la_chiave(indice):
    senza = []
    for mod, fn, regola, metodi in indice.rotte_get():
        if not regola.startswith("/admin"):
            continue
        ai_trovate, scritture = indice.raggiunge(mod, fn)
        if not (ai_trovate or scritture):
            continue
        corpo = ast.get_source_segment(indice.sorgenti[mod], fn) or ""
        if not CONTROLLO_ADMIN.search(corpo):
            senza.append(f"{regola} ({mod}:{fn.lineno})")
    assert senza == [], "rotte /admin GET con AI o scritture senza controllo della chiave:\n" + "\n".join(senza)


def test_nessuna_rotta_get_pubblica_scrive_nel_grafo(indice):
    problemi = []
    for mod, fn, regola, metodi in indice.rotte_get():
        if regola.startswith("/admin"):
            continue
        _, scritture = indice.raggiunge(mod, fn)
        if not scritture:
            continue
        corpo = ast.get_source_segment(indice.sorgenti[mod], fn) or ""
        if regola.startswith("/v1/criteri/") and "_admin_ok()" in corpo and "applica" in corpo:
            continue   # prova a secco; scrive solo con ?conferma=applica e chiave admin
        for catena in scritture:
            problemi.append(f"{regola} ({mod}:{fn.lineno}): " + " -> ".join(catena))
    assert problemi == [], "rotte GET pubbliche che scrivono in nodes/edges:\n" + "\n".join(problemi)


# ═════════════════════════ 3) GET /v1/strumenti ═════════════════════════
def test_strumenti_per_disciplina_in_inglese_solo_cache(monkeypatch):
    import routes.api as api
    import traduzioni
    visti = []

    def traduci_molti(testi, lang="it", solo_cache=False):
        visti.append(solo_cache)
        return {t: t for t in testi}

    monkeypatch.setattr(traduzioni, "traduci_molti", traduci_molti)
    app = flask.Flask(__name__)
    app.register_blueprint(api.bp)
    c = app.test_client()
    assert c.get("/v1/strumenti/bar?lang=en").status_code == 200
    assert c.get("/v1/strumenti?lang=es").status_code == 200
    assert visti and all(v is True for v in visti), f"traduzione dal vivo da una GET: {visti}"


def test_lista_quiz_in_inglese_solo_cache_nessuna_ai(monkeypatch):
    """GET /v1/quiz?lang=en (trovata dalla scansione): prima ogni testo non in cache era una
    chiamata AI dal vivo (fino a 50 quiz × domanda+opzioni+spiegazione) e una INSERT in cache."""
    import routes.quiz_engine as qe
    import traduzioni
    righe = [(1, "fen-x", "bar", "fenomeno", 1, "Domanda uno", ["Sì", "No"], "Sì", "Perché sì"),
             (2, "fen-y", "bar", "fenomeno", 1, "Domanda due", json.dumps(["A", "B"]), "B", None)]
    sql = []

    class Cur:
        def execute(self, q, p=None):
            sql.append(" ".join(q.split()))

        def fetchall(self):
            return righe

        def close(self):
            pass

    class Conn:
        def cursor(self):
            return Cur()

        def commit(self):
            pass

        def rollback(self):
            pass

    ai_chiamate = []
    monkeypatch.setattr(ai_gateway, "route_fast", lambda *a, **k: ai_chiamate.append(a) or "TRAD")
    monkeypatch.setattr(traduzioni, "DATABASE_URL", "postgresql://finto/finto")
    monkeypatch.setattr(traduzioni, "_get_conn", lambda: Conn())
    monkeypatch.setattr(traduzioni, "_release_conn", lambda c: None)
    monkeypatch.setattr(qe, "DATABASE_URL", "postgresql://finto/finto")
    monkeypatch.setattr(qe, "_get_conn", lambda: Conn())
    monkeypatch.setattr(qe, "_release_conn", lambda c: None)
    visti = []
    vero = traduzioni.traduci_molti

    def traduci_molti(testi, lang="it", solo_cache=False):
        visti.append(solo_cache)
        out = vero(testi, lang, solo_cache=solo_cache)        # SELECT vera sul db finto (vuoto)
        out.update({"Sì": "Yes", "Domanda uno": "Question one"})   # come se fossero in cache
        return out

    monkeypatch.setattr(traduzioni, "traduci_molti", traduci_molti)
    app = flask.Flask(__name__)
    app.register_blueprint(qe.bp)
    d = app.test_client().get("/v1/quiz?lang=en").get_json()
    assert ai_chiamate == [], f"una GET ha chiamato l'AI {len(ai_chiamate)} volte"
    assert visti == [True]
    assert not [q for q in sql if q.startswith("INSERT")]
    q1, q2 = d["quiz"]
    assert q1["domanda"] == "Question one" and q1["opzioni"] == ["Yes", "No"] and q1["risposta_corretta"] == "Yes"
    assert q2["domanda"] == "Domanda due" and q2["opzioni"] == ["A", "B"]   # non in cache: italiano


# ═════════════════════════ 4) Foto: il limitatore conta ogni chiamata ═════════════════════════
_IMG = base64.b64encode(b"\xff\xd8\xff finta").decode()


@pytest.fixture
def foto(monkeypatch):
    import routes.api as api
    stato = {"vision": 0, "ripieghi": 0}

    def route_vision(img, prompt, media_type="image/jpeg", **k):
        stato["vision"] += 1
        return json.dumps({"ingredienti": [{"nome": f"limone {stato['vision']}", "confidenza": 0.9}]})

    monkeypatch.setattr(ai_gateway, "route_vision", route_vision)
    app = flask.Flask(__name__)
    app.register_blueprint(api.bp)
    stato["client"] = app.test_client()
    return stato


def test_foto_sei_immagini_budget_cinque_cinque_chiamate_e_parziale(foto):
    r = foto["client"].post("/v1/menu/riconosci-ingredienti", json={"immagini_b64": [_IMG] * 6}, headers=_h())
    assert r.status_code == 200
    d = r.get_json()
    assert foto["vision"] == LIMITE, f"chiamate di riconoscimento: {foto['vision']} (attese {LIMITE})"
    assert d["parziale"] is True and d["foto_non_analizzate"] == 1 and d["foto_analizzate"] == LIMITE
    assert d["messaggio"].startswith("Analisi parziale: ho letto 5 foto su 6")
    assert d["totale"] == LIMITE                        # gli ingredienti delle foto lette ci sono


def test_foto_dopo_il_limite_429_senza_chiamate(foto):
    c = foto["client"]
    c.post("/v1/menu/riconosci-ingredienti", json={"immagini_b64": [_IMG] * 6}, headers=_h())
    prima = foto["vision"]
    r = c.post("/v1/menu/riconosci-ingredienti", json={"immagini_b64": [_IMG]}, headers=_h())
    assert r.status_code == 429 and r.get_json()["errore"] == "troppe_richieste"
    assert foto["vision"] == prima


def test_foto_entro_il_limite_risposta_completa(foto):
    d = foto["client"].post("/v1/menu/riconosci-ingredienti", json={"immagini_b64": [_IMG] * 3},
                            headers=_h()).get_json()
    assert foto["vision"] == 3 and d["foto_analizzate"] == 3 and "parziale" not in d
    assert d["messaggio"].startswith("Ho riconosciuto 3 ingredienti")


def test_foto_il_ripiego_conta_come_chiamata(monkeypatch):
    """Primo fornitore giù per ogni foto: ogni foto costa 2 chiamate (gpt + ripiego Claude).
    Budget 5 con 3 foto: foto 1 (2), foto 2 (2), foto 3 primo tentativo (1), ripiego negato."""
    import routes.api as api
    stato = {"openai": 0, "claude": 0}

    def openai_giu(*a, **k):
        stato["openai"] += 1
        raise RuntimeError("quota esaurita")

    def claude(b64, prompt, media_type="image/jpeg"):
        stato["claude"] += 1
        return json.dumps({"ingredienti": [{"nome": f"basilico {stato['claude']}", "confidenza": 0.9}]})

    monkeypatch.setattr(ai_gateway, "_openai_call", openai_giu)
    monkeypatch.setattr(ai_gateway, "_route_vision_anthropic", claude)
    app = flask.Flask(__name__)
    app.register_blueprint(api.bp)
    d = app.test_client().post("/v1/menu/riconosci-ingredienti", json={"immagini_b64": [_IMG] * 3},
                               headers=_h()).get_json()
    assert stato["openai"] + stato["claude"] == LIMITE, stato
    assert stato == {"openai": 3, "claude": 2}
    assert d["parziale"] is True and d["foto_analizzate"] == 2 and d["foto_non_analizzate"] == 1


def test_route_vision_senza_controllo_ripiego_come_prima(monkeypatch):
    monkeypatch.setattr(ai_gateway, "_openai_call", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("giù")))
    monkeypatch.setattr(ai_gateway, "_route_vision_anthropic", lambda b64, p, mt="image/jpeg": "ok claude")
    assert ai_gateway.route_vision(b"x", "p") == "ok claude"
    with pytest.raises(RuntimeError):
        ai_gateway.route_vision(b"x", "p", prima_del_ripiego=lambda: False)
