"""Ponte «chiave di servizio + X-User-Email» chiuso (contenimento urgente, 25/12).

Fonte del rischio: risposta di Cifra del 25/12, sezione (b): Cifra non verifica le email dei
suoi utenti (registrazione senza link di conferma) e manda a Matter X-User-Email = email del
titolare del conto, con la chiave di servizio. Chiunque poteva registrarsi su Cifra con l'email
di un utente Matter e leggerne esperimenti e profili tramite _auth_cifra.

Regola fissata qui: X-User-Email vale SOLO per le email in MATTER_CIFRA_EMAIL_CONSENTITE
(virgole, trim, minuscole). Variabile assente o vuota = nessuna email (fail-closed): 403
«collegamento_non_autorizzato», forma del contratto matter-cifra/v0, stessa risposta per email
con o senza account (il database non viene neppure interrogato), nessuna email in risposta o log.

App Flask VERA (app.py, con il suo gestore globale degli errori); database finto (monkeypatch)
che registra le query. Nessuna chiave vera, solo indirizzi example.com.

D0 M3: le tre rotte stanno dietro il decoratore unico richiede_collegamento; la via vecchia vale
solo col PONTE aperto (ponte_cifra, qui MATTER_PONTE_CIFRA_FINO_AL = PONTE_DATA_MASSIMA e data
simulata prima della chiusura). Le regole della #850 restano identiche dentro il ponte e si
provano qui sul codice VERO del decoratore; il database finto risponde anche alle query del
decoratore (contatori dei limiti, registro accessi). «Database mai toccato» diventa: la tabella
utenti e gli esperimenti non vengono mai letti (il registro accessi sì: è il registro del ponte).
La sessione di un utente Matter non vale più su queste rotte (D0 v2 §2.5: solo token o ponte).
Ponte chiuso, account già collegato e registro: tests/test_d0_m3_ponte_rotte.py (Postgres vero).
"""
import datetime
import os
import re

import pytest

import cifra_utils
import collegamento as C
import config
import db as dbmod
import ponte_cifra
import routes.cifra as cifra

CHIAVE = "chiave-servizio-solo-test"
VAR = "MATTER_CIFRA_EMAIL_CONSENTITE"
TITOLARE = "titolare@example.com"      # account Matter esistente (id 42), in elenco nei test
ALTRO = "altro@example.com"            # account Matter esistente (id 7), MAI in elenco
NESSUNO = "nessuno@example.com"        # nessun account Matter
UTENTI = {TITOLARE: 42, ALTRO: 7}
ROTTE_AUTH_CIFRA = ("/v1/cifra/ricette", "/v1/ricetta/5", "/v1/ricetta/5/sicurezza")
RIGA_RICETTA = (5, "Crema", "pasticceria", ["latte"], [], 6.5, 20, None, None, 4, None,
                None, None, "2026-12-25")
RIGA_SICUREZZA = (5, "Crema", "pasticceria", 6.5, 20, None, 4, None, ["latte"], [])


class _Cur:
    def __init__(self, log):
        self.log, self.sql, self.par = log, "", ()

    def execute(self, sql, par=()):
        self.sql, self.par = sql, par
        if not _del_decoratore(sql):
            self.log.append((sql, par))

    def fetchone(self):
        if "collegamento_limiti" in self.sql:            # contatori del decoratore
            return (1,) if "RETURNING" in self.sql else None
        if "INSERT INTO collegamento_accessi" in self.sql:
            return (1,)                                  # id della riga del registro
        if "FROM collegamento WHERE user_id" in self.sql:
            return None                                  # nessun collegamento attivo
        if "FROM utenti" in self.sql:
            uid = UTENTI.get(self.par[0])
            return (uid,) if uid else None
        if "ingredienti, fenomeni" in self.sql and "costo_mercato_eur" in self.sql:
            return RIGA_RICETTA
        return RIGA_SICUREZZA

    def fetchall(self):
        return [(5, "Crema", "pasticceria", "2026-12-25")]

    def close(self):
        pass


def _del_decoratore(sql):
    """Query del decoratore (limiti, registro, savepoint): non contano come «database toccato»."""
    return ("collegamento_limiti" in sql or "collegamento_accessi" in sql or sql.startswith("SAVEPOINT")
            or sql.startswith("RELEASE") or sql.startswith("ROLLBACK TO"))


class _Conn:
    def __init__(self, log):
        self.log = log

    def cursor(self):
        return _Cur(self.log)

    def commit(self):
        pass

    def rollback(self):
        pass


@pytest.fixture(scope="module")
def app_vera():
    os.environ.setdefault("ADMIN_SECRET", "chiave-prova-ponte-email-chiuso-77")
    import app as modulo_app
    return modulo_app.app


