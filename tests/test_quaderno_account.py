"""Quaderno sull'account (PR quaderno-account, proposta P1 della PR #834): le API.

Prima: le pagine del Quaderno mandavano solo X-Device-Id, quindi il Quaderno era del DISPOSITIVO
anche con l'account: su un altro telefono era vuoto, dopo «Esci» restava visibile, la
cancellazione dell'account non lo toccava.
Dopo, regola unica:
  - collegato (X-Token valido) → il Quaderno è dell'account, letto e scritto da qualunque
    dispositivo (il backend lo faceva già: routes/stato._chiave_utente; ora le pagine mandano il token);
  - anonimo → resta sul dispositivo, come prima;
  - le voci scritte SENZA accesso su un telefono NON passano da sole all'account di chi accede
    (revisore 23/12, giro 2: telefono condiviso). Passano solo con il sì esplicito:
    POST /v1/quaderno2/dispositivo/sposta (token nell'intestazione, corpo JSON, stesso sito),
    idempotente, una transazione col blocco contro la cancellazione in corso;
  - dopo «Esci» (il telefono non manda più il token) il dispositivo non vede più il Quaderno
    dell'account;
  - cancellazione dell'account → via anche le voci del Quaderno dell'account (già nella
    transazione esistente: cancellazione_account.TABELLE_CHIAVE_UTENTE).
Il food cost di Planner e Menu usa il listino dell'identità: i prezzi sull'account restano
presenti da ogni telefono (se la chiamata manda il token, come ora fanno le pagine).

Postgres VERO usa-e-getta (tests/quaderno_account_ambiente.py), email simulata, nessuna AI."""
import pytest

import cancellazione_account
import routes.stato as stato
from quaderno_account_ambiente import pg_q, nuovo_db, collega, DEV_A, DEV_A2, DEV_B  # noqa: F401
from salvataggi_ambiente import link_conferma

DEV_X = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"   # telefono condiviso


@pytest.fixture
def amb(pg_q, monkeypatch):  # noqa: F811
    nuova, dsn = nuovo_db(pg_q)
    app, posta = collega(monkeypatch, nuova, dsn, "http://localhost")
    return {"c": app.test_client(), "posta": posta, "nuova": nuova, "app": app}


def _h(dev=None, tok=None):
    h = {}
    if dev:
        h["X-Device-Id"] = dev
    if tok:
        h["X-Token"] = tok
    return h


def _iscrivi(amb, email, pw, dev):
    c = amb["c"]
    r = c.post("/v1/auth/registra", json={"email": email, "password": pw, "lang": "it"},
               headers={"X-Device-Id": dev})
    assert r.status_code == 200, r.get_json()
    link = link_conferma(amb["posta"], email)
    r = c.post("/v1/auth/verifica-email", json={"token": link.split("verifica=")[1]},
               headers={"X-Device-Id": dev})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["token"]


def _accedi(amb, email, pw, dev):
    r = amb["c"].post("/v1/auth/login", json={"email": email, "password": pw}, headers={"X-Device-Id": dev})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["token"]


def _nota(c, h, titolo):
    r = c.post("/v1/quaderno2/salva", headers=h, json={
        "porta": "quaderno", "funzione": "appunto", "tipo": "nota", "titolo": titolo,
        "stato_input": {}, "stato_output": {"testo": "testo " + titolo}})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["id"]


def _titoli(c, h):
    r = c.get("/v1/quaderno2/lista", headers=h)
    assert r.status_code == 200, r.get_json()
    return sorted(x["titolo"] for x in r.get_json()["record"])


def _prezzo(c, h, ing, pk):
    r = c.post("/v1/listino", headers=h, json={"ingrediente": ing, "prezzo_kg": pk})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["id"]


def _listino(c, h):
    return {v["ingrediente"]: v["prezzo_kg"] for v in c.get("/v1/listino", headers=h).get_json()["voci"]}


def _dispositivo(c, dev, tok):
    r = c.get("/v1/quaderno2/dispositivo", headers=_h(dev, tok))
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def _si(c, dev, tok, ids=None, **altro):
    """Il «Sì, sono mie: spostale» della pagina: ids = quelli dell'anteprima mostrata."""
    if ids is None:
        ids = _dispositivo(c, dev, tok)["ids"]
    h = dict(_h(dev, tok), **altro.get("headers", {}))
    return c.post("/v1/quaderno2/dispositivo/sposta", headers=h, json={"ids": ids})


