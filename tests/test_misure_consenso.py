"""Memoria del banco e stato dei fenomeni sull'account SOLO con il sì (PR misure-consenso): le API.

Prima: al login e alla conferma dell'email routes/stato.merge_device_su_utente spostava IN
AUTOMATICO sull'account di chi accedeva le misure della Memoria del banco (misure_banco) e lo
stato dei fenomeni (stato_fenomeni, ultima misura del Mirino) scritti da anonimo su quel telefono.
Su un telefono condiviso finivano nell'account di un'altra persona (revisore 23/12).
Dopo: nessuna unione automatica. La stessa domanda del Quaderno (PR #835) copre anche questi dati:
  GET  /v1/quaderno2/dispositivo         anteprima: misure {n, fenomeni}, stati {n}, ids_banco
  POST /v1/quaderno2/dispositivo/sposta  il sì con gli id ESATTI dell'anteprima
       ("m:<id>" misure, "s:<id>@<versione>" stato): FOR UPDATE, 409 se anche un solo id non è
       più anonimo di quel telefono (o lo stato è cambiato dopo l'anteprima), idempotente.

Postgres VERO usa-e-getta (tests/quaderno_account_ambiente.py; in questa PR /home/claude/pg-misure,
porta 5514), email simulata, nessuna AI."""
import pytest

import cancellazione_account
from quaderno_account_ambiente import pg_q, nuovo_db, collega, DEV_A, DEV_A2, DEV_B  # noqa: F401
from test_quaderno_account import _h, _iscrivi, _accedi, _nota, _titoli, _conta

DEV_X = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"   # telefono condiviso


@pytest.fixture
def amb(pg_q, monkeypatch):  # noqa: F811
    nuova, dsn = nuovo_db(pg_q)
    app, posta = collega(monkeypatch, nuova, dsn, "http://localhost")
    return {"c": app.test_client(), "posta": posta, "nuova": nuova, "app": app}


def _misura(c, h, fen, v):
    r = c.post("/v1/banco/salva", headers=h, json={"fenomeno": fen, "valore": v, "unita": "%"})
    assert r.status_code == 200, r.get_json()


def _profilo(c, h):
    return sorted((p["fenomeno"], p["misure"]) for p in c.get("/v1/banco/profilo", headers=h).get_json()["profilo"])


def _stati(c, h):
    return sorted((s["id"], s["stato"], s["ultima_misura"]) for s in
                  c.get("/v1/stato-fenomeni", headers=h).get_json()["stati"])


def _anteprima(c, dev, tok):
    r = c.get("/v1/quaderno2/dispositivo", headers=_h(dev, tok))
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def _si(c, dev, tok, ids):
    return c.post("/v1/quaderno2/dispositivo/sposta", headers=_h(dev, tok), json={"ids": ids})


def _tutti(d):
    return d["ids"] + d["ids_banco"]


def _righe(amb, tabella, tipo, chiave):
    return _conta(amb, "SELECT count(*) FROM " + tabella + " WHERE chiave_tipo=%s AND chiave=%s", (tipo, chiave))


def _uid(amb, email):
    return str(_conta(amb, "SELECT id FROM utenti WHERE email=%s", (email,)))


# ── 1. al login niente si sposta; col sì misure e stato passano, con conteggio ──────────

