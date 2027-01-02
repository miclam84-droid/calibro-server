"""PR sicurezza-admin (02/01/2027) — audit sicurezza §3, §7, §10; audit rischi 19/12 R6, R9, R14, R16.

1. CRON_SECRET: se impostata vale SOLO per /cron/* e SOLO nell'header X-Cron-Secret; da quel momento
   ADMIN_SECRET non apre più i cron. Senza CRON_SECRET (transizione) tutto come prima.
2. Secondo fattore admin (TOTP, RFC 6238) attivo solo con ADMIN_TOTP_SEGRETO: vettori dell'RFC,
   finestra ±1 passo, anti-riuso, limiti, QR solo al primo avvio e solo dopo la chiave, sessioni
   vecchie decadute, header da solo valido solo su ROTTE_SOLO_CHIAVE, segreto mai nei log.
3. CSP minima su tutte le risposte (le 'none' più strette restano) + Report-Only su script-src con
   raccolta limitata dei report.
4. Sessioni: token mai accettato dall'indirizzo; limite dei login sbagliati anche per email.

Niente rete né database veri: Postgres finto per le due tabelle admin.
"""
import base64
import pathlib
import re
import subprocess
import time

import pytest

RADICE = pathlib.Path(__file__).resolve().parent.parent
GIUSTA = "chiave-admin-di-prova-sicurezza-7c1e9a"
CRON = "chiave-cron-di-prova-sicurezza-0123456789abcdef"
# RFC 6238, appendice B: segreto ASCII "12345678901234567890" (SHA-1)
RFC_ASCII = b"12345678901234567890"
RFC_B32 = base64.b32encode(RFC_ASCII).decode()          # GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ
TOTP = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"                # segreto di prova (32 caratteri base32)


class _DbFinto:
    """Postgres finto per admin_accesso_tentativi e admin_totp_stato."""

    def __init__(self):
        self.tentativi = {}      # chiave -> conteggio (senza finestra: i test sono brevi)
        self.totp = {}           # impronta -> [confermato(bool), ultimo_passo]
        self.giu = False

    def connessione(self):
        import contextlib
        db = self

        @contextlib.contextmanager
        def _cm():
            if db.giu:
                raise RuntimeError("Database non configurato")
            yield _Conn(db)
        return _cm()


class _Conn:
    def __init__(self, db):
        self.db, self.ultimo = db, None

    def cursor(self):
        return self

    def execute(self, sql, params=None):
        q = " ".join(sql.split())
        if q.startswith("CREATE TABLE IF NOT EXISTS"):
            return
        if q.startswith("INSERT INTO admin_accesso_tentativi"):
            k = params[0]
            self.db.tentativi[k] = self.db.tentativi.get(k, 0) + 1
            self.ultimo = (self.db.tentativi[k], 900)
        elif q.startswith("DELETE FROM admin_accesso_tentativi"):
            pass
        elif q.startswith("SELECT confermato_il FROM admin_totp_stato"):
            r = self.db.totp.get(params[0])
            self.ultimo = ("2027-01-02",) if (r and r[0]) else ((None,) if r else None)
        elif q.startswith("INSERT INTO admin_totp_stato"):
            assert "WHERE s.ultimo_passo < EXCLUDED.ultimo_passo" in q and "RETURNING" in q
            imp, passo = params
            r = self.db.totp.get(imp)
            if r is None:
                self.db.totp[imp] = [True, passo]
                self.ultimo = (1,)
            elif r[1] < passo:
                r[0], r[1] = True, passo
                self.ultimo = (1,)
            else:
                self.ultimo = None
        else:
            raise AssertionError("SQL inatteso: " + q[:80])

    def fetchone(self):
        return self.ultimo

    def commit(self):
        pass


@pytest.fixture(autouse=True)
def db(monkeypatch):
    monkeypatch.setenv("ADMIN_SECRET", GIUSTA)
    for v in ("CRON_SECRET", "ADMIN_TOTP_SEGRETO", "DATABASE_URL"):
        monkeypatch.delenv(v, raising=False)
    import admin_auth
    import db as D
    import utils
    finto = _DbFinto()
    monkeypatch.setattr(D, "connessione", finto.connessione)
    monkeypatch.setattr(admin_auth, "_TABELLA_TENTATIVI_PRONTA", False, raising=False)
    monkeypatch.setattr(admin_auth, "_TABELLA_TOTP_PRONTA", False, raising=False)
    monkeypatch.setattr(utils, "_rate_store_login", {})
    if hasattr(utils, "_rate_store_login_email"):
        monkeypatch.setattr(utils, "_rate_store_login_email", {})
    yield finto