def _esito(r):
    j = r.get_json()
    return {k: j[k] for k in ("ok", "spostate") if k in j}


def _conta(amb, sql, params=()):
    c = amb["nuova"]()
    cur = c.cursor()
    cur.execute(sql, params)
    n = cur.fetchone()[0]
    c.close()
    return n


# ── 1. due dispositivi, stesso account: stesso Quaderno ─────────────────────────

def test_due_dispositivi_stesso_account_vedono_e_modificano_lo_stesso_quaderno(amb):
    c = amb["c"]
    tok1 = _iscrivi(amb, "a@prova.local", "password-a-123", DEV_A)
    tok2 = _accedi(amb, "a@prova.local", "password-a-123", DEV_A2)
    rid = _nota(c, _h(DEV_A, tok1), "Scritta dal telefono 1")
    _prezzo(c, _h(DEV_A, tok1), "riso", 4.0)
    # il telefono 2 legge, apre, modifica
    assert _titoli(c, _h(DEV_A2, tok2)) == ["Prezzo: riso", "Scritta dal telefono 1"]
    assert c.get("/v1/quaderno2/" + rid, headers=_h(DEV_A2, tok2)).get_json()["record"]["titolo"] \
        == "Scritta dal telefono 1"
    r = c.post("/v1/quaderno2/%s/aggiorna" % rid, headers=_h(DEV_A2, tok2), json={"titolo": "Modificata dal 2"})
    assert r.get_json() == {"ok": True, "aggiornati": 1}
    assert _listino(c, _h(DEV_A2, tok2)) == {"riso": 4.0}
    # e il telefono 1 vede la modifica
    assert _titoli(c, _h(DEV_A, tok1)) == ["Modificata dal 2", "Prezzo: riso"]
    # tutto è sull'account, niente sul dispositivo
    assert _conta(amb, "SELECT count(*) FROM quaderno_record WHERE chiave_tipo='device'") == 0
    assert _titoli(c, _h(DEV_A)) == [] and _titoli(c, _h(DEV_A2)) == []


# ── 2. anonimo, poi accesso: le voci passano sull'account SOLO col sì ──────────

def test_all_accesso_niente_si_sposta_da_solo_poi_col_si_tutto_insieme(amb):
    c = amb["c"]
    _nota(c, _h(DEV_A), "Anonima 1")
    _nota(c, _h(DEV_A), "Anonima 2")
    _prezzo(c, _h(DEV_A), "burro", 9.0)
    r = c.post("/v1/misura-sensoriale", headers=_h(DEV_A), json={"ingrediente": "pomodoro", "asse": "acido", "valore": 6})
    assert r.status_code == 200, r.get_json()
    r = c.post("/v1/esperimento/completa", headers=_h(DEV_A), json={"fenomeno_id": "fen-acidita", "esito": "ok"})
    assert r.status_code == 200, r.get_json()
    ids_prima = sorted(x["id"] for x in c.get("/v1/quaderno2/lista", headers=_h(DEV_A)).get_json()["record"])

    tok = _iscrivi(amb, "a@prova.local", "password-a-123", DEV_A)
    # niente spostato all'accesso: l'account è vuoto, il telefono ha ancora le sue 5 voci
    assert _titoli(c, _h(DEV_A, tok)) == []
    assert _conta(amb, "SELECT count(*) FROM quaderno_record WHERE chiave_tipo='device' AND chiave=%s", (DEV_A,)) == 5
    d = _dispositivo(c, DEV_A, tok)
    assert d["n"] == 5 and len(d["voci"]) == 5 and d["altre"] == 0
    assert {v["titolo"] for v in d["voci"]} >= {"Anonima 1", "Anonima 2", "Prezzo: burro"}
    # «Sì, sono mie»: stesse righe (stessi id), ora dell'account
    r = _si(c, DEV_A, tok)
    assert r.status_code == 200 and r.get_json() == {"ok": True, "spostate": 5, "spostate_misure": 0, "spostati_stati": 0, "restanti": 0}
    ids_dopo = sorted(x["id"] for x in c.get("/v1/quaderno2/lista", headers=_h(DEV_A, tok)).get_json()["record"])
    assert ids_dopo == ids_prima
    assert _titoli(c, _h(DEV_A)) == []
    assert _listino(c, _h(DEV_A, tok)) == {"burro": 9.0}
    assert "acido" in c.get("/v1/misure-sensoriali/pomodoro", headers=_h(DEV_A, tok)).get_json()["misure"]
    tok2 = _accedi(amb, "a@prova.local", "password-a-123", DEV_A2)
    assert _titoli(c, _h(DEV_A2, tok2)) == _titoli(c, _h(DEV_A, tok))


