"""Corsia veloce (sicurezza), revisore 19/12: il token di sessione non deve MAI fare da
identificativo del dispositivo.

Prima: diverse pagine sceglievano il device_id come «matter_device_id || matter_token»; la
pagina del Quaderno pubblicava nella Vetrina con quel valore e GET /v1/community/feed
(pubblico) lo restituiva come "autore_device": un token vivo poteva finire nel feed, e
chiunque lo leggesse poteva entrare nell'account.

Qui si verifica, lato server:
- utils.device_id_valido rifiuta il formato del token (43 caratteri [A-Za-z0-9_-]),
  accetta gli UUID, rifiuta gli UUID malformati dove la rotta già voleva un UUID;
- il feed non restituisce più alcun device_id (né token);
- le rotte che leggono un device_id trattano il token come assente (o 400, rotta per rotta);
- la pubblicazione nella Vetrina con un UUID funziona come prima, «Connetti» passa
  dall'id della ricetta e non più dal device dell'autore;
- nessun file legge X-Device-Id / device_id dalla richiesta senza passare dall'helper.
Db finto in memoria: nessun Postgres, nessuna rete, nessuna AI."""
import json
import os
import re
import secrets

import flask
import pytest

import utils

RADICE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOKEN = secrets.token_urlsafe(32)                 # stesso formato di auth._genera_token
UUID_OK = "3f2b8c1e-9a4d-4e7b-8c2a-1d5e6f7a8b9c"
UUID_ALTRO = "11111111-1111-4111-8111-111111111111"


def test_formato_del_token_di_prova():
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", TOKEN)


# ───────────────────────── helper ─────────────────────────

def test_helper_rifiuta_il_token_di_sessione():
    from utils import device_id_valido
    assert device_id_valido(TOKEN) == ""
    assert device_id_valido("  " + TOKEN + "  ") == ""          # anche con spazi intorno
    assert device_id_valido(TOKEN, uuid=True) == ""
    assert device_id_valido(TOKEN, max_len=80) == ""
    for _ in range(50):                                          # qualunque token generato
        assert device_id_valido(secrets.token_urlsafe(32)) == ""


def test_helper_accetta_uuid_valido():
    from utils import device_id_valido
    assert device_id_valido(UUID_OK) == UUID_OK
    assert device_id_valido(UUID_OK, uuid=True) == UUID_OK
    assert device_id_valido(" " + UUID_OK + " ", uuid=True) == UUID_OK


def test_helper_rifiuta_uuid_malformato_dove_serve_uuid():
    from utils import device_id_valido
    for v in ("dev-abc", "1234", UUID_OK[:-1], UUID_OK + "0", "z" * 36, "anon"):
        assert device_id_valido(v, uuid=True) == "", v


def test_helper_valori_assenti_o_non_testo():
    from utils import device_id_valido
    for v in (None, "", "   ", 123, {"a": 1}, ["x"]):
        assert device_id_valido(v) == ""


def test_helper_dove_non_serve_uuid_resta_come_prima():
    # rotte senza controllo UUID (mie_cose, community, quiz...): si rifiuta SOLO il token,
    # gli altri valori restano accettati come prima (nessuna regressione per chi li usa)
    from utils import device_id_valido
    assert device_id_valido("MIO-DEV") == "MIO-DEV"
    assert device_id_valido("x" * 200, max_len=80) == "x" * 80
    assert device_id_valido("a" * 42) == "a" * 42                # 42 o 44 caratteri: non è il token
    assert device_id_valido("a" * 44) == "a" * 44


# ───────────────────────── db finto per la community ─────────────────────────