@pytest.fixture
def client(app_vera, monkeypatch):
    query = []
    monkeypatch.setenv("MATTER_SERVICE_KEY", CHIAVE)
    monkeypatch.delenv(VAR, raising=False)
    for mod in (cifra_utils, cifra, dbmod):
        monkeypatch.setattr(mod, "DATABASE_URL", "postgres://finto", raising=False)
        monkeypatch.setattr(mod, "_get_conn", lambda: _Conn(query))
        monkeypatch.setattr(mod, "_release_conn", lambda *a, **k: None)
    monkeypatch.setattr(config, "DATABASE_URL", "postgres://finto")
    # ponte aperto: data massima del codice, orologio simulato al giorno prima della chiusura
    monkeypatch.setenv(ponte_cifra.VARIABILE, ponte_cifra.PONTE_DATA_MASSIMA.isoformat())
    monkeypatch.setattr(ponte_cifra, "adesso", lambda: datetime.datetime.combine(
        ponte_cifra.PONTE_DATA_MASSIMA, datetime.time(12), datetime.timezone.utc))
    c = app_vera.test_client()
    c.query = query
    return c


def _get(client, path, email, **h):
    headers = {"Authorization": "Bearer " + CHIAVE}
    if email is not None:
        headers["X-User-Email"] = email
    headers.update(h)
    return client.get(path, headers=headers)


def _senza_rif(r):
    return re.sub(rb'"rif":\s*"[0-9A-F]{8}"', b'"rif":"X"', r.data)


def _query_utenti(client):
    return [q for q in client.query if "FROM utenti" in q[0]]


def _rifiuto_403(r, lang="it"):
    assert r.status_code == 403
    d = r.get_json()
    assert d["codice"] == "collegamento_non_autorizzato"
    assert d["errore"] == cifra_utils._MSG_COLLEGAMENTO_NON_AUTORIZZATO[lang]
    assert d["contratto"] == "matter-cifra/v0"
    assert r.headers["X-Matter-Contratto"] == "matter-cifra/v0"
    assert re.fullmatch(r"[0-9A-F]{8}", d["rif"])
    assert set(d) == {"errore", "codice", "rif", "contratto"}


def test_le_rotte_che_usano_auth_cifra_sono_queste_tre(app_vera):
    """Inventario (D0 M3): nessuna rotta chiama più _auth_cifra; le tre rotte con X-User-Email
    sono quelle con il decoratore e l'ambito ricette:leggi, e il path arriva davvero alla
    funzione di routes/cifra.py (non a una rotta omonima di api.py)."""
    import inspect
    viste = vars(app_vera).get("view_functions", {})
    chiamanti = {n for n, f in viste.items() if "_auth_cifra()" in inspect.getsource(f)}
    assert chiamanti == set()
    ricette = {n for n, f in viste.items()
               if getattr(f, "_richiede_collegamento", (None, None))[1] == "ricette:leggi"}
    assert ricette == {"cifra.ricette_per_cifra", "cifra.ricetta_per_cifra", "cifra.ricetta_sicurezza"}
    a = app_vera.url_map.bind("localhost")
    assert [a.match(p)[0] for p in ROTTE_AUTH_CIFRA] == [
        "cifra.ricette_per_cifra", "cifra.ricetta_per_cifra", "cifra.ricetta_sicurezza"]


@pytest.mark.parametrize("valore", [None, "", "   ", " , ,, "])
@pytest.mark.parametrize("path", ROTTE_AUTH_CIFRA)
def test_variabile_assente_o_vuota_403_su_ogni_rotta(client, monkeypatch, path, valore):
    if valore is not None:
        monkeypatch.setenv(VAR, valore)
    for email in (TITOLARE, ALTRO, NESSUNO):
        r = _get(client, path, email)
        _rifiuto_403(r)
        assert email.encode() not in r.data
    assert _query_utenti(client) == [] and client.query == []   # database mai toccato


@pytest.mark.parametrize("path", ROTTE_AUTH_CIFRA)
def test_email_in_elenco_come_oggi(client, monkeypatch, path):
    monkeypatch.setenv(VAR, TITOLARE)
    r = _get(client, path, TITOLARE)
    assert r.status_code == 200
    d = r.get_json()
    if path == "/v1/cifra/ricette":
        assert d == [{"id": 5, "nome": "Crema", "disciplina": "pasticceria", "ts": "2026-12-25"}]
    else:
        assert d["id"] == 5 and d["nome"] == "Crema"
    assert TITOLARE.encode() not in r.data
    # la query sugli esperimenti usa l'id dell'utente risolto (42), come prima
    assert any(p == ("42",) or (len(p) == 2 and p[1] == "42") for _, p in client.query)