def test_telefono_condiviso_le_voci_di_a_non_passano_a_b(amb):
    """A scrive da anonimo sul telefono condiviso X; B accede da X: le voci NON passano a B senza
    il sì. B dice no: restano sul telefono. Poi A accede da X e dice sì: passano ad A."""
    c = amb["c"]
    _iscrivi(amb, "a@prova.local", "password-a-123", DEV_A)
    _iscrivi(amb, "b@prova.local", "password-b-123", DEV_B)
    _nota(c, _h(DEV_X), "Ricetta segreta di A")
    _prezzo(c, _h(DEV_X), "zafferano", 5000)
    tok_b = _accedi(amb, "b@prova.local", "password-b-123", DEV_X)
    assert _titoli(c, _h(DEV_X, tok_b)) == []                        # B non vede le voci di A
    assert _listino(c, _h(DEV_X, tok_b)) == {}
    assert _dispositivo(c, DEV_X, tok_b)["n"] == 2                   # gli viene solo chiesto
    # B dice «no»: la pagina lo ricorda, il server non tocca niente
    assert _conta(amb, "SELECT count(*) FROM quaderno_record WHERE chiave_tipo='device' AND chiave=%s", (DEV_X,)) == 2
    # B esce; A accede dallo stesso telefono e dice sì
    tok_a = _accedi(amb, "a@prova.local", "password-a-123", DEV_X)
    assert _esito(_si(c, DEV_X, tok_a)) == {"ok": True, "spostate": 2}
    assert _titoli(c, _h(DEV_X, tok_a)) == ["Prezzo: zafferano", "Ricetta segreta di A"]
    tok_b2 = _accedi(amb, "b@prova.local", "password-b-123", DEV_B)
    assert _titoli(c, _h(DEV_B, tok_b2)) == [] and _titoli(c, _h(DEV_X, tok_b)) == []
    assert _dispositivo(c, DEV_X, tok_b)["n"] == 0


def test_sposta_e_idempotente_e_chiede_di_nuovo_per_voci_nuove(amb):
    c = amb["c"]
    tok = _iscrivi(amb, "a@prova.local", "password-a-123", DEV_A)
    _nota(c, _h(DEV_A), "Prima")
    d1 = _dispositivo(c, DEV_A, tok)
    assert _si(c, DEV_A, tok, d1["ids"]).get_json() == {"ok": True, "spostate": 1, "spostate_misure": 0, "spostati_stati": 0, "restanti": 0}
    # ripetuto (doppio clic, rete che riprova): niente doppioni, niente errore
    assert _si(c, DEV_A, tok, d1["ids"]).get_json() == {"ok": True, "spostate": 0, "spostate_misure": 0, "spostati_stati": 0, "restanti": 0}
    assert _conta(amb, "SELECT count(*) FROM quaderno_record") == 1
    # una voce nuova scritta da anonimo: nuova domanda, nuova firma (un «no» di prima non vale)
    _nota(c, _h(DEV_A), "Dopo l'uscita, da anonimo")
    d = _dispositivo(c, DEV_A, tok)
    assert d["n"] == 1 and d["firma"] != d1["firma"]
    assert _esito(_si(c, DEV_A, tok, d["ids"])) == {"ok": True, "spostate": 1}


def test_voce_creata_tra_anteprima_e_si_resta_sul_telefono(amb):
    """Giro 3 (revisore 23/12): si spostano SOLO gli id dell'anteprima confermata. Una voce
    anonima nata dopo l'anteprima resta sul telefono e la domanda si rifà solo per lei."""
    c = amb["c"]
    tok = _iscrivi(amb, "a@prova.local", "password-a-123", DEV_A)
    _nota(c, _h(DEV_A), "Vista nell'anteprima")
    anteprima = _dispositivo(c, DEV_A, tok)
    assert anteprima["n"] == 1
    nuova = _nota(c, _h(DEV_A), "Nata dopo l'anteprima")        # un'altra scheda, un altro utente…
    r = _si(c, DEV_A, tok, anteprima["ids"])
    assert r.get_json() == {"ok": True, "spostate": 1, "spostate_misure": 0, "spostati_stati": 0, "restanti": 1}
    assert _titoli(c, _h(DEV_A, tok)) == ["Vista nell'anteprima"]
    assert _titoli(c, _h(DEV_A)) == ["Nata dopo l'anteprima"]
    d = _dispositivo(c, DEV_A, tok)
    assert d["n"] == 1 and d["ids"] == [nuova]                     # la domanda solo per lei


