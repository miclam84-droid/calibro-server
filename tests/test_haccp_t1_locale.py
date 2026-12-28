"""HACCP T1 (direzione v2 §6, criterio A8): locale, membri, ruoli, inviti.

Rotte Flask VERE (`from app import app`), Postgres VERO usa e getta con lo schema creato dal file di
migrazione vero (sql/haccp_t1_locale.sql). Prove:
  1. isolamento tra locali (A8): chi non è membro riceve 404, identico a «locale inesistente», su
     ogni rotta; oggetti (membri, inviti) di un altro locale non si toccano;
  2. matrice: tutti i ruoli (più «estraneo» e «nessun locale») × tutte le rotte, con il controllo che
     un rifiuto non scriva niente;
  3. ultimo titolare: mai senza titolare (uscita, cambio di ruolo, concorrenza tra due titolari);
  4. inviti: scaduto, riusato, revocato, per un'altra email, di un altro locale, già membro;
  5. CSRF, stesso sito, solo JSON; 401 (senza sessione, token falso, token mtc1_, account disattivato);
  6. email mai nei log né nelle risposte (cattura dei log, con invio email acceso e spento, e con un
     errore interno forzato);
  7. GET senza scritture (connessioni in sola lettura), limiti atomici (confine con lucchetto);
  8. cancellazione dell'account (M8): il locale resta, la persona sparisce dalle righe.
"""
import hashlib
import json
import logging
import os
import threading
import time

import pytest

import auth
import config
import db as dbmod
import routes.persone_locale as PL
from app import app as APP

from haccp_t1_ambiente import SQL_COMANDO, TABELLE, esegui_file, nuovo_db, pg_haccp, sql  # noqa: F401

N_UTENTI = 10
SESS = {n: "sessione-finta-haccp-%02d-" % n + "s" * 24 for n in range(1, N_UTENTI + 1)}
EMAIL = {n: "persona%02d@example.com" % n for n in range(1, N_UTENTI + 1)}
ADMIN_FINTO = "admin-finto-solo-test-haccp-t1"
CHIAVE_FINTA = "chiave-locale-finta-solo-test-haccp-t1-0123456789"     # ≥ 32 caratteri
# chi è chi (id utente = n): 1 titolare di A, 2 responsabile A, 3 operatore A, 4 verificatore A,
# 5 consulente A, 6 titolare di B, 7 nessun locale, 8 operatore A ma account disattivato,
# 9 secondo operatore A (bersaglio), 10 libero (per gli inviti)
ATTORI = {"titolare": 1, "responsabile": 2, "operatore": 3, "verificatore": 4, "consulente": 5,
          "estraneo": 6, "nessuno": 7}
A, B = 1, 2


@pytest.fixture(scope="module")
def base(pg_haccp):  # noqa: F811
    nuova = nuovo_db(pg_haccp, "t1rotte")
    esegui_file(nuova, SQL_COMANDO)
    return nuova


@pytest.fixture
def amb(base, monkeypatch):
    def chiudi(conn):
        try:
            conn.close()
        except Exception:
            pass
    for mod in (dbmod, auth):
        monkeypatch.setattr(mod, "_get_conn", base)
        monkeypatch.setattr(mod, "_release_conn", chiudi)
    monkeypatch.setattr(config, "DATABASE_URL", "postgres://test-locale")
    monkeypatch.setattr(auth, "DATABASE_URL", "postgres://test-locale")
    monkeypatch.setenv("ADMIN_SECRET", ADMIN_FINTO)
    monkeypatch.setenv(PL.VAR_CHIAVE, CHIAVE_FINTA)
    monkeypatch.delenv(PL.VAR_CHIAVE_PRECEDENTE, raising=False)
    monkeypatch.delenv(PL.ATTIVA_EMAIL_INVITI, raising=False)
    monkeypatch.setenv("MATTER_BASE_URL", "https://matter.example")
    prepara(base)
    return base


def prepara(nuova, secondo_titolare=False):
    sql(nuova, "TRUNCATE locale_limiti, locale_membro, locale_invito, locale, sessioni, utenti RESTART IDENTITY CASCADE")
    h = auth._hash_pw("password-finta-123")
    for n in range(1, N_UTENTI + 1):
        sql(nuova, "INSERT INTO utenti (email, password_h, attivo) VALUES (%s, %s, %s)", (EMAIL[n], h, n != 8))
        sql(nuova, "INSERT INTO sessioni (token, user_id) VALUES (%s, %s)", (SESS[n], n))
    sql(nuova, "INSERT INTO locale (nome, tipo_attivita, creato_da) VALUES ('Forno A', 'panificio_pasticceria', 1), "
               "('Bar B', 'bar', 6)")
    righe = [(A, 1, "titolare_osa"), (A, 2, "responsabile_haccp"), (A, 3, "operatore"), (A, 4, "verificatore"),
             (A, 5, "consulente_lettura"), (A, 9, "operatore"), (A, 8, "operatore"), (B, 6, "titolare_osa")]
    if secondo_titolare:
        righe.append((A, 10, "titolare_osa"))
    for lid, uid, ruolo in righe:
        sql(nuova, "INSERT INTO locale_membro (locale_id, user_id, ruolo) VALUES (%s, %s, %s)", (lid, uid, ruolo))


