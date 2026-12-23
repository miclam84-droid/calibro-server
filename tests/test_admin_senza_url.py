"""Criterio di lancio C7 (23/12/2026): la chiave admin NON viaggia più nell'indirizzo.

Cosa si verifica:
  1. INVENTARIO: tutte le rotte che passano dal controllo admin (scoperte dal codice, ~300) per
     ogni metodo: ?s=<chiave giusta> -> 400 chiaro (mai 500) e la rotta NON parte; header giusto ->
     il controllo dice sì; header sbagliato -> il controllo dice no e la rotta rifiuta.
  2. Nessun punto del codice, dei template o del JS legge o costruisce ?s=.
  3. /admin/accesso: cookie firmato HttpOnly, Secure, SameSite=Strict, 8 ore; uscita; ritorno
     solo a percorsi interni; limite tentativi GLOBALE in Postgres (5 ogni 15 minuti per IP con
     hash, UPSERT atomico, fail-closed se il DB non risponde).
  4. CSRF: con il cookie, le POST passano solo col token (header o campo del modulo); le GET solo
     sulle rotte in sola lettura (admin_get_sola_lettura.py), le altre ricevono 405 + conferma POST.
  5. La chiave non compare mai nei log catturati (caplog + stdout/stderr) né nelle risposte.

Niente DB né rete: per il caso "header giusto" il controllo centrale viene avvolto e, quando
dice sì, ferma la rotta con un'eccezione (BaseException) prima che faccia qualunque cosa.
"""
import inspect
import logging
import os
import pathlib
import re
import subprocess

import pytest

RADICE = pathlib.Path(__file__).resolve().parent.parent
GIUSTA = "chiave-di-prova-C7-7f3a9c1e5b"
SBAGLIATA = "chiave-sbagliata-C7-000000"

# chiamate al controllo admin che una rotta può fare (centrale o tramite i vecchi helper delegati)
_CHIAMA_CONTROLLO = re.compile(
    r"_admin_ok\(|_admin_autenticato\(|\badmin_ok\(|\bheader_ok\(|\b_auth\(\)|\b_admin\(req")
# rotte di routes/criteri.py: la prova a secco è pubblica, la chiave serve per ?conferma=applica
# /chiedi/stream (routes/chat.py) chiama il controllo solo in modalità collaudo (?collaudo=haiku|sonnet)
_QUERY_EXTRA = {"routes.criteri": "conferma=applica", "routes.chat": "collaudo=haiku"}


class DbTentativiFinto:
    """Postgres finto per admin_accesso_tentativi: emula l'UPSERT (finestra di 15 minuti dal primo
    tentativo) con un orologio controllabile e registra i parametri ricevuti. L'SQL vero è provato
    su Postgres in test_limite_su_postgres_vero (se c'è MATTER_TEST_PG_URL)."""

    def __init__(self):
        self.ora = 1_000_000.0
        self.righe = {}          # chiave -> [inizio, tentativi]
        self.parametri = []
        self.giu = False         # True = database che non risponde
        self.create = 0

    def connessione(self):
        import contextlib
        finto = self

        @contextlib.contextmanager
        def _cm():
            if finto.giu:
                raise RuntimeError("Database non configurato")
            yield _Conn(finto)
        return _cm()


class _Conn:
    def __init__(self, db):
        self.db = db
        self.ultimo = None

    def cursor(self):
        return self

    def execute(self, sql, params=None):
        q = " ".join(sql.split())
        if q.startswith("CREATE TABLE IF NOT EXISTS admin_accesso_tentativi"):
            self.db.create += 1
        elif q.startswith("INSERT INTO admin_accesso_tentativi"):
            assert "ON CONFLICT (chiave) DO UPDATE" in q and "RETURNING" in q
            chiave, f1, f2, f3 = params
            self.db.parametri.append(params)
            r = self.db.righe.get(chiave)
            if r is None or r[0] <= self.db.ora - f1:
                r = [self.db.ora, 1]
            else:
                r[1] += 1
            self.db.righe[chiave] = r
            self.ultimo = (r[1], max(1, int(r[0] + f3 - self.db.ora + 0.999)))
        elif q.startswith("DELETE FROM admin_accesso_tentativi"):
            pass
        else:
            raise AssertionError("SQL inatteso: " + q[:80])

    def fetchone(self):
        return self.ultimo

    def commit(self):
        pass


@pytest.fixture(autouse=True)
def _ambiente(monkeypatch):
    monkeypatch.setenv("ADMIN_SECRET", GIUSTA)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    import admin_auth
    import db
    finto = DbTentativiFinto()
    monkeypatch.setattr(db, "connessione", finto.connessione)
    monkeypatch.setattr(admin_auth, "_TABELLA_TENTATIVI_PRONTA", False)
    yield finto


def _app():
    os.environ.setdefault("ADMIN_SECRET", GIUSTA)
    import app as A
    return A.app


def _url(regola):
    u = regola.rule
    for conv in re.findall(r"<[^>]+>", u):
        u = u.replace(conv, "1" if conv.startswith(("<int", "<float")) else "x")
    return u


def _inventario():
    """(regola, metodo, modulo) di ogni rotta il cui codice chiama il controllo admin."""
    app = _app()
    righe = []
    for r in app.url_map.iter_rules():
        if r.endpoint == "static" or r.rule in ("/admin/accesso", "/admin/uscita"):
            continue
        fn = app.view_functions[r.endpoint]
        try:
            src = inspect.getsource(fn)
        except (OSError, TypeError):
            continue
        if not _CHIAMA_CONTROLLO.search(src):
            continue
        for m in sorted(r.methods - {"HEAD", "OPTIONS"}):
            righe.append((r.rule, m, fn.__module__, _url(r)))
    return sorted(set(righe))