def test_al_login_restano_sul_telefono_poi_col_si_passano_tutte(amb):
    c = amb["c"]
    for v in (1.0, 1.1, 1.2):
        _misura(c, _h(DEV_A), "Acidità", v)
    _misura(c, _h(DEV_A), "Brix", 12)
    assert c.post("/v1/misura", headers=_h(DEV_A), json={"fenomeno": "maillard", "valore": 140}).status_code == 200
    _nota(c, _h(DEV_A), "Appunto anonimo")
    tok = _iscrivi(amb, "a@prova.local", "password-a-123", DEV_A)
    tok2 = _accedi(amb, "a@prova.local", "password-a-123", DEV_A)          # anche il login: niente
    # niente passa da solo: l'account è vuoto, il telefono ha ancora tutto
    assert _profilo(c, _h(DEV_A, tok)) == [] and _stati(c, _h(DEV_A, tok2)) == []
    assert _profilo(c, _h(DEV_A)) == [("Acidità", 3)]
    assert _righe(amb, "misure_banco", "device", DEV_A) == 4 and _righe(amb, "stato_fenomeni", "device", DEV_A) == 3
    # anteprima: conteggi e nomi comprensibili
    d = _anteprima(c, DEV_A, tok)
    assert d["n"] == 1 and d["misure"] == {"n": 4, "fenomeni": ["Acidità", "Brix"], "altri": 0}
    assert d["stati"] == {"n": 3} and d["totale"] == 8
    assert len(d["ids_banco"]) == 7 and all(x.startswith(("m:", "s:")) for x in d["ids_banco"])
    assert all("@" in x for x in d["ids_banco"] if x.startswith("s:"))
    # «Sì, sono miei»
    r = _si(c, DEV_A, tok, _tutti(d))
    assert r.status_code == 200
    assert r.get_json() == {"ok": True, "spostate": 1, "spostate_misure": 4, "spostati_stati": 3, "restanti": 0}
    assert _profilo(c, _h(DEV_A, tok)) == [("Acidità", 3)]
    assert _stati(c, _h(DEV_A, tok)) == [("Acidità", "misurato", 1.2), ("Brix", "misurato", 12.0),
                                         ("maillard", "misurato", 140.0)]
    assert _titoli(c, _h(DEV_A, tok)) == ["Appunto anonimo"]
    assert _profilo(c, _h(DEV_A)) == [] and _stati(c, _h(DEV_A)) == []
    # stesso account da un altro telefono
    tok3 = _accedi(amb, "a@prova.local", "password-a-123", DEV_A2)
    assert _profilo(c, _h(DEV_A2, tok3)) == [("Acidità", 3)]


def test_lo_script_vecchio_manda_solo_il_quaderno_e_sposta_solo_quello(amb):
    """«ids» dell'anteprima resta solo il Quaderno: una pagina con lo script vecchio in cache
    chiede delle sole voci e rimanda solo quelle; le misure restano sul telefono."""
    c = amb["c"]
    _nota(c, _h(DEV_A), "Voce")
    _misura(c, _h(DEV_A), "pH", 3.2)
    tok = _iscrivi(amb, "a@prova.local", "password-a-123", DEV_A)
    d = _anteprima(c, DEV_A, tok)
    r = _si(c, DEV_A, tok, d["ids"])
    assert r.get_json() == {"ok": True, "spostate": 1, "spostate_misure": 0, "spostati_stati": 0, "restanti": 2}
    assert _righe(amb, "misure_banco", "device", DEV_A) == 1
    d2 = _anteprima(c, DEV_A, tok)
    assert d2["n"] == 0 and d2["misure"]["n"] == 1 and d2["stati"]["n"] == 1 and d2["firma"] != d["firma"]


# ── 2. telefono condiviso A/B ──────────────────────────────────────────────────────────

def test_telefono_condiviso_le_misure_di_a_non_passano_a_b(amb):
    c = amb["c"]
    _iscrivi(amb, "a@prova.local", "password-a-123", DEV_A)
    _iscrivi(amb, "b@prova.local", "password-b-123", DEV_B)
    for v in (3.1, 3.2, 3.3):
        _misura(c, _h(DEV_X), "pH del sour di A", v)
    tok_b = _accedi(amb, "b@prova.local", "password-b-123", DEV_X)
    # B non vede le misure di A: gli viene solo chiesto
    assert _profilo(c, _h(DEV_X, tok_b)) == [] and _stati(c, _h(DEV_X, tok_b)) == []
    d = _anteprima(c, DEV_X, tok_b)
    assert d["misure"]["n"] == 3 and d["stati"]["n"] == 1
    # B dice «no» (la pagina lo ricorda, il server non tocca niente) ed esce
    assert _righe(amb, "misure_banco", "device", DEV_X) == 3
    tok_a = _accedi(amb, "a@prova.local", "password-a-123", DEV_X)
    r = _si(c, DEV_X, tok_a, _tutti(_anteprima(c, DEV_X, tok_a)))
    assert r.get_json()["spostate_misure"] == 3 and r.get_json()["spostati_stati"] == 1
    assert _profilo(c, _h(DEV_X, tok_a)) == [("pH del sour di A", 3)]
    assert _profilo(c, _h(DEV_X, tok_b)) == [] and _stati(c, _h(DEV_X, tok_b)) == []
    assert _righe(amb, "misure_banco", "user", _uid(amb, "b@prova.local")) == 0
    # B, se ci riprova con gli id vecchi dell'anteprima, non prende niente: 409
    r = _si(c, DEV_X, tok_b, _tutti(d))
    assert r.status_code == 409 and r.get_json()["codice"] == "voci_non_valide"
    assert _profilo(c, _h(DEV_X, tok_b)) == []


