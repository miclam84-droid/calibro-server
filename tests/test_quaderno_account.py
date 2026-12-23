"""Quaderno sull'account (PR quaderno-account, proposta P1 della PR #834): le API.

Prima: le pagine del Quaderno mandavano solo X-Device-Id, quindi il Quaderno era del DISPOSITIVO
anche con l'account: su un altro telefono era vuoto, dopo «Esci» restava visibile, la
cancellazione dell'account non lo toccava.
Dopo, regola unica:
  - collegato (X-Token valido) → il Quaderno è dell'account, letto e scritto da qualunque
    dispositivo (il backend lo faceva già: routes/stato._chiave_utente; ora le pagine mandano il token);
  - anonimo → resta sul dispositivo, come prima;
  - all'accesso (link di conferma o login) le voci anonime di quel dispositivo passano
    sull'account: una volta, idempotente, nella stessa transazione dell'unione delle misure
    (routes/stato.merge_device_su_utente);
  - dopo «Esci» (il telefono non manda più il token) il dispositivo non vede più il Quaderno
    dell'account;
  - cancellazione dell'account → via anche le voci del Quaderno dell'account (già nella
    transazione esistente: cancellazione_account.TABELLE_CHIAVE_UTENTE).
Il food cost di Planner e Menu usa il listino dell'identità: dopo l'accesso, i prezzi spostati
sull'account restano presenti (se la chiamata manda il token, come ora fanno le pagine).

Postgres VERO usa-e-getta (tests/quaderno_account_ambiente.py), email simulata, nessuna AI."""
import pytest

import cancellazione_account
import routes.stato as stato
from quaderno_account_ambiente import pg_q, nuovo_db, collega, DEV_A, DEV_A2, DEV_B  # noqa: F401
from salvataggi_ambiente import link_conferma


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


# ── 2. anonimo, poi accesso: le voci passano sull'account ──────────────────────

def test_voci_anonime_passano_sull_account_al_link_di_conferma(amb):
    c = amb["c"]
    _nota(c, _h(DEV_A), "Anonima 1")
    _nota(c, _h(DEV_A), "Anonima 2")
    _prezzo(c, _h(DEV_A), "burro", 9.0)
    r = c.post("/v1/misura-sensoriale", headers=_h(DEV_A), json={"ingrediente": "pomodoro", "asse": "acido", "valore": 6})
    assert r.status_code == 200, r.get_json()
    r = c.post("/v1/esperimento/completa", headers=_h(DEV_A), json={"fenomeno_id": "fen-acidita", "esito": "ok"})
    assert r.status_code == 200, r.get_json()
    n_prima = _conta(amb, "SELECT count(*) FROM quaderno_record WHERE chiave_tipo='device' AND chiave=%s", (DEV_A,))
    assert n_prima == 5
    ids_prima = sorted(x["id"] for x in c.get("/v1/quaderno2/lista", headers=_h(DEV_A)).get_json()["record"])

    tok = _iscrivi(amb, "a@prova.local", "password-a-123", DEV_A)
    # stesse righe (stessi id), ora dell'account; il dispositivo da solo non le vede più
    ids_dopo = sorted(x["id"] for x in c.get("/v1/quaderno2/lista", headers=_h(DEV_A, tok)).get_json()["record"])
    assert ids_dopo == ids_prima
    assert _titoli(c, _h(DEV_A)) == []
    assert _listino(c, _h(DEV_A, tok)) == {"burro": 9.0}
    mis = c.get("/v1/misure-sensoriali/pomodoro", headers=_h(DEV_A, tok)).get_json()
    assert "acido" in mis["misure"], mis
    # da un altro telefono con lo stesso account
    tok2 = _accedi(amb, "a@prova.local", "password-a-123", DEV_A2)
    assert _titoli(c, _h(DEV_A2, tok2)) == _titoli(c, _h(DEV_A, tok))
    uid = _conta(amb, "SELECT id FROM utenti WHERE email='a@prova.local'")
    assert _conta(amb, "SELECT count(*) FROM quaderno_record WHERE chiave_tipo='user' AND chiave=%s", (str(uid),)) == 5


def test_unione_al_login_una_volta_e_idempotente(amb):
    c = amb["c"]
    _iscrivi(amb, "a@prova.local", "password-a-123", DEV_B)     # account creato da un altro telefono
    _nota(c, _h(DEV_A), "Prima del login")
    tok = _accedi(amb, "a@prova.local", "password-a-123", DEV_A)
    assert _titoli(c, _h(DEV_A, tok)) == ["Prima del login"]
    # un secondo accesso dallo stesso telefono non duplica e non perde niente
    tok_bis = _accedi(amb, "a@prova.local", "password-a-123", DEV_A)
    assert _titoli(c, _h(DEV_A, tok_bis)) == ["Prima del login"]
    uid = _conta(amb, "SELECT id FROM utenti WHERE email='a@prova.local'")
    assert stato.merge_device_su_utente(DEV_A, uid) == "fatto"       # di nuovo: niente da spostare
    assert _conta(amb, "SELECT count(*) FROM quaderno_record") == 1
    # una voce scritta da anonimo DOPO l'uscita passa all'account al prossimo accesso
    _nota(c, _h(DEV_A), "Dopo l'uscita, da anonimo")
    tok3 = _accedi(amb, "a@prova.local", "password-a-123", DEV_A)
    assert _titoli(c, _h(DEV_A, tok3)) == ["Dopo l'uscita, da anonimo", "Prima del login"]