@pytest.mark.parametrize("caso", ["altro_dispositivo", "di_un_altro_account", "inesistente"])
def test_id_non_anonimo_di_questo_telefono_rifiuta_tutto(amb, caso):
    c = amb["c"]
    tok = _iscrivi(amb, "a@prova.local", "password-a-123", DEV_A)
    tok_b = _iscrivi(amb, "b@prova.local", "password-b-123", DEV_B)
    _nota(c, _h(DEV_A), "Mia, anonima")
    validi = _dispositivo(c, DEV_A, tok)["ids"]
    estraneo = {"altro_dispositivo": lambda: _nota(c, _h(DEV_A2), "Di un altro telefono"),
                "di_un_altro_account": lambda: _nota(c, _h(DEV_B, tok_b), "Di B"),
                "inesistente": lambda: "qr-" + "0" * 24}[caso]()
    r = _si(c, DEV_A, tok, validi + [estraneo])
    assert r.status_code == 409 and r.get_json()["codice"] == "voci_non_valide"
    # niente spostato, nemmeno la voce valida; l'estranea è dov'era
    assert _titoli(c, _h(DEV_A, tok)) == [] and _titoli(c, _h(DEV_A)) == ["Mia, anonima"]
    if caso == "altro_dispositivo":
        assert _titoli(c, _h(DEV_A2)) == ["Di un altro telefono"]
    if caso == "di_un_altro_account":
        assert _titoli(c, _h(DEV_B, tok_b)) == ["Di B"]


def test_ids_malformati(amb):
    c = amb["c"]
    tok = _iscrivi(amb, "a@prova.local", "password-a-123", DEV_A)
    _nota(c, _h(DEV_A), "x")
    for corpo in ({}, {"ids": []}, {"ids": "qr-1"}, {"ids": [1, 2]}, {"firma": "vecchio formato"}):
        r = c.post("/v1/quaderno2/dispositivo/sposta", headers=_h(DEV_A, tok), json=corpo)
        assert r.status_code == 400, corpo
    assert _conta(amb, "SELECT count(*) FROM quaderno_record WHERE chiave_tipo='device'") == 1


def test_sposta_protetto(amb):
    """Solo con il token nell'intestazione (non nel corpo), corpo JSON, stesso sito."""
    c = amb["c"]
    tok = _iscrivi(amb, "a@prova.local", "password-a-123", DEV_A)
    _nota(c, _h(DEV_A), "Anonima")
    ids = _dispositivo(c, DEV_A, tok)["ids"]
    r = c.post("/v1/quaderno2/dispositivo/sposta", headers=_h(DEV_A), json={"ids": ids, "token": tok})
    assert r.status_code == 401                                    # token nel corpo: no
    r = c.post("/v1/quaderno2/dispositivo/sposta", headers=_h(DEV_A, tok), data="ids=" + ids[0],
               content_type="application/x-www-form-urlencoded")
    assert r.status_code == 415                                    # modulo HTML da un altro sito: no
    r = _si(c, DEV_A, tok, ids, headers={"Origin": "https://sito-altrui.example"})
    assert r.status_code == 403
    assert c.get("/v1/quaderno2/dispositivo", headers=_h(DEV_A)).status_code == 401
    assert _conta(amb, "SELECT count(*) FROM quaderno_record WHERE chiave_tipo='device'") == 1
    r = _si(c, DEV_A, tok, ids, headers={"Origin": "http://localhost"})
    assert _esito(r) == {"ok": True, "spostate": 1}