# ── 3. dati nati dopo l'anteprima ──────────────────────────────────────────────────────

def test_misura_nata_dopo_l_anteprima_resta_sul_telefono(amb):
    c = amb["c"]
    tok = _iscrivi(amb, "a@prova.local", "password-a-123", DEV_A)
    _misura(c, _h(DEV_A), "Acidità", 1.0)
    anteprima = _anteprima(c, DEV_A, tok)
    assert anteprima["misure"]["n"] == 1 and anteprima["stati"]["n"] == 1
    _misura(c, _h(DEV_A), "Brix", 12)                     # un'altra scheda, un'altra persona…
    r = _si(c, DEV_A, tok, _tutti(anteprima))
    assert r.get_json() == {"ok": True, "spostate": 0, "spostate_misure": 1, "spostati_stati": 1, "restanti": 2}
    assert _stati(c, _h(DEV_A, tok)) == [("Acidità", "misurato", 1.0)]
    assert _stati(c, _h(DEV_A)) == [("Brix", "misurato", 12.0)]
    d = _anteprima(c, DEV_A, tok)                         # la domanda solo per loro
    assert d["misure"] == {"n": 1, "fenomeni": ["Brix"], "altri": 0} and d["stati"]["n"] == 1


def test_stato_aggiornato_dopo_l_anteprima_rifiuta_tutto(amb):
    """Una nuova misura dello STESSO fenomeno aggiorna la stessa riga di stato_fenomeni (stesso
    id): la versione cambia, quindi il sì vecchio è rifiutato (409) e niente si sposta. Senza
    la versione, l'ultima misura del Mirino (non confermata) sarebbe passata sull'account."""
    c = amb["c"]
    tok = _iscrivi(amb, "a@prova.local", "password-a-123", DEV_A)
    _misura(c, _h(DEV_A), "Acidità", 1.0)
    anteprima = _anteprima(c, DEV_A, tok)
    _misura(c, _h(DEV_A), "Acidità", 9.9)
    r = _si(c, DEV_A, tok, _tutti(anteprima))
    assert r.status_code == 409 and r.get_json()["rifiutate"] == 1
    assert _righe(amb, "misure_banco", "device", DEV_A) == 2 and _righe(amb, "stato_fenomeni", "device", DEV_A) == 1
    assert _stati(c, _h(DEV_A, tok)) == []
    d = _anteprima(c, DEV_A, tok)                         # nuova anteprima: ora vale
    assert _si(c, DEV_A, tok, _tutti(d)).get_json()["spostate_misure"] == 2
    assert _stati(c, _h(DEV_A, tok)) == [("Acidità", "misurato", 9.9)]


# ── 4. idempotenza e fenomeno già sull'account ─────────────────────────────────────────

def test_si_ripetuto_non_duplica(amb):
    c = amb["c"]
    tok = _iscrivi(amb, "a@prova.local", "password-a-123", DEV_A)
    _misura(c, _h(DEV_A), "Acidità", 1.0)
    _misura(c, _h(DEV_A), "Acidità", 1.1)
    d = _anteprima(c, DEV_A, tok)
    assert _si(c, DEV_A, tok, _tutti(d)).get_json()["spostate_misure"] == 2
    r = _si(c, DEV_A, tok, _tutti(d))                     # doppio clic, rete che riprova
    assert r.get_json() == {"ok": True, "spostate": 0, "spostate_misure": 0, "spostati_stati": 0, "restanti": 0}
    assert _conta(amb, "SELECT count(*) FROM misure_banco") == 2
    assert _conta(amb, "SELECT count(*) FROM stato_fenomeni") == 1