class FakeCur:
    def __init__(self, db):
        self.db, self._ris = db, []

    def execute(self, sql, params=()):
        s = " ".join(sql.split())
        self.db.query.append((s, params))
        if s.startswith("INSERT INTO ricette_pubbliche"):
            dev, nome, post, rid, nm, dati, lingua = params
            self.db.pubbliche.append({"id": len(self.db.pubbliche) + 1, "device_id": dev,
                                      "autore_nome": nome, "autore_postazione": post,
                                      "nome": nm, "dati": dati, "lingua": lingua, "ricetta_id": rid,
                                      "dal_team": False, "creato_il": "2026-12-19"})
            self._ris = [(len(self.db.pubbliche),)]
        elif s.startswith("SELECT") and "FROM ricette_pubbliche WHERE lingua" in s:
            cols = s[len("SELECT "):s.index(" FROM")].split(", ")
            self._ris = [tuple(r[c] for c in cols) for r in self.db.pubbliche
                         if r["lingua"] == params[0]]
        elif s.startswith("SELECT device_id FROM ricette_pubbliche WHERE id"):
            self._ris = [(r["device_id"],) for r in self.db.pubbliche
                         if r["id"] == params[0] and not r["dal_team"]]
        elif s.startswith("SELECT nome, dati, ricetta_id, dal_team FROM ricette_pubbliche"):
            # quarantena (A1): clona legge anche dal_team
            self._ris = [(r["nome"], r["dati"], "", r["dal_team"]) for r in self.db.pubbliche
                         if r["id"] == params[0]]
        elif s.startswith("SELECT nome, postazione, contatto_tipo, contatto_valore FROM profili"):
            p = self.db.profili.get(params[0])
            self._ris = [p] if p else []
        elif s.startswith("INSERT INTO profili"):
            self.db.profili[params[0]] = params[1:]
            self._ris = []
        else:
            self._ris = []

    def fetchone(self):
        return self._ris[0] if self._ris else None

    def fetchall(self):
        return list(self._ris)


class FakeConn:
    def __init__(self, db):
        self.db = db

    def cursor(self):
        return FakeCur(self.db)

    def commit(self):
        pass

    def rollback(self):
        pass


class FakeDB:
    def __init__(self):
        self.pubbliche, self.profili, self.query = [], {}, []


@pytest.fixture
def community(monkeypatch):
    import routes.community as com
    db = FakeDB()
    monkeypatch.setattr(com, "_ensure_tabelle", lambda: None)
    monkeypatch.setattr(com, "_get_conn", lambda: FakeConn(db))
    monkeypatch.setattr(com, "_release_conn", lambda c: None)
    app = flask.Flask(__name__)
    app.register_blueprint(com.bp_community)
    return app.test_client(), db


def _pubblica(client, headers, nome="Focaccia 72h"):
    return client.post("/v1/community/pubblica", headers=headers,
                       json={"nome": nome, "dati": {"x": 1}, "autore_nome": "Ada", "lingua": "it"})


def test_feed_non_restituisce_mai_il_token(community):
    client, db = community
    # una riga già nel db (scritta prima della correzione) col token come device_id
    db.pubbliche.append({"id": 1, "device_id": TOKEN, "autore_nome": "Ada", "autore_postazione": "",
                         "nome": "Vecchia", "dati": "{}", "lingua": "it", "dal_team": False,
                         "creato_il": "2026-12-18", "ricetta_id": ""})
    r = client.get("/v1/community/feed?lingua=it")
    assert r.status_code == 200
    assert TOKEN not in r.get_data(as_text=True)
    assert r.get_json()["ricette"][0]["nome"] == "Vecchia"


def test_feed_non_espone_il_device_id_di_nessuno(community):
    client, db = community
    assert _pubblica(client, {"X-Device-Id": UUID_OK}).status_code == 200
    r = client.get("/v1/community/feed?lingua=it")
    testo = r.get_data(as_text=True)
    assert UUID_OK not in testo
    for ric in r.get_json()["ricette"]:
        assert "autore_device" not in ric
        assert not any("device" in k for k in ric), ric
    # nemmeno la query chiede più la colonna device_id per il feed
    assert not any("FROM ricette_pubbliche WHERE lingua" in q and "device_id" in q for q, _ in db.query)


def test_pubblica_rifiuta_il_token_come_device(community):
    client, db = community
    for h, corpo, qs in (({"X-Device-Id": TOKEN}, {}, ""),
                         ({}, {"device_id": TOKEN}, ""),
                         ({}, {}, "?device_id=" + TOKEN)):
        r = client.post("/v1/community/pubblica" + qs, headers=h,
                        json=dict({"nome": "Pane", "dati": {}}, **corpo))
        assert r.status_code == 400, (h, corpo, qs)
    assert db.pubbliche == []                     # nessuna riga scritta