def test_anteprima_e_si_anche_senza_le_tabelle_del_banco(amb):
    """misure_banco e stato_fenomeni nascono al primo uso: su un database dove non esistono
    l'anteprima e il sì funzionano lo stesso (solo Quaderno). E al login non c'è più nessuna
    unione automatica (PR misure-consenso)."""
    c = amb["c"]
    for t in ("misure_banco", "stato_fenomeni"):
        assert _conta(amb, "SELECT count(*) FROM information_schema.tables WHERE table_name=%s", (t,)) == 0
    assert not hasattr(stato, "merge_device_su_utente")
    _nota(c, _h(DEV_A), "Unica")
    tok = _iscrivi(amb, "a@prova.local", "password-a-123", DEV_A)
    assert _titoli(c, _h(DEV_A, tok)) == [] and _titoli(c, _h(DEV_A)) == ["Unica"]
    d = _dispositivo(c, DEV_A, tok)
    assert d["n"] == 1 and d["totale"] == 1 and d["ids_banco"] == [] and d["misure"]["n"] == 0
    assert _esito(_si(c, DEV_A, tok)) == {"ok": True, "spostate": 1}


def test_sposta_fallito_non_perde_niente(amb, monkeypatch):
    import routes.quaderno_unico as quaderno_unico
    c = amb["c"]
    tok = _iscrivi(amb, "a@prova.local", "password-a-123", DEV_A)
    _nota(c, _h(DEV_A), "Da non perdere")
    ids = _dispositivo(c, DEV_A, tok)["ids"]
    originale = quaderno_unico._conn

    class _Cur:                                 # l'UPDATE dello spostamento fallisce
        def __init__(self, cur):
            self._c = cur

        def execute(self, sql, params=None):
            if sql.lstrip().startswith("UPDATE quaderno_record"):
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

    def conn_che_fallisce():
        conn, pooled = originale()
        return _Conn(conn), pooled
    monkeypatch.setattr(quaderno_unico, "_conn", conn_che_fallisce)
    assert _si(c, DEV_A, tok, ids).status_code == 500
    monkeypatch.setattr(quaderno_unico, "_conn", originale)
    assert _titoli(c, _h(DEV_A)) == ["Da non perdere"] and _titoli(c, _h(DEV_A, tok)) == []
    assert _esito(_si(c, DEV_A, tok, ids)) == {"ok": True, "spostate": 1}


# ── 2b. chi era GIÀ collegato prima di questa PR ────────────────────────────────

def test_chi_era_gia_collegato_non_ha_spostamenti_automatici_ma_la_domanda(amb):
    """Prima di questa PR le pagine, anche da collegato, salvavano col solo X-Device-Id. Niente
    spostamento alla prima richiesta col token (giro 2): vale la domanda, come per tutti."""
    c = amb["c"]
    tok = _iscrivi(amb, "a@prova.local", "password-a-123", DEV_A)
    _nota(c, _h(DEV_A), "Salvata da collegato, prima della PR")
    _prezzo(c, _h(DEV_A), "riso", 4.0)
    r = c.post("/v1/planner/genera", headers=_h(DEV_A, tok),
               json={"giorni": 2, "slot": ["primo"], "no_ripeti_giorni": 1, "mese": 7})
    assert r.get_json()["analisi"]["food_cost_piatti_prezzo_tuo"] == 0      # non presi senza il sì
    assert _titoli(c, _h(DEV_A, tok)) == []
    assert _conta(amb, "SELECT count(*) FROM quaderno_record WHERE chiave_tipo='device'") == 2
    assert _dispositivo(c, DEV_A, tok)["n"] == 2
    assert _si(c, DEV_A, tok).get_json()["spostate"] == 2
    r = c.post("/v1/planner/genera", headers=_h(DEV_A, tok),
               json={"giorni": 2, "slot": ["primo"], "no_ripeti_giorni": 1, "mese": 7})
    assert r.get_json()["analisi"]["food_cost_piatti_prezzo_tuo"] == 2


def test_sposta_non_scrive_su_un_account_cancellato(amb, monkeypatch):
    import auth
    c = amb["c"]
    tok = _iscrivi(amb, "a@prova.local", "password-a-123", DEV_B)
    uid = _conta(amb, "SELECT id FROM utenti WHERE email='a@prova.local'")
    _nota(c, _h(DEV_A), "Anonima")
    ids = _dispositivo(c, DEV_A, tok)["ids"]
    r = c.delete("/v1/auth/cancella-account", json={"password": "password-a-123"},
                 headers={"Authorization": "Bearer " + tok})
    assert r.status_code == 200
    assert _si(c, DEV_A, tok, ids).status_code == 401              # token non più valido
    # corsa: token verificato un attimo PRIMA della cancellazione → il blocco dell'account ferma tutto
    monkeypatch.setattr(auth, "_utente_da_token", lambda t: uid)
    r = _si(c, DEV_A, tok, ids)
    assert r.status_code == 401 and r.get_json()["codice"] == "account_non_attivo"
    assert _titoli(c, _h(DEV_A)) == ["Anonima"]
    assert _conta(amb, "SELECT count(*) FROM quaderno_record WHERE chiave_tipo='user'") == 0