def membro(nuova, lid, uid):
    r = sql(nuova, "SELECT id FROM locale_membro WHERE locale_id = %s AND user_id = %s AND stato = 'attivo'", (lid, uid))
    return r[0][0] if r else None


def _cl():
    return APP.test_client()


def _get(url, n):
    return _cl().get(url, headers={"Authorization": "Bearer " + SESS[n]} if n else {})


def _post(url, n, corpo=None, csrf=None, headers=None):
    h = {"Authorization": "Bearer " + SESS[n]} if n else {}
    if n:
        h["X-CSRF-Token"] = PL.csrf_per(n, SESS[n]) if csrf is None else csrf
    h.update(headers or {})
    return _cl().post(url, json={} if corpo is None else corpo, headers=h)


def _invito_sql(nuova, lid, ruolo="operatore", email=None, creato_da=1, giorni=7, n=None):
    """Invito scritto direttamente (token noto), come lo scrive la rotta."""
    tok = PL.PREFISSO_INVITO + hashlib.sha256(("tok-%s-%s-%s" % (lid, ruolo, n or time.time())).encode()).hexdigest()[:43]
    sql(nuova, "INSERT INTO locale_invito (locale_id, token_sha256, ruolo, email_hmac, email_mascherata, creato_da, "
               "scade_il) VALUES (%s, %s, %s, %s, %s, %s, now() + make_interval(days => %s))",
        (lid, hashlib.sha256(tok.encode()).hexdigest(), ruolo, PL.email_hmac(email or EMAIL[10]),
         PL.maschera_email(email or EMAIL[10]), creato_da, giorni))
    iid = sql(nuova, "SELECT id FROM locale_invito WHERE token_sha256 = %s", (hashlib.sha256(tok.encode()).hexdigest(),))[0][0]
    return tok, iid


def _impronta_dati(nuova):
    """md5 di locale, locale_membro, locale_invito (non dei contatori dei limiti)."""
    out = []
    for t in ("locale", "locale_membro", "locale_invito"):
        out.append(sql(nuova, "SELECT md5(coalesce(string_agg(x::text, ',' ORDER BY x.id), '')) FROM %s x" % t)[0][0])
    return tuple(out)


# ═══════════════════ 1. isolamento tra locali (A8) ═══════════════════

def _rotte_locale(lid, membro_id=1, invito_id=1):
    return [("GET", "/v1/locali/%d" % lid, None),
            ("POST", "/v1/locali/%d/inviti" % lid, {"email": EMAIL[10], "ruolo": "operatore"}),
            ("POST", "/v1/locali/%d/inviti/%d/revoca" % (lid, invito_id), {}),
            ("POST", "/v1/locali/%d/membri/%d/ruolo" % (lid, membro_id), {"ruolo": "verificatore"}),
            ("POST", "/v1/locali/%d/membri/%d/rimuovi" % (lid, membro_id), {}),
            ("POST", "/v1/locali/%d/esci" % lid, {})]


def test_isolamento_estraneo_riceve_404_identico_a_inesistente_su_ogni_rotta(amb):
    _tok, iid = _invito_sql(amb, A)
    mid = membro(amb, A, 9)
    prima = _impronta_dati(amb)
    for (metodo, url, corpo), (_m2, url_no, _c2) in zip(_rotte_locale(A, mid, iid), _rotte_locale(999999, mid, iid)):
        r = _get(url, 6) if metodo == "GET" else _post(url, 6, corpo)          # titolare di B su A
        r0 = _get(url_no, 6) if metodo == "GET" else _post(url_no, 6, corpo)   # locale inesistente
        assert r.status_code == 404, (url, r.status_code, r.get_json())
        assert r0.status_code == 404, (url_no, r0.status_code)
        assert r.get_json() == r0.get_json(), url
    assert _impronta_dati(amb) == prima


def test_isolamento_oggetti_di_un_altro_locale_non_si_toccano(amb):
    """Il titolare di A, con gli id di un membro o di un invito di B nel percorso di A: 404."""
    mid_b = membro(amb, B, 6)
    _tok, iid_b = _invito_sql(amb, B, creato_da=6)
    prima = _impronta_dati(amb)
    assert _post("/v1/locali/%d/membri/%d/ruolo" % (A, mid_b), 1, {"ruolo": "operatore"}).status_code == 404
    assert _post("/v1/locali/%d/membri/%d/rimuovi" % (A, mid_b), 1).status_code == 404
    assert _post("/v1/locali/%d/inviti/%d/revoca" % (A, iid_b), 1).status_code == 404
    assert _impronta_dati(amb) == prima


def test_elenco_mostra_solo_i_propri_locali(amb):
    assert [l["id"] for l in _get("/v1/locali", 1).get_json()["locali"]] == [A]
    assert [l["id"] for l in _get("/v1/locali", 6).get_json()["locali"]] == [B]
    assert _get("/v1/locali", 7).get_json()["locali"] == []
    det = _get("/v1/locali/%d" % A, 3).get_json()
    assert {m["sei_tu"] for m in det["membri"]} == {True, False}
    assert "persona" not in json.dumps(det)          # nessuna email intera, solo mascherate
    assert det["inviti"] is None                     # l'operatore non vede gli inviti