@pytest.mark.parametrize("path", ROTTE_AUTH_CIFRA)
def test_email_fuori_elenco_esistente_e_inesistente_risposta_identica(client, monkeypatch, path):
    monkeypatch.setenv(VAR, TITOLARE)
    r1 = _get(client, path, ALTRO)
    r2 = _get(client, path, NESSUNO)
    _rifiuto_403(r1)
    _rifiuto_403(r2)
    assert _senza_rif(r1) == _senza_rif(r2)                     # byte per byte, a parte rif
    assert r1.status_code == r2.status_code
    assert sorted(r1.headers.items()) == sorted(r2.headers.items())
    assert _query_utenti(client) == []                          # nessuna differenza di percorso
    assert ALTRO.encode() not in r1.data and NESSUNO.encode() not in r2.data


@pytest.mark.parametrize("path", ROTTE_AUTH_CIFRA)
def test_maiuscole_e_spazi_normalizzati(client, monkeypatch, path):
    monkeypatch.setenv(VAR, "  Titolare@EXAMPLE.com  ")
    r = _get(client, path, "   TITOLARE@Example.COM ")
    assert r.status_code == 200
    assert _query_utenti(client)[0][1] == (TITOLARE,)


def test_elenco_con_spazi_e_virgole_vuote(client, monkeypatch):
    monkeypatch.setenv(VAR, " , ,titolare@example.com,,  secondo@example.com , ,")
    assert cifra_utils._email_cifra_consentite() == {TITOLARE, "secondo@example.com"}
    assert _get(client, "/v1/cifra/ricette", TITOLARE).status_code == 200
    # in elenco ma senza account Matter: 401 come oggi (decide il database, come prima)
    r = _get(client, "/v1/cifra/ricette", "secondo@example.com")
    assert r.status_code == 401 and b"secondo@example.com" not in r.data
    # fuori elenco: 403; la voce vuota dell'elenco non fa passare niente
    _rifiuto_403(_get(client, "/v1/cifra/ricette", ALTRO))
    # chiave di servizio senza X-User-Email (o vuota): 401 come oggi, non 403
    assert _get(client, "/v1/cifra/ricette", None).status_code == 401
    assert _get(client, "/v1/cifra/ricette", "   ").status_code == 401


@pytest.mark.parametrize("lang", ["it", "en", "es"])
def test_messaggio_nelle_tre_lingue(client, lang):
    _rifiuto_403(_get(client, "/v1/ricetta/5/sicurezza?lang=" + lang, NESSUNO), lang)
    _rifiuto_403(_get(client, "/v1/cifra/ricette", NESSUNO, **{"Accept-Language": lang}), lang)


def test_nessuna_email_nei_log(client, monkeypatch, caplog):
    import hashlib
    monkeypatch.setenv(VAR, TITOLARE)
    with caplog.at_level("DEBUG"):
        r = _get(client, "/v1/ricetta/5", "  Altro@Example.com ")
    _rifiuto_403(r)
    testo = caplog.text.lower()
    assert "example.com" not in testo and "altro@" not in testo
    assert "esito=collegamento_non_autorizzato" in testo
    assert "rif=" + r.get_json()["rif"].lower() in testo
    assert "email_h=" + hashlib.sha256(ALTRO.encode()).hexdigest()[:8] in testo


def test_token_utente_matter_non_vale_piu(client, monkeypatch):
    """D0 M3: la sessione dell'utente Matter non apre più le rotte di Cifra (solo il token del
    collegamento o, durante il ponte, la chiave di servizio): 401 «collega Matter»."""
    monkeypatch.setattr(cifra_utils, "_utente_da_token", lambda t: "42" if t == "sessione-utente" else None)
    r = client.get("/v1/cifra/ricette", headers={"Authorization": "Bearer sessione-utente"})
    assert r.status_code == 401 and r.get_json()["azione"] == "collega_matter"
    assert [q for q in client.query if "esperimenti" in q[0]] == []


def test_chiave_sbagliata_resta_401(client):
    r = client.get("/v1/cifra/ricette", headers={"Authorization": "Bearer sbagliata",
                                                 "X-User-Email": TITOLARE})
    assert r.status_code == 401


def test_rotte_di_sicurezza_senza_dati_utente_invariate(client):
    """/v1/sicurezza e /batch non usano _auth_cifra: con la variabile assente funzionano."""
    h = {"Authorization": "Bearer " + CHIAVE, "X-User-Email": NESSUNO}
    r = client.post("/v1/sicurezza", json={"nome": "Crema", "ph": 6.5}, headers=h)
    assert r.status_code == 200 and r.get_json()["valutabile"] is False
    r = client.post("/v1/sicurezza/batch", json={"nomi": ["Panna fresca"]}, headers=h)
    assert r.status_code == 200 and r.get_json()["totale"] == 1
