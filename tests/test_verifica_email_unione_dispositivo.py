"""Unione dei dati del dispositivo con l'account alla verifica email (revisore 19/12 notte).

La regressione (#790, e7d6ea7): merge_device_su_utente apre una connessione SUA e, come prima
istruzione, controlla che l'account sia attivo (auth.blocca_account: SELECT ... attivo=TRUE
FOR KEY SHARE). Alla verifica email l'unione girava PRIMA del commit dell'attivazione: l'altra
connessione vedeva ancora attivo=FALSE e non univa niente (in silenzio).

La correzione: l'unione parte DOPO conn.commit() della verifica, con la connessione della
verifica già restituita; il suo primo controllo legge lo stato committato. Un errore
dell'unione si registra a parte (log) e non tocca la verifica già completata (200, sessione
valida). Lo stesso schema vale per il login.

Postgres VERO locale e usa-e-getta (fixture `pg`), una connessione nuova per ogni richiesta,
thread veri per le prove concorrenti.
"""
import logging
import threading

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


# ── caso normale ────────────────────────────────────────────────────────────────────────

def test_pg_verifica_email_unisce_i_dati_del_dispositivo_nell_account(pg, monkeypatch):
    nuova, app = _prepara(pg, monkeypatch)
    assert _conta(nuova, "device", DEV) == (1, 2)
    r = _verifica(app)
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["ok"] is True
    assert _conta(nuova, "user", "3") == (1, 2), "i dati del dispositivo non sono passati all'account"
    assert _conta(nuova, "device", DEV) == (0, 0)
    c = nuova()
    cur = c.cursor()
    cur.execute("SELECT stato, valore FROM stato_fenomeni WHERE chiave_tipo='user' AND chiave='3'")
    assert cur.fetchone() == ("misurato", 140)
    cur.execute("SELECT valore FROM misure_banco WHERE chiave_tipo='user' AND chiave='3' ORDER BY valore")
    assert [v for (v,) in cur.fetchall()] == [3.2, 3.4]
    c.close()


def test_pg_l_unione_parte_solo_dopo_il_commit_dell_attivazione(pg, monkeypatch):
    """Nel momento in cui l'unione parte, una connessione esterna vede già l'attivazione, il
    link usato e la sessione: sono committati."""
    nuova, app = _prepara(pg, monkeypatch)
    viste = []
    originale = ar.merge_device_su_utente

    def spia(dev, uid):
        viste.append(_vista_esterna(nuova, uid))
        return originale(dev, uid)

    monkeypatch.setattr(ar, "merge_device_su_utente", spia)
    r = _verifica(app)
    assert r.status_code == 200, r.get_json()
    assert viste == [{"attivo": True, "usato": True, "sessioni": 1}], viste


def test_pg_verifica_senza_dispositivo_non_chiama_l_unione(pg, monkeypatch):
    nuova, app = _prepara(pg, monkeypatch)
    chiamate = []
    monkeypatch.setattr(ar, "merge_device_su_utente", lambda *a: chiamate.append(a))
    r = _verifica(app, dev=None)
    assert r.status_code == 200
    assert chiamate == []
    assert _vista_esterna(nuova) == {"attivo": True, "usato": True, "sessioni": 1}


# ── errore nell'unione: la verifica resta completata ───────────────────────────────────

def _token_valido(nuova, token):
    c = nuova()
    cur = c.cursor()
    cur.execute("SELECT user_id FROM sessioni WHERE token=%s", (token,))
    r = cur.fetchone()
    c.close()
    return r and r[0]


def test_pg_errore_dentro_l_unione_non_annulla_la_verifica(pg, monkeypatch, caplog):
    """Errore del database DENTRO l'unione (stato_fenomeni non scrivibile): l'unione si annulla
    da sola, la verifica no. 200, sessione valida, account attivo, link usato; i dati restano
    sul dispositivo (non persi); l'errore è registrato nel log."""
    nuova, app = _prepara(pg, monkeypatch)

    def guasto(cur):
        cur.execute("SELECT * FROM tabella_che_non_esiste")

    monkeypatch.setattr(stato, "_init_tabella", guasto)
    with caplog.at_level(logging.WARNING, logger="routes.auth_routes"):
        r = _verifica(app)
    assert r.status_code == 200, r.get_json()
    corpo = r.get_json()
    assert corpo["ok"] is True and corpo["token"]
    assert _token_valido(nuova, corpo["token"]) == 3
    assert _vista_esterna(nuova) == {"attivo": True, "usato": True, "sessioni": 1}
    assert _conta(nuova, "device", DEV) == (1, 2)
    assert _conta(nuova, "user", "3") == (0, 0)
    assert any("unione" in m and "errore" in m for m in caplog.messages), caplog.messages