INVENTARIO = _inventario()


def test_inventario_completo():
    regole = {r for r, *_ in INVENTARIO}
    assert len(INVENTARIO) >= 280, len(INVENTARIO)
    # i punti citati nel criterio C7 ci sono tutti
    for attesa in ("/admin/tassonomia", "/admin/copertura", "/health/check",
                   "/admin/deriva-gusti-ciqual", "/admin/audit-nomi-ambigui-ciqual",
                   "/admin/disambigua-nodo", "/admin/copertura-gusti", "/admin/nodi-doppioni",
                   "/admin/ampiezza-candidati", "/admin/ingest-wikidata-skeleton",
                   "/hq", "/atlas-studio", "/copertura-stato", "/admin/onesta-dati",
                   "/cron/ricarica-free", "/cron/diario-settimanale", "/admin/kpi",
                   "/admin/audit-fonti", "/admin/audit-provenienza", "/admin/backup-grafo",
                   "/v1/criteri/link-fenomeni/applica", "/admin/test-sentry"):
        assert attesa in regole, attesa


class _Superato(BaseException):
    """Il controllo ha detto sì: la rotta si ferma qui, prima di fare qualunque cosa."""


@pytest.fixture
def controllo(monkeypatch):
    import admin_auth
    esiti = []
    vero_ok, vero_h = admin_auth.admin_ok, admin_auth.header_ok

    def ok(req=None):
        r = vero_ok(req)
        esiti.append(r)
        if r:
            raise _Superato()
        return r

    def solo_header(req):
        r = vero_h(req)
        esiti.append(r)
        if r:
            raise _Superato()
        return r

    monkeypatch.setattr(admin_auth, "admin_ok", ok)
    monkeypatch.setattr(admin_auth, "header_ok", solo_header)
    import routes.criteri as cr   # la prova del DB viene prima del controllo: non si connette mai
    monkeypatch.setattr(cr, "DATABASE_URL", "postgres://finto-mai-usato")
    return esiti


def _q(url, modulo, extra=""):
    parti = [p for p in (_QUERY_EXTRA.get(modulo, ""), extra) if p]
    return url + ("?" + "&".join(parti) if parti else "")


@pytest.mark.parametrize("regola,metodo,modulo,url", INVENTARIO,
                         ids=[f"{m} {r}" for r, m, _, _ in INVENTARIO])
def test_rifiuta_s_nell_indirizzo(controllo, regola, metodo, modulo, url):
    c = _app().test_client()
    r = c.open(_q(url, modulo, "s=" + GIUSTA), method=metodo,
               headers={"Accept": "application/json"})
    assert r.status_code == 400
    assert r.get_json()["errore"] == "chiave_nell_indirizzo"
    assert "/admin/accesso" in r.get_json()["messaggio"]
    assert controllo == []            # la rotta non è nemmeno partita
    assert GIUSTA not in r.get_data(as_text=True)


@pytest.mark.parametrize("regola,metodo,modulo,url", INVENTARIO,
                         ids=[f"{m} {r}" for r, m, _, _ in INVENTARIO])
def test_accetta_header_giusto(controllo, regola, metodo, modulo, url):
    c = _app().test_client()
    with pytest.raises(_Superato):
        c.open(_q(url, modulo), method=metodo, headers={"X-Admin-Secret": GIUSTA},
               json={} if metodo != "GET" else None)
    assert controllo and controllo[-1] is True


@pytest.mark.parametrize("regola,metodo,modulo,url", INVENTARIO,
                         ids=[f"{m} {r}" for r, m, _, _ in INVENTARIO])
def test_rifiuta_header_sbagliato(controllo, regola, metodo, modulo, url):
    c = _app().test_client()
    r = c.open(_q(url, modulo), method=metodo, headers={"X-Admin-Secret": SBAGLIATA},
               json={} if metodo != "GET" else None)
    assert controllo and not any(controllo)
    if r.status_code == 302:     # pagine HTML: rimandano al modulo di accesso
        assert r.headers["Location"].startswith("/admin/accesso?prossima=")
    else:
        assert r.status_code in (401, 403), r.status_code


# ── nessuno legge o costruisce più ?s= ──

_LEGGE_S = re.compile(r"""args\.get\(\s*['"]s['"]|args\[\s*['"]s['"]\s*\]|values\.get\(\s*['"]s['"]""")
_COSTRUISCE_S = re.compile(r"""[?&]s=['"]?\s*\+|[?&]s=\$\{|[?&]s=\{|get\(\s*['"]s['"]\s*\)""")


def _file_git(*percorsi):
    out = subprocess.run(["git", "ls-files", *percorsi], cwd=RADICE,
                         capture_output=True, text=True, check=True).stdout.split()
    return [RADICE / p for p in out]


def test_nessun_codice_legge_s_dall_indirizzo():
    colpevoli = []
    for f in _file_git("*.py"):
        if "tests/" in str(f.relative_to(RADICE)):
            continue
        righe = f.read_text(encoding="utf-8").splitlines()
        for i, riga in enumerate(righe, 1):
            if not _LEGGE_S.search(riga):
                continue
            # unica eccezione: /admin/context legge PANEL_SECRET (non la chiave admin) da ?s=,
            # contratto con Cifra e col pannello Galileo; da spostare in header con loro
            if f.name == "admin_panel.py" and "PANEL_SECRET" in righe[i - 2]:
                continue
            colpevoli.append(f"{f.relative_to(RADICE)}:{i}")
    assert colpevoli == []