def test_pubblica_con_uuid_funziona_come_prima(community):
    client, db = community
    r = _pubblica(client, {"X-Device-Id": UUID_OK})
    assert r.status_code == 200 and r.get_json()["ok"] is True
    assert db.pubbliche[0]["device_id"] == UUID_OK
    r = client.get("/v1/community/feed?lingua=it")
    ric = r.get_json()["ricette"]
    assert [x["nome"] for x in ric] == ["Focaccia 72h"]
    assert ric[0]["autore"] == "Ada" and ric[0]["id"] == 1


def test_profilo_e_clona_rifiutano_il_token(community):
    client, db = community
    db.profili[TOKEN] = ("Ada", "bar", "telegram", "ada")
    r = client.get("/v1/community/profilo?device_id=" + TOKEN)
    assert r.get_json() == {"trovato": False}
    r = client.post("/v1/community/profilo", headers={"X-Device-Id": TOKEN},
                    json={"nome": "X", "contatto_tipo": "telegram", "contatto_valore": "x"})
    assert r.status_code == 400
    assert set(db.profili) == {TOKEN}             # nessun profilo nuovo col token
    db.pubbliche.append({"id": 1, "device_id": UUID_ALTRO, "autore_nome": "B", "autore_postazione": "",
                         "nome": "P", "dati": "{}", "lingua": "it", "dal_team": False, "creato_il": ""})
    r = client.post("/v1/community/clona", headers={"X-Device-Id": TOKEN}, json={"id_pubblica": 1})
    assert r.status_code == 400


def test_connetti_dall_id_della_ricetta(community):
    client, db = community
    assert _pubblica(client, {"X-Device-Id": UUID_OK}).status_code == 200
    assert client.post("/v1/community/profilo", headers={"X-Device-Id": UUID_OK},
                       json={"nome": "Ada", "postazione": "bar", "contatto_tipo": "telegram",
                             "contatto_valore": "@ada"}).status_code == 200
    r = client.get("/v1/community/profilo?id_pubblica=1")
    j = r.get_json()
    assert j["trovato"] is True and j["contatto_link"] == "https://t.me/ada" and j["nome"] == "Ada"
    assert UUID_OK not in r.get_data(as_text=True)
    # id inesistente o non numerico: non trovato, mai 500
    assert client.get("/v1/community/profilo?id_pubblica=99").get_json() == {"trovato": False}
    assert client.get("/v1/community/profilo?id_pubblica=abc").get_json() == {"trovato": False}
    # il proprio profilo per device_id (UUID) resta come prima
    assert client.get("/v1/community/profilo?device_id=" + UUID_OK).get_json()["trovato"] is True


def test_connetti_su_riga_vecchia_col_token_non_trova_nulla(community):
    client, db = community
    db.pubbliche.append({"id": 1, "device_id": TOKEN, "autore_nome": "Ada", "autore_postazione": "",
                         "nome": "Vecchia", "dati": "{}", "lingua": "it", "dal_team": False,
                         "creato_il": ""})
    db.profili[TOKEN] = ("Ada", "bar", "telegram", "ada")
    assert client.get("/v1/community/profilo?id_pubblica=1").get_json() == {"trovato": False}


# ───────────────────────── altre rotte che leggono un device_id ─────────────────────────

def _ctx(path="/x", **kw):
    return flask.Flask(__name__).test_request_context(path, **kw)


def test_mie_cose_token_come_assente():
    from routes import mie_cose
    with _ctx(headers={"X-Device-Id": TOKEN}):
        assert mie_cose._device() == ""
    with _ctx(method="POST", json={"device_id": TOKEN}):
        assert mie_cose._device() == ""
    with _ctx(method="POST", headers={"X-Device-Id": TOKEN}, json={"device_id": UUID_OK}):
        assert mie_cose._device() == UUID_OK
    with _ctx(headers={"X-Device-Id": UUID_OK}):
        assert mie_cose._device() == UUID_OK


def test_community_device_token_come_assente():
    from routes import community
    with _ctx(headers={"X-Device-Id": TOKEN}):
        assert community._device() == ""
    with _ctx(headers={"X-Device-Id": UUID_OK}):
        assert community._device() == UUID_OK