@pytest.mark.parametrize("caso,atteso", [
    ("account_piu_recente", ("misurato", 2.0)),     # a parità di stato vince il più recente
    ("telefono_piu_recente", ("misurato", 3.0)),
    ("telefono_solo_studiato", ("misurato", 2.0)),  # «misurato» non torna mai a «studiato»
])
def test_stesso_fenomeno_gia_sull_account_resta_una_riga(amb, caso, atteso):
    c = amb["c"]
    tok = _iscrivi(amb, "a@prova.local", "password-a-123", DEV_A)
    uid = _uid(amb, "a@prova.local")
    if caso == "account_piu_recente":
        _misura(c, _h(DEV_A), "Acidità", 3.0)
        _misura(c, _h(DEV_A, tok), "Acidità", 2.0)
    elif caso == "telefono_piu_recente":
        _misura(c, _h(DEV_A, tok), "Acidità", 2.0)
        _misura(c, _h(DEV_A), "Acidità", 3.0)
    else:
        _misura(c, _h(DEV_A, tok), "Acidità", 2.0)
        cn = amb["nuova"]()
        cn.cursor().execute("INSERT INTO stato_fenomeni (chiave_tipo, chiave, fenomeno, stato) "
                            "VALUES ('device', %s, 'Acidità', 'studiato')", (DEV_A,))
        cn.commit(); cn.close()
    d = _anteprima(c, DEV_A, tok)
    id_tel = int([x for x in d["ids_banco"] if x.startswith("s:")][0][2:].split("@")[0])
    r = _si(c, DEV_A, tok, _tutti(d))
    assert r.status_code == 200 and r.get_json()["spostati_stati"] == 1, r.get_json()
    righe = _conta(amb, "SELECT count(*) FROM stato_fenomeni WHERE fenomeno='Acidità'")
    assert righe == 1
    assert _conta(amb, "SELECT id FROM stato_fenomeni WHERE chiave_tipo='user' AND chiave=%s", (uid,)) == id_tel
    s = _stati(c, _h(DEV_A, tok))
    assert [(x[1], x[2]) for x in s] == [atteso]
    assert _si(c, DEV_A, tok, _tutti(d)).get_json()["spostati_stati"] == 0      # ripetuto: ok, 0


# ── 5. isolamento: id non anonimi di questo telefono ───────────────────────────────────

@pytest.mark.parametrize("caso", ["misura_altro_telefono", "misura_di_un_altro_account", "misura_inesistente",
                                  "stato_altro_telefono", "stato_di_un_altro_account"])
def test_id_estraneo_rifiuta_tutto(amb, caso):
    c = amb["c"]
    tok = _iscrivi(amb, "a@prova.local", "password-a-123", DEV_A)
    tok_b = _iscrivi(amb, "b@prova.local", "password-b-123", DEV_B)
    _misura(c, _h(DEV_A), "Mia", 1.0)
    _nota(c, _h(DEV_A), "Mia nota")
    validi = _tutti(_anteprima(c, DEV_A, tok))
    _misura(c, _h(DEV_A2), "Di un altro telefono", 5.0)
    _misura(c, _h(DEV_B, tok_b), "Di B", 7.0)
    def primo(tabella, tipo, chiave, pref):
        rid = _conta(amb, "SELECT max(id) FROM " + tabella + " WHERE chiave_tipo=%s AND chiave=%s", (tipo, chiave))
        if pref == "m":
            return "m:%d" % rid
        ver = _conta(amb, "SELECT COALESCE((EXTRACT(EPOCH FROM quando) * 1000000)::bigint, 0) "
                          "FROM stato_fenomeni WHERE id=%s", (rid,))
        return "s:%d@%d" % (rid, ver)
    uid_b = _uid(amb, "b@prova.local")
    estraneo = {"misura_altro_telefono": lambda: primo("misure_banco", "device", DEV_A2, "m"),
                "misura_di_un_altro_account": lambda: primo("misure_banco", "user", uid_b, "m"),
                "misura_inesistente": lambda: "m:999999",
                "stato_altro_telefono": lambda: primo("stato_fenomeni", "device", DEV_A2, "s"),
                "stato_di_un_altro_account": lambda: primo("stato_fenomeni", "user", uid_b, "s")}[caso]()
    r = _si(c, DEV_A, tok, validi + [estraneo])
    assert r.status_code == 409 and r.get_json()["codice"] == "voci_non_valide"
    # niente spostato, nemmeno i dati validi (Quaderno compreso); l'estraneo è dov'era
    assert _profilo(c, _h(DEV_A, tok)) == [] and _stati(c, _h(DEV_A, tok)) == [] and _titoli(c, _h(DEV_A, tok)) == []
    assert _righe(amb, "misure_banco", "device", DEV_A2) == 1 and _righe(amb, "stato_fenomeni", "device", DEV_A2) == 1
    assert _righe(amb, "misure_banco", "user", uid_b) == 1 and _righe(amb, "stato_fenomeni", "user", uid_b) == 1