def test_nessuna_pagina_o_js_costruisce_s():
    colpevoli = []
    for f in _file_git("templates/*.html", "static/*.js", "routes/*.py"):
        testo = f.read_text(encoding="utf-8", errors="ignore")
        for i, riga in enumerate(testo.splitlines(), 1):
            if _COSTRUISCE_S.search(riga) and "args.get" not in riga:
                colpevoli.append(f"{f.relative_to(RADICE)}:{i}")
    assert colpevoli == []


def test_migrazioni_usano_il_controllo_centrale():
    # routes/admin_migrazioni.py si carica solo con ABILITA_MIGRAZIONI=1: controllo statico
    testo = (RADICE / "routes" / "admin_migrazioni.py").read_text(encoding="utf-8")
    assert not _LEGGE_S.search(testo)
    assert "from routes.admin import" in testo and "_admin_ok," in testo


# ── ?s= : risposta chiara, mai 500 ──

def test_s_su_pagina_html_risposta_leggibile_senza_chiave():
    r = _app().test_client().get("/hq?s=" + GIUSTA, headers={"Accept": "text/html"})
    assert r.status_code == 400
    html = r.get_data(as_text=True)
    assert "/admin/accesso?prossima=%2Fhq" in html
    assert GIUSTA not in html
    assert r.headers["Referrer-Policy"] == "no-referrer"
    assert r.headers["Cache-Control"] == "no-store"


def test_s_vuoto_o_su_rotta_pubblica_rifiutato_uguale():
    c = _app().test_client()
    assert c.get("/admin/kpi?s=").status_code == 400
    assert c.get("/health/check?s=x", headers={"X-Admin-Secret": GIUSTA}).status_code == 400


def test_admin_context_resta_esente(monkeypatch):
    # /admin/context usa PANEL_SECRET (contratto con Cifra/pannello), non ADMIN_SECRET
    monkeypatch.setenv("PANEL_SECRET", "pannello-prova")
    r = _app().test_client().get("/admin/context?s=sbagliato")
    assert r.status_code == 403


# ── /admin/accesso e la sessione ──

def _entra(c, chiave=GIUSTA, prossima="/admin/build"):
    return c.post("/admin/accesso", data={"chiave": chiave, "prossima": prossima})


def _set_cookie(r, nome):
    for v in r.headers.getlist("Set-Cookie"):
        if v.startswith(nome + "="):
            return v
    return None


def test_pagina_accesso_e_modulo_post():
    r = _app().test_client().get("/admin/accesso?prossima=/hq")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "method='post'" in html and "type='password'" in html
    assert "value='/hq'" in html
    assert r.headers["Cache-Control"] == "no-store"
    assert r.headers["X-Frame-Options"] == "DENY"


def test_accesso_imposta_cookie_con_attributi_giusti():
    c = _app().test_client()
    r = _entra(c)
    assert r.status_code == 303 and r.headers["Location"] == "/admin/build"
    sess = _set_cookie(r, "matter_admin")
    assert sess is not None
    for attr in ("HttpOnly", "Secure", "SameSite=Strict", "Max-Age=28800", "Path=/"):
        assert attr in sess, attr
    assert GIUSTA not in sess        # il cookie è firmato, non contiene la chiave
    csrf = _set_cookie(r, "matter_admin_csrf")
    for attr in ("Secure", "SameSite=Strict", "Max-Age=28800"):
        assert attr in csrf
    assert "HttpOnly" not in csrf    # lo legge il JS delle pagine admin
    # con la sessione la pagina admin si apre senza chiave
    p = c.get("/admin/build")
    assert p.status_code == 200 and b"Build Dataset Ingredienti" in p.data


def test_accesso_chiave_sbagliata_401_senza_cookie():
    c = _app().test_client()
    r = _entra(c, SBAGLIATA)
    assert r.status_code == 401
    assert _set_cookie(r, "matter_admin") is None
    assert c.get("/admin/build").status_code == 302


def test_accesso_senza_admin_secret_configurato(monkeypatch):
    monkeypatch.delenv("ADMIN_SECRET", raising=False)
    c = _app().test_client()
    assert _entra(c, "").status_code == 401
    assert _entra(c, "qualunque").status_code == 401


@pytest.mark.parametrize("prossima", ["//evil.example/x", "https://evil.example/", "javascript:alert(1)",
                                      "\\\\evil.example", "admin/build", "/\\evil.example"])
def test_ritorno_solo_a_percorsi_interni(prossima):
    r = _entra(_app().test_client(), prossima=prossima)
    assert r.status_code == 303 and r.headers["Location"] == "/admin/accesso"


def test_ritorno_toglie_s_dalla_prossima():
    r = _entra(_app().test_client(), prossima="/admin/copertura?s=vecchia&x=1")
    assert r.headers["Location"] == "/admin/copertura?x=1"


def test_pagina_admin_senza_sessione_rimanda_all_accesso():
    r = _app().test_client().get("/atlas-studio")
    assert r.status_code == 302
    assert r.headers["Location"] == "/admin/accesso?prossima=%2Fatlas-studio"


def test_sessione_scaduta_non_vale(monkeypatch):
    import admin_auth
    c = _app().test_client()
    _entra(c)
    monkeypatch.setattr(admin_auth, "DURATA_SESSIONE", -1)
    assert c.get("/admin/build").status_code == 302


def test_cookie_manomesso_o_di_altra_chiave_non_vale(monkeypatch):
    c = _app().test_client()
    _entra(c)
    valore = c.get_cookie("matter_admin").value
    c.set_cookie("matter_admin", valore[:-2] + ("AA" if not valore.endswith("AA") else "BB"))
    assert c.get("/admin/build").status_code == 302
    c.set_cookie("matter_admin", valore)
    assert c.get("/admin/build").status_code == 200
    monkeypatch.setenv("ADMIN_SECRET", GIUSTA + "-ruotata")   # chiave cambiata: sessioni decadute
    assert c.get("/admin/build").status_code == 302


