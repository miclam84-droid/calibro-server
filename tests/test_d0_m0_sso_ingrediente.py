"""D0 M0 (25/12): SSO senza email, /v1/cifra/ingrediente con credenziali, chiave di servizio a
tempo costante, errori generici, nessuna credenziale nell'indirizzo.

Fonte: D0 v2 §3 e §5 (CA10, CA11), approvata «per le PR» dal revisore il 25/12, e l'addendum
D0-v2-ADDENDUM-SEI-CORREZIONI (punto 2: nessuna credenziale in URL, test statico lato Matter).

Tutte le prove HTTP passano dall'applicazione Flask VERA (`from app import app`), con le rotte
registrate come in produzione. Le prove con il database usano un Postgres vero, locale e
usa-e-getta (fixture `pg` di test_cancella_account.py), con thread veri per la concorrenza.
Nessuna chiave vera: la chiave di servizio è un valore finto messo con monkeypatch.
"""
import datetime
import hashlib
import pathlib
import re
import threading
import types

import pytest

import cifra_utils
import db as dbmod
from app import app as APP

CHIAVE = "chiave-servizio-solo-test-d0m0"
RADICE = pathlib.Path(__file__).resolve().parent.parent


def _c():
    return APP.test_client()


def _h(valore):
    return {"Authorization": "Bearer " + valore}


@pytest.fixture
def chiave(monkeypatch):
    monkeypatch.setenv("MATTER_SERVICE_KEY", CHIAVE)
    return CHIAVE


@pytest.fixture
def sessione_utente(monkeypatch):
    """Un token di sessione di un UTENTE Matter valido (autenticato, ma non è il servizio)."""
    monkeypatch.setattr(cifra_utils, "_utente_da_token", lambda t: "7" if t == "sessione-utente-7" else None)
    return "sessione-utente-7"


class _GrafoFinto:
    def __init__(self, righe): self.righe = righe
    def execute(self, *a, **k): return self
    def fetchall(self): return self.righe


@pytest.fixture
def grafo(monkeypatch):
    monkeypatch.setattr(dbmod, "carica_grafo", lambda: _GrafoFinto(
        [("ing-x", "Ingrediente X", {"operativo": {"yield": 90, "shelf_life_giorni": 2}})]))
    # D0 M3: le rotte del perimetro stanno dietro il decoratore unico, che vuole il database.
    # Qui si prova la chiave (confronto vero, a tempo costante, nel decoratore) senza database:
    # chiave giusta = ponte aperto. Ponte vero, data e registro: test_d0_m3_ponte_rotte.py.
    from aiuto_decoratore_finto import ponte_finto
    ponte_finto(monkeypatch)


# ═══════════════════ 1. /v1/cifra/ingrediente: credenziali (CA11 in versione M0) ═══════════════════

def test_ingrediente_senza_credenziale_401(chiave, grafo):
    r = _c().get("/v1/cifra/ingrediente/ing-x")
    assert r.status_code == 401
    d = r.get_json()
    assert d["codice"] == "autenticazione_richiesta"
    assert "nome" not in d and "shelf_life_giorni" not in d          # nessun dato


def test_ingrediente_chiave_sbagliata_401(chiave, grafo):
    for v in (CHIAVE + "x", CHIAVE[:-1], "", "Bearer", CHIAVE.upper()):
        r = _c().get("/v1/cifra/ingrediente/ing-x", headers=_h(v))
        assert r.status_code == 401, v


def test_ingrediente_sessione_utente_matter_401_collega(chiave, grafo, sessione_utente):
    """D0 M3: la sessione di un utente Matter non è né il token del collegamento né la chiave:
    401 «collega Matter» (Q1), non più il 403 di M0."""
    r = _c().get("/v1/cifra/ingrediente/ing-x", headers=_h(sessione_utente))
    assert r.status_code == 401
    d = r.get_json()
    assert d["codice"] == "autenticazione_richiesta" and d["azione"] == "collega_matter" and "nome" not in d