# ═══════════════════ 2. matrice ruoli × rotte ═══════════════════

T, R_, O, V, C, E, N = "titolare", "responsabile", "operatore", "verificatore", "consulente", "estraneo", "nessuno"


def _attesi(t, r, o, v, c, e=404, n=404):
    return {T: t, R_: r, O: o, V: v, C: c, E: e, N: n}


MATRICE = {
    "dettaglio": _attesi(200, 200, 200, 200, 200),
    "invita_operatore": _attesi(201, 201, 403, 403, 403),
    "invita_responsabile": _attesi(201, 403, 403, 403, 403),
    "invita_titolare": _attesi(201, 403, 403, 403, 403),
    "revoca_invito_operatore": _attesi(200, 200, 403, 403, 403),
    "revoca_invito_responsabile": _attesi(200, 403, 403, 403, 403),
    "cambia_ruolo_operatore": _attesi(200, 403, 403, 403, 403),
    "rimuovi_operatore": _attesi(200, 200, 403, 403, 403),
    "rimuovi_responsabile": _attesi(200, 400, 403, 403, 403),     # il responsabile su sé stesso: usa «Esci»
    "esci": _attesi(409, 200, 200, 200, 200),                      # 409: è l'unico titolare
    # regola 2 (decisione del titolare 28/12), con un secondo titolare (10) nel locale A:
    "promuovi_a_titolare": _attesi(200, 403, 403, 403, 403),        # l'operatore 9 diventa titolare
    "declassa_altro_titolare": _attesi(403, 403, 403, 403, 403),    # bersaglio: il titolare 10
    "rimuovi_altro_titolare": _attesi(403, 403, 403, 403, 403),
    "declassa_se_stesso": _attesi(200, 403, 403, 403, 403),         # il titolare sì (resta il 10)
    "esci_con_due_titolari": _attesi(200, 200, 200, 200, 200),
}
DUE_TITOLARI = {"promuovi_a_titolare", "declassa_altro_titolare", "rimuovi_altro_titolare", "declassa_se_stesso",
                "esci_con_due_titolari"}
CODICE_ATTESO = {("declassa_altro_titolare", T): "altro_titolare", ("rimuovi_altro_titolare", T): "altro_titolare",
                 ("declassa_altro_titolare", R_): "ruolo_insufficiente",
                 ("rimuovi_altro_titolare", R_): "ruolo_insufficiente"}


def _esegui_caso(nuova, caso, n):
    if caso == "dettaglio":
        return _get("/v1/locali/%d" % A, n)
    if caso.startswith("invita_"):
        ruolo = {"invita_operatore": "operatore", "invita_responsabile": "responsabile_haccp",
                 "invita_titolare": "titolare_osa"}[caso]
        return _post("/v1/locali/%d/inviti" % A, n, {"email": EMAIL[10], "ruolo": ruolo})
    if caso.startswith("revoca_invito_"):
        ruolo = "operatore" if caso.endswith("operatore") else "responsabile_haccp"
        _tok, iid = _invito_sql(nuova, A, ruolo)
        return _post("/v1/locali/%d/inviti/%d/revoca" % (A, iid), n)
    if caso == "cambia_ruolo_operatore":
        return _post("/v1/locali/%d/membri/%d/ruolo" % (A, membro(nuova, A, 9)), n, {"ruolo": "verificatore"})
    if caso == "rimuovi_operatore":
        return _post("/v1/locali/%d/membri/%d/rimuovi" % (A, membro(nuova, A, 9)), n)
    if caso == "rimuovi_responsabile":
        return _post("/v1/locali/%d/membri/%d/rimuovi" % (A, membro(nuova, A, 2)), n)
    if caso in ("esci", "esci_con_due_titolari"):
        return _post("/v1/locali/%d/esci" % A, n)
    if caso == "promuovi_a_titolare":
        return _post("/v1/locali/%d/membri/%d/ruolo" % (A, membro(nuova, A, 9)), n, {"ruolo": "titolare_osa"})
    if caso == "declassa_altro_titolare":
        return _post("/v1/locali/%d/membri/%d/ruolo" % (A, membro(nuova, A, 10)), n, {"ruolo": "operatore"})
    if caso == "rimuovi_altro_titolare":
        return _post("/v1/locali/%d/membri/%d/rimuovi" % (A, membro(nuova, A, 10)), n)
    if caso == "declassa_se_stesso":     # la propria appartenenza (estraneo e nessuno: quella dell'1)
        mid = membro(nuova, A, n) or membro(nuova, A, 1)
        return _post("/v1/locali/%d/membri/%d/ruolo" % (A, mid), n, {"ruolo": "consulente_lettura"})
    raise AssertionError(caso)


@pytest.mark.parametrize("caso", sorted(MATRICE))
@pytest.mark.parametrize("attore", [T, R_, O, V, C, E, N])
def test_matrice_ruoli_per_rotte(amb, caso, attore):
    prepara(amb, secondo_titolare=caso in DUE_TITOLARI)
    if caso.startswith("revoca_invito_"):
        prima = None    # l'invito si crea dentro il caso
    else:
        prima = _impronta_dati(amb)
    r = _esegui_caso(amb, caso, ATTORI[attore])
    atteso = MATRICE[caso][attore]
    assert r.status_code == atteso, (caso, attore, r.status_code, r.get_json())
    if atteso >= 400 and prima is not None:
        assert _impronta_dati(amb) == prima, (caso, attore, "un rifiuto ha scritto qualcosa")
    if atteso >= 400:
        corpo = r.get_json()
        assert set(corpo) == {"errore", "codice"}, corpo
        if (caso, attore) in CODICE_ATTESO:
            assert corpo["codice"] == CODICE_ATTESO[(caso, attore)], (caso, attore, corpo)