def test_header_sbagliato_nega_anche_con_sessione():
    c = _app().test_client()
    _entra(c)
    assert c.get("/admin/build", headers={"X-Admin-Secret": SBAGLIATA}).status_code == 302


def test_uscita_cancella_la_sessione():
    c = _app().test_client()
    _entra(c)
    assert c.get("/admin/accesso").get_data(as_text=True).count("Sei dentro") >= 1
    r = c.post("/admin/uscita")
    assert r.status_code == 200
    for nome in ("matter_admin", "matter_admin_csrf"):
        v = _set_cookie(r, nome)
        assert v is not None and "Max-Age=0" in v
    assert c.get("/admin/build").status_code == 302
    assert c.get("/admin/uscita").status_code == 200   # la GET mostra solo il bottone


# ── CSRF sulle POST con il cookie ──
# /admin/build-batch: POST admin, dopo il controllo risponde 410 (strumento disattivato), senza DB.

def test_post_con_cookie_senza_token_csrf_rifiutata():
    c = _app().test_client()
    _entra(c)
    assert c.post("/admin/build-batch", json={}).status_code == 403
    assert c.post("/admin/build-batch", json={}, headers={"X-CSRF-Token": "falso"}).status_code == 403


def test_post_con_cookie_e_token_csrf_passa():
    c = _app().test_client()
    _entra(c)
    token = c.get_cookie("matter_admin_csrf").value
    assert c.post("/admin/build-batch", json={}, headers={"X-CSRF-Token": token}).status_code == 410
    assert c.post("/admin/build-batch", data={"csrf_token": token}).status_code == 410


def test_post_con_header_non_chiede_csrf():
    c = _app().test_client()
    assert c.post("/admin/build-batch", json={}, headers={"X-Admin-Secret": GIUSTA}).status_code == 410


def test_get_con_cookie_non_chiede_csrf():
    c = _app().test_client()
    _entra(c)
    assert c.get("/admin/build-status").status_code == 410


def test_token_csrf_di_un_altra_sessione_non_vale():
    a, b = _app().test_client(), _app().test_client()
    _entra(a)
    _entra(b)
    token_b = b.get_cookie("matter_admin_csrf").value
    assert a.post("/admin/build-batch", json={}, headers={"X-CSRF-Token": token_b}).status_code == 403


# ── limite tentativi su /admin/accesso: globale in Postgres, fail-closed ──

def test_limite_tentativi_accesso(_ambiente):
    import admin_auth
    c = _app().test_client()
    for _ in range(admin_auth.LIMITE_TENTATIVI):
        assert _entra(c, SBAGLIATA).status_code == 401
    r = _entra(c, GIUSTA)                 # anche la chiave giusta aspetta: niente oracolo
    assert r.status_code == 429
    assert r.headers["Retry-After"] == str(15 * 60)
    assert _set_cookie(r, "matter_admin") is None


def test_limite_finestra_di_15_minuti(_ambiente):
    import admin_auth
    c = _app().test_client()
    for _ in range(admin_auth.LIMITE_TENTATIVI):
        _entra(c, SBAGLIATA)
    _ambiente.ora += 10 * 60
    r = _entra(c, GIUSTA)
    assert r.status_code == 429 and r.headers["Retry-After"] == str(5 * 60)
    _ambiente.ora += 5 * 60 + 1
    assert _entra(c, GIUSTA).status_code == 303


def test_limite_conta_per_ip_e_salva_solo_l_hash(_ambiente):
    import admin_auth
    c = _app().test_client()
    for _ in range(admin_auth.LIMITE_TENTATIVI):
        _entra(c, SBAGLIATA)
    assert _entra(c, GIUSTA).status_code == 429
    assert len(_ambiente.righe) == 1
    chiave = next(iter(_ambiente.righe))
    assert re.fullmatch(r"[0-9a-f]{64}", chiave)
    assert all("127.0.0.1" not in str(p) for p in _ambiente.parametri)   # mai l'IP in chiaro
    assert chiave == admin_auth.chiave_tentativi("127.0.0.1")
    assert admin_auth.chiave_tentativi("127.0.0.2") != chiave
    assert _ambiente.create == 1       # CREATE TABLE IF NOT EXISTS solo al primo uso (per processo)


def test_limite_fail_closed_se_il_db_non_risponde(_ambiente, capsys):
    _ambiente.giu = True
    c = _app().test_client()
    r = _entra(c, GIUSTA)
    assert r.status_code == 503
    assert _set_cookie(r, "matter_admin") is None
    assert "accesso negato" in capsys.readouterr().out
    # l'header resta usabile per gli script
    assert c.get("/admin/build", headers={"X-Admin-Secret": GIUSTA}).status_code == 200