def test_pg_eccezione_dell_unione_non_diventa_un_500(pg, monkeypatch, caplog):
    """Anche un'eccezione che esce dall'unione (non prevista) resta separata: niente 500."""
    nuova, app = _prepara(pg, monkeypatch)

    def esplode(dev, uid):
        raise RuntimeError("guasto simulato nell'unione")

    monkeypatch.setattr(ar, "merge_device_su_utente", esplode)
    with caplog.at_level(logging.WARNING, logger="routes.auth_routes"):
        r = _verifica(app)
    assert r.status_code == 200, r.get_json()
    assert _token_valido(nuova, r.get_json()["token"]) == 3
    assert _vista_esterna(nuova) == {"attivo": True, "usato": True, "sessioni": 1}
    assert any("unione" in m for m in caplog.messages), caplog.messages


def test_pg_commit_della_verifica_fallito_nessuna_unione(pg, monkeypatch):
    """Se il commit della verifica fallisce, l'unione NON parte (nessun dato spostato)."""
    nuova, app = _prepara(pg, monkeypatch)
    chiamate = []
    monkeypatch.setattr(ar, "merge_device_su_utente", lambda *a: chiamate.append(a))

    class ConnCommitRotto:
        def __init__(self, c):
            self._c = c

        def commit(self):
            raise RuntimeError("commit fallito")

        def __getattr__(self, n):
            return getattr(self._c, n)

    monkeypatch.setattr(ar, "_get_conn", lambda: ConnCommitRotto(nuova()))
    r = _verifica(app)
    assert r.status_code == 500
    assert chiamate == []
    assert _vista_esterna(nuova) == {"attivo": False, "usato": False, "sessioni": 0}
    assert _conta(nuova, "device", DEV) == (1, 2)


# ── concorrenza ─────────────────────────────────────────────────────────────────────────

def _cancella_c(app, token):
    return app.test_client().delete("/v1/auth/cancella-account", json={"password": PW},
                                    headers={"Authorization": "Bearer " + token})


def test_pg_corsa_cancellazione_tra_verifica_e_unione_nessuna_riga_per_l_account(pg, monkeypatch, caplog):
    """La verifica fa commit; prima che l'unione parta, l'utente cancella l'account (commit).
    L'unione non scrive nulla per l'account cancellato; la verifica ha già risposto 200."""
    nuova, app = _prepara(pg, monkeypatch)
    pronta, riparti = threading.Event(), threading.Event()
    originale = ar.merge_device_su_utente

    def unione_dopo_pausa(dev, uid):
        pronta.set()
        assert riparti.wait(10)
        return originale(dev, uid)

    monkeypatch.setattr(ar, "merge_device_su_utente", unione_dopo_pausa)
    esito = {}
    t = threading.Thread(target=lambda: esito.update(r=_verifica(app)))
    with caplog.at_level(logging.WARNING, logger="routes.auth_routes"):
        t.start()
        assert pronta.wait(10)
        # la verifica è committata: la sessione c'è e vale
        c = nuova()
        cur = c.cursor()
        cur.execute("SELECT token FROM sessioni WHERE user_id=3")
        token = cur.fetchone()[0]
        c.close()
        assert _cancella_c(app, token).status_code == 200
        riparti.set()
        t.join(10)
    assert not t.is_alive()
    assert esito["r"].status_code == 200, esito["r"].get_json()
    assert _conta(nuova, "user", "3") == (0, 0), "righe scritte per un account cancellato"
    assert _vista_esterna(nuova)["attivo"] is None          # account non c'è più
    assert any("unione" in m and "non attivo" in m for m in caplog.messages), caplog.messages


def test_pg_corsa_unione_in_corso_la_cancellazione_aspetta_e_cancella_anche_i_dati_uniti(pg, monkeypatch):
    """L'unione ha preso il lucchetto dell'account quando parte la cancellazione: la
    cancellazione aspetta il commit dell'unione, poi cancella anche le righe appena unite."""
    nuova, app = _prepara(pg, monkeypatch)
    in_unione, riparti = threading.Event(), threading.Event()
    originale = stato._init_tabella

    def init_dopo_pausa(cur):
        in_unione.set()                      # puo_scrivere ha già preso FOR KEY SHARE
        assert riparti.wait(10)
        return originale(cur)

    monkeypatch.setattr(stato, "_init_tabella", init_dopo_pausa)
    esito_v, esito_c = {}, {}
    v = threading.Thread(target=lambda: esito_v.update(r=_verifica(app)))
    v.start()
    assert in_unione.wait(10)
    c = nuova()
    cur = c.cursor()
    cur.execute("SELECT token FROM sessioni WHERE user_id=3")
    token = cur.fetchone()[0]
    c.close()
    k = threading.Thread(target=lambda: esito_c.update(r=_cancella_c(app, token)))
    k.start()
    k.join(1.5)
    assert k.is_alive(), "la cancellazione doveva aspettare l'unione in corso"
    riparti.set()
    v.join(10)
    k.join(10)
    assert not v.is_alive() and not k.is_alive()
    assert esito_v["r"].status_code == 200, esito_v["r"].get_json()
    assert esito_c["r"].status_code == 200, esito_c["r"].get_json()
    assert _conta(nuova, "user", "3") == (0, 0), "righe unite rimaste dopo la cancellazione"