def test_responsabile_non_toglie_ne_declassa_i_titolari(amb):
    prepara(amb, secondo_titolare=True)
    assert _post("/v1/locali/%d/membri/%d/rimuovi" % (A, membro(amb, A, 10)), 2).status_code == 403
    assert _post("/v1/locali/%d/membri/%d/ruolo" % (A, membro(amb, A, 10)), 2, {"ruolo": "operatore"}).status_code == 403
    assert membro(amb, A, 10) is not None


def test_cambio_ruolo_lascia_lo_storico(amb):
    mid = membro(amb, A, 9)
    r = _post("/v1/locali/%d/membri/%d/ruolo" % (A, mid), 1, {"ruolo": "verificatore"})
    assert r.status_code == 200 and r.get_json()["ruolo"] == "verificatore"
    righe = sql(amb, "SELECT ruolo, stato, al IS NOT NULL, chiuso_da FROM locale_membro WHERE locale_id = %s "
                     "AND user_id = 9 ORDER BY id", (A,))
    assert righe == [("operatore", "ruolo_cambiato", True, 1), ("verificatore", "attivo", False, None)]


# ═══════════════════ 3. ultimo titolare ═══════════════════

def test_ultimo_titolare_non_esce_non_si_declassa(amb):
    prima = _impronta_dati(amb)
    r = _post("/v1/locali/%d/esci" % A, 1)
    assert r.status_code == 409 and r.get_json()["codice"] == "ultimo_titolare"
    r = _post("/v1/locali/%d/membri/%d/ruolo" % (A, membro(amb, A, 1)), 1, {"ruolo": "operatore"})
    assert r.status_code == 409 and r.get_json()["codice"] == "ultimo_titolare"
    assert _post("/v1/locali/%d/membri/%d/rimuovi" % (A, membro(amb, A, 1)), 1).status_code == 400   # su di sé
    assert _impronta_dati(amb) == prima


def test_con_due_titolari_uno_puo_uscire_il_secondo_no(amb):
    prepara(amb, secondo_titolare=True)
    assert _post("/v1/locali/%d/esci" % A, 10).status_code == 200
    assert _post("/v1/locali/%d/esci" % A, 1).status_code == 409
    prepara(amb, secondo_titolare=True)
    # regola 2 (decisione del titolare 28/12): l'1 non toglie il 10; il 10 passa da sé a un altro ruolo
    assert _post("/v1/locali/%d/membri/%d/rimuovi" % (A, membro(amb, A, 10)), 1).status_code == 403
    assert _post("/v1/locali/%d/membri/%d/ruolo" % (A, membro(amb, A, 10)), 10, {"ruolo": "operatore"}).status_code == 200
    assert _post("/v1/locali/%d/membri/%d/ruolo" % (A, membro(amb, A, 1)), 1, {"ruolo": "operatore"}).status_code == 409


def test_concorrenza_due_titolari_resta_sempre_un_titolare(amb):
    """Il titolare 1 esce mentre il titolare 10 passa da sé a operatore (regola 2, decisione del
    titolare 28/12: nessuno dei due può togliere l'altro): con il lucchetto sulla riga del locale
    (preso qui da una connessione di prova e poi rilasciato) le richieste si mettono in fila; ne
    passa una sola e alla fine c'è sempre un titolare."""
    prepara(amb, secondo_titolare=True)
    m10 = membro(amb, A, 10)
    blocco = amb()
    blocco.cursor().execute("SELECT id FROM locale WHERE id = %s FOR UPDATE", (A,))
    esiti = {}
    fili = [threading.Thread(target=lambda: esiti.__setitem__("esci1", _post(
                "/v1/locali/%d/esci" % A, 1).status_code)),
            threading.Thread(target=lambda: esiti.__setitem__("declassa10", _post(
                "/v1/locali/%d/membri/%d/ruolo" % (A, m10), 10, {"ruolo": "operatore"}).status_code))]
    for f in fili:
        f.start()
    time.sleep(0.5)
    assert esiti == {}            # entrambe in attesa del lucchetto del locale
    blocco.rollback()
    blocco.close()
    for f in fili:
        f.join(30)
    # chi arriva secondo trova un solo titolare (sé stesso): 409 «ultimo_titolare»
    assert sorted(esiti.values()) == [200, 409], esiti
    n = sql(amb, "SELECT count(*) FROM locale_membro WHERE locale_id = %s AND stato = 'attivo' "
                 "AND ruolo = 'titolare_osa'", (A,))[0][0]
    assert n == 1


# ═══════════════════ 4. inviti ═══════════════════