def test_limite_su_postgres_vero(monkeypatch):
    """L'SQL VERO su un Postgres di prova (mai la produzione): 5 ammessi, il 6° no, finestra che
    riparte, e UPSERT atomico con 40 tentativi in parallelo da 8 thread = conteggio esatto 40.
    Gira solo se MATTER_TEST_PG_URL punta a un database di prova."""
    url = os.environ.get("MATTER_TEST_PG_URL")
    if not url:
        pytest.skip("MATTER_TEST_PG_URL non impostato (Postgres di prova)")
    import contextlib
    import threading
    import psycopg2
    import admin_auth
    import db

    @contextlib.contextmanager
    def _vera():
        conn = psycopg2.connect(url)
        try:
            yield conn
        finally:
            conn.close()

    monkeypatch.setattr(db, "connessione", _vera)
    with _vera() as conn:
        conn.cursor().execute("DROP TABLE IF EXISTS admin_accesso_tentativi")
        conn.commit()
    esiti = [admin_auth.conta_tentativo_accesso("10.0.0.1") for _ in range(6)]
    assert [e[0] for e in esiti] == [True] * 5 + [False]
    assert 1 <= esiti[-1][1] <= 15 * 60
    with _vera() as conn:
        cur = conn.cursor()
        cur.execute("SELECT chiave, tentativi FROM admin_accesso_tentativi")
        (chiave, n), = cur.fetchall()
        assert n == 6 and chiave == admin_auth.chiave_tentativi("10.0.0.1") and "10.0.0.1" not in chiave
        cur.execute("UPDATE admin_accesso_tentativi SET inizio = NOW() - INTERVAL '16 minutes'")
        conn.commit()
    assert admin_auth.conta_tentativo_accesso("10.0.0.1") == (True, 15 * 60)
    def _colpi():
        for _ in range(5):
            admin_auth.conta_tentativo_accesso("10.0.0.2")
    th = [threading.Thread(target=_colpi) for _ in range(8)]
    [t.start() for t in th]
    [t.join() for t in th]
    with _vera() as conn:
        cur = conn.cursor()
        cur.execute("SELECT tentativi FROM admin_accesso_tentativi WHERE chiave = %s",
                    (admin_auth.chiave_tentativi("10.0.0.2"),))
        assert cur.fetchone()[0] == 40


# ── la chiave non finisce nei log ──

def test_chiave_mai_nei_log(caplog, capsys):
    caplog.set_level(logging.DEBUG)
    c = _app().test_client()
    risposte = [
        _entra(c, SBAGLIATA),
        _entra(c, GIUSTA),
        c.get("/admin/kpi?s=" + GIUSTA),
        c.get("/hq?s=" + GIUSTA, headers={"Accept": "text/html"}),
        c.get("/admin/build", headers={"X-Admin-Secret": GIUSTA}),
        c.get("/admin/build", headers={"X-Admin-Secret": SBAGLIATA}),
        c.post("/admin/build-batch", json={}),
        c.post("/admin/uscita"),
    ]
    fuori = capsys.readouterr()
    assert GIUSTA not in caplog.text
    assert GIUSTA not in fuori.out and GIUSTA not in fuori.err
    for r in risposte:
        assert GIUSTA not in r.get_data(as_text=True)
        assert all(GIUSTA not in v for _, v in r.headers.items())
    assert "[admin-accesso] chiave sbagliata" in fuori.out   # l'esito sì, la chiave no


# ── nel browser vero (Playwright, viewport da telefono) ──

def test_flusso_nel_browser_telefono():
    sync_api = pytest.importorskip("playwright.sync_api")
    import threading
    from werkzeug.serving import make_server
    srv = make_server("127.0.0.1", 0, _app(), threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://localhost:{srv.server_port}"   # localhost: contesto sicuro, i cookie Secure valgono
    try:
        try:
            pw = sync_api.sync_playwright().start()
        except Exception as e:
            pytest.skip(f"Playwright non avviabile: {e}")
        try:
            try:
                browser = pw.chromium.launch()
            except Exception as e:
                pytest.skip(f"Chromium non disponibile: {e}")
            ctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True,
                                      has_touch=True, device_scale_factor=3)
            page = ctx.new_page()

            # pagina admin senza sessione -> modulo di accesso
            page.goto(base + "/admin/build")
            assert "/admin/accesso?prossima=%2Fadmin%2Fbuild" in page.url
            page.fill("#chiave", SBAGLIATA)
            page.click("button[type=submit]")
            assert "Chiave sbagliata" in page.inner_text("body")
            page.fill("#chiave", GIUSTA)
            page.click("button[type=submit]")
            page.wait_for_url(base + "/admin/build")
            assert "Build Dataset Ingredienti" in page.inner_text("body")
            assert "s=" not in page.url

            cookie = {c["name"]: c for c in ctx.cookies()}
            s = cookie["matter_admin"]
            assert s["httpOnly"] is True and s["secure"] is True and s["sameSite"] == "Strict"
            assert cookie["matter_admin_csrf"]["httpOnly"] is False
            # il JS della pagina non vede il cookie di sessione, vede solo il token CSRF
            assert "matter_admin=" not in page.evaluate("document.cookie").replace("matter_admin_csrf=", "")

            # POST dalla pagina: con adminFetch (token CSRF) passa, con fetch nudo no
            con = page.evaluate("adminFetch('/admin/build-batch',{method:'POST',"
                                "headers:{'Content-Type':'application/json'},body:'{}'}).then(r=>r.status)")
            senza = page.evaluate("fetch('/admin/build-batch',{method:'POST',"
                                  "headers:{'Content-Type':'application/json'},body:'{}'}).then(r=>r.status)")
            assert (con, senza) == (410, 403)

            # pagina HTML rappresentativa: /hq si apre con la sessione (GET di sola lettura) ...
            page.goto(base + "/hq")
            assert page.url == base + "/hq" and "Galileo" in page.inner_text("body")
            # ... e se una pagina HTML NON fosse autorizzata in GET, con la sessione valida niente
            # 302 verso /admin/accesso (girerebbe in tondo): 405 con spiegazione, senza bottone
            # perché /hq non accetta POST
            import admin_get_sola_lettura as SL
            vecchio = SL.GET_SOLA_LETTURA
            SL.GET_SOLA_LETTURA = frozenset(vecchio - {"admin.hq_panel"})
            try:
                risp = page.goto(base + "/hq")
                assert risp.status == 405 and page.url == base + "/hq"
                testo = page.inner_text("body")
                assert "Conferma operazione admin" in testo and "non accetta POST" in testo
                assert page.locator("form").count() == 0
            finally:
                SL.GET_SOLA_LETTURA = vecchio

            # operazione con effetti aperta come indirizzo: 405 con bottone, il clic la fa in POST
            page.goto(base + "/admin/deriva-gusti-usda?esegui=1&limite=2")
            assert "Conferma operazione admin" in page.inner_text("body")
            page.click("text=Esegui (POST)")
            assert "USDA_API_KEY" in page.inner_text("body")   # la rotta è partita (in locale si ferma qui)

            # vecchio segnalibro con ?s=: pagina chiara, nessun 500, link all'accesso
            page.goto(base + "/admin/build?s=" + GIUSTA)
            assert "La chiave non va nell'indirizzo" in page.inner_text("body")
            page.click("text=Vai alla pagina di accesso")
            assert "Sei dentro" in page.inner_text("body")

            # uscita
            page.click("text=Esci")
            assert "Sei uscito" in page.inner_text("body")
            page.goto(base + "/admin/build")
            assert "/admin/accesso" in page.url
            browser.close()
        finally:
            pw.stop()
    finally:
        srv.shutdown()