def test_id_del_banco_malformati(amb):
    c = amb["c"]
    tok = _iscrivi(amb, "a@prova.local", "password-a-123", DEV_A)
    _misura(c, _h(DEV_A), "x", 1.0)
    for x in ("m:abc", "m:", "s:12", "s:x@1", "s:1@", "s:@5"):
        assert _si(c, DEV_A, tok, [x]).status_code == 400, x
    assert _righe(amb, "misure_banco", "device", DEV_A) == 1


def test_errore_a_meta_non_sposta_niente(amb, monkeypatch):
    """L'UPDATE delle misure fallisce DOPO quello del Quaderno: si annulla tutto (una transazione)."""
    import routes.quaderno_unico as quaderno_unico
    c = amb["c"]
    tok = _iscrivi(amb, "a@prova.local", "password-a-123", DEV_A)
    _nota(c, _h(DEV_A), "Nota")
    _misura(c, _h(DEV_A), "pH", 3.2)
    d = _anteprima(c, DEV_A, tok)
    originale = quaderno_unico._conn

    class _Cur:
        def __init__(self, cur):
            self._c = cur

        def execute(self, sql, params=None):
            if sql.lstrip().startswith("UPDATE misure_banco"):
                raise RuntimeError("errore simulato del database")
            return self._c.execute(sql, params)

        def __getattr__(self, nome):
            return getattr(self._c, nome)

    class _Conn:
        def __init__(self, conn):
            self._k = conn

        def cursor(self):
            return _Cur(self._k.cursor())

        def __getattr__(self, nome):
            return getattr(self._k, nome)

    monkeypatch.setattr(quaderno_unico, "_conn", lambda: (lambda cp: (_Conn(cp[0]), cp[1]))(originale()))
    assert _si(c, DEV_A, tok, _tutti(d)).status_code == 500
    monkeypatch.setattr(quaderno_unico, "_conn", originale)
    assert _titoli(c, _h(DEV_A)) == ["Nota"] and _profilo(c, _h(DEV_A, tok)) == []
    assert _righe(amb, "misure_banco", "device", DEV_A) == 1
    assert _si(c, DEV_A, tok, _tutti(d)).get_json()["spostate_misure"] == 1


# ── 6. cancellazione dell'account ──────────────────────────────────────────────────────

def test_cancellazione_toglie_le_misure_spostate_e_lascia_quelle_rimaste_sul_telefono(amb, monkeypatch):
    import auth
    c = amb["c"]
    _misura(c, _h(DEV_A), "Spostata col sì", 1.0)
    tok = _iscrivi(amb, "a@prova.local", "password-a-123", DEV_A)
    uid = _uid(amb, "a@prova.local")
    assert _si(c, DEV_A, tok, _tutti(_anteprima(c, DEV_A, tok))).get_json()["spostate_misure"] == 1
    _misura(c, _h(DEV_A, tok), "Da collegato", 2.0)
    _misura(c, _h(DEV_X), "Anonima lasciata sul telefono", 3.0)   # A ha detto «no» su X
    tok_b = _iscrivi(amb, "b@prova.local", "password-b-123", DEV_B)
    _misura(c, _h(DEV_B, tok_b), "Di B", 4.0)
    assert _righe(amb, "misure_banco", "user", uid) == 2 and _righe(amb, "stato_fenomeni", "user", uid) == 2
    r = c.delete("/v1/auth/cancella-account", json={"password": "password-a-123", "lang": "it"},
                 headers={"Authorization": "Bearer " + tok})
    assert r.status_code == 200 and r.get_json()["messaggio"] == cancellazione_account.testo("ok", "it")
    assert _righe(amb, "misure_banco", "user", uid) == 0 and _righe(amb, "stato_fenomeni", "user", uid) == 0
    assert _righe(amb, "misure_banco", "device", DEV_X) == 1          # mai spostata: resta (lo dice il testo)
    assert _profilo(c, _h(DEV_B, tok_b)) == [] and _stati(c, _h(DEV_B, tok_b)) == [("Di B", "misurato", 4.0)]
    # il sì di un account appena cancellato (token verificato un attimo prima): 401, niente scritto
    d = {"ids": [], "ids_banco": ["m:%d" % _conta(amb, "SELECT id FROM misure_banco WHERE chiave=%s", (DEV_X,))]}
    assert _si(c, DEV_X, tok, _tutti(d)).status_code == 401
    monkeypatch.setattr(auth, "_utente_da_token", lambda t: int(uid))
    r = _si(c, DEV_X, tok, _tutti(d))
    assert r.status_code == 401 and r.get_json()["codice"] == "account_non_attivo"
    assert _righe(amb, "misure_banco", "device", DEV_X) == 1 and _righe(amb, "misure_banco", "user", uid) == 0