def test_invito_completo_link_nel_frammento_accetta_una_volta(amb):
    r = _post("/v1/locali/%d/inviti" % A, 1, {"email": " Persona10@Example.com ", "ruolo": "verificatore"})
    assert r.status_code == 201, r.get_json()
    j = r.get_json()
    assert j["invito"]["email_mascherata"] == "p***@e***.com"
    assert j["link"].startswith("https://matter.example/account/persone#invito=minv1_")
    assert "?" not in j["link"] and "persona10" not in json.dumps(j).lower()
    tok = j["link"].split("#invito=")[1]
    riga = sql(amb, "SELECT token_sha256, email_hmac FROM locale_invito WHERE id = %s", (j["invito"]["id"],))[0]
    assert riga[0] == hashlib.sha256(tok.encode()).hexdigest() and tok not in riga   # solo lo hash
    r = _post("/v1/locali/inviti/accetta", 10, {"token": tok})
    assert r.status_code == 200 and r.get_json()["ruolo"] == "verificatore"
    assert membro(amb, A, 10) is not None
    assert sql(amb, "SELECT email_hmac, email_mascherata, usato_da FROM locale_invito WHERE id = %s",
               (j["invito"]["id"],))[0] == (None, None, 10)
    r2 = _post("/v1/locali/inviti/accetta", 10, {"token": tok})            # riusato
    assert r2.status_code == 404


def test_invito_scaduto_revocato_inesistente_malformato_404_uguali(amb):
    tok_s, iid_s = _invito_sql(amb, A, n="s")
    sql(amb, "UPDATE locale_invito SET creato_il = now() - interval '9 days', scade_il = now() - interval '2 days' "
             "WHERE id = %s", (iid_s,))
    tok_r, iid_r = _invito_sql(amb, A, n="r")
    assert _post("/v1/locali/%d/inviti/%d/revoca" % (A, iid_r), 1).status_code == 200
    corpi = []
    for tok in (tok_s, tok_r, PL.PREFISSO_INVITO + "x" * 43, "non-un-token", None):
        r = _post("/v1/locali/inviti/accetta", 10, {"token": tok})
        assert r.status_code == 404, tok
        corpi.append(r.get_json())
    assert all(c == corpi[0] for c in corpi)
    assert membro(amb, A, 10) is None


def test_invito_per_un_altra_email_non_si_consuma(amb):
    tok, iid = _invito_sql(amb, A, email=EMAIL[10])
    r = _post("/v1/locali/inviti/accetta", 7, {"token": tok})              # account 7: email diversa
    assert r.status_code == 404
    assert sql(amb, "SELECT usato_il FROM locale_invito WHERE id = %s", (iid,))[0][0] is None
    assert _post("/v1/locali/inviti/accetta", 10, {"token": tok}).status_code == 200


def test_invito_di_un_altro_locale_e_gia_membro(amb):
    tok_b, iid_b = _invito_sql(amb, B, email=EMAIL[3], creato_da=6)
    # revoca dal locale sbagliato: 404; il titolare di B la vede e la revoca
    assert _post("/v1/locali/%d/inviti/%d/revoca" % (A, iid_b), 1).status_code == 404
    det = _get("/v1/locali/%d" % B, 6).get_json()
    assert [i["id"] for i in det["inviti"]] == [iid_b]
    assert [i["id"] for i in (_get("/v1/locali/%d" % A, 1).get_json()["inviti"])] == []
    # l'operatore di A accetta l'invito di B: entra in B (solo B), resta operatore in A
    assert _post("/v1/locali/inviti/accetta", 3, {"token": tok_b}).status_code == 200
    assert sorted(l["id"] for l in _get("/v1/locali", 3).get_json()["locali"]) == [A, B]
    tok_a, _ = _invito_sql(amb, A, email=EMAIL[3])
    r = _post("/v1/locali/inviti/accetta", 3, {"token": tok_a})
    assert r.status_code == 409 and r.get_json()["codice"] == "gia_membro"


def test_nuovo_invito_alla_stessa_persona_revoca_il_precedente(amb):
    r1 = _post("/v1/locali/%d/inviti" % A, 1, {"email": EMAIL[10], "ruolo": "operatore"}).get_json()
    r2 = _post("/v1/locali/%d/inviti" % A, 1, {"email": EMAIL[10], "ruolo": "verificatore"}).get_json()
    tok1 = r1["link"].split("#invito=")[1]
    assert _post("/v1/locali/inviti/accetta", 10, {"token": tok1}).status_code == 404
    assert [i["id"] for i in _get("/v1/locali/%d" % A, 1).get_json()["inviti"]] == [r2["invito"]["id"]]


def test_invito_dati_non_validi(amb):
    for corpo in ({"email": "non-email", "ruolo": "operatore"}, {"email": EMAIL[10], "ruolo": "capo"},
                  {"email": ["x"], "ruolo": "operatore"}, {"ruolo": "operatore"}):
        assert _post("/v1/locali/%d/inviti" % A, 1, corpo).status_code == 400, corpo


# ═══════════════════ 5. CSRF, origine, 401 ═══════════════════