# ── GET con la sessione: solo rotte in sola lettura; il resto POST + token (secondo giro) ──

def _indice_statico():
    """Stessa analisi statica di tests/test_get_senza_ai.py (grafo delle chiamate prudente)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("_tgsa", RADICE / "tests" / "test_get_senza_ai.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod, mod._Indice()


_SCRIVE = re.compile(r"^\s*(UPDATE|INSERT|DELETE|REPLACE|UPSERT|ALTER|DROP|TRUNCATE|"
                     r"CREATE(?!\s+(TABLE|INDEX|UNIQUE\s+INDEX)\s+IF\s+NOT\s+EXISTS))\b", re.I)


def _effetti(T, idx, mod, fn, profondita=6):
    """Effetti raggiungibili da una rotta: SQL che scrive, commit, thread, subprocess, chiamate AI.
    (CREATE TABLE/INDEX IF NOT EXISTS non conta: non cambia dati.)"""
    import ast
    out, visti, pila = set(), set(), [(mod, fn, 0)]
    while pila:
        m, f, liv = pila.pop()
        if (m, f.name, f.lineno) in visti:
            continue
        visti.add((m, f.name, f.lineno))
        for n in ast.walk(f):
            if isinstance(n, ast.Constant) and isinstance(n.value, str):
                if _SCRIVE.match(n.value):
                    out.add("sql")
                if T.AI_HOST.search(n.value):
                    out.add("ai")
            if isinstance(n, ast.Attribute) and n.attr in ("commit", "Thread"):
                out.add(n.attr)
            if (isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
                    and n.value.id == "subprocess"):
                out.add("subprocess")
            if isinstance(n, ast.Call):
                dove = idx._risolvi(m, n)
                if not dove:
                    continue
                if dove[0] == "ai_gateway" and dove[1] in T.AI_GATEWAY:
                    out.add("ai")
                elif liv < profondita and dove in idx.defs:
                    pila.append((dove[0], idx.defs[dove], liv + 1))
    return out


def _disattivata(fn):
    """La rotta risponde 'strumento disattivato' subito dopo il controllo: il resto è codice morto."""
    import ast
    for st in fn.body:
        if isinstance(st, ast.Return):
            return "_strumento_disattivato" in ast.unparse(st)
    return False


def _rotte_admin_get():
    """(endpoint, regola, metodi, modulo, nodo funzione) delle rotte admin con GET nell'app vera."""
    T, idx = _indice_statico()
    nodi = {(m, f.name): f for m, f, _, _ in idx.rotte}
    app = _app()
    out = []
    for r in app.url_map.iter_rules():
        if "GET" not in r.methods or r.endpoint == "static" or r.rule in ("/admin/accesso", "/admin/uscita"):
            continue
        vf = app.view_functions[r.endpoint]
        try:
            src = inspect.getsource(vf)
        except (OSError, TypeError):
            continue
        if not _CHIAMA_CONTROLLO.search(src):
            continue
        out.append((r.endpoint, r.rule, r.methods, vf.__module__, nodi.get((vf.__module__, vf.__name__))))
    return T, idx, out


def test_elenco_sola_lettura_davvero_senza_effetti():
    from admin_get_sola_lettura import GET_SOLA_LETTURA
    T, idx, rotte = _rotte_admin_get()
    per_endpoint = {e: (regola, mod, fn) for e, regola, _, mod, fn in rotte}
    assert set(GET_SOLA_LETTURA) <= set(per_endpoint), set(GET_SOLA_LETTURA) - set(per_endpoint)
    colpevoli = []
    for e in sorted(GET_SOLA_LETTURA):
        regola, mod, fn = per_endpoint[e]
        assert fn is not None, e
        eff = _effetti(T, idx, mod, fn)
        if eff and not _disattivata(fn):
            colpevoli.append(f"{regola}: {sorted(eff)}")
    assert colpevoli == [], "rotte in sola lettura che raggiungono effetti:\n" + "\n".join(colpevoli)
    # le esclusioni fatte a mano restano fuori
    for regola in ("/admin/test-sentry", "/admin/riempitore/stop", "/cron/diario-settimanale",
                   "/admin/prova-immagine", "/admin/diag-cloudinary"):
        assert not any(r == regola for e, r, *_ in rotte if e in GET_SOLA_LETTURA), regola


def test_ogni_get_admin_con_effetti_accetta_post():
    # le rotte non in sola lettura devono avere POST, così col cookie si possono usare (POST + token).
    # Eccezione: /cron/* (chiamati da cron-job.org con l'header: non toccati, per istruzione).
    from admin_get_sola_lettura import GET_SOLA_LETTURA
    _, _, rotte = _rotte_admin_get()
    senza = [r for e, r, metodi, *_ in rotte
             if e not in GET_SOLA_LETTURA and "POST" not in metodi and not r.startswith("/cron/")]
    assert senza == []
    assert sum(1 for e, *_ in rotte if e not in GET_SOLA_LETTURA) >= 140