def test_ingrediente_chiave_non_configurata_rifiuta_sempre(monkeypatch, grafo):
    monkeypatch.delenv("MATTER_SERVICE_KEY", raising=False)
    for v in ("", "qualsiasi"):
        assert _c().get("/v1/cifra/ingrediente/ing-x", headers=_h(v)).status_code == 401


def test_ingrediente_con_chiave_200_e_forma_invariata(chiave, grafo):
    r = _c().get("/v1/cifra/ingrediente/ing-x", headers=_h(CHIAVE))
    assert r.status_code == 200
    d = r.get_json()
    assert d["nome"] == "Ingrediente X" and d["shelf_life_giorni"] == 2


# ═══════════════════ 2. Nessuna credenziale nell'indirizzo (addendum, punto 2) ═══════════════════

@pytest.mark.parametrize("metodo,percorso", [
    ("get", "/v1/cifra/ingrediente/ing-x"),
    ("post", "/v1/sicurezza"),
    ("post", "/v1/sicurezza/batch"),
    ("post", "/v1/token/verify"),
])
@pytest.mark.parametrize("param", ["key", "token", "chiave", "matter_service_key", "access_token"])
def test_chiave_nell_indirizzo_non_vale_mai(chiave, grafo, metodo, percorso, param):
    # D0 M3: il filtro WSGI (filtro_credenziali) rifiuta con 400 PRIMA di Flask ogni indirizzo che
    # contiene la chiave di servizio; prima di M3 era il 401 della rotta. Mai 200.
    r = getattr(_c(), metodo)(percorso + "?" + param + "=" + CHIAVE, json={})
    assert r.status_code == 400, (percorso, param, r.status_code)
    assert r.get_json()["codice"] == "credenziale_nell_indirizzo"
    assert CHIAVE not in r.get_data(as_text=True)                   # niente eco della richiesta


def test_statico_integrazione_non_mette_credenziali_negli_indirizzi():
    """Il codice dell'integrazione Matter→Cifra non costruisce indirizzi con credenziali o email
    (via il deep_link con matter_token e matter_email) e non legge credenziali dall'indirizzo,
    salvo il ramo GET di verify che serve solo a BRUCIARE un token finito per errore in un URL."""
    testi = {p: (RADICE / p).read_text() for p in ("routes/cifra.py", "cifra_utils.py")}
    misc = (RADICE / "routes/misc.py").read_text()
    a = misc.index("def cifra_ingrediente(")
    testi["routes/misc.py:cifra_ingrediente"] = misc[a:misc.index("\n@bp.route", a)]
    url_con_credenziale = re.compile(
        r"[?&](matter_)?(token|email|key|chiave|secret|segreto|password|access_token)=", re.I)
    for nome, testo in testi.items():
        codice = "\n".join(r for r in testo.splitlines() if not r.lstrip().startswith("#"))
        codice = re.sub(r'"""(.|\n)*?"""', "", codice)              # docstring: solo testo
        assert not url_con_credenziale.search(codice), nome
        assert "deep_link" not in codice, nome
        assert "cruscotto-production" not in codice, nome
        letture = re.findall(r"request\.args\.get\(\s*[\"'](token|key|chiave|secret|s)[\"']", codice)
        if nome == "routes/cifra.py":
            assert letture == ["token"], letture                    # solo il ramo GET che brucia
            corpo_get = codice[codice.index("def token_verify("):]
            corpo_get = corpo_get[:corpo_get.index("rifiuto = rifiuto_servizio()")]
            assert 'request.args.get("token")' in corpo_get and "_brucia_sso(tok_url)" in corpo_get
        else:
            assert letture == [], (nome, letture)


# ═══════════════════ 3. Chiave di servizio: un solo aiutante, a tempo costante ═══════════════════

def test_statico_un_solo_punto_legge_la_chiave_e_mai_con_uguale():
    trovati = []
    for p in list(RADICE.glob("*.py")) + list((RADICE / "routes").glob("*.py")):
        testo = p.read_text(errors="ignore")
        if 'environ.get("MATTER_SERVICE_KEY"' in testo or "environ['MATTER_SERVICE_KEY']" in testo \
                or 'environ["MATTER_SERVICE_KEY"]' in testo:
            trovati.append(p.name)
        assert not re.search(r"(==|!=)\s*service_key\b|\bservice_key\s*(==|!=)", testo), p.name
    assert trovati == ["cifra_utils.py"], trovati
    fonte = (RADICE / "cifra_utils.py").read_text()
    corpo = fonte[fonte.index("def chiave_servizio_ok("):fonte.index("_TESTI_RIFIUTO")]
    corpo = re.sub(r'"""(.|\n)*?"""', "", corpo)                     # la docstring cita «==»
    assert "hmac.compare_digest(" in corpo and "==" not in corpo