def test_csrf_mancante_sbagliato_di_altra_sessione_o_altro_account(amb):
    sql(amb, "INSERT INTO sessioni (token, user_id) VALUES ('sessione-seconda-di-uno-xxxxxxxxxxxxxxxx', 1)")
    url = "/v1/locali/%d/inviti" % A
    corpo = {"email": EMAIL[10], "ruolo": "operatore"}
    prima = _impronta_dati(amb)
    for csrf in ("", "0" * 64, PL.csrf_per(1, "sessione-seconda-di-uno-xxxxxxxxxxxxxxxx"), PL.csrf_per(2, SESS[2])):
        r = _post(url, 1, corpo, csrf=csrf)
        assert r.status_code == 403 and r.get_json()["codice"] == "csrf_non_valido", csrf
    # stesso sito e solo JSON
    r = _post(url, 1, corpo, headers={"Origin": "https://altro.example"})
    assert r.status_code == 403 and r.get_json()["codice"] == "origine_non_ammessa"
    r = _cl().post(url, data="email=x", headers={"Authorization": "Bearer " + SESS[1],
                                                 "X-CSRF-Token": PL.csrf_per(1, SESS[1]),
                                                 "Content-Type": "application/x-www-form-urlencoded"})
    assert r.status_code == 403
    assert _impronta_dati(amb) == prima
    # il token CSRF arriva dalla GET dell'elenco ed è quello giusto
    assert _get("/v1/locali", 1).get_json()["csrf"] == PL.csrf_per(1, SESS[1])


def test_senza_chiave_propria_503_e_nessuna_scrittura_anche_con_admin_secret(amb, monkeypatch):
    """Revisione interna #873 (P2): HMAC dell'email e CSRF NON vengono da ADMIN_SECRET. Senza
    HACCP_LOCALE_CHIAVE (o con una chiave corta) le rotte rispondono 503 anche se ADMIN_SECRET c'è."""
    monkeypatch.delenv(PL.VAR_CHIAVE)
    assert os.environ.get("ADMIN_SECRET")
    prima = _impronta_dati(amb)
    r = _cl().post("/v1/locali", json={"nome": "X", "tipo_attivita": "bar"},
                   headers={"Authorization": "Bearer " + SESS[1], "X-CSRF-Token": "0" * 64})
    assert r.status_code == 503
    assert _get("/v1/locali", 1).status_code == 503
    monkeypatch.setenv(PL.VAR_CHIAVE, "corta-" + "x" * 20)              # < 32 caratteri: come assente
    assert _get("/v1/locali", 1).status_code == 503
    # verifica interna #873 (nota): anche il dettaglio in sola lettura, per tutti i ruoli
    assert [_get("/v1/locali/%d" % A, n).status_code for n in (1, 2, 3, 6)] == [503] * 4
    assert _impronta_dati(amb) == prima


@pytest.mark.parametrize("metodo,url", [("GET", "/v1/locali"), ("GET", "/v1/locali/1"), ("POST", "/v1/locali"),
                                        ("POST", "/v1/locali/1/inviti"), ("POST", "/v1/locali/inviti/accetta"),
                                        ("POST", "/v1/locali/1/membri/1/ruolo"), ("POST", "/v1/locali/1/membri/1/rimuovi"),
                                        ("POST", "/v1/locali/1/inviti/1/revoca"), ("POST", "/v1/locali/1/esci")])
def test_401_senza_sessione_token_falso_mtc1_e_account_disattivato(amb, metodo, url):
    for h in ({}, {"Authorization": "Bearer token-che-non-esiste"},
              {"Authorization": "Bearer mtc1_" + "a" * 43},
              {"Authorization": "Bearer " + SESS[8]}):                      # 8: membro di A, account disattivato
        r = _cl().open(url, method=metodo, json={}, headers=dict(h, **{"X-CSRF-Token": PL.csrf_per(8, SESS[8])}))
        assert r.status_code == 401, (url, h, r.status_code)
        assert r.get_json()["codice"] == "autenticazione_richiesta"


def test_account_disattivato_durante_la_richiesta_401_nessuna_scrittura(amb, monkeypatch):
    """La sessione era valida alla lettura, ma l'account è disattivato prima della transazione:
    blocca_account (prima istruzione) lo vede e non si scrive niente."""
    vero = PL._sessione

    def sessione_poi_disattiva():
        esito = vero()
        sql(amb, "UPDATE utenti SET attivo = FALSE WHERE id = 1")
        return esito
    monkeypatch.setattr(PL, "_sessione", sessione_poi_disattiva)
    prima = _impronta_dati(amb)
    r = _post("/v1/locali", 1, {"nome": "Nuovo", "tipo_attivita": "bar"})
    assert r.status_code == 401
    assert _impronta_dati(amb) == prima


# ═══════════════════ 6. email mai nei log né nelle risposte ═══════════════════

def _tutto_il_log(caplog, capsys):
    out = capsys.readouterr()
    return "\n".join([caplog.text, out.out, out.err] + [str(r.args) for r in caplog.records])


