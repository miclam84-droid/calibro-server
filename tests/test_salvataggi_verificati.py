"""Salvataggi e accesso verificati (criterio di lancio C9, verifica da utente del 23/12): le API.

Postgres VERO, locale e usa-e-getta (fixture `pg`, vedi tests/salvataggi_ambiente.py); email
simulata; nessuna chiamata AI. Saltato se sulla macchina non c'è PostgreSQL.

Cosa resta garantito:
1. Chiedi — conversazioni: si salvano (anche il secondo scambio), si rileggono, si eliminano, solo
   dal loro utente. Prima della correzione elenco/riapertura/secondo scambio davano 500
   (conversazioni.user_id è TEXT, il token dava un intero: «text = integer»).
2. Iscrizione → email → link → sessione; le misure del banco fatte da anonimo passano sull'account
   e si rileggono col token (anche da un altro dispositivo); un altro utente non le vede.
3. Quaderno: si salva, si rilegge, si archivia; un altro dispositivo non vede, non apre e non
   modifica gli appunti altrui. Con l'account (PR quaderno-account) il Quaderno passa sull'account
   (col sì esplicito per le voci scritte prima senza accesso) e si ritrova da un altro telefono (prima restava del DISPOSITIVO: proposta P1 di questa PR).
4. Cancella account: via le conversazioni, le misure e (PR quaderno-account) il Quaderno
   dell'account; i dati di un altro utente intatti.
"""
import pytest

import cancellazione_account
from test_cancella_account import pg  # noqa: F401  (fixture)
from salvataggi_ambiente import nuovo_db, collega, link_conferma

DEV_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
DEV_A2 = "abababab-abab-4bab-8bab-abababababab"   # secondo telefono di A
DEV_B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"


@pytest.fixture
def ambiente(pg, monkeypatch):  # noqa: F811
    nuova = nuovo_db(pg)
    app, posta = collega(monkeypatch, nuova, "http://localhost")
    return {"c": app.test_client(), "posta": posta, "nuova": nuova}


def _iscrivi(amb, email, pw, dev):
    c = amb["c"]
    r = c.post("/v1/auth/registra", json={"email": email, "password": pw, "lang": "it"},
               headers={"X-Device-Id": dev})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["verifica_richiesta"] is True
    link = link_conferma(amb["posta"], email)
    assert link, "nessuna email di conferma (simulata) per " + email
    tok_link = link.split("verifica=")[1]
    r = c.post("/v1/auth/verifica-email", json={"token": tok_link}, headers={"X-Device-Id": dev})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["token"]


def _h(dev=None, tok=None):
    h = {}
    if dev:
        h["X-Device-Id"] = dev
    if tok:
        h["X-Token"] = tok
    return h


def _conta(amb, sql, params=()):
    c = amb["nuova"]()
    cur = c.cursor()
    cur.execute(sql, params)
    n = cur.fetchone()[0]
    c.close()
    return n


# ── 1. Chiedi: conversazioni ─────────────────────────────────────────────────