# ── 7. due «sì» simultanei dallo stesso account, da due telefoni, sullo stesso fenomeno ─

def _pausa_dopo(quaderno_unico, monkeypatch, frammento, nome_thread, fermo, riparti):
    """Il thread `nome_thread` si ferma DENTRO la sua transazione subito dopo l'istruzione che
    contiene `frammento` (i lucchetti presi fin lì restano); gli altri thread passano."""
    import threading
    originale = quaderno_unico._conn

    class _Cur:
        def __init__(self, cur):
            self._c = cur

        def execute(self, sql, params=None):
            r = self._c.execute(sql, params)
            if threading.current_thread().name == nome_thread and frammento in sql:
                fermo.set()
                assert riparti.wait(10)
            return r

        def __getattr__(self, n):
            return getattr(self._c, n)

    class _Conn:
        def __init__(self, k):
            self._k = k

        def cursor(self):
            return _Cur(self._k.cursor())

        def __getattr__(self, n):
            return getattr(self._k, n)

    def conn():
        k, pooled = originale()
        return _Conn(k), pooled
    monkeypatch.setattr(quaderno_unico, "_conn", conn)


@pytest.mark.parametrize("gia_sull_account", [False, True])
def test_due_si_simultanei_stesso_fenomeno_nessun_500_nessun_dato_perso(amb, monkeypatch, gia_sull_account):
    """Telefono 1 e telefono 2, stesso account, ognuno con lo stesso fenomeno anonimo. Il sì del
    telefono 1 si ferma dopo aver letto (e bloccato) lo stato dell'account; parte il sì del
    telefono 2. Prima: il secondo rinominava la sua riga sull'account e falliva sul vincolo
    UNIQUE (chiave_tipo, chiave, fenomeno) → 500. Ora i due sì dello stesso account si mettono in
    fila (lucchetto per account): il secondo aspetta, poi vede la riga del primo e la unisce."""
    import threading
    import routes.quaderno_unico as quaderno_unico
    c = amb["c"]
    tok = _iscrivi(amb, "a@prova.local", "password-a-123", DEV_A)
    tok2 = _accedi(amb, "a@prova.local", "password-a-123", DEV_A2)
    uid = _uid(amb, "a@prova.local")
    if gia_sull_account:
        _misura(c, _h(DEV_A, tok), "Acidità", 0.5)
    _misura(c, _h(DEV_A), "Acidità", 1.0)
    _misura(c, _h(DEV_A2), "Acidità", 2.0)
    d1, d2 = _anteprima(c, DEV_A, tok), _anteprima(c, DEV_A2, tok2)
    fermo, riparti = threading.Event(), threading.Event()
    _pausa_dopo(quaderno_unico, monkeypatch, "WHERE chiave_tipo='user' AND chiave=%s AND fenomeno",
                "si-1", fermo, riparti)
    esiti = {}
    t1 = threading.Thread(name="si-1", target=lambda: esiti.update(
        uno=amb["app"].test_client().post("/v1/quaderno2/dispositivo/sposta", headers=_h(DEV_A, tok),
                                           json={"ids": _tutti(d1)})))
    t2 = threading.Thread(name="si-2", target=lambda: esiti.update(
        due=amb["app"].test_client().post("/v1/quaderno2/dispositivo/sposta", headers=_h(DEV_A2, tok2),
                                           json={"ids": _tutti(d2)})))
    t1.start()
    assert fermo.wait(10)
    t2.start()
    t2.join(1.5)
    assert t2.is_alive(), "il secondo sì doveva aspettare il primo"
    riparti.set()
    t1.join(15); t2.join(15)
    assert not t1.is_alive() and not t2.is_alive()
    for k in ("uno", "due"):
        r = esiti[k]
        assert r.status_code == 200, (k, r.status_code, r.get_json())
        assert r.get_json()["spostate_misure"] == 1 and r.get_json()["spostati_stati"] == 1
    # nessun dato perso: le misure (storico) ci sono tutte; dello stato resta UNA riga, la più recente
    attese = 3 if gia_sull_account else 2
    assert _righe(amb, "misure_banco", "user", uid) == attese
    assert _righe(amb, "misure_banco", "device", DEV_A) == 0 and _righe(amb, "misure_banco", "device", DEV_A2) == 0
    assert _conta(amb, "SELECT count(*) FROM stato_fenomeni WHERE fenomeno='Acidità'") == 1
    assert _stati(c, _h(DEV_A, tok)) == [("Acidità", "misurato", 2.0)]