def test_email_mai_nei_log_con_invio_acceso(amb, monkeypatch, caplog, capsys):
    import notifiche
    inviate = []

    def finto(to, subject, body_html, body_text=None):
        inviate.append({"to": to, "html": body_html})
        logging.getLogger("notifiche").info("invio finto")   # nessuna email
        return {"esito": "inviata", "provider": "resend", "codice": 200}
    monkeypatch.setattr(notifiche, "_invia_email_resend_esito", finto)
    monkeypatch.setenv(PL.ATTIVA_EMAIL_INVITI, "1")
    sql(amb, "UPDATE locale SET nome = '<b>Forno</b> & co' WHERE id = %s", (A,))
    caplog.set_level(logging.DEBUG)
    email = "Mario.Segreto@Example.com"
    r = _post("/v1/locali/%d/inviti" % A, 1, {"email": email, "ruolo": "operatore", "lang": "en"})
    assert r.status_code == 201 and r.get_json()["email_inviata"] is True
    assert inviate and inviate[0]["to"] == email.lower()
    assert "&lt;b&gt;Forno&lt;/b&gt; &amp; co" in inviate[0]["html"] and "<b>" not in inviate[0]["html"]   # SEC-26
    testo = _tutto_il_log(caplog, capsys)
    corpo = r.get_data(as_text=True)
    token = r.get_json()["link"].split("#invito=")[1]
    assert "mario.segreto" not in testo.lower()
    assert token not in testo
    assert "mario.segreto" not in corpo.lower()
    assert "invito_locale email esito=inviata" in testo


def test_email_mai_nei_log_con_invio_spento_e_errore_interno(amb, monkeypatch, caplog, capsys):
    import notifiche
    monkeypatch.setattr(notifiche, "_invia_email_resend_esito",
                        lambda **k: pytest.fail("con l'interruttore spento non si invia"))
    caplog.set_level(logging.DEBUG)
    email = "anna.riservata@example.com"
    r = _post("/v1/locali/%d/inviti" % A, 1, {"email": email, "ruolo": "operatore"})
    assert r.status_code == 201 and r.get_json()["email_inviata"] is None
    # errore interno con l'email nel messaggio dell'eccezione (come farebbe un errore del database)
    def esplode(e):
        raise RuntimeError("guasto finto con %s dentro, Key (email)=(%s)" % (e, e))
    monkeypatch.setattr(PL, "email_hmac", esplode)
    r2 = _post("/v1/locali/%d/inviti" % A, 1, {"email": email, "ruolo": "verificatore"})
    assert r2.status_code == 500
    j = r2.get_json()
    assert set(j) == {"errore", "rif"} and "guasto" not in j["errore"] and "anna" not in r2.get_data(as_text=True)
    testo = _tutto_il_log(caplog, capsys)
    assert "anna.riservata" not in testo.lower() and "example.com" not in testo.lower()
    assert j["rif"] in testo                                  # il dettaglio è nel log, ripulito


# ═══════════════════ 7. GET senza scritture, limiti atomici ═══════════════════

def test_get_in_sola_lettura(amb, monkeypatch):
    """Le GET girano su connessioni con default_transaction_read_only: una scrittura farebbe 500."""
    def sola_lettura():
        return amb(options="-c default_transaction_read_only=on")
    monkeypatch.setattr(dbmod, "_get_conn", sola_lettura)
    monkeypatch.setattr(auth, "_get_conn", sola_lettura)
    _invito_sql(amb, A)
    prima = _impronta_dati(amb)
    for n in (1, 2, 3, 6, 7):
        assert _get("/v1/locali", n).status_code == 200
        assert _get("/v1/locali/%d" % A, n).status_code in (200, 404)
    assert _impronta_dati(amb) == prima
    assert sql(amb, "SELECT count(*) FROM locale_limiti")[0][0] == 0
    # e la stessa connessione rifiuta davvero una scrittura (il test misura qualcosa)
    r = _post("/v1/locali", 1, {"nome": "X", "tipo_attivita": "bar"})
    assert r.status_code == 500


def test_limite_creazione_locali_429_senza_incremento(amb):
    limite = PL.LIMITI["crea"][0]
    for i in range(limite):
        assert _post("/v1/locali", 7, {"nome": "Locale %d" % i, "tipo_attivita": "bar"}).status_code == 201
    r = _post("/v1/locali", 7, {"nome": "Uno di troppo", "tipo_attivita": "bar"})
    assert r.status_code == 429 and int(r.headers["Retry-After"]) >= 1
    assert sql(amb, "SELECT conteggio FROM locale_limiti WHERE chiave = 'crea:7'")[0][0] == limite
    assert sql(amb, "SELECT count(*) FROM locale WHERE creato_da = 7")[0][0] == limite


def test_limite_sul_confine_con_lucchetto_passa_una_sola(amb):
    """Contatore a limite-1, riga del contatore bloccata da una connessione di prova, due richieste
    in parallelo: ne passa esattamente una (il limite è dentro l'UPSERT)."""
    limite = PL.LIMITI["crea"][0]
    sql(amb, "INSERT INTO locale_limiti (chiave, finestra, conteggio) VALUES "
             "('crea:7', to_timestamp(floor(extract(epoch FROM now()) / 86400) * 86400), %s)", (limite - 1,))
    blocco = amb()
    blocco.cursor().execute("SELECT 1 FROM locale_limiti WHERE chiave = 'crea:7' FOR UPDATE")
    esiti = []
    fili = [threading.Thread(target=lambda i=i: esiti.append(
        _post("/v1/locali", 7, {"nome": "Corsa %d" % i, "tipo_attivita": "bar"}).status_code)) for i in range(2)]
    for f in fili:
        f.start()
    time.sleep(0.5)
    blocco.rollback()
    blocco.close()
    for f in fili:
        f.join(30)
    assert sorted(esiti) == [201, 429], esiti
    assert sql(amb, "SELECT conteggio FROM locale_limiti WHERE chiave = 'crea:7'")[0][0] == limite