def test_conversazioni_si_salvano_rileggono_eliminano_solo_dal_proprio_utente(ambiente):
    c = ambiente["c"]
    tok_a = _iscrivi(ambiente, "a@prova.local", "password-a-123", DEV_A)
    tok_b = _iscrivi(ambiente, "b@prova.local", "password-b-123", DEV_B)

    r1 = c.post("/v1/conversazioni/salva", headers=_h(tok=tok_a),
                json={"domanda": "Perché il sour è aspro?", "risposta": "Risposta simulata 1."})
    assert r1.status_code == 200, r1.get_json()
    cid = r1.get_json()["conversazione_id"]
    # secondo scambio nella stessa conversazione: prima della correzione → 500 (UPDATE … user_id = 1)
    r2 = c.post("/v1/conversazioni/salva", headers=_h(tok=tok_a),
                json={"conversazione_id": cid, "domanda": "E con più zucchero?", "risposta": "Risposta simulata 2."})
    assert r2.status_code == 200, r2.get_json()
    assert r2.get_json()["conversazione_id"] == cid

    lista = c.get("/v1/conversazioni", headers=_h(tok=tok_a))
    assert lista.status_code == 200, lista.get_json()
    conv = lista.get_json()["conversazioni"]
    assert [(x["id"], x["n"]) for x in conv] == [(cid, 4)]
    aperta = c.get("/v1/conversazioni/" + cid, headers=_h(tok=tok_a)).get_json()
    assert [m["testo"] for m in aperta["messaggi"]] == [
        "Perché il sour è aspro?", "Risposta simulata 1.", "E con più zucchero?", "Risposta simulata 2."]

    # B non vede, non apre, non elimina, non scrive nella conversazione di A
    assert c.get("/v1/conversazioni", headers=_h(tok=tok_b)).get_json()["conversazioni"] == []
    assert c.get("/v1/conversazioni/" + cid, headers=_h(tok=tok_b)).status_code == 404
    assert c.delete("/v1/conversazioni/" + cid, headers=_h(tok=tok_b)).get_json() == {"eliminata": False}
    r3 = c.post("/v1/conversazioni/salva", headers=_h(tok=tok_b),
                json={"conversazione_id": cid, "domanda": "intrusione", "risposta": "x"})
    assert r3.get_json()["conversazione_id"] != cid          # ne nasce una nuova di B
    assert c.get("/v1/conversazioni/" + cid, headers=_h(tok=tok_a)).get_json()["messaggi"][-1]["testo"] \
        == "Risposta simulata 2."

    # anonimo: non si salva e lo si dice ({saltato: true}), nessun errore
    r4 = c.post("/v1/conversazioni/salva", headers=_h(dev=DEV_A), json={"domanda": "x", "risposta": "y"})
    assert r4.get_json() == {"saltato": True, "motivo": "non loggato"}

    assert c.delete("/v1/conversazioni/" + cid, headers=_h(tok=tok_a)).get_json() == {"eliminata": True}
    assert c.get("/v1/conversazioni", headers=_h(tok=tok_a)).get_json()["conversazioni"] == []


# ── 2. accesso + misure del banco ────────────────────────────────────────────

def _misure(c, h, valori):
    for v in valori:
        r = c.post("/v1/banco/salva", headers=h, json={"fenomeno": "Acidità", "valore": v, "unita": "%"})
        assert r.status_code == 200, r.get_json()


def _profilo(c, h):
    return [(p["fenomeno"], p["misure"]) for p in c.get("/v1/banco/profilo", headers=h).get_json()["profilo"]]


def test_misure_da_anonimo_passano_sull_account_col_si_e_si_rileggono_col_token(ambiente):
    c = ambiente["c"]
    _misure(c, _h(dev=DEV_A), (1.0, 1.1, 1.2))
    assert _profilo(c, _h(dev=DEV_A)) == [("Acidità", 3)]

    tok_a = _iscrivi(ambiente, "a@prova.local", "password-a-123", DEV_A)
    # PR misure-consenso: al link di conferma niente passa da solo; restano sul telefono…
    assert _profilo(c, _h(dev=DEV_A, tok=tok_a)) == []
    assert _profilo(c, _h(dev=DEV_A)) == [("Acidità", 3)]
    # …finché l'utente non dice sì (la stessa domanda del Quaderno)
    d = c.get("/v1/quaderno2/dispositivo", headers=_h(dev=DEV_A, tok=tok_a)).get_json()
    assert d["misure"] == {"n": 3, "fenomeni": ["Acidità"], "altri": 0} and d["stati"] == {"n": 1}
    r = c.post("/v1/quaderno2/dispositivo/sposta", headers=_h(dev=DEV_A, tok=tok_a),
               json={"ids": d["ids"] + d["ids_banco"]})
    assert r.get_json() == {"ok": True, "spostate": 0, "spostate_misure": 3, "spostati_stati": 1, "restanti": 0}
    # col token (come ora /banco/profilo e /scienza) le misure ci sono; col solo X-Device-Id no
    assert _profilo(c, _h(dev=DEV_A, tok=tok_a)) == [("Acidità", 3)]
    assert _profilo(c, _h(dev=DEV_A)) == []
    # stesso account da un altro telefono (accesso con password)
    r = c.post("/v1/auth/login", json={"email": "a@prova.local", "password": "password-a-123"},
               headers={"X-Device-Id": DEV_A2})
    assert r.status_code == 200
    tok_a2 = r.get_json()["token"]
    assert _profilo(c, _h(dev=DEV_A2, tok=tok_a2)) == [("Acidità", 3)]
    # una nuova misura col token va sull'account
    _misure(c, _h(dev=DEV_A2, tok=tok_a2), (1.3,))
    assert _profilo(c, _h(dev=DEV_A, tok=tok_a)) == [("Acidità", 4)]

    # un altro utente non vede niente di A
    tok_b = _iscrivi(ambiente, "b@prova.local", "password-b-123", DEV_B)
    assert _profilo(c, _h(dev=DEV_B, tok=tok_b)) == []
    # password sbagliata: nessuna sessione
    r = c.post("/v1/auth/login", json={"email": "a@prova.local", "password": "sbagliata-123"})
    assert r.status_code == 401 and "token" not in r.get_json()


