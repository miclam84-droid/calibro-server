"""Verifica email e login NON spostano più i dati del dispositivo sull'account (PR misure-consenso).

Storia: fino alla PR #835 merge_device_su_utente (routes/stato.py), chiamata dopo il commit della
verifica email e del login, spostava sull'account di chi accedeva lo stato dei fenomeni e le misure
della Memoria del banco scritti da anonimo su quel telefono. Il revisore (23/12): su un telefono
condiviso finiscono nell'account di un'altra persona. Ora l'unione automatica non c'è più: quei
dati restano sul telefono finché l'utente non dice sì (GET/POST /v1/quaderno2/dispositivo…, vedi
tests/test_misure_consenso.py). Questi test, sullo stesso scenario dei test della regressione
#790, controllano che verifica e login funzionino come prima e non tocchino niente.

Postgres VERO locale e usa-e-getta (fixture `pg`), una connessione nuova per ogni richiesta.
"""
import pytest

import routes.auth_routes as ar
import routes.stato as stato

from test_cancella_account import pg, PW  # noqa: F401  (pg è una fixture)
from test_cancella_account_corsa import _db, _collega, DEV

TOK_VERIFICA = "verifica_" + "c" * 40
EMAIL_C = "c@example.com"


def _prepara(pg, monkeypatch):
    """Database con A e B attivi (da _db) + C appena registrato (attivo=FALSE) con il suo link
    di verifica; il dispositivo DEV ha uno stato e due misure del banco, fatti da anonimo."""
    nuova = _db(pg)
    app = _collega(monkeypatch, nuova)
    c = nuova()
    cur = c.cursor()
    cur.execute("CREATE TABLE verifica_email (token TEXT PRIMARY KEY, email TEXT NOT NULL, "
                "ts TIMESTAMPTZ DEFAULT NOW(), scade TIMESTAMPTZ DEFAULT NOW() + INTERVAL '24 hours', "
                "usato BOOLEAN DEFAULT FALSE)")
    import auth
    # colonne del blocco come in produzione dopo B1 (sql/B1_utenti_bloccato.sql, PR #805):
    # qui inutilizzate, servono perché questi test valgano anche dopo il merge di #805.
    cur.execute("ALTER TABLE utenti ADD COLUMN IF NOT EXISTS bloccato_il TIMESTAMPTZ, "
                "ADD COLUMN IF NOT EXISTS bloccato_motivo TEXT")
    cur.execute("INSERT INTO utenti (email, password_h, attivo) VALUES (%s, %s, FALSE) RETURNING id",
                (EMAIL_C, auth._hash_pw(PW)))
    assert cur.fetchone()[0] == 3
    cur.execute("INSERT INTO verifica_email (token, email) VALUES (%s, %s)", (TOK_VERIFICA, EMAIL_C))
    stato._init_tabella(cur)
    stato._init_banco(cur)
    cur.execute("INSERT INTO stato_fenomeni (chiave_tipo, chiave, fenomeno, stato, valore) "
                "VALUES ('device', %s, 'maillard', 'misurato', 140)", (DEV,))
    cur.execute("INSERT INTO misure_banco (chiave_tipo, chiave, fenomeno, valore) "
                "VALUES ('device', %s, 'ph', 3.2), ('device', %s, 'ph', 3.4)", (DEV, DEV))
    c.commit()
    c.close()
    return nuova, app


def _conta(nuova, tipo, chiave):
    c = nuova()
    cur = c.cursor()
    cur.execute("SELECT count(*) FROM stato_fenomeni WHERE chiave_tipo=%s AND chiave=%s", (tipo, chiave))
    s = cur.fetchone()[0]
    cur.execute("SELECT count(*) FROM misure_banco WHERE chiave_tipo=%s AND chiave=%s", (tipo, chiave))
    b = cur.fetchone()[0]
    c.close()
    return s, b


def _vista_esterna(nuova, uid=3):
    """Cosa vede una connessione QUALSIASI (solo dati committati): attivo, link usato, sessioni."""
    c = nuova()
    cur = c.cursor()
    cur.execute("SELECT attivo FROM utenti WHERE id=%s", (uid,))
    r = cur.fetchone()
    cur.execute("SELECT usato FROM verifica_email WHERE token=%s", (TOK_VERIFICA,))
    u = cur.fetchone()
    cur.execute("SELECT count(*) FROM sessioni WHERE user_id=%s", (uid,))
    n = cur.fetchone()[0]
    c.close()
    return {"attivo": r[0] if r else None, "usato": u[0] if u else None, "sessioni": n}


def _verifica(app, dev=DEV):
    h = {"X-Device-Id": dev} if dev else {}
    return app.test_client().post("/v1/auth/verifica-email", json={"token": TOK_VERIFICA}, headers=h)


# ── verifica email ──────────────────────────────────────────────────────────────────────

def test_pg_verifica_email_non_sposta_i_dati_del_dispositivo(pg, monkeypatch):
    nuova, app = _prepara(pg, monkeypatch)
    assert _conta(nuova, "device", DEV) == (1, 2)
    r = _verifica(app)
    assert r.status_code == 200, r.get_json()
    corpo = r.get_json()
    assert corpo["ok"] is True and corpo["token"]
    assert _vista_esterna(nuova) == {"attivo": True, "usato": True, "sessioni": 1}
    assert _conta(nuova, "user", "3") == (0, 0), "dati del telefono passati da soli all'account"
    assert _conta(nuova, "device", DEV) == (1, 2)


def test_pg_verifica_email_senza_dispositivo_come_prima(pg, monkeypatch):
    nuova, app = _prepara(pg, monkeypatch)
    r = _verifica(app, dev=None)
    assert r.status_code == 200
    assert _vista_esterna(nuova) == {"attivo": True, "usato": True, "sessioni": 1}
    assert _conta(nuova, "device", DEV) == (1, 2)


def test_nessuna_unione_automatica_nel_codice():
    assert not hasattr(stato, "merge_device_su_utente")
    assert not hasattr(ar, "merge_device_su_utente")
    assert not hasattr(ar, "_unisci_dispositivo_dopo_commit")


# ── login ───────────────────────────────────────────────────────────────────────────────

def _login(app, email="a@example.com", dev=DEV):
    return app.test_client().post("/v1/auth/login", json={"email": email, "password": PW},
                                  headers={"X-Device-Id": dev})


def test_pg_login_non_sposta_i_dati_del_dispositivo(pg, monkeypatch):
    nuova, app = _prepara(pg, monkeypatch)
    monkeypatch.setattr(ar, "_check_rate_limit", lambda ip: True)
    r = _login(app)
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["token"]
    assert _conta(nuova, "user", "1") == (0, 0)
    assert _conta(nuova, "device", DEV) == (1, 2)