def _app():
    import app as A
    return A.app


def _client(ip="10.9.0.1"):
    c = _app().test_client()
    c.environ_base["REMOTE_ADDR"] = ip
    return c


class _Partita(BaseException):
    """La rotta cron ha superato il controllo ed è arrivata al database: fermata qui."""


@pytest.fixture
def cron_fermo(monkeypatch):
    import db as D

    import sys

    def _stop(*a, **k):
        # solo la rotta cron si ferma qui; altri moduli (registri degli errori) vedono un DB assente
        if sys._getframe(1).f_globals.get("__name__") == "routes.cron":
            raise _Partita()
        raise RuntimeError("Database non configurato")
    monkeypatch.setattr(D, "_get_conn", _stop)


def _codice(segreto_b32, t=None):
    import admin_auth
    k = base64.b32decode(segreto_b32)
    return admin_auth.codice_totp(k, int((time.time() if t is None else t) // 30))


# ───────────────────────── 1. CRON_SECRET ─────────────────────────

@pytest.mark.parametrize("rotta", ["/cron/ricarica-free", "/cron/diario-settimanale"])
def test_cron_con_cron_secret_passa_solo_x_cron_secret(monkeypatch, cron_fermo, rotta):
    monkeypatch.setenv("CRON_SECRET", CRON)
    c = _client()
    with pytest.raises(_Partita):
        c.get(rotta, headers={"X-Cron-Secret": CRON})
    # la chiave admin non apre più i cron
    assert c.get(rotta, headers={"X-Admin-Secret": GIUSTA}).status_code == 403
    assert c.get(rotta, headers={"X-Cron-Secret": GIUSTA}).status_code == 403
    assert c.get(rotta, headers={"X-Cron-Secret": CRON + "x"}).status_code == 403
    assert c.get(rotta).status_code == 403
    # mai dall'indirizzo
    assert c.get(rotta + "?cron=" + CRON).status_code == 403


def test_cron_con_cron_secret_la_sessione_admin_non_basta(monkeypatch, cron_fermo):
    monkeypatch.setenv("CRON_SECRET", CRON)
    c = _client()
    assert c.post("/admin/accesso", data={"chiave": GIUSTA, "prossima": "/admin/build"}).status_code == 303
    tok = c.get_cookie("matter_admin_csrf").value
    assert c.get("/cron/ricarica-free").status_code in (403, 405)
    assert c.post("/cron/ricarica-free", headers={"X-CSRF-Token": tok}).status_code in (403, 405)


def test_cron_transizione_senza_cron_secret_vale_ancora_admin_secret(cron_fermo):
    c = _client()
    with pytest.raises(_Partita):
        c.get("/cron/ricarica-free", headers={"X-Admin-Secret": GIUSTA})
    assert c.get("/cron/ricarica-free", headers={"X-Cron-Secret": CRON}).status_code == 403


@pytest.mark.parametrize("valore", ["corta-123", GIUSTA])
def test_cron_secret_corta_o_uguale_alla_chiave_admin_nega(monkeypatch, cron_fermo, valore, capsys):
    monkeypatch.setenv("CRON_SECRET", valore)
    r = _client().get("/cron/ricarica-free", headers={"X-Cron-Secret": valore})
    assert r.status_code == 403
    out = capsys.readouterr()
    assert valore not in out.out + out.err


@pytest.mark.parametrize("rotta", ["/admin/csp-report", "/admin/kpi", "/admin/ip-client"])
def test_cron_secret_non_apre_le_rotte_admin(monkeypatch, rotta):
    monkeypatch.setenv("CRON_SECRET", CRON)
    c = _client()
    for h in ({"X-Cron-Secret": CRON}, {"X-Admin-Secret": CRON}):
        r = c.get(rotta, headers={**h, "Accept": "application/json"})
        assert r.status_code in (302, 401, 403), (rotta, h, r.status_code)


def test_cron_confronto_a_tempo_costante():
    import inspect
    import admin_auth
    src = inspect.getsource(admin_auth.cron_ok)
    assert "hmac.compare_digest" in src and "==" not in src.replace("!=", "")


# ───────────────────────── 2. TOTP ─────────────────────────

@pytest.mark.parametrize("t,atteso", [(59, "287082"), (1111111109, "081804"), (1111111111, "050471"),
                                      (1234567890, "005924"), (2000000000, "279037")])
def test_vettori_rfc6238_sha1(t, atteso):
    import admin_auth
    assert admin_auth.codice_totp(RFC_ASCII, t // 30) == atteso


def test_finestra_piu_meno_un_passo(monkeypatch):
    import admin_auth
    monkeypatch.setenv("ADMIN_TOTP_SEGRETO", RFC_B32)
    t = 1234567890
    for d in (-30, 0, 30):
        assert admin_auth.verifica_totp(_codice(RFC_B32, t + d), ora=t) == (t + d) // 30
    for d in (-90, -60, 60, 90):
        assert admin_auth.verifica_totp(_codice(RFC_B32, t + d), ora=t) is None
    assert admin_auth.verifica_totp("12345", ora=t) is None
    assert admin_auth.verifica_totp("abcdef", ora=t) is None


def test_senza_variabile_totp_accesso_come_prima():
    c = _client()
    assert "name='codice'" not in c.get("/admin/accesso").get_data(as_text=True)
    r = c.post("/admin/accesso", data={"chiave": GIUSTA, "prossima": "/admin/build"})
    assert r.status_code == 303
    assert "Secondo fattore: <b>NON attivo" in c.get("/admin/accesso").get_data(as_text=True)


def test_totp_primo_avvio_qr_solo_dopo_la_chiave_poi_mai_piu(monkeypatch, db, capsys, caplog):
    monkeypatch.setenv("ADMIN_TOTP_SEGRETO", TOTP)
    c = _client()
    # pagina di accesso: chiede anche il codice, nessun QR
    p = c.get("/admin/accesso").get_data(as_text=True)
    assert "name='codice'" in p and "<svg" not in p and TOTP not in p
    # chiave sbagliata: niente QR
    r = c.post("/admin/accesso", data={"chiave": "sbagliata", "prossima": "/admin/build"})
    assert r.status_code == 401 and "<svg" not in r.get_data(as_text=True)
    # chiave giusta senza codice, primo avvio: QR, nessun cookie
    r = c.post("/admin/accesso", data={"chiave": GIUSTA, "prossima": "/admin/build"})
    corpo = r.get_data(as_text=True)
    assert r.status_code == 200 and "<svg" in corpo and "otpauth" not in corpo.split("<svg")[0]
    assert r.headers["Cache-Control"] == "no-store"
    assert "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]
    assert not any(v.startswith("matter_admin=") for v in r.headers.getlist("Set-Cookie"))
    pre = re.search(r"name='pre' value='([^']+)'", corpo).group(1)
    # conferma col primo codice (gettone firmato, niente chiave nella pagina)
    assert GIUSTA not in corpo
    r = c.post("/admin/accesso", data={"pre": pre, "codice": _codice(TOTP), "prossima": "/admin/build"})
    assert r.status_code == 303 and r.headers["Location"] == "/admin/build"
    # da qui il QR non si vede più, nemmeno con la chiave giusta
    c2 = _client("10.9.0.2")
    r = c2.post("/admin/accesso", data={"chiave": GIUSTA, "prossima": "/admin/build"})
    assert r.status_code == 401 and "<svg" not in r.get_data(as_text=True)
    assert "Serve anche il codice" in r.get_data(as_text=True)
    # il segreto non finisce mai nei log
    out = capsys.readouterr()
    testo_log = out.out + out.err + caplog.text
    assert TOTP not in testo_log and GIUSTA not in testo_log


def test_totp_codice_giusto_una_volta_sola(monkeypatch, db):
    monkeypatch.setenv("ADMIN_TOTP_SEGRETO", TOTP)
    import admin_auth
    db.totp[admin_auth.impronta_totp()] = [True, -1]     # già confermato
    cod = _codice(TOTP)
    r = _client("10.9.1.1").post("/admin/accesso", data={"chiave": GIUSTA, "codice": cod, "prossima": "/hq"})
    assert r.status_code == 303
    r = _client("10.9.1.2").post("/admin/accesso", data={"chiave": GIUSTA, "codice": cod, "prossima": "/hq"})
    assert r.status_code == 401 and "già usato" in r.get_data(as_text=True)


def test_totp_codice_sbagliato_e_chiave_sbagliata(monkeypatch, db):
    monkeypatch.setenv("ADMIN_TOTP_SEGRETO", TOTP)
    import admin_auth
    db.totp[admin_auth.impronta_totp()] = [True, -1]
    cod = _codice(TOTP)
    sbagliato = "%06d" % ((int(cod) + 500000) % 1000000)
    r = _client("10.9.2.1").post("/admin/accesso", data={"chiave": GIUSTA, "codice": sbagliato})
    assert r.status_code == 401 and not r.headers.getlist("Set-Cookie")
    r = _client("10.9.2.2").post("/admin/accesso", data={"chiave": "sbagliata", "codice": cod})
    assert r.status_code == 401 and not r.headers.getlist("Set-Cookie")


def test_totp_limite_globale_dei_codici_anche_cambiando_ip(monkeypatch, db, capsys):
    monkeypatch.setenv("ADMIN_TOTP_SEGRETO", TOTP)
    import admin_auth
    db.totp[admin_auth.impronta_totp()] = [True, -1]
    cod = _codice(TOTP)
    sbagliato = "%06d" % ((int(cod) + 500000) % 1000000)
    for i in range(admin_auth.LIMITE_CODICI_SBAGLIATI):
        r = _client(f"10.8.0.{i + 1}").post("/admin/accesso", data={"chiave": GIUSTA, "codice": sbagliato})
        assert r.status_code == 401, i
    # l'undicesimo, da un IP nuovo e anche col codice giusto: bloccato
    r = _client("10.8.1.1").post("/admin/accesso", data={"chiave": GIUSTA, "codice": cod})
    assert r.status_code == 429 and "Retry-After" in r.headers
    assert "troppi codici TOTP" in capsys.readouterr().out


def test_totp_limite_per_ip_conta_anche_i_codici(monkeypatch, db):
    monkeypatch.setenv("ADMIN_TOTP_SEGRETO", TOTP)
    import admin_auth
    db.totp[admin_auth.impronta_totp()] = [True, -1]
    c = _client("10.7.0.1")
    for _ in range(admin_auth.LIMITE_TENTATIVI):
        c.post("/admin/accesso", data={"chiave": GIUSTA, "codice": "000000"})
    assert c.post("/admin/accesso", data={"chiave": GIUSTA, "codice": _codice(TOTP)}).status_code == 429


def test_totp_database_giu_nega_mai_la_sola_chiave(monkeypatch, db):
    monkeypatch.setenv("ADMIN_TOTP_SEGRETO", TOTP)
    db.giu = True
    r = _client().post("/admin/accesso", data={"chiave": GIUSTA, "codice": _codice(TOTP)})
    assert r.status_code == 503 and not r.headers.getlist("Set-Cookie")


def test_totp_segreto_non_valido_nega_tutto(monkeypatch, db):
    monkeypatch.setenv("ADMIN_TOTP_SEGRETO", "corto1")
    r = _client().post("/admin/accesso", data={"chiave": GIUSTA})
    assert r.status_code == 503 and not r.headers.getlist("Set-Cookie")
    r = _client().get("/admin/csp-report", headers={"X-Admin-Secret": GIUSTA})
    assert r.status_code == 403


def test_totp_sessione_aperta_con_la_sola_chiave_decade_all_attivazione(monkeypatch, db):
    c = _client()
    assert c.post("/admin/accesso", data={"chiave": GIUSTA, "prossima": "/hq"}).status_code == 303
    assert c.get("/admin/csp-report").status_code == 200
    monkeypatch.setenv("ADMIN_TOTP_SEGRETO", TOTP)
    r = c.get("/admin/csp-report", headers={"Accept": "application/json"})
    assert r.status_code == 403


def test_totp_cookie_fabbricato_con_la_sola_chiave_non_vale(monkeypatch, db):
    """Chi conosce solo ADMIN_SECRET non può firmarsi un cookie «mfa»: la firma dipende dal TOTP."""
    import hashlib
    import hmac
    from itsdangerous import URLSafeTimedSerializer
    monkeypatch.setenv("ADMIN_TOTP_SEGRETO", TOTP)
    k = hmac.new(GIUSTA.encode(), b"matter-admin-sessione-v1", hashlib.sha256).digest()
    falso = URLSafeTimedSerializer(k, salt="matter-admin-sessione").dumps({"v": 1, "csrf": "t", "mfa": 1})
    c = _client()
    c.set_cookie("matter_admin", falso)
    assert c.get("/admin/csp-report", headers={"Accept": "application/json"}).status_code == 403


def test_totp_sessione_con_codice_apre_l_admin(monkeypatch, db):
    monkeypatch.setenv("ADMIN_TOTP_SEGRETO", TOTP)
    import admin_auth
    db.totp[admin_auth.impronta_totp()] = [True, -1]
    c = _client()
    assert c.post("/admin/accesso", data={"chiave": GIUSTA, "codice": _codice(TOTP), "prossima": "/hq"}).status_code == 303
    assert c.get("/admin/csp-report").status_code == 200
    assert "Secondo fattore: <b>attivo</b>" in c.get("/admin/accesso").get_data(as_text=True)


def test_totp_header_da_solo_vale_solo_sulle_rotte_da_script(monkeypatch, db):
    monkeypatch.setenv("ADMIN_TOTP_SEGRETO", TOTP)
    import admin_auth
    assert admin_auth.ROTTE_SOLO_CHIAVE == frozenset({
        "/admin/ip-client", "/admin/verifica-selezione/esegui",
        "/admin/collaudo-esteso/esegui", "/admin/banco-prova/esegui"})
    c = _client()
    r = c.get("/admin/csp-report", headers={"X-Admin-Secret": GIUSTA})
    assert r.status_code == 403 and r.get_json()["errore"] == "serve_secondo_fattore"
    assert "Content-Security-Policy" in r.headers
    r = c.post("/admin/backup-grafo", headers={"X-Admin-Secret": GIUSTA}, json={})
    assert r.status_code in (401, 403)
    assert c.get("/admin/ip-client", headers={"X-Admin-Secret": GIUSTA}).status_code == 200
    # senza TOTP l'header vale ovunque, come prima
    monkeypatch.delenv("ADMIN_TOTP_SEGRETO")
    assert c.get("/admin/csp-report", headers={"X-Admin-Secret": GIUSTA}).status_code == 200


def test_totp_cron_in_transizione_non_si_fermano(monkeypatch, db, cron_fermo):
    monkeypatch.setenv("ADMIN_TOTP_SEGRETO", TOTP)
    with pytest.raises(_Partita):
        _client().get("/cron/ricarica-free", headers={"X-Admin-Secret": GIUSTA})


def test_totp_uri_per_authenticator(monkeypatch):
    import admin_auth
    monkeypatch.setenv("ADMIN_TOTP_SEGRETO", "jbsw y3dp ehpk 3pxp jbsw y3dp ehpk 3pxp")
    u = admin_auth.uri_totp()
    assert u.startswith("otpauth://totp/Matter%20admin%3Aadmin?") and "secret=" + TOTP in u
    assert "digits=6" in u and "period=30" in u and "issuer=Matter" in u


# ───────────────────────── 3. CSP ─────────────────────────

def _direttive(v):
    return {p.split()[0]: p.split(None, 1)[1] for p in v.split(";") if p.strip()}


@pytest.mark.parametrize("url", ["/admin/accesso", "/health", "/manifest.json", "/csp-report-non-esiste"])
def test_csp_minima_su_tutte_le_risposte(url):
    r = _client().get(url)
    d = _direttive(r.headers["Content-Security-Policy"])
    assert d["object-src"] == "'none'" and d["base-uri"] == "'self'"
    assert d["form-action"] == "'self'"
    assert d["frame-ancestors"] in ("'self'", "'none'")
    assert "script-src" not in d and "img-src" not in d and "default-src" not in d


def test_csp_tiene_le_none_piu_strette():
    import sicurezza_csp
    v = sicurezza_csp.unisci_csp("frame-ancestors 'none'")
    d = _direttive(v)
    assert d["frame-ancestors"] == "'none'" and d["object-src"] == "'none'" and d["form-action"] == "'self'"
    assert v.count("frame-ancestors") == 1


def test_csp_report_only_solo_html():
    c = _client()
    r = c.get("/admin/accesso")
    assert r.headers["Content-Security-Policy-Report-Only"] == "script-src 'self'; report-uri /csp-report"
    r = c.get("/admin/csp-report", headers={"X-Admin-Secret": GIUSTA})
    assert r.mimetype == "application/json" and "Content-Security-Policy-Report-Only" not in r.headers


def test_csp_report_raccolti_con_limite(monkeypatch):
    import routes.csp_report as R
    monkeypatch.setattr(R, "_conteggi", {})
    monkeypatch.setattr(R, "_per_ip", {})
    monkeypatch.setattr(R, "_stato", {"totale": 0, "scartati_limite": 0, "altro": 0, "dal": time.time()})
    c = _client("10.6.0.1")
    rep = {"csp-report": {"document-uri": "https://x.app/nuovo?token=SEGRETO&q=1",
                          "effective-directive": "script-src-elem", "blocked-uri": "inline",
                          "source-file": "https://x.app/nuovo", "line-number": 12,
                          "script-sample": "var token='SEGRETO'"}}
    r = c.post("/csp-report", json=rep, headers={"Content-Type": "application/csp-report"})
    assert r.status_code == 204 and r.get_data() == b""
    api = [{"type": "csp-violation", "body": {"effectiveDirective": "script-src-attr",
            "blockedURL": "inline", "documentURL": "https://x.app/account"}}]
    assert c.post("/csp-report", json=api).status_code == 204
    j = c.get("/admin/csp-report", headers={"X-Admin-Secret": GIUSTA}).get_json()
    assert j["totale_report"] == 2 and j["per_pagina"] == {"/nuovo": 1, "/account": 1}
    assert "SEGRETO" not in str(j)            # niente query né frammenti di codice
    # corpo troppo grande: scartato
    assert c.post("/csp-report", data=b"x" * (R.MAX_CORPO + 10),
                  headers={"Content-Type": "application/csp-report"}).status_code == 204
    # limite per IP
    for _ in range(R.LIMITE_PER_IP):
        c.post("/csp-report", json=rep)
    j = c.get("/admin/csp-report", headers={"X-Admin-Secret": GIUSTA}).get_json()
    assert j["scartati_per_limite"] >= 2 and j["totale_report"] <= R.LIMITE_PER_IP
    # tetto delle voci diverse
    monkeypatch.setattr(R, "MAX_VOCI", 1)
    c2 = _client("10.6.0.2")
    c2.post("/csp-report", json={"csp-report": {"document-uri": "https://x.app/altra",
                                                "effective-directive": "script-src-elem"}})
    assert c2.get("/admin/csp-report", headers={"X-Admin-Secret": GIUSTA}).get_json()["oltre_il_tetto_voci"] >= 1


def test_csp_riepilogo_solo_admin():
    assert _client().get("/admin/csp-report", headers={"Accept": "application/json"}).status_code == 403


# ───────────────────────── 4. Sessioni ─────────────────────────

def _file_git(*percorsi):
    out = subprocess.run(["git", "ls-files", *percorsi], cwd=RADICE,
                         capture_output=True, text=True, check=True).stdout.split()
    return [RADICE / p for p in out]


def test_nessuna_rotta_legge_il_token_dall_indirizzo():
    colpevoli = []
    legge = re.compile(r"""args\.get\(\s*['"]token['"]|args\[\s*['"]token['"]|values\.get\(\s*['"]token['"]""")
    for f in _file_git("*.py"):
        rel = str(f.relative_to(RADICE))
        if rel.startswith("tests/"):
            continue
        for i, riga in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if legge.search(riga):
                colpevoli.append(f"{rel}:{i}")
    # unica eccezione: /v1/token/verify legge ?token= solo per BRUCIARE il gettone SSO finito in un URL
    assert colpevoli == ["routes/cifra.py:%d" % next(
        i for i, r in enumerate((RADICE / "routes/cifra.py").read_text(encoding="utf-8").splitlines(), 1)
        if legge.search(r))]


def test_nessun_js_mette_il_token_nell_indirizzo():
    colpevoli = []
    for f in _file_git("static/*.js", "templates/*.html"):
        for i, riga in enumerate(f.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
            if re.search(r"[?&]token=\$\{|[?&]token='\s*\+|[?&]token=\"\s*\+", riga):
                colpevoli.append(f"{f.relative_to(RADICE)}:{i}")
    assert colpevoli == []


@pytest.mark.parametrize("metodo,url", [("POST", "/v1/conversazioni/salva"), ("GET", "/lezione/bar/0")])
def test_token_nell_indirizzo_ignorato(monkeypatch, metodo, url):
    visti = []
    import routes.conversazioni as RC
    import routes.lezione as RL

    def registra(tok):
        visti.append(tok)
        return None
    monkeypatch.setattr(RC, "_utente_da_token", registra)
    monkeypatch.setattr(RL, "_utente_da_token", registra, raising=False)
    monkeypatch.setattr(RL, "DATABASE_URL", "postgres://finto", raising=False)
    c = _client()
    c.open(url + "?token=tok-nell-indirizzo", method=metodo, json={} if metodo == "POST" else None)
    assert "tok-nell-indirizzo" not in visti


class _CurLogin:
    def __init__(self, riga):
        self.riga = riga

    def execute(self, *a):
        pass

    def fetchone(self):
        return self.riga

    def close(self):
        pass


class _ConnLogin:
    def __init__(self, riga):
        self.riga = riga

    def cursor(self):
        return _CurLogin(self.riga)

    def commit(self):
        pass


@pytest.fixture
def login(monkeypatch):
    import routes.auth_routes as RA
    from werkzeug.security import generate_password_hash
    utenti = {"vero@esempio.it": (7, generate_password_hash("giusta-123"), "free")}
    stato = {"email": None}
    monkeypatch.setattr(RA, "DATABASE_URL", "postgres://finto")
    monkeypatch.setattr(RA, "_get_conn", lambda: _ConnLogin(utenti.get(stato["email"])))
    monkeypatch.setattr(RA, "_release_conn", lambda c: None)

    def entra(email, password, ip):
        stato["email"] = email
        return _client(ip).post("/v1/auth/login", json={"email": email, "password": password})
    return entra


def test_login_limite_per_email_anche_cambiando_ip(login):
    import utils
    for i in range(utils._LIMITE_LOGIN_EMAIL):
        assert login("vero@esempio.it", "sbagliata", f"10.5.0.{i + 1}").status_code == 401
    r = login("vero@esempio.it", "giusta-123", "10.5.1.1")      # IP nuovo, password giusta: bloccato
    assert r.status_code == 429
    assert r.get_json()["errore"] == "Troppi tentativi di accesso. Riprova tra qualche minuto."
    assert "token" not in r.get_json()
    # un'altra email non è toccata
    assert login("altra@esempio.it", "x", "10.5.1.2").status_code == 401


def test_login_limite_per_email_messaggio_neutro_anche_se_l_email_non_esiste(login):
    import utils
    for i in range(utils._LIMITE_LOGIN_EMAIL):
        login("nessuno@esempio.it", "x", f"10.4.0.{i + 1}")
    a = login("nessuno@esempio.it", "x", "10.4.1.1")
    for i in range(utils._LIMITE_LOGIN_EMAIL):
        login("vero@esempio.it", "x", f"10.4.2.{i + 1}")
    b = login("vero@esempio.it", "x", "10.4.1.2")
    assert a.status_code == b.status_code == 429 and a.get_json() == b.get_json()


def test_login_riuscito_azzera_il_conto(login):
    import utils
    for i in range(utils._LIMITE_LOGIN_EMAIL - 1):
        login("vero@esempio.it", "sbagliata", f"10.3.0.{i + 1}")
    assert login("vero@esempio.it", "giusta-123", "10.3.1.1").status_code == 200
    for i in range(utils._LIMITE_LOGIN_EMAIL - 1):
        assert login("vero@esempio.it", "sbagliata", f"10.3.2.{i + 1}").status_code == 401


def test_login_email_memoria_con_tetto(monkeypatch):
    import utils
    monkeypatch.setattr(utils, "_MAX_CHIAVI_LOGIN_EMAIL", 50)
    for i in range(200):
        utils.login_email_fallito(f"u{i}@esempio.it")
    assert len(utils._rate_store_login_email) <= 50
    assert all(len(k) == 64 and "@" not in k for k in utils._rate_store_login_email)