def _GET_CON_EFFETTI():
    from admin_get_sola_lettura import GET_SOLA_LETTURA
    _, _, rotte = _rotte_admin_get()
    app = _app()
    out = []
    for e, regola, metodi, mod, _ in rotte:
        if e in GET_SOLA_LETTURA:
            continue
        r = next(x for x in app.url_map.iter_rules() if x.endpoint == e)
        out.append((regola, mod, _url(r), "POST" in metodi))
    return sorted(out)


GET_CON_EFFETTI = _GET_CON_EFFETTI()


def _client_con_sessione():
    c = _app().test_client()
    assert _entra(c).status_code == 303
    return c, c.get_cookie("matter_admin_csrf").value


@pytest.mark.parametrize("regola,modulo,url,ha_post", GET_CON_EFFETTI,
                         ids=[r for r, *_ in GET_CON_EFFETTI])
def test_get_con_effetti_e_sessione_negata_post_con_token_passa(controllo, regola, modulo, url, ha_post):
    c, token = _client_con_sessione()
    controllo.clear()
    r = c.get(_q(url, modulo), headers={"Accept": "application/json"})
    assert controllo and not any(controllo)        # il controllo ha detto no, la rotta non è partita
    assert r.status_code == 405 and r.get_json()["errore"] == "serve_post"
    assert r.headers["Allow"] == ("POST" if ha_post else "GET")
    if ha_post:                                    # la stessa operazione in POST col token passa
        controllo.clear()
        with pytest.raises(_Superato):
            c.post(_q(url, modulo), headers={"X-CSRF-Token": token}, json={})
        assert controllo[-1] is True


def test_get_con_effetti_pagina_di_conferma_e_post_vero():
    c, token = _client_con_sessione()
    r = c.get("/admin/deriva-gusti-usda?esegui=1&limite=3", headers={"Accept": "text/html"})
    assert r.status_code == 405
    html = r.get_data(as_text=True)
    assert "method='post' action='/admin/deriva-gusti-usda?esegui=1&amp;limite=3'" in html
    assert f"name='csrf_token' value='{token}'" in html
    assert "USDA_API_KEY" not in html               # la rotta non è partita
    # il bottone manda la stessa richiesta in POST col token: il controllo passa (poi la rotta
    # si ferma da sola qui perché in locale manca USDA_API_KEY: prova che è partita)
    p = c.post("/admin/deriva-gusti-usda?esegui=1&limite=3", data={"csrf_token": token})
    assert p.status_code == 400 and "USDA_API_KEY" in p.get_json()["errore"]
    assert c.post("/admin/deriva-gusti-usda?esegui=1", data={}).status_code == 403   # senza token


def test_get_con_effetti_con_header_resta_come_prima():
    c = _app().test_client()
    r = c.get("/admin/deriva-gusti-usda?esegui=1", headers={"X-Admin-Secret": GIUSTA})
    assert r.status_code == 400 and "USDA_API_KEY" in r.get_json()["errore"]


def test_get_sola_lettura_con_sessione_passa():
    c, _ = _client_con_sessione()
    assert c.get("/admin/build").status_code == 200
    assert c.get("/admin/build-status").status_code == 410     # disattivata, ma il controllo passa
    assert c.head("/admin/deriva-gusti-usda").status_code == 405   # HEAD = GET: negata


# ── terzo giro ──

def test_ogni_elemento_dell_elenco_e_un_endpoint_registrato():
    # admin_auth confronta request.endpoint, che è la stringa "<blueprint>.<funzione>"
    # (o "<funzione>" per le rotte dell'app): ogni elemento deve essere ESATTAMENTE uno di quelli
    from admin_get_sola_lettura import GET_SOLA_LETTURA
    registrati = {r.endpoint for r in _app().url_map.iter_rules()}
    assert len(GET_SOLA_LETTURA) == 123
    for e in GET_SOLA_LETTURA:
        assert isinstance(e, str) and e.count(".") == 1, e
        assert e in registrati, e
    # e request.endpoint ha proprio quella forma: prova su una richiesta vera
    with _app().test_request_context("/admin/kpi"):
        import flask
        assert flask.request.endpoint == "api.admin_kpi" and "api.admin_kpi" in GET_SOLA_LETTURA


@pytest.mark.parametrize("regola,modulo,url,ha_post", GET_CON_EFFETTI,
                         ids=[r for r, *_ in GET_CON_EFFETTI])
def test_get_con_effetti_dal_browser_mai_302(controllo, regola, modulo, url, ha_post):
    # con sessione valida e Accept text/html: 405 + pagina di conferma, mai un rimando all'accesso
    c, token = _client_con_sessione()
    r = c.get(_q(url, modulo), headers={"Accept": "text/html"})
    assert r.status_code == 405, (regola, r.status_code, r.headers.get("Location"))
    html = r.get_data(as_text=True)
    assert "Conferma operazione admin" in html
    assert (f"name='csrf_token' value='{token}'" in html) == ha_post


def test_pagina_html_non_autorizzata_in_get_niente_rimando_in_tondo(monkeypatch):
    import admin_get_sola_lettura as SL
    monkeypatch.setattr(SL, "GET_SOLA_LETTURA", frozenset(SL.GET_SOLA_LETTURA - {"admin.atlas_studio"}))
    c, _ = _client_con_sessione()
    r = c.get("/atlas-studio", headers={"Accept": "text/html"})
    assert r.status_code == 405 and "Location" not in r.headers
    assert r.headers["Allow"] == "GET" and "non accetta POST" in r.get_data(as_text=True)
    # senza sessione il rimando all'accesso resta quello di sempre
    assert _app().test_client().get("/atlas-studio").status_code == 302