@pytest.fixture
def spia_confronto(monkeypatch):
    chiamate = []
    vero = cifra_utils.hmac.compare_digest

    def spia(a, b):
        chiamate.append((a, b))
        return vero(a, b)
    monkeypatch.setattr(cifra_utils, "hmac", types.SimpleNamespace(compare_digest=spia))
    return chiamate


@pytest.mark.parametrize("metodo,percorso,extra", [
    ("get", "/v1/cifra/ingrediente/ing-x", {}),
    ("post", "/v1/sicurezza", {"json": {}}),
    ("post", "/v1/sicurezza/batch", {"json": {}}),
    ("post", "/v1/token/verify", {"json": {}}),
    ("get", "/v1/cifra/ricette", {"headers_extra": {"X-User-Email": "x@example.com"}}),
    ("get", "/v1/ricetta/1", {"headers_extra": {"X-User-Email": "x@example.com"}}),
])
def test_ogni_rotta_della_chiave_passa_dal_confronto_a_tempo_costante(
        chiave, grafo, spia_confronto, metodo, percorso, extra):
    h = dict(_h(CHIAVE), **extra.get("headers_extra", {}))
    getattr(_c(), metodo)(percorso, headers=h, **({"json": extra["json"]} if "json" in extra else {}))
    assert (CHIAVE.encode(), CHIAVE.encode()) in spia_confronto, percorso


# ═══════════════════ 4. SSO senza database: forma della verify (CA10) ═══════════════════

def test_verify_in_get_405_anche_con_token_nell_indirizzo(chiave):
    r = _c().get("/v1/token/verify?token=qualcosa-di-segreto", headers=_h(CHIAVE))
    assert r.status_code == 405
    assert r.headers.get("Allow") == "POST"
    assert "qualcosa-di-segreto" not in r.get_data(as_text=True)


def test_verify_senza_credenziale_401_utente_403_corpo_mancante_400(chiave, sessione_utente):
    assert _c().post("/v1/token/verify", json={"token": "t"}).status_code == 401
    assert _c().post("/v1/token/verify", json={"token": "t"}, headers=_h("sbagliata")).status_code == 401
    r = _c().post("/v1/token/verify", json={"token": "t"}, headers=_h(sessione_utente))
    assert r.status_code == 403 and r.get_json()["codice"] == "non_autorizzato"
    for corpo in (None, {}, {"token": ""}, {"token": 5}, ["t"]):
        r = _c().post("/v1/token/verify", json=corpo, headers=_h(CHIAVE))
        assert r.status_code == 400, corpo


def test_statico_errori_generici_nelle_rotte_di_cifra():
    """Nessun testo d'eccezione al client (M5 della diagnosi D0; #839 per le rotte di cifra.py)."""
    for p in ("routes/cifra.py", "cifra_utils.py"):
        codice = "\n".join(r for r in (RADICE / p).read_text().splitlines()
                           if not r.lstrip().startswith("#"))
        assert not re.search(r"\bstr\(e\)|\brepr\(e\)|\{e\}|\{e!r\}|traceback\.format_exc", codice), p
    misc = (RADICE / "routes/misc.py").read_text()
    a = misc.index("def cifra_ingrediente(")
    corpo = misc[a:misc.index("\n@bp.route", a)]
    assert "str(e)" not in corpo and "_testo_errore(e)" in corpo


# ═══════════════════ 5. SSO con Postgres vero ═══════════════════

from test_cancella_account import pg  # noqa: E402,F401  (fixture)
from test_cancella_account_corsa import TOK_A, _db, _collega  # noqa: E402