# ── 3. «Esci»: il dispositivo non mostra più il Quaderno dell'account ─────────

def test_dopo_esci_il_dispositivo_non_vede_il_quaderno_dell_account(amb):
    c = amb["c"]
    tok = _iscrivi(amb, "a@prova.local", "password-a-123", DEV_A)
    rid = _nota(c, _h(DEV_A, tok), "Dell'account")
    _prezzo(c, _h(DEV_A, tok), "riso", 4.0)
    # «Esci» = la pagina non manda più il token (il server non lo vede più)
    assert _titoli(c, _h(DEV_A)) == []
    assert c.get("/v1/quaderno2/" + rid, headers=_h(DEV_A)).status_code == 404
    assert c.post("/v1/quaderno2/%s/aggiorna" % rid, headers=_h(DEV_A), json={"archiviato": True}).status_code == 404
    assert _listino(c, _h(DEV_A)) == {}
    assert c.get("/v1/misure-sensoriali/riso", headers=_h(DEV_A)).get_json()["misure"] == {}


# ── 4. due account non si vedono ───────────────────────────────────────────────

def test_due_account_non_si_vedono(amb):
    c = amb["c"]
    tok_a = _iscrivi(amb, "a@prova.local", "password-a-123", DEV_A)
    tok_b = _iscrivi(amb, "b@prova.local", "password-b-123", DEV_B)
    rid_a = _nota(c, _h(DEV_A, tok_a), "Di A")
    pid_a = _prezzo(c, _h(DEV_A, tok_a), "riso", 4.0)
    _nota(c, _h(DEV_B, tok_b), "Di B")
    assert _titoli(c, _h(DEV_B, tok_b)) == ["Di B"]
    assert c.get("/v1/quaderno2/" + rid_a, headers=_h(DEV_B, tok_b)).status_code == 404
    assert c.post("/v1/quaderno2/%s/aggiorna" % rid_a, headers=_h(DEV_B, tok_b), json={"archiviato": True}).status_code == 404
    assert c.post("/v1/listino/%s/elimina" % pid_a, headers=_h(DEV_B, tok_b)).status_code == 404
    assert _listino(c, _h(DEV_B, tok_b)) == {}
    # B sul telefono di A (accesso con B): vede il Quaderno di B, non quello di A
    tok_b_su_a = _accedi(amb, "b@prova.local", "password-b-123", DEV_A)
    assert _titoli(c, _h(DEV_A, tok_b_su_a)) == ["Di B"]
    assert _titoli(c, _h(DEV_A, tok_a)) == ["Di A", "Prezzo: riso"]


# ── 5. cancellazione dell'account ──────────────────────────────────────────────

def test_cancellazione_toglie_il_quaderno_dell_account_e_lo_dice(amb):
    c = amb["c"]
    _nota(c, _h(DEV_A), "Anonima poi spostata")
    tok_a = _iscrivi(amb, "a@prova.local", "password-a-123", DEV_A)
    assert _si(c, DEV_A, tok_a).get_json()["spostate"] == 1
    _nota(c, _h(DEV_A, tok_a), "Scritta da collegato")
    _prezzo(c, _h(DEV_A, tok_a), "riso", 4.0)
    tok_b = _iscrivi(amb, "b@prova.local", "password-b-123", DEV_B)
    _nota(c, _h(DEV_B, tok_b), "Di B")
    _nota(c, _h(DEV_A2), "Anonima di un telefono mai collegato")
    uid_a = _conta(amb, "SELECT id FROM utenti WHERE email='a@prova.local'")
    assert _conta(amb, "SELECT count(*) FROM quaderno_record WHERE chiave_tipo='user' AND chiave=%s", (str(uid_a),)) == 3

    r = c.delete("/v1/auth/cancella-account", json={"password": "password-a-123", "lang": "it"},
                 headers={"Authorization": "Bearer " + tok_a})
    assert r.status_code == 200, r.get_json()
    msg = r.get_json()["messaggio"]
    assert msg == cancellazione_account.testo("ok", "it")
    assert "il Quaderno dell'account" in msg.split("NON abbiamo cancellato")[0]
    assert "oggi resta sul dispositivo" not in msg
    assert "lasciate sul telefono, non spostate sull'account" in msg.split("NON abbiamo cancellato")[1]

    assert _conta(amb, "SELECT count(*) FROM quaderno_record WHERE chiave_tipo='user' AND chiave=%s", (str(uid_a),)) == 0
    assert _titoli(c, _h(DEV_A, tok_a)) == [] and _titoli(c, _h(DEV_A)) == []
    assert _titoli(c, _h(DEV_B, tok_b)) == ["Di B"]                               # B intatto
    assert _titoli(c, _h(DEV_A2)) == ["Anonima di un telefono mai collegato"]     # anonimo altrui intatto