# ── 3. Quaderno ──────────────────────────────────────────────────────────────

def _nota(c, h, titolo):
    r = c.post("/v1/quaderno2/salva", headers=h, json={
        "porta": "quaderno", "funzione": "appunto", "tipo": "nota", "titolo": titolo,
        "stato_input": {}, "stato_output": {"testo": "testo " + titolo}})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["id"]


def _titoli(c, h):
    return [x["titolo"] for x in c.get("/v1/quaderno2/lista", headers=h).get_json()["record"]]


def test_quaderno_salva_rilegge_archivia_e_passa_sull_account(ambiente):
    c = ambiente["c"]
    rid = _nota(c, _h(dev=DEV_A), "Nota di A")
    assert _titoli(c, _h(dev=DEV_A)) == ["Nota di A"]
    assert c.get("/v1/quaderno2/" + rid, headers=_h(dev=DEV_A)).get_json()["record"]["stato_output"] \
        == {"testo": "testo Nota di A"}

    # un altro dispositivo: non vede, non apre, non archivia
    assert _titoli(c, _h(dev=DEV_B)) == []
    assert c.get("/v1/quaderno2/" + rid, headers=_h(dev=DEV_B)).status_code == 404
    assert c.post("/v1/quaderno2/%s/aggiorna" % rid, headers=_h(dev=DEV_B), json={"archiviato": True}).status_code == 404
    assert _titoli(c, _h(dev=DEV_A)) == ["Nota di A"]

    # accesso (PR quaderno-account): gli appunti del dispositivo NON passano da soli (giro 2:
    # telefono condiviso); passano col sì esplicito. Le pagine, da collegato, mandano il token.
    tok_a = _iscrivi(ambiente, "a@prova.local", "password-a-123", DEV_A)
    assert _titoli(c, _h(dev=DEV_A, tok=tok_a)) == []
    ids = c.get("/v1/quaderno2/dispositivo", headers=_h(dev=DEV_A, tok=tok_a)).get_json()["ids"]
    r = c.post("/v1/quaderno2/dispositivo/sposta", headers=_h(dev=DEV_A, tok=tok_a), json={"ids": ids})
    assert r.get_json() == {"ok": True, "spostate": 1, "spostate_misure": 0, "spostati_stati": 0, "restanti": 0}
    _nota(c, _h(dev=DEV_A, tok=tok_a), "Nota scritta da collegato")
    assert sorted(_titoli(c, _h(dev=DEV_A, tok=tok_a))) == ["Nota di A", "Nota scritta da collegato"]
    assert _titoli(c, _h(dev=DEV_A)) == []          # senza token (dopo «Esci») non si vedono
    assert _conta(ambiente, "SELECT count(*) FROM quaderno_record WHERE chiave_tipo='device'") == 0
    # lo stesso account su un altro telefono li ritrova
    r = c.post("/v1/auth/login", json={"email": "a@prova.local", "password": "password-a-123"},
               headers={"X-Device-Id": DEV_A2})
    tok_a2 = r.get_json()["token"]
    assert sorted(_titoli(c, _h(dev=DEV_A2, tok=tok_a2))) == ["Nota di A", "Nota scritta da collegato"]

    # Esperimenti («L'ho provato → salva nel Quaderno») finisce nello stesso Quaderno
    r = c.post("/v1/esperimento/completa", headers=_h(dev=DEV_A, tok=tok_a), json={"fenomeno_id": "fen-acidita", "esito": "riuscito"})
    assert r.status_code == 200, r.get_json()
    assert "Esperimento · Acidità" in _titoli(c, _h(dev=DEV_A2, tok=tok_a2))

    # archiviare (il «cancella» del Quaderno): sparisce dalla lista, anche sull'altro telefono
    r = c.post("/v1/quaderno2/%s/aggiorna" % rid, headers=_h(dev=DEV_A, tok=tok_a), json={"archiviato": True})
    assert r.get_json() == {"ok": True, "aggiornati": 1}
    assert "Nota di A" not in _titoli(c, _h(dev=DEV_A2, tok=tok_a2))