def test_tentativi_di_accettazione_falliti_contano(amb):
    limite = PL.LIMITI["accetta"][0]
    for _ in range(limite):
        assert _post("/v1/locali/inviti/accetta", 10, {"token": PL.PREFISSO_INVITO + "q" * 43}).status_code == 404
    tok, _ = _invito_sql(amb, A)
    assert _post("/v1/locali/inviti/accetta", 10, {"token": tok}).status_code == 429


def test_senza_tabelle_503(amb, monkeypatch, pg_haccp):  # noqa: F811
    vuoto = nuovo_db(pg_haccp, "t1vuoto")
    monkeypatch.setattr(dbmod, "_get_conn", vuoto)
    monkeypatch.setattr(auth, "_get_conn", vuoto)
    sql(vuoto, "INSERT INTO utenti (email, password_h) VALUES ('a@example.com', 'x')")
    sql(vuoto, "INSERT INTO sessioni (token, user_id) VALUES (%s, 1)", (SESS[1],))
    assert _get("/v1/locali", 1).status_code == 503
    assert _post("/v1/locali", 1, {"nome": "X", "tipo_attivita": "bar"}).status_code == 503


def test_pagina_persone_guscio_senza_dati(amb):
    r = _cl().get("/account/persone")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "Forno A" not in html and "example.com" not in html
    assert r.headers["Cache-Control"] == "no-store" and r.headers["X-Frame-Options"] == "DENY"


def test_nessun_collegamento_pubblico_alla_pagina_persone():
    """UI-2: nessuna pagina o script porta a /account/persone (la si raggiunge solo dal link d'invito
    o scrivendo l'indirizzo)."""
    import pathlib
    radice = pathlib.Path(__file__).resolve().parent.parent
    trovati = []
    for cartella in ("templates", "static"):
        for p in (radice / cartella).rglob("*"):
            if p.is_file() and p.suffix in (".html", ".js", ".json") and p.name != "account-persone.html":
                if "/account/persone" in p.read_text(errors="replace"):
                    trovati.append(str(p))
    assert trovati == []


# ═══════════════════ 8. cancellazione dell'account (M8) ═══════════════════

def _cancella(nuova, uid):
    from cancellazione_account import cancella_dati_account
    c = nuova()
    cur = c.cursor()
    conti = cancella_dati_account(cur, uid)
    c.commit()
    c.close()
    return conti


def test_cancellazione_account_il_locale_resta_la_persona_sparisce(amb):
    prepara(amb, secondo_titolare=True)                                # 1 e 10 titolari
    tok, iid = _invito_sql(amb, A, email=EMAIL[7])                     # invito aperto all'email di 7
    _tok2, iid2 = _invito_sql(amb, A, email="altra@example.com", creato_da=2, n="da2")
    assert _post("/v1/locali/%d/membri/%d/ruolo" % (A, membro(amb, A, 9)), 1, {"ruolo": "verificatore"}).status_code == 200
    _cancella(amb, 3)            # operatore
    _cancella(amb, 7)            # destinatario dell'invito aperto
    _cancella(amb, 2)            # responsabile che aveva creato un invito
    _cancella(amb, 1)            # titolare e creatore del locale (resta il titolare 10)
    assert sql(amb, "SELECT nome, creato_da FROM locale WHERE id = %s", (A,)) == [("Forno A", None)]
    assert sql(amb, "SELECT count(*) FROM locale_membro WHERE user_id IN (1, 2, 3) OR chiuso_da IN (1, 2, 3)")[0][0] == 0
    assert sql(amb, "SELECT count(*) FROM locale_membro WHERE stato = 'account_cancellato'")[0][0] == 3
    assert sql(amb, "SELECT count(*) FROM locale_invito WHERE id = %s", (iid,))[0][0] == 0
    assert sql(amb, "SELECT count(*) FROM locale_invito WHERE creato_da IN (1, 2)")[0][0] == 0
    # l'invito aperto creato dal responsabile cancellato è revocato, con l'email svuotata
    assert sql(amb, "SELECT revocato_il IS NOT NULL, email_hmac, email_mascherata FROM locale_invito WHERE id = %s",
               (iid2,)) == [(True, None, None)]
    # gli altri restano membri, e il locale resta loro, con un titolare
    assert sorted(r[0] for r in sql(amb, "SELECT user_id FROM locale_membro WHERE locale_id = %s AND stato = 'attivo'",
                                    (A,))) == [4, 5, 8, 9, 10]
    assert _get("/v1/locali/%d" % A, 1).status_code == 401
    assert _get("/v1/locali/%d" % A, 4).status_code == 200


def test_cancellazione_account_non_si_ferma_per_vincoli_verso_utenti(amb):
    """Le tabelle nuove non hanno chiavi esterne verso utenti: cancellazione_account non si annulla."""
    righe = sql(amb, "SELECT conrelid::regclass::text FROM pg_constraint WHERE contype = 'f' "
                     "AND confrelid = 'utenti'::regclass")
    assert {r[0] for r in righe} == {"sessioni"}
    _cancella(amb, 4)