def test_stato_token_rifiutato_uuid_accettato(monkeypatch):
    import routes.stato as stato
    monkeypatch.setattr(stato, "_utente_da_token", lambda t: None)
    with _ctx(headers={"X-Device-Id": TOKEN}):
        assert stato._chiave_utente() == (None, None)
    with _ctx(headers={"X-Device-Id": UUID_OK}):
        assert stato._chiave_utente() == ("device", UUID_OK)
    with _ctx(headers={"X-Device-Id": "dev-abc"}):            # UUID malformato: come prima
        assert stato._chiave_utente() == (None, None)


def test_stato_merge_ignora_token(monkeypatch):
    import routes.stato as stato
    chiamate = []
    monkeypatch.setattr(stato, "_get_conn", lambda: chiamate.append(1) or (_ for _ in ()).throw(AssertionError))
    stato.merge_device_su_utente(TOKEN, 5)       # nessuna connessione aperta
    assert chiamate == []


def test_limitatori_trattano_il_token_come_assente(monkeypatch):
    monkeypatch.setattr(utils, "ip_client", lambda: "9.9.9.9")
    with _ctx(headers={"X-Device-Id": TOKEN}):
        assert utils._chiave_rate() == "ip:9.9.9.9"
    with _ctx(headers={"X-Device-Id": UUID_OK}):
        assert utils._chiave_rate() == "dev:" + UUID_OK
    with _ctx(headers={"X-Device-Id": TOKEN}):
        assert utils.entro_limite_ai_pubblico("t:") is True
    assert not any(TOKEN in k for k in utils._rate_store_ai)


def _app_con(bp):
    app = flask.Flask(__name__)
    app.register_blueprint(bp)
    return app.test_client()


def test_esperimenti_token_come_assente(monkeypatch):
    import routes.esperimenti as esp
    monkeypatch.setattr(esp, "DATABASE_URL", "postgres://finto")
    monkeypatch.setattr(esp, "_get_conn", lambda: (_ for _ in ()).throw(AssertionError("niente db")))
    c = _app_con(esp.bp_exp)
    r = c.post("/v1/esperimento/completa", headers={"X-Device-Id": TOKEN}, json={"fenomeno_id": "f1"})
    assert r.status_code == 400
    r = c.get("/v1/esperimento/miei", headers={"X-Device-Id": TOKEN})
    assert r.status_code == 200 and r.get_json()["esperimenti"] == []
    r = c.get("/v1/esperimento/miei?device_id=" + TOKEN)
    assert r.status_code == 200 and r.get_json()["esperimenti"] == []


def test_quiz_progressi_token_come_assente(monkeypatch):
    import routes.quiz_engine as qe
    monkeypatch.setattr(qe, "DATABASE_URL", "postgres://finto")
    monkeypatch.setattr(qe, "_get_conn", lambda: (_ for _ in ()).throw(AssertionError("niente db")))
    c = _app_con(qe.bp)
    for h, qs in (({"X-Device-Id": TOKEN}, ""), ({}, "?device_id=" + TOKEN)):
        r = c.get("/v1/quiz/progressi" + qs, headers=h)
        assert r.status_code == 200 and r.get_json()["progressi"] == {}


class _CurRegistra:
    def __init__(self, scritte):
        self.scritte = scritte

    def execute(self, sql, params=()):
        if "INSERT" in sql:
            self.scritte.append(params)

    def fetchone(self):
        return (1,)

    def fetchall(self):
        return []

    def close(self):
        pass


class _ConnRegistra:
    def __init__(self, scritte):
        self.scritte = scritte

    def cursor(self):
        return _CurRegistra(self.scritte)

    def commit(self):
        pass

    def rollback(self):
        pass


