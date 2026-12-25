"""D0 M3 (25/12): le 6 rotte del perimetro sul decoratore unico, con il PONTE della via vecchia.

Fonte: D0 v2 §2.4, §2.11, §3, §4 (Q1), §5 (CA1, CA3, CA5, CA6, CA7, CA11), approvata «per le PR»
dal revisore il 25/12; addendum D0-v2-ADDENDUM-SEI-CORREZIONI.

Applicazione VERA (`from app import app`) con le rotte VERE (niente viste finte: le risposte sono
quelle di routes/cifra.py e routes/misc.py), Postgres VERO locale e usa-e-getta (fixture di
test_d0_m1_collegamento.py, schema dal comando `flask migra-collegamento`). Data del ponte
simulata su ponte_cifra.adesso. Nessuna chiave vera: valori finti con monkeypatch.
"""
import datetime

import pytest

import cifra_utils
import collegamento as C
import ponte_cifra
import routes.cifra as cifra
from app import app as APP

from test_cancella_account import pg  # noqa: F401  (fixture)
from test_d0_m1_collegamento import base, amb, _sql, _nuovo_collegamento, _accessi  # noqa: F401

CHIAVE = "chiave-servizio-solo-test-d0m3-ponte"
PRECEDENTE = "chiave-servizio-precedente-solo-test-d0m3"
UTC = datetime.timezone.utc
ESPERIMENTI = """CREATE TABLE IF NOT EXISTS esperimenti (
    id SERIAL PRIMARY KEY, user_id TEXT, nome TEXT, disciplina TEXT, ingredienti JSONB, fenomeni JSONB,
    ph REAL, brix REAL, abv REAL, ey_perc REAL, temperatura REAL, idratazione REAL,
    costo_mercato_eur REAL, area_mercato TEXT, ts TIMESTAMPTZ DEFAULT now())"""


class _Grafo:
    def execute(self, *a, **k):
        return self

    def fetchall(self):
        return [("ing-x", "Ingrediente X", {"operativo": {"yield": 90}})]


@pytest.fixture
def rotte(amb, monkeypatch):
    """Le rotte vere sul database di prova: esperimenti 1 e 2 dell'account 1, 3 dell'account 2."""
    for nome in ("_get_conn", "_release_conn"):
        monkeypatch.setattr(cifra, nome, getattr(__import__("db"), nome))
    monkeypatch.setattr(cifra, "DATABASE_URL", "postgres://test-locale")
    monkeypatch.setattr(__import__("db"), "carica_grafo", lambda: _Grafo())
    _sql(amb, ESPERIMENTI)
    _sql(amb, "TRUNCATE esperimenti RESTART IDENTITY")
    _sql(amb, "INSERT INTO esperimenti (user_id, nome, disciplina, ph, temperatura) VALUES "
              "('1', 'Crema uno', 'pasticceria', 6.5, 4), ('1', 'Salsa uno', 'cucina', 4.0, 4), "
              "('2', 'Pane due', 'bakery', 5.5, 20)")
    monkeypatch.setenv("MATTER_SERVICE_KEY", CHIAVE)
    monkeypatch.delenv("MATTER_SERVICE_KEY_PRECEDENTE", raising=False)
    monkeypatch.delenv("MATTER_SERVICE_KEY_PRECEDENTE_FINO_AL", raising=False)
    monkeypatch.delenv(ponte_cifra.VARIABILE, raising=False)
    monkeypatch.delenv("MATTER_CIFRA_EMAIL_CONSENTITE", raising=False)
    return amb


_IP = [0]