@pytest.mark.parametrize("lang,dentro,fuori", [
    ("it", "il Quaderno dell'account", "oggi resta sul dispositivo"),
    ("en", "the account's Notebook", "today it stays on the device"),
    ("es", "el Cuaderno de la cuenta", "hoy se queda en el dispositivo"),
])
def test_messaggio_di_cancellazione_trilingue(lang, dentro, fuori):
    msg = cancellazione_account.testo("ok", lang)
    cancellati, non_cancellati = msg.split({"it": "NON abbiamo cancellato", "en": "We have NOT deleted",
                                            "es": "NO hemos eliminado"}[lang])
    assert dentro in cancellati and fuori not in msg


# ── 6. food cost di Planner e Menu: i tuoi prezzi restano dopo l'accesso ───────

def _planner(c, h):
    r = c.post("/v1/planner/genera", headers=h, json={"giorni": 3, "slot": ["primo"], "no_ripeti_giorni": 1, "mese": 7})
    j = r.get_json()
    assert "errore" not in j, j
    return j["analisi"]


def _fc_menu(c, h):
    r = c.post("/v1/menu/food-cost", headers=h, json={"voci": [{"nome": "Risotto", "ingredienti": [
        {"nome": "riso", "quantita": 320, "unita": "g"}, {"nome": "burro", "quantita": 40, "unita": "g"}]}]})
    return r.get_json()["voci"][0]


def test_prezzi_del_listino_presenti_in_planner_e_menu_prima_e_dopo_l_accesso(amb):
    c = amb["c"]
    # senza listino: prezzi di riferimento (ISMEA), presenti
    a0 = _planner(c, _h(DEV_A))
    assert a0["food_cost_piatti_con_prezzo"] == 3 and a0["food_cost_piatti_prezzo_tuo"] == 0
    assert _fc_menu(c, _h(DEV_A))["fonte"] == "riferimento"
    # da anonimo: il tuo prezzo del riso entra
    _prezzo(c, _h(DEV_A), "riso", 4.0)
    assert _planner(c, _h(DEV_A))["food_cost_piatti_prezzo_tuo"] == 3
    assert _fc_menu(c, _h(DEV_A))["fonte"] == "misto"
    # accesso: il listino resta sul telefono finché non dici sì; poi è dell'account
    tok = _iscrivi(amb, "a@prova.local", "password-a-123", DEV_A)
    assert _planner(c, _h(DEV_A, tok))["food_cost_piatti_prezzo_tuo"] == 0
    assert _si(c, DEV_A, tok).get_json()["spostate"] == 1
    a1 = _planner(c, _h(DEV_A, tok))
    assert a1["food_cost_piatti_prezzo_tuo"] == 3 and "dal tuo listino" in a1["food_cost_fonte"]
    assert _fc_menu(c, _h(DEV_A, tok))["fonte"] == "misto"
    # altro telefono, stesso account
    tok2 = _accedi(amb, "a@prova.local", "password-a-123", DEV_A2)
    assert _planner(c, _h(DEV_A2, tok2))["food_cost_piatti_prezzo_tuo"] == 3
    # dopo «Esci» il telefono torna ai prezzi di riferimento (il listino è dell'account)
    assert _planner(c, _h(DEV_A))["food_cost_piatti_prezzo_tuo"] == 0
    assert _fc_menu(c, _h(DEV_A))["fonte"] == "riferimento"
    # la richiesta del Planner SENZA identità (come la mandava la pagina prima): mai il listino
    assert _planner(c, {})["food_cost_piatti_prezzo_tuo"] == 0