def test_unione_su_database_senza_misure_banco(amb):
    """Su un database dove nessuno ha mai salvato una misura del banco la tabella misure_banco
    non esiste (nasce al primo uso): prima l'UPDATE su misure_banco faceva fallire tutta l'unione
    e il Quaderno restava sul dispositivo. Ora le tabelle assenti si saltano."""
    c = amb["c"]
    assert _conta(amb, "SELECT count(*) FROM information_schema.tables WHERE table_name='misure_banco'") == 0
    _nota(c, _h(DEV_A), "Unica")
    tok = _iscrivi(amb, "a@prova.local", "password-a-123", DEV_A)
    assert _titoli(c, _h(DEV_A, tok)) == ["Unica"]


def test_unione_annullata_non_perde_niente(amb, monkeypatch):
    """Se l'unione fallisce (errore del database) le voci restano sul dispositivo: nulla si perde,
    e al prossimo accesso riuscito passano sull'account."""
    c = amb["c"]
    _iscrivi(amb, "a@prova.local", "password-a-123", DEV_B)
    _nota(c, _h(DEV_A), "Da non perdere")
    originale = stato._tabella_esiste

    def esplode(cur, nome):
        if nome == "quaderno_record":
            raise RuntimeError("errore simulato del database")
        return originale(cur, nome)
    monkeypatch.setattr(stato, "_tabella_esiste", esplode)
    tok = _accedi(amb, "a@prova.local", "password-a-123", DEV_A)     # il login riesce lo stesso
    assert _titoli(c, _h(DEV_A, tok)) == []
    assert _titoli(c, _h(DEV_A)) == ["Da non perdere"]               # resta sul dispositivo
    monkeypatch.setattr(stato, "_tabella_esiste", originale)
    tok = _accedi(amb, "a@prova.local", "password-a-123", DEV_A)
    assert _titoli(c, _h(DEV_A, tok)) == ["Da non perdere"]


# ── 2b. chi era GIÀ collegato prima di questa PR ────────────────────────────────

def test_chi_era_gia_collegato_ritrova_il_quaderno_alla_prima_richiesta(amb):
    """Prima di questa PR le pagine, anche da collegato, salvavano col solo X-Device-Id: le voci
    di chi è già collegato sono sul DISPOSITIVO e quella persona non rifà l'accesso. Alla prima
    richiesta al Quaderno con token + X-Device-Id passano sull'account (adotta_dispositivo)."""
    c = amb["c"]
    tok = _iscrivi(amb, "a@prova.local", "password-a-123", DEV_A)
    # come salvavano le pagine prima: collegato, ma senza token nella richiesta
    _nota(c, _h(DEV_A), "Salvata da collegato, prima della PR")
    _prezzo(c, _h(DEV_A), "riso", 4.0)
    assert _conta(amb, "SELECT count(*) FROM quaderno_record WHERE chiave_tipo='device'") == 2
    # prima richiesta col token (es. il Planner, prima ancora di aprire il Quaderno)
    r = c.post("/v1/planner/genera", headers=_h(DEV_A, tok),
               json={"giorni": 2, "slot": ["primo"], "no_ripeti_giorni": 1, "mese": 7})
    assert r.get_json()["analisi"]["food_cost_piatti_prezzo_tuo"] == 2
    assert _conta(amb, "SELECT count(*) FROM quaderno_record WHERE chiave_tipo='device'") == 0
    assert _titoli(c, _h(DEV_A, tok)) == ["Prezzo: riso", "Salvata da collegato, prima della PR"]
    # e si ritrovano dall'altro telefono
    tok2 = _accedi(amb, "a@prova.local", "password-a-123", DEV_A2)
    assert _titoli(c, _h(DEV_A2, tok2)) == ["Prezzo: riso", "Salvata da collegato, prima della PR"]


def test_adozione_non_scrive_su_un_account_cancellato(amb):
    import routes.quaderno_unico as quaderno_unico
    c = amb["c"]
    tok = _iscrivi(amb, "a@prova.local", "password-a-123", DEV_B)
    uid = _conta(amb, "SELECT id FROM utenti WHERE email='a@prova.local'")
    _nota(c, _h(DEV_A), "Anonima")
    r = c.delete("/v1/auth/cancella-account", json={"password": "password-a-123"},
                 headers={"Authorization": "Bearer " + tok})
    assert r.status_code == 200
    with amb["app"].test_request_context():
        assert quaderno_unico.adotta_dispositivo(uid, DEV_A) is None
    assert _titoli(c, _h(DEV_A)) == ["Anonima"]                      # resta dov'era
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
    # accesso: il listino passa sull'account e resta presente (con il token)
    tok = _iscrivi(amb, "a@prova.local", "password-a-123", DEV_A)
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