# punto 4: nessuna pagina scrive su una rotta admin con fetch() nudo

_PAGINE_ADMIN = re.compile(r"templates/(admin-[^/]+|hq|atlas-studio|copertura|tassonomia|copertura-stato)\.html$"
                           r"|routes/(gusti_runner|admin)\.py$")
_DESTINAZIONE_ADMIN = re.compile(r"""^\s*['"`](/admin/|/v1/admin/|/v1/criteri/|/cron/)""")


def _fetch_nudi(testo):
    """Ogni chiamata fetch( ... ) (non adminFetch) con il suo testo, parentesi bilanciate."""
    for m in re.finditer(r"(?<![A-Za-z_.$])fetch\s*\(", testo):
        i, prof = m.end(), 1
        while i < len(testo) and prof:
            prof += {"(": 1, ")": -1}.get(testo[i], 0)
            i += 1
        yield testo[:m.start()].count("\n") + 1, testo[m.end():i - 1]


def test_nessun_fetch_che_scrive_senza_token_csrf():
    colpevoli, get_admin = [], []
    for f in _file_git("templates/*.html", "static/*.js", "routes/*.py"):
        rel = str(f.relative_to(RADICE))
        pagina_admin = bool(_PAGINE_ADMIN.search(rel))
        for riga, args in _fetch_nudi(f.read_text(encoding="utf-8", errors="ignore")):
            scrive = re.search(r"method\s*:\s*['\"](POST|PUT|PATCH|DELETE)", args, re.I)
            verso_admin = bool(_DESTINAZIONE_ADMIN.match(args))
            if scrive and (verso_admin or pagina_admin):
                if "X-CSRF-Token" not in args and "X-Admin-Secret" not in args:
                    colpevoli.append(f"{rel}:{riga}")
            elif not scrive and re.match(r"""\s*['"`]/admin/""", args):   # pubbliche /v1/criteri/<x>: escluse
                get_admin.append((rel, riga, re.match(r"""\s*['"`]([^'"`?]+)""", args).group(1)))
    assert colpevoli == [], "fetch che scrivono su rotte admin senza token CSRF:\n" + "\n".join(colpevoli)
    # le GET dirette verso rotte admin devono essere rotte di sola lettura (col cookie passano solo loro)
    from admin_get_sola_lettura import GET_SOLA_LETTURA
    adattatore = _app().url_map.bind("localhost")
    for rel, riga, percorso in get_admin:
        endpoint, _ = adattatore.match(percorso, method="GET")
        assert endpoint in GET_SOLA_LETTURA, f"{rel}:{riga} GET {percorso} non è di sola lettura"
    assert len(get_admin) >= 5    # il test vede davvero le GET delle pagine (hq, build, revisione…)


def test_il_controllo_dei_fetch_vede_le_violazioni():
    finto = "fetch('/admin/cancella-nodo?id=x', {method:'POST', headers:{'Content-Type':'application/json'}})"
    (riga, args), = list(_fetch_nudi(finto))
    assert re.search(r"method\s*:\s*['\"]POST", args) and _DESTINAZIONE_ADMIN.match(args)
    assert "X-CSRF-Token" not in args
    assert list(_fetch_nudi("adminFetch('/admin/x',{method:'POST'})")) == []


# punto 5: l'IP del limite non si falsifica con X-Forwarded-For

def test_limite_ignora_x_forwarded_for_falsificato(_ambiente, monkeypatch):
    # Ipotesi documentata in utils.py e verificata in produzione il 19/12 con /admin/ip-client:
    # davanti all'app c'è UN proxy, l'edge di Railway, che SOVRASCRIVE X-Real-IP con l'IP vero.
    # Il client può scrivere quello che vuole in X-Forwarded-For: non cambia il conteggio.
    import admin_auth
    monkeypatch.delenv("IP_PROXY_FIDATI", raising=False)
    monkeypatch.delenv("IP_FONTE", raising=False)
    c = _app().test_client()
    for i in range(admin_auth.LIMITE_TENTATIVI):
        r = c.post("/admin/accesso", data={"chiave": SBAGLIATA},
                   headers={"X-Real-IP": "203.0.113.7",                       # messo dall'edge
                            "X-Forwarded-For": f"198.51.100.{i}, 10.0.0.{i}"})  # scritto dal client
        assert r.status_code == 401
    r = c.post("/admin/accesso", data={"chiave": GIUSTA},
               headers={"X-Real-IP": "203.0.113.7", "X-Forwarded-For": "1.2.3.4"})
    assert r.status_code == 429
    assert list(_ambiente.righe) == [admin_auth.chiave_tentativi("203.0.113.7")]


def test_limite_senza_x_real_ip_usa_solo_l_elemento_del_proxy(_ambiente, monkeypatch):
    # riserva (X-Real-IP assente): conta l'elemento aggiunto dal proxy fidato, contando da DESTRA;
    # quello che il client mette a sinistra non conta
    import admin_auth
    monkeypatch.delenv("IP_PROXY_FIDATI", raising=False)
    c = _app().test_client()
    for i in range(admin_auth.LIMITE_TENTATIVI):
        c.post("/admin/accesso", data={"chiave": SBAGLIATA},
               headers={"X-Forwarded-For": f"9.9.9.{i}, 203.0.113.8"})
    r = c.post("/admin/accesso", data={"chiave": GIUSTA},
               headers={"X-Forwarded-For": "8.8.8.8, 203.0.113.8"})
    assert r.status_code == 429
    assert list(_ambiente.righe) == [admin_auth.chiave_tentativi("203.0.113.8")]