@pytest.fixture
def sso(pg, monkeypatch, chiave):
    nuova = _db(pg)
    _collega(monkeypatch, nuova)        # ogni richiesta: connessione nuova, come dal pool
    return nuova


def _genera(ricetta_id=3):
    r = _c().post("/v1/token/generate", json={"ricetta_id": ricetta_id}, headers=_h(TOK_A))
    assert r.status_code == 200, r.get_json()
    return r


def _verify(token):
    return _c().post("/v1/token/verify", json={"token": token}, headers=_h(CHIAVE))


def _righe(nuova):
    c = nuova()
    cur = c.cursor()
    cur.execute("SELECT token, email, used FROM sso_tokens")
    out = cur.fetchall()
    c.close()
    return out


def test_pg_generate_senza_email_ne_deep_link_e_token_salvato_come_sha256(sso):
    r = _genera()
    testo = r.get_data(as_text=True)
    d = r.get_json()
    assert set(d) == {"token", "expires_at"}                         # niente deep_link, niente email
    assert "@" not in testo and "a@example.com" not in testo
    assert r.headers.get("Cache-Control") == "no-store"
    tok = d["token"]
    assert len(tok) >= 43                                            # 32 byte in base64url
    righe = _righe(sso)
    assert len(righe) == 1
    assert righe[0][0] == hashlib.sha256(tok.encode()).hexdigest()   # solo l'impronta
    assert tok not in str(righe)                                     # mai in chiaro


def test_pg_verify_valida_una_volta_e_non_restituisce_l_email(sso):
    tok = _genera(ricetta_id=9).get_json()["token"]
    r = _verify(tok)
    assert r.status_code == 200
    d = r.get_json()
    assert d == {"valid": True, "ricetta_id": 9}
    assert "@" not in r.get_data(as_text=True) and "email" not in d
    again = _verify(tok).get_json()
    assert again["valid"] is False and again["codice"] == "token_non_valido"


def test_pg_due_verify_contemporanee_una_sola_valida(sso):
    tok = _genera().get_json()["token"]
    n = 8
    barriera = threading.Barrier(n)
    esiti = []

    def una():
        barriera.wait()
        esiti.append(_verify(tok).get_json()["valid"])
    fili = [threading.Thread(target=una) for _ in range(n)]
    for f in fili:
        f.start()
    for f in fili:
        f.join(20)
    assert len(esiti) == n
    assert esiti.count(True) == 1, esiti


def test_pg_token_scaduto_non_valido(sso):
    tok = _genera().get_json()["token"]
    c = sso()
    c.cursor().execute("UPDATE sso_tokens SET expires_at = %s",
                       (datetime.datetime.utcnow() - datetime.timedelta(seconds=1),))
    c.commit(); c.close()
    assert _verify(tok).get_json()["valid"] is False


def test_pg_token_nell_indirizzo_viene_bruciato(sso):
    tok = _genera().get_json()["token"]
    r = _c().get("/v1/token/verify?token=" + tok, headers=_h(CHIAVE))
    assert r.status_code == 405 and tok not in r.get_data(as_text=True)
    assert _verify(tok).get_json()["valid"] is False                 # compromesso: bruciato


def test_pg_vecchio_token_in_chiaro_non_vale_piu(sso):
    """Righe scritte prima di M0 (uuid in chiaro): non sono impronte, quindi non combaciano mai.
    Durano comunque 15 minuti: al deploy non c'è niente da migrare."""
    c = sso()
    c.cursor().execute("CREATE TABLE IF NOT EXISTS sso_tokens (token TEXT PRIMARY KEY, email TEXT NOT NULL, "
                       "ricetta_id INTEGER, expires_at TIMESTAMP NOT NULL, used BOOLEAN DEFAULT FALSE, "
                       "created_at TIMESTAMP DEFAULT NOW())")
    vecchio = "11111111-2222-4333-8444-555555555555"
    c.cursor().execute("INSERT INTO sso_tokens (token, email, expires_at) VALUES (%s, 'a@example.com', %s)",
                       (vecchio, datetime.datetime.utcnow() + datetime.timedelta(minutes=10)))
    c.commit(); c.close()
    assert _verify(vecchio).get_json()["valid"] is False