def _h(cred=None, email=None, **extra):
    _IP[0] += 1                      # un IP per chiamata: il limite dei 401 per IP non interferisce
    h = {"X-Real-IP": "10.33.%d.%d" % (_IP[0] // 250, _IP[0] % 250 + 1)}
    if cred:
        h["Authorization"] = "Bearer " + cred
    if email:
        h["X-User-Email"] = email
    h.update(extra)
    return h


def _get(percorso, cred=None, email=None, **extra):
    return APP.test_client().get(percorso, headers=_h(cred, email, **extra))


def _post(percorso, corpo, cred=None, email=None):
    return APP.test_client().post(percorso, json=corpo, headers=_h(cred, email))


def _orologio(monkeypatch, giorno, ora=12, minuto=0, secondo=0):
    monkeypatch.setattr(ponte_cifra, "adesso", lambda: datetime.datetime.combine(
        giorno, datetime.time(ora, minuto, secondo), UTC))


def _ponte(monkeypatch, fino_al=ponte_cifra.PONTE_DATA_MASSIMA, oggi=None):
    monkeypatch.setenv(ponte_cifra.VARIABILE, fino_al.isoformat() if hasattr(fino_al, "isoformat") else fino_al)
    _orologio(monkeypatch, oggi or datetime.date(2026, 12, 26))


def _collega_matter(r):
    d = r.get_json()
    return d.get("azione") == "collega_matter" and d.get("valutabile") is False


# ═══════════════════ 1. token valido, per ambito, sulle rotte vere ═══════════════════

def test_token_ricette_legge_solo_le_sue_ricette_e_404_per_le_altrui(rotte):
    _cid, tok = _nuovo_collegamento(rotte, user_id=1, ambiti=("ricette:leggi",))
    r = _get("/v1/cifra/ricette", tok)
    assert r.status_code == 200
    assert sorted(x["nome"] for x in r.get_json()) == ["Crema uno", "Salsa uno"]    # solo le proprie
    assert _get("/v1/ricetta/1", tok).get_json()["nome"] == "Crema uno"
    assert _get("/v1/ricetta/1/sicurezza", tok).get_json()["valutabile"] is False
    for p in ("/v1/ricetta/3", "/v1/ricetta/3/sicurezza", "/v1/ricetta/999"):       # di un altro: 404
        assert _get(p, tok).status_code == 404, p
    assert "Deprecation" not in _get("/v1/cifra/ricette", tok).headers                # col token: niente ponte


def test_token_sicurezza_legge_le_tre_rotte_di_sicurezza(rotte):
    _cid, tok = _nuovo_collegamento(rotte, ambiti=("sicurezza:leggi",))
    r = _post("/v1/sicurezza", {"nome": "Crema", "ph": 6.5}, tok)
    assert r.status_code == 200 and r.get_json()["valutabile"] is False
    r = _post("/v1/sicurezza/batch", {"nomi": ["Panna", "Cornetto"]}, tok)
    assert r.status_code == 200 and r.get_json()["totale"] == 2
    r = _get("/v1/cifra/ingrediente/ing-x", tok)
    assert r.status_code == 200 and r.get_json()["nome"] == "Ingrediente X"


# ═══════════════════ 2. ambito sbagliato 403, revocato 401 ═══════════════════

def test_ambito_sbagliato_403_collega_matter(rotte):
    _c1, solo_sic = _nuovo_collegamento(rotte, ambiti=("sicurezza:leggi",), attivita="att-s")
    _c2, solo_ric = _nuovo_collegamento(rotte, ambiti=("ricette:leggi",), attivita="att-r")
    for p in ("/v1/cifra/ricette", "/v1/ricetta/1", "/v1/ricetta/1/sicurezza"):
        r = _get(p, solo_sic)
        assert r.status_code == 403 and r.get_json()["codice"] == "fuori_ambito" and _collega_matter(r), p
        assert "nome" not in r.get_json()
    for r in (_post("/v1/sicurezza", {}, solo_ric), _post("/v1/sicurezza/batch", {"nomi": ["x"]}, solo_ric),
              _get("/v1/cifra/ingrediente/ing-x", solo_ric)):
        assert r.status_code == 403 and r.get_json()["codice"] == "fuori_ambito"


def test_token_revocato_401_subito_sulle_rotte_vere(rotte):
    cid, tok = _nuovo_collegamento(rotte)
    assert _get("/v1/cifra/ricette", tok).status_code == 200
    _sql(rotte, "UPDATE collegamento_token SET revocato_il = now() WHERE collegamento_id = %s", (cid,))
    r = _get("/v1/cifra/ricette", tok)                    # CA3: nessuna cache, effetto immediato
    assert r.status_code == 401 and r.get_json()["codice"] == "token_revocato" and _collega_matter(r)
    _sql(rotte, "UPDATE collegamento SET stato = 'revocato', revocato_il = now() WHERE id = %s", (cid,))
    r = _post("/v1/sicurezza", {}, tok)
    assert r.status_code == 401 and r.get_json()["codice"] == "collegamento_revocato"


# ═══════════════════ 3. Q1: senza collegamento né ponte → «Non valutabile: collega Matter» ═══════════════════

@pytest.mark.parametrize("lingua,testo", [("it", "Non valutabile: collega Matter."),
                                          ("en", "Not assessable: connect Matter."),
                                          ("es", "No evaluable: conecta Matter.")])
def test_q1_senza_credenziale_collega_matter_non_irraggiungibile(rotte, lingua, testo):
    for r in (_get("/v1/cifra/ricette", **{"Accept-Language": lingua}),
              APP.test_client().post("/v1/sicurezza", json={}, headers=_h(**{"Accept-Language": lingua}))):
        assert r.status_code == 401                        # Matter risponde: non è «non raggiungibile» (5xx)
        d = r.get_json()
        assert d["errore"] == testo and d["codice"] == "autenticazione_richiesta" and _collega_matter(r)
        assert d["contratto"] == "matter-cifra/v0" and r.headers["X-Matter-Contratto"] == "matter-cifra/v0"


def test_q1_chiave_di_servizio_a_ponte_chiuso(rotte):
    """Variabile del ponte assente = ponte chiuso: la chiave di servizio non apre niente (401
    collega Matter), con la riga «ponte_chiuso» nel registro."""
    for r in (_post("/v1/sicurezza", {}, CHIAVE), _get("/v1/cifra/ricette", CHIAVE, "uno@example.com")):
        assert r.status_code == 401 and r.get_json()["codice"] == "autenticazione_richiesta" and _collega_matter(r)
        assert "Sunset" not in r.headers and r.headers["Deprecation"].startswith("@")
    righe = _sql(rotte, "SELECT meccanismo, esito, codice, motivo FROM collegamento_accessi ORDER BY id")
    assert righe == [("ponte", "rifiutato", 401, "ponte_chiuso")] * 2


@pytest.mark.parametrize("valore", ["", "  ", "domani", "2027-1-5", "24/01/2027", "2027-01-24T00:00"])
def test_variabile_illeggibile_ponte_chiuso(rotte, monkeypatch, valore):
    monkeypatch.setenv(ponte_cifra.VARIABILE, valore)
    _orologio(monkeypatch, datetime.date(2026, 12, 26))
    assert ponte_cifra.aperto() is False
    assert _post("/v1/sicurezza", {}, CHIAVE).status_code == 401


# ═══════════════════ 4. ponte: prima e dopo la data (orologio simulato), senza deploy ═══════════════════

def test_ponte_il_giorno_prima_accetta_il_giorno_dopo_rifiuta(rotte, monkeypatch):
    fino = datetime.date(2027, 1, 10)
    monkeypatch.setenv(ponte_cifra.VARIABILE, fino.isoformat())
    _orologio(monkeypatch, datetime.date(2027, 1, 9))                      # giorno prima
    r = _post("/v1/sicurezza", {"nome": "Crema"}, CHIAVE)
    assert r.status_code == 200 and r.get_json()["valutabile"] is False
    assert r.headers["Deprecation"] == "@%d" % int(datetime.datetime(2026, 12, 25, tzinfo=UTC).timestamp())
    assert r.headers["Sunset"] == "Mon, 11 Jan 2027 00:00:00 GMT"         # primo istante non ammesso
    _orologio(monkeypatch, fino, 23, 59, 59)                               # ultimo secondo dell'ultimo giorno
    assert _post("/v1/sicurezza", {}, CHIAVE).status_code == 200
    _orologio(monkeypatch, datetime.date(2027, 1, 11), 0, 0, 0)            # giorno dopo: rifiuto da solo
    r = _post("/v1/sicurezza", {}, CHIAVE)
    assert r.status_code == 401 and _collega_matter(r) and r.headers["Sunset"] == "Mon, 11 Jan 2027 00:00:00 GMT"
    assert _sql(rotte, "SELECT esito, motivo FROM collegamento_accessi WHERE meccanismo = 'ponte' ORDER BY id") == [
        ("ok", None), ("ok", None), ("rifiutato", "ponte_chiuso")]


def test_ponte_non_supera_la_data_massima_del_codice(rotte, monkeypatch):
    assert ponte_cifra.PONTE_DATA_MASSIMA == datetime.date(2026, 12, 25) + datetime.timedelta(days=30)
    monkeypatch.setenv(ponte_cifra.VARIABILE, "2030-01-01")               # oltre: vale la data massima
    assert ponte_cifra.fino_al() == ponte_cifra.PONTE_DATA_MASSIMA
    _orologio(monkeypatch, ponte_cifra.PONTE_DATA_MASSIMA, 23, 59)
    assert _post("/v1/sicurezza", {}, CHIAVE).status_code == 200
    _orologio(monkeypatch, ponte_cifra.PONTE_DATA_MASSIMA + datetime.timedelta(days=1))
    assert _post("/v1/sicurezza", {}, CHIAVE).status_code == 401


def test_ponte_su_tutte_e_6_le_rotte_con_le_intestazioni(rotte, monkeypatch):
    _ponte(monkeypatch)
    monkeypatch.setenv("MATTER_CIFRA_EMAIL_CONSENTITE", "uno@example.com")
    rs = [_post("/v1/sicurezza", {}, CHIAVE), _post("/v1/sicurezza/batch", {"nomi": ["x"]}, CHIAVE),
          _get("/v1/cifra/ingrediente/ing-x", CHIAVE)]
    rs += [_get(p, CHIAVE, "uno@example.com") for p in ("/v1/cifra/ricette", "/v1/ricetta/1", "/v1/ricetta/1/sicurezza")]
    for r in rs:
        assert r.status_code == 200, r.get_json()
        assert r.headers["Deprecation"].startswith("@") and r.headers["Sunset"].endswith("GMT")
    assert _get("/v1/ricetta/3", CHIAVE, "uno@example.com").status_code == 404    # ricetta di un altro account
    righe = _sql(rotte, "SELECT categoria, meccanismo, esito, codice, collegamento_id, impronta "
                        "FROM collegamento_accessi ORDER BY id")
    assert righe == [("servizio_cifra", "ponte", "ok", 200, None, None)] * 6 + [
        ("servizio_cifra", "ponte", "rifiutato", 404, None, None)]               # codice finale della rotta
    assert "@" not in repr(_accessi(rotte))                                         # mai l'email nel registro


def test_ponte_ricette_regole_della_850_e_account_gia_collegato(rotte, monkeypatch):
    _ponte(monkeypatch)
    # elenco vuoto: 403 collegamento_non_autorizzato, come la #850
    r = _get("/v1/cifra/ricette", CHIAVE, "uno@example.com")
    assert r.status_code == 403 and r.get_json()["codice"] == "collegamento_non_autorizzato"
    monkeypatch.setenv("MATTER_CIFRA_EMAIL_CONSENTITE", "uno@example.com, tre@example.com")
    assert _get("/v1/cifra/ricette", CHIAVE).status_code == 401                     # senza email
    assert _get("/v1/cifra/ricette", CHIAVE, "tre@example.com").status_code == 401  # account disattivato
    assert _get("/v1/cifra/ricette", CHIAVE, "uno@example.com").status_code == 200
    # l'account 1 si collega: per lui la via vecchia si chiude SUBITO
    _nuovo_collegamento(rotte, user_id=1)
    r = _get("/v1/cifra/ricette", CHIAVE, "uno@example.com")
    assert r.status_code == 401 and _collega_matter(r)
    motivi = [m for (m,) in _sql(rotte, "SELECT motivo FROM collegamento_accessi WHERE meccanismo = 'ponte' ORDER BY id")]
    assert motivi == ["email_non_consentita", "autenticazione_richiesta", "autenticazione_richiesta", None,
                      "ponte_account_collegato"]


def test_ponte_batch_pesato_400_oltre_200(rotte, monkeypatch):
    _ponte(monkeypatch)
    assert _post("/v1/sicurezza/batch", {"nomi": ["x%d" % i for i in range(200)]}, CHIAVE).status_code == 200
    r = _post("/v1/sicurezza/batch", {"nomi": ["x%d" % i for i in range(201)]}, CHIAVE)
    assert r.status_code == 400 and r.get_json()["codice"] == "troppi_articoli"


def test_chiave_sbagliata_o_token_finto_non_entrano_dal_ponte(rotte, monkeypatch):
    _ponte(monkeypatch)
    for cred in (CHIAVE + "x", CHIAVE.upper(), "mtc1_" + CHIAVE, "mtc1_" + "A" * 43):
        r = _post("/v1/sicurezza", {}, cred)
        assert r.status_code == 401, cred
        assert "Deprecation" not in r.headers                                     # non è una chiamata ponte


# ═══════════════════ 5. rotazione della chiave di servizio (due chiavi) ═══════════════════

def test_rotazione_due_chiavi_la_precedente_solo_fino_alla_data(rotte, monkeypatch):
    _ponte(monkeypatch)
    adesso = datetime.datetime.now(UTC)
    monkeypatch.setenv("MATTER_SERVICE_KEY_PRECEDENTE", PRECEDENTE)
    for fino, atteso in ((adesso + datetime.timedelta(days=2), 200),             # in rotazione: entrambe
                         (adesso - datetime.timedelta(minutes=1), 401),          # data passata
                         (adesso + datetime.timedelta(days=8), 401),             # oltre 7 giorni: fail-closed
                         ("illeggibile", 401), (None, 401)):
        if fino is None:
            monkeypatch.delenv("MATTER_SERVICE_KEY_PRECEDENTE_FINO_AL", raising=False)
        else:
            monkeypatch.setenv("MATTER_SERVICE_KEY_PRECEDENTE_FINO_AL",
                               fino.isoformat() if hasattr(fino, "isoformat") else fino)
        assert _post("/v1/sicurezza", {}, PRECEDENTE).status_code == atteso, fino
        assert _post("/v1/sicurezza", {}, CHIAVE).status_code == 200               # la corrente vale sempre
    assert cifra_utils.chiavi_servizio_configurate() == [CHIAVE, PRECEDENTE]


def test_rotazione_confronta_sempre_tutte_e_due(monkeypatch):
    import types
    chiamate = []
    vero = cifra_utils.hmac.compare_digest
    monkeypatch.setattr(cifra_utils, "hmac", types.SimpleNamespace(
        compare_digest=lambda a, b: chiamate.append((a, b)) or vero(a, b)))
    monkeypatch.setenv("MATTER_SERVICE_KEY", CHIAVE)
    monkeypatch.delenv("MATTER_SERVICE_KEY_PRECEDENTE", raising=False)
    for v in (CHIAVE, "sbagliata", ""):
        chiamate.clear()
        cifra_utils.chiave_servizio_ok(v)
        assert len(chiamate) == 2, v                       # corrente e precedente (finta se assente)
    monkeypatch.delenv("MATTER_SERVICE_KEY")
    assert cifra_utils.chiave_servizio_ok("") is False and cifra_utils.chiave_servizio_ok("x") is False


# ═══════════════════ 6. monitoraggio del ponte in admin ═══════════════════

def test_admin_ponte_cifra_stato_e_conteggi(rotte, monkeypatch):
    _ponte(monkeypatch, fino_al=datetime.date(2027, 1, 10), oggi=datetime.date(2027, 1, 5))
    _post("/v1/sicurezza", {}, CHIAVE)
    _post("/v1/sicurezza", {}, CHIAVE + "x")              # chiave sbagliata: non è ponte
    assert APP.test_client().get("/admin/ponte-cifra").status_code == 403
    r = APP.test_client().get("/admin/ponte-cifra", headers={"X-Admin-Secret": "segreto-finto-solo-test-m1"})
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
    d = r.get_json()
    assert d["ponte"] == {"aperto": True, "fino_al": "2027-01-10", "giorni_rimasti": 5,
                          "data_massima": "2027-01-24", "variabile": ponte_cifra.VARIABILE}
    assert [(x["ok"], x["rifiutate"]) for x in d["chiamate_per_giorno"]] == [(1, 0)]


# ═══════════════════ 7. guardia: nessuna rotta del perimetro senza decoratore ═══════════════════

def test_le_6_rotte_vere_hanno_il_decoratore_e_nessuna_legge_piu_la_chiave_da_se():
    import inspect
    attese = {ep: a for a, eps in C.AMBITI[C.VERSIONE_AMBITI_CORRENTE].items() for ep in eps}
    for ep, ambito in attese.items():
        vista = APP.view_functions[ep]
        assert vista._richiede_collegamento == (C.MARCA, ambito), ep
        corpo = inspect.getsource(vista.__wrapped__)
        for vietato in ("_auth_cifra(", "chiave_servizio_ok(", "_service_key_ok(", "rifiuto_servizio("):
            assert vietato not in corpo, (ep, vietato)


def test_i_401_del_ponte_non_bloccano_l_ip_dei_server_di_cifra(rotte, monkeypatch):
    """Tutte le attività di Cifra arrivano dallo stesso IP: i 401 di chi ha la chiave giusta (ponte
    chiuso) non contano nel limite dei rifiuti per IP, così le chiamate col token non finiscono in 429."""
    _cid, tok = _nuovo_collegamento(rotte, ambiti=("sicurezza:leggi",))
    ip = {"X-Real-IP": "10.66.0.1"}
    for _ in range(C.LIMITE_401_IP + 5):
        r = APP.test_client().post("/v1/sicurezza", json={}, headers=dict(ip, Authorization="Bearer " + CHIAVE))
        assert r.status_code == 401
    assert _sql(rotte, "SELECT count(*) FROM collegamento_limiti WHERE chiave LIKE 'rif401:%%'") == [(0,)]
    r = APP.test_client().post("/v1/sicurezza", json={}, headers=dict(ip, Authorization="Bearer " + tok))
    assert r.status_code == 200