def test_quiz_rispondi_token_non_salva_progressi(monkeypatch):
    import routes.quiz_engine as qe
    scritte = []

    class Cur(_CurRegistra):
        def fetchone(self):
            return ("a", "perché sì", json.dumps(["a", "b"]))
    monkeypatch.setattr(qe, "DATABASE_URL", "postgres://finto")
    monkeypatch.setattr(qe, "_assicura_tabelle", lambda cur: None)
    monkeypatch.setattr(qe, "_get_conn", lambda: type("C", (_ConnRegistra,), {"cursor": lambda s: Cur(scritte)})(scritte))
    monkeypatch.setattr(qe, "_release_conn", lambda c: None, raising=False)
    c = _app_con(qe.bp)
    r = c.post("/v1/quiz/rispondi", headers={"X-Device-Id": TOKEN}, json={"quiz_id": 1, "risposta": "a"})
    assert r.status_code == 200
    assert not any(TOKEN in str(p) for p in scritte)
    r = c.post("/v1/quiz/rispondi", headers={"X-Device-Id": UUID_OK}, json={"quiz_id": 1, "risposta": "a"})
    assert r.status_code == 200
    assert any(UUID_OK in str(p) for p in scritte)


def test_api_esperimento_utente_token_rifiutato_uuid_accettato(monkeypatch):
    import db as dbmod
    import routes.api as api
    scritte = []
    monkeypatch.setattr(dbmod, "_get_conn", lambda: _ConnRegistra(scritte))
    monkeypatch.setattr(dbmod, "_release_conn", lambda c: None)
    c = _app_con(api.bp)
    r = c.post("/v1/quaderno/esperimento", headers={"X-Device-Id": TOKEN}, json={"nome": "Focaccia"})
    assert r.status_code == 400
    r = c.post("/v1/quaderno/esperimento", json={"nome": "Focaccia", "device_id": TOKEN})
    assert r.status_code == 400
    assert scritte == []
    r = c.post("/v1/quaderno/esperimento", headers={"X-Device-Id": UUID_OK}, json={"nome": "Focaccia"})
    assert r.status_code == 200 and r.get_json()["salvato"] is True
    assert scritte and scritte[0][1] == UUID_OK


# ───────────────────────── censimento statico (backend) ─────────────────────────

# Letture del device_id dalla richiesta (header X-Device-Id, corpo, query). Ogni riga così
# deve passare da utils.device_id_valido, salvo le eccezioni motivate qui sotto.
_LETTURA = re.compile(r"""headers\.get\(\s*["']X-Device-Id["']"""
                      r"""|\.get\(\s*["'](device_id|account_id|device|dev)["']""")
_ECCEZIONI = {
    # merge al login: il valore va a stato.merge_device_su_utente, che lo controlla
    # (device_id_valido uuid=True). auth_routes.py non si tocca: lo modifica la PR #790.
    ("routes/auth_routes.py", 'request.headers.get("X-Device-Id","").strip()'),
    # menu: _uuid_dispositivo applica l'helper (uuid=True) prima del controllo canonico
    ("routes/menu_builder.py", 'request.headers.get("X-Device-Id")'),
    # salva esperimento: guarda solo SE un device è stato mandato (per il 400), non lo usa
    ("routes/api.py", 'if body.get("device_id") or request.headers.get("X-Device-Id"):'),
}


def _letture_backend():
    out = []
    for cartella, _dirs, files in os.walk(RADICE):
        rel = os.path.relpath(cartella, RADICE)
        if rel != "." and (rel.startswith(("tests", "node_modules")) or "/." in "/" + rel):
            continue
        for f in files:
            if not f.endswith(".py"):
                continue
            p = os.path.join(cartella, f)
            relp = os.path.relpath(p, RADICE)
            with open(p, encoding="utf-8", errors="replace") as fh:
                for n, riga in enumerate(fh, 1):
                    if "request" not in riga and "_rq" not in riga and not re.search(r"\b(body|d)\.get", riga):
                        continue
                    if _LETTURA.search(riga) and not riga.lstrip().startswith("#"):
                        out.append((relp, n, riga.strip()))
    return out


def test_ogni_lettura_del_device_id_passa_dall_helper():
    mancanti = []
    for relp, n, riga in _letture_backend():
        if "device_id_valido" in riga:
            continue
        if any(relp == f and frammento in riga for f, frammento in _ECCEZIONI):
            continue
        if relp.startswith("routes/admin") or relp in ("test_critici.py",):
            continue          # admin/collaudo: non leggono l'identità di un utente
        mancanti.append(f"{relp}:{n}: {riga}")
    assert not mancanti, "letture del device_id senza device_id_valido:\n" + "\n".join(mancanti)