def test_pg_corsa_due_unioni_dello_stesso_dispositivo_nessun_doppione(pg, monkeypatch):
    """Verifica email e una seconda unione dello stesso dispositivo (es. login da un'altra
    scheda) partono insieme. Limite noto e PREESISTENTE (anche su master): _init_tabella fa
    CREATE INDEX IF NOT EXISTS a ogni scrittura, e due transazioni che lo fanno insieme possono
    andare in deadlock; Postgres ne annulla una ("errore"). Quello che deve valere comunque:
    la verifica risponde 200, nessun doppione, nessun dato perso (quelli non uniti restano sul
    dispositivo) e l'unione successiva (prossimo login) completa il lavoro."""
    nuova, app = _prepara(pg, monkeypatch)
    barriera = threading.Barrier(2, timeout=10)
    originale = stato._init_tabella

    def init_insieme(cur):
        try:
            barriera.wait()
        except threading.BrokenBarrierError:
            pass
        return originale(cur)

    monkeypatch.setattr(stato, "_init_tabella", init_insieme)
    esiti = {}
    originale_merge = ar.merge_device_su_utente

    def seconda():
        # aspetta che l'attivazione sia committata (come farebbe un login)
        for _ in range(200):
            if _vista_esterna(nuova)["attivo"]:
                break
            threading.Event().wait(0.02)
        esiti["seconda"] = originale_merge(DEV, 3)

    v = threading.Thread(target=lambda: esiti.update(r=_verifica(app)))
    s = threading.Thread(target=seconda)
    v.start(); s.start()
    v.join(15); s.join(15)
    assert not v.is_alive() and not s.is_alive()
    assert esiti["r"].status_code == 200, esiti["r"].get_json()
    assert esiti["seconda"] in ("fatto", "errore")
    su_account, su_device = _conta(nuova, "user", "3"), _conta(nuova, "device", DEV)
    assert su_account[0] <= 1 and su_device[0] <= 1, "doppione in stato_fenomeni"
    assert su_account[1] + su_device[1] == 2, "misure del banco perse o duplicate"
    assert su_account[0] + su_device[0] >= 1, "stato del fenomeno perso"
    monkeypatch.setattr(stato, "_init_tabella", originale)
    assert originale_merge(DEV, 3) == "fatto"            # il prossimo login completa
    assert _conta(nuova, "user", "3") == (1, 2)
    assert _conta(nuova, "device", DEV) == (0, 0)


# ── login: stesso schema (unione dopo il commit, errore a parte) ───────────────────────

def _login(app, email="a@example.com", dev=DEV):
    return app.test_client().post("/v1/auth/login", json={"email": email, "password": PW},
                                  headers={"X-Device-Id": dev})


def test_pg_login_unisce_i_dati_del_dispositivo(pg, monkeypatch):
    nuova, app = _prepara(pg, monkeypatch)
    monkeypatch.setattr(ar, "_check_rate_limit", lambda ip: True)
    r = _login(app)
    assert r.status_code == 200, r.get_json()
    assert _conta(nuova, "user", "1") == (1, 2)
    assert _conta(nuova, "device", DEV) == (0, 0)


def test_pg_login_unione_dopo_il_commit_della_sessione(pg, monkeypatch):
    nuova, app = _prepara(pg, monkeypatch)
    monkeypatch.setattr(ar, "_check_rate_limit", lambda ip: True)
    prima = _vista_esterna(nuova, 1)["sessioni"]          # A ha già la sessione TOK_A
    viste = []
    originale = ar.merge_device_su_utente

    def spia(dev, uid):
        viste.append(_vista_esterna(nuova, uid)["sessioni"])
        return originale(dev, uid)

    monkeypatch.setattr(ar, "merge_device_su_utente", spia)
    r = _login(app)
    assert r.status_code == 200
    assert viste == [prima + 1], "la sessione del login doveva essere già committata all'avvio dell'unione"


def test_pg_login_eccezione_dell_unione_non_blocca_il_login(pg, monkeypatch, caplog):
    nuova, app = _prepara(pg, monkeypatch)
    monkeypatch.setattr(ar, "_check_rate_limit", lambda ip: True)

    def esplode(dev, uid):
        raise RuntimeError("guasto simulato nell'unione")

    monkeypatch.setattr(ar, "merge_device_su_utente", esplode)
    with caplog.at_level(logging.WARNING, logger="routes.auth_routes"):
        r = _login(app)
    assert r.status_code == 200, r.get_json()
    assert _token_valido(nuova, r.get_json()["token"]) == 1
    assert any("unione" in m for m in caplog.messages), caplog.messages


# ── merge_device_su_utente dice com'è andata ────────────────────────────────────────────

def test_pg_merge_restituisce_l_esito(pg, monkeypatch):
    nuova, app = _prepara(pg, monkeypatch)
    assert stato.merge_device_su_utente("", 3) is None
    assert stato.merge_device_su_utente(DEV, 3) == "account_non_attivo"   # C non ancora verificato
    assert _conta(nuova, "device", DEV) == (1, 2)                          # nulla spostato
    assert stato.merge_device_su_utente(DEV, 1) == "fatto"
    assert _conta(nuova, "user", "1") == (1, 2)