def test_conflitto_residuo_sul_vincolo_unico_da_409_riprova(amb, monkeypatch):
    """Rete di sicurezza: se tra la lettura e lo spostamento lo STESSO account scrive lo stesso
    fenomeno da un altro telefono (/v1/misura, fuori dal lucchetto del sì), lo spostamento urta il
    vincolo unico. Risposta 409 «riprova», tutto annullato, niente perso; il sì ripetuto riesce."""
    import threading
    import routes.quaderno_unico as quaderno_unico
    c = amb["c"]
    tok = _iscrivi(amb, "a@prova.local", "password-a-123", DEV_A)
    uid = _uid(amb, "a@prova.local")
    _misura(c, _h(DEV_A), "Acidità", 1.0)
    d = _anteprima(c, DEV_A, tok)
    fermo, riparti = threading.Event(), threading.Event()
    conn_vera = quaderno_unico._conn
    _pausa_dopo(quaderno_unico, monkeypatch, "WHERE chiave_tipo='user' AND chiave=%s AND fenomeno",
                "si-1", fermo, riparti)
    esiti = {}
    t = threading.Thread(name="si-1", target=lambda: esiti.update(r=amb["app"].test_client().post(
        "/v1/quaderno2/dispositivo/sposta", headers=_h(DEV_A, tok), json={"ids": _tutti(d)})))
    t.start()
    assert fermo.wait(10)
    # intanto l'account scrive lo stesso fenomeno da un altro telefono (commit). Scrittura diretta:
    # /v1/banco/salva qui aspetterebbe la fine del sì (il suo CREATE INDEX IF NOT EXISTS vuole un
    # lucchetto sulla tabella che il sì sta modificando), quindi non arriverebbe nel mezzo.
    k = amb["nuova"]()
    k.cursor().execute("INSERT INTO stato_fenomeni (chiave_tipo, chiave, fenomeno, stato, valore, quando) "
                       "VALUES ('user', %s, 'Acidità', 'misurato', 5.0, NOW())", (uid,))
    k.commit(); k.close()
    riparti.set()
    t.join(15)
    r = esiti["r"]
    assert r.status_code == 409 and r.get_json()["codice"] == "riprova", r.get_json()
    assert "token" not in str(r.get_json()).lower()
    assert _righe(amb, "misure_banco", "device", DEV_A) == 1 and _righe(amb, "stato_fenomeni", "device", DEV_A) == 1
    monkeypatch.setattr(quaderno_unico, "_conn", conn_vera)
    r = _si(c, DEV_A, tok, _tutti(d))
    assert r.status_code == 200 and r.get_json()["spostate_misure"] == 1, r.get_json()
    assert _righe(amb, "misure_banco", "user", uid) == 1
    assert _conta(amb, "SELECT count(*) FROM stato_fenomeni WHERE fenomeno='Acidità'") == 1
    assert _stati(c, _h(DEV_A, tok)) == [("Acidità", "misurato", 5.0)]     # vince la più recente