# ── 4. cancella account ──────────────────────────────────────────────────────

def test_cancella_account_toglie_cio_che_e_sull_account_e_lo_dice(ambiente):
    c = ambiente["c"]
    tok_a = _iscrivi(ambiente, "a@prova.local", "password-a-123", DEV_A)
    tok_b = _iscrivi(ambiente, "b@prova.local", "password-b-123", DEV_B)
    for tok, dev, segno in ((tok_a, DEV_A, "A"), (tok_b, DEV_B, "B")):
        c.post("/v1/conversazioni/salva", headers=_h(tok=tok), json={"domanda": "D-" + segno, "risposta": "R-" + segno})
        _misure(c, _h(dev=dev, tok=tok), (1.0, 1.1, 1.2))
        _nota(c, _h(dev=dev, tok=tok), "Nota-" + segno)

    r = c.delete("/v1/auth/cancella-account", json={"password": "password-a-123", "lang": "it"},
                 headers={"Authorization": "Bearer " + tok_a})
    assert r.status_code == 200, r.get_json()
    msg = r.get_json()["messaggio"]
    assert msg == cancellazione_account.testo("ok", "it")
    assert "il Quaderno dell'account" in msg

    assert _conta(ambiente, "SELECT count(*) FROM utenti WHERE email='a@prova.local'") == 0
    assert _conta(ambiente, "SELECT count(*) FROM conversazioni WHERE titolo='D-A'") == 0
    assert _conta(ambiente, "SELECT count(*) FROM misure_banco WHERE chiave_tipo='user' "
                            "AND chiave NOT IN (SELECT id::text FROM utenti)") == 0
    # il Quaderno di A era sull'account: cancellato con l'account (PR quaderno-account)
    assert _titoli(c, _h(dev=DEV_A)) == [] and _titoli(c, _h(dev=DEV_A, tok=tok_a)) == []
    assert _conta(ambiente, "SELECT count(*) FROM quaderno_record WHERE titolo='Nota-A'") == 0
    # la sessione di A non vale più
    assert c.get("/v1/conversazioni", headers=_h(tok=tok_a)).get_json()["conversazioni"] == []
    # B intatto
    assert [x["titolo"] for x in c.get("/v1/conversazioni", headers=_h(tok=tok_b)).get_json()["conversazioni"]] == ["D-B"]
    assert _profilo(c, _h(dev=DEV_B, tok=tok_b)) == [("Acidità", 3)]
    assert _titoli(c, _h(dev=DEV_B, tok=tok_b)) == ["Nota-B"]
