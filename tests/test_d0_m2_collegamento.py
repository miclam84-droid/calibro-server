"""D0 M2 (25/12): consenso, scambio, rinnovo, revoca, revoca totale, Collegamenti, cancellazione.

Fonte: D0 v2 §2.1, §2.2, §2.6, §2.7, §5 (CA2, CA3, CA13, CA14, CA15, CA17) e §10 (M2); addendum
D0-v2-ADDENDUM-SEI-CORREZIONI punti 1 (matrice a–f sulla rotta), 4 (segreto client) e 6 (revoca
contro rinnovo). Applicazione VERA (`from app import app`, rotte registrate), Postgres VERO locale
usa e getta (fixture `pg` di test_cancella_account.py), schema dal comando vero
`flask migra-collegamento`. Per le letture col token si usa la fixture `chiamate` di M1 (il
decoratore messo, solo nel test, sulle 6 rotte vere: in produzione arriva con M3).
Segreti, sessioni e ADMIN_SECRET sono valori finti messi con monkeypatch.
"""
import datetime
import hmac as _hmac
import itertools
import secrets
import threading
import time

import pytest

import auth
import collegamento as C
import config
import db as dbmod
import routes.auth_routes as ar
import routes.collegamento_rotte as R
from app import app as APP

from test_cancella_account import pg  # noqa: F401  (fixture)
from test_d0_m1_collegamento import chiamate, _chiama, _lontano_dal_bordo  # noqa: F401  (fixture e aiutanti di M1)

SEG = "segreto-finto-corrente-solo-test-m2-" + "c" * 12
SEG_OLD = "segreto-finto-precedente-solo-test-m2-" + "p" * 10
S1, S2, S3 = "sessione-finta-uno-" + "1" * 20, "sessione-finta-due-" + "2" * 20, "sessione-finta-tre-" + "3" * 20
PW = "password-giusta-123"
AVVISO_IT = ("In questa versione Matter non separa i dati per sede: tutte le attività collegate a questo "
             "account Matter vedono le stesse ricette.")
_IP = itertools.count(1)
# A1: chiave dedicata dell'account_ref, finta (32 byte in base64url), solo nei test
CHIAVE_REF = "Y2hpYXZlLWZpbnRhLWRlbC1yZWYtc29sby10ZXN0LTMy"


# ═══════════════════ ambiente ═══════════════════

@pytest.fixture(scope="module")
def base(pg):  # noqa: F811
    psycopg2 = pg["psycopg2"]
    pg["n"] += 1
    nome = "m2coll%d" % pg["n"]
    par = {k: pg[k] for k in ("host", "port", "user")}
    adm = psycopg2.connect(dbname="postgres", **par)
    adm.autocommit = True
    adm.cursor().execute("CREATE DATABASE %s" % nome)
    adm.close()

    def nuova():
        return psycopg2.connect(dbname=nome, **par)
    c = nuova()
    c.cursor().execute("CREATE TABLE utenti (id SERIAL PRIMARY KEY, email TEXT UNIQUE NOT NULL, "
                       "password_h TEXT NOT NULL, attivo BOOLEAN DEFAULT TRUE); "
                       "CREATE TABLE sessioni (token TEXT PRIMARY KEY, user_id INTEGER REFERENCES utenti(id), "
                       "ts TIMESTAMPTZ DEFAULT now(), scade TIMESTAMPTZ DEFAULT now() + INTERVAL '1 day')")
    c.commit()
    c.close()
    return nuova


@pytest.fixture
def amb(base, monkeypatch):
    def chiudi(conn):
        try:
            conn.close()
        except Exception:
            pass
    for mod in (dbmod, auth, ar):
        monkeypatch.setattr(mod, "_get_conn", base)
        monkeypatch.setattr(mod, "_release_conn", chiudi)
    monkeypatch.setattr(config, "DATABASE_URL", "postgres://test-locale")
    monkeypatch.setattr(auth, "DATABASE_URL", "postgres://test-locale")
    monkeypatch.setattr(ar, "DATABASE_URL", "postgres://test-locale")
    r = APP.test_cli_runner().invoke(args=["migra-collegamento"])
    assert r.exit_code == 0, r.output
    h = auth._hash_pw(PW)
    _sql(base, "TRUNCATE collegamento_accessi, collegamento_limiti, collegamento_token, collegamento_richiesta, "
               "collegamento, sessioni, utenti RESTART IDENTITY CASCADE")
    _sql(base, "INSERT INTO utenti (email, password_h, attivo) VALUES ('uno@example.com', %s, TRUE), "
               "('due@example.com', %s, TRUE), ('tre@example.com', %s, TRUE)", (h, h, h))
    _sql(base, "INSERT INTO sessioni (token, user_id) VALUES (%s, 1), (%s, 2), (%s, 3)", (S1, S2, S3))
    monkeypatch.setenv("ADMIN_SECRET", "admin-finto-solo-test-m2")
    monkeypatch.setenv("IP_PROXY_FIDATI", "1")
    monkeypatch.delenv("IP_FONTE", raising=False)
    monkeypatch.setenv("MATTER_CIFRA_SEGRETO", SEG)
    for v in ("MATTER_CIFRA_SEGRETO_PRECEDENTE", "MATTER_CIFRA_SEGRETO_PRECEDENTE_FINO_AL"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("MATTER_CIFRA_URL_RITORNO", "https://cifra.example/torna")
    monkeypatch.setenv("MATTER_CIFRA_REF_CHIAVE", CHIAVE_REF)
    return base


def _sql(nuova, sql, par=()):
    c = nuova()
    cur = c.cursor()
    cur.execute(sql, par)
    righe = cur.fetchall() if cur.description else None
    c.commit()
    c.close()
    return righe


def _uno(nuova, sql, par=()):
    return _sql(nuova, sql, par)[0][0]


def _cl():
    return APP.test_client()


def _ip():
    n = next(_IP)
    return {"X-Real-IP": "10.%d.%d.%d" % (n // 65536 % 256, n // 256 % 256, n % 256)}


def _verifier():
    return secrets.token_urlsafe(48)


def _avvia(attivita="att-1", conto="conto-1", ambiti=("sicurezza:leggi", "ricette:leggi"), segreto=SEG,
           verifier=None, headers=None, **extra):
    v = verifier or _verifier()
    corpo = {"segreto_client": segreto, "sfida": R.sfida_s256(v), "metodo_sfida": "S256",
             "cifra_conto_id": conto, "cifra_attivita_id": attivita, "etichetta_attivita": "Bar " + attivita,
             "etichetta_conto": "Conto " + conto, "etichetta_referente": "Mario", "ambiti": list(ambiti)}
    corpo.update(extra)
    r = _cl().post("/v1/collegamento/avvia", json=corpo, headers=headers or _ip())
    return r, v


def _bearer(t):
    return {"Authorization": "Bearer " + t}


def _dettagli(rid, sess=S1, lingua="it"):
    return _cl().post("/v1/collegamento/richiesta", json={"richiesta": rid, "lingua": lingua}, headers=_bearer(sess))


def _conferma(rid, det, sess=S1, csrf=None, headers=None, **sovr):
    corpo = {"richiesta": rid, "versione_testo": det["versione_testo"], "impronta": det["impronta"],
             "lingua": det["lingua"], "tipo_consenso": det.get("tipo_consenso", "ordinario")}
    corpo.update(sovr)
    h = dict(_bearer(sess), **{"X-CSRF-Token": det["csrf"] if csrf is None else csrf})
    h.update(headers or {})
    return _cl().post("/v1/collegamento/conferma", json=corpo, headers=h)


def _scambia(rid, verifier, segreto=SEG):
    return _cl().post("/v1/collegamento/scambia", json={"richiesta_id": rid, "code_verifier": verifier,
                                                        "segreto_client": segreto}, headers=_ip())


def _accetta(token):
    return _cl().post("/v1/collegamento/accetta", headers=dict(_bearer(token), **_ip()))


def _flusso(sess=S1, attivita="att-1", conto="conto-1", accetta=True, sostituisci=None):
    """avvia → dettagli → conferma → scambia (→ accetta, A1 punto D, come farebbe Cifra dopo il
    confronto del ref). Restituisce (collegamento_id, token)."""
    extra = {} if sostituisci is None else {"sostituisci_account": sostituisci}
    r, v = _avvia(attivita=attivita, conto=conto, **extra)
    assert r.status_code == 201, r.get_json()
    rid = r.get_json()["richiesta_id"]
    det = _dettagli(rid, sess).get_json()
    assert _conferma(rid, det, sess).status_code == 200
    s = _scambia(rid, v)
    assert s.status_code == 200, s.get_json()
    if accetta:
        assert _accetta(s.get_json()["token"]).status_code == 200
    return s.get_json()["collegamento_id"], s.get_json()["token"]


def _rinnova(token):
    return _cl().post("/v1/collegamento/rinnova", headers=dict(_bearer(token), **_ip()))


def _revoca(token):
    return _cl().post("/v1/collegamento/revoca", headers=dict(_bearer(token), **_ip()))


def _accessi(nuova, categoria=None):
    sql = "SELECT categoria, collegamento_id, motivo, codice, esito FROM collegamento_accessi"
    if categoria:
        return _sql(nuova, sql + " WHERE categoria = %s ORDER BY id", (categoria,))
    return _sql(nuova, sql + " ORDER BY id")


def _n_token(nuova):
    return _uno(nuova, "SELECT count(*) FROM collegamento_token")


# ═══════════════════ 1. flusso completo, pagina di consenso (D0-1, D0-2) ═══════════════════

def test_flusso_completo_consenso_registrato_token_una_volta(amb, chiamate):
    r, v = _avvia()
    assert r.status_code == 201 and r.headers["Cache-Control"] == "no-store"
    rid = r.get_json()["richiesta_id"]
    assert r.get_json()["pagina"] == "/collega#richiesta=" + rid          # frammento: mai al server (riserve M2)
    assert _uno(amb, "SELECT count(*) FROM collegamento_richiesta WHERE id_sha256 = %s", (C.sha256_hex(rid),)) == 1
    assert _uno(amb, "SELECT count(*) FROM collegamento_richiesta WHERE id_sha256 = %s", (rid,)) == 0  # mai in chiaro
    d = _dettagli(rid)
    assert d.status_code == 200 and d.headers["Cache-Control"] == "no-store"
    det = d.get_json()
    t = det["testo"]
    assert t["righe"][0] == ["Servizio", "Cifra"]
    assert t["righe"][1] == ["Attività", "Bar att-1"]
    assert t["righe"][2] == ["Account Cifra", "Conto conto-1 (referente: Mario)"]
    assert t["righe"][3] == ["Account Matter che autorizza", "uno@example.com"]     # A1 R5
    assert t["cifra_riceve"].count("un•••@example.com") == 1 and t["sostituzione"] is None
    assert t["permessi"] == ["leggere le tue ricette e i loro profili",
                             "leggere i profili di sicurezza calcolati da Matter"]
    assert len(t["conseguenze"]) == 4 and "Account → Collegamenti" in t["conseguenze"][3]
    assert t["avviso"] == AVVISO_IT
    assert t["gia_collegate"] == ["Nessuna."]
    assert det["versione_testo"] == R.VERSIONE_TESTO_CORRENTE == "consenso-d0-v2" and len(det["impronta"]) == 64
    assert det["tipo_consenso"] == "ordinario"
    c = _conferma(rid, det)
    assert c.status_code == 200
    assert c.get_json()["ritorno"] == "https://cifra.example/torna?richiesta=" + rid
    assert _uno(amb, "SELECT count(*) FROM collegamento") == 0                  # A1 R1: solo il consenso
    assert _sql(amb, "SELECT confermata_da, versione_testo, lingua, impronta_testo, ip_hmac_conferma ~ '^[0-9a-f]{64}$', "
                     "sigillo_consenso ~ '^[0-9a-f]{64}$', esito FROM collegamento_richiesta") == [
        (1, "consenso-d0-v2", "it", det["impronta"], True, True, None)]
    s = _scambia(rid, v)
    assert s.status_code == 200 and s.headers["Cache-Control"] == "no-store"
    tok = s.get_json()["token"]
    assert tok.startswith("mtc1_") and s.get_json()["collegamento_id"] == 1
    assert s.get_json()["stato"] == "da_accettare"
    am = s.get_json()["account_matter"]
    assert am["etichetta"] == "un•••@example.com" and am["tipo_consenso"] == "ordinario"
    assert am["ref"].startswith("r1.") and am["confermato_il"]
    riga = _sql(amb, "SELECT user_id, ambiti, versione_ambiti, versione_testo, lingua, impronta_testo, stato, "
                     "account_ref, etichetta_account, tipo_consenso, sostituisce_id, accettato_il FROM collegamento")
    assert riga == [(1, ["ricette:leggi", "sicurezza:leggi"], "ambiti-v1", "consenso-d0-v2", "it",
                     det["impronta"], "attivo", am["ref"], "un•••@example.com", "ordinario", None, None)]
    assert _uno(amb, "SELECT token_sha256 FROM collegamento_token") == C.sha256_hex(tok)   # CA9
    assert _scambia(rid, v).status_code == 400                                             # una volta sola
    assert _chiama("cifra.ricette_per_cifra", tok).status_code == 403                    # A1 D: da accettare
    assert _accetta(tok).status_code == 200
    assert _chiama("cifra.ricette_per_cifra", tok).status_code == 200
    assert {(a[0], a[2]) for a in _accessi(amb)} >= {("azione_titolare", "consenso_dato"),
                                                     ("azione_titolare", "accettazione"),
                                                     ("rinnovo_revoca", "avvio"), ("rinnovo_revoca", "scambio")}


def test_pagina_consenso_in_tre_lingue_e_attivita_gia_collegate(amb):
    _flusso(attivita="att-a")
    _flusso(sess=S2, attivita="att-b", conto="conto-2")             # di un altro account: non compare
    r, _v = _avvia(attivita="att-c")
    rid = r.get_json()["richiesta_id"]
    impronte = set()
    for lingua, avviso in (("it", "non separa i dati per sede"), ("en", "does not separate data by location"),
                           ("es", "no separa los datos por local")):
        det = _dettagli(rid, lingua=lingua).get_json()
        assert det["lingua"] == lingua and avviso in det["testo"]["avviso"]
        assert det["testo"]["gia_collegate"] == ["Bar att-a — Conto conto-1"]
        impronte.add(det["impronta"])
    assert len(impronte) == 3
    # la lingua scelta resta nel collegamento
    det = _dettagli(rid, lingua="es").get_json()
    assert _conferma(rid, det).status_code == 200
    assert _uno(amb, "SELECT lingua FROM collegamento_richiesta WHERE cifra_attivita_id = 'att-c'") == "es"


# ═══════════════════ 2. CA14: sessione, richiesta, CSRF ═══════════════════

def test_ca14_senza_sessione_401_richiesta_scaduta_o_usata_400(amb):
    r, v = _avvia()
    rid = r.get_json()["richiesta_id"]
    assert _cl().post("/v1/collegamento/richiesta", json={"richiesta": rid}).status_code == 401
    assert _dettagli(rid, sess="sconosciuta").status_code == 401
    _cid, tok = _flusso(attivita="att-z")
    assert _dettagli(rid, sess=tok).status_code == 401                 # un token mtc1_ non è una sessione
    _sql(amb, "UPDATE utenti SET attivo = FALSE WHERE id = 1")
    assert _dettagli(rid).status_code == 401                           # account disattivato
    _sql(amb, "UPDATE utenti SET attivo = TRUE WHERE id = 1")
    det = _dettagli(rid).get_json()
    _sql(amb, "UPDATE collegamento_richiesta SET creata_il = now() - INTERVAL '1 hour', "
              "scade_il = now() - INTERVAL '1 second' WHERE id_sha256 = %s", (C.sha256_hex(rid),))
    assert _dettagli(rid).status_code == 400
    assert _conferma(rid, det).status_code == 400                      # scaduta
    r2, v2 = _avvia(attivita="att-2")
    rid2 = r2.get_json()["richiesta_id"]
    det2 = _dettagli(rid2).get_json()
    assert _conferma(rid2, det2).status_code == 200
    assert _conferma(rid2, det2).status_code == 400                    # già confermata
    assert _scambia(rid2, v2).status_code == 200
    assert _dettagli(rid2).status_code == 400                          # usata
    assert _dettagli("x" * 43 + "@").status_code == 400


def test_conferma_csrf_stesso_sito_post_json(amb):
    r, _v = _avvia()
    rid = r.get_json()["richiesta_id"]
    det = _dettagli(rid).get_json()
    det_due = _dettagli(rid, sess=S2).get_json()
    assert _conferma(rid, det, csrf="").status_code == 403
    assert _conferma(rid, det, csrf=det_due["csrf"]).status_code == 403      # CSRF di un'altra sessione
    assert _conferma(rid, det, headers={"Origin": "https://sito-cattivo.example"}).status_code == 403
    h = dict(_bearer(S1), **{"X-CSRF-Token": det["csrf"]})
    assert _cl().post("/v1/collegamento/conferma", data={"richiesta": rid}, headers=h).status_code == 403
    assert _cl().get("/v1/collegamento/conferma", headers=h).status_code == 405
    assert _cl().post("/v1/collegamento/conferma", json={"richiesta": rid}).status_code == 401
    assert _uno(amb, "SELECT count(*) FROM collegamento") == 0
    assert _conferma(rid, det, headers={"Origin": "http://localhost"}).status_code == 200   # stesso sito


# ═══════════════════ 3. CA17: consenso versionato ═══════════════════

def test_ca17_versione_o_impronta_diverse_409(amb, monkeypatch):
    r, _v = _avvia()
    rid = r.get_json()["richiesta_id"]
    det = _dettagli(rid).get_json()
    assert _conferma(rid, det, versione_testo="consenso-d0-v0").status_code == 409
    assert _conferma(rid, det, impronta="0" * 64).status_code == 409
    assert _conferma(rid, det, lingua="en").status_code == 409                 # testo mostrato in italiano
    # tra la pagina e il sì cambia l'elenco delle attività già collegate: 409, si rilegge
    _flusso(attivita="att-nuova")
    risposta = _conferma(rid, det)
    assert risposta.status_code == 409 and risposta.get_json()["codice"] == "consenso_cambiato"
    det = _dettagli(rid).get_json()
    # gli ambiti cambiano versione dopo l'avvio: la richiesta v1 non si conferma più
    monkeypatch.setattr(C, "VERSIONE_AMBITI_CORRENTE", "ambiti-v2")
    assert _conferma(rid, det).status_code == 409
    monkeypatch.setattr(C, "VERSIONE_AMBITI_CORRENTE", "ambiti-v1")
    assert _conferma(rid, det).status_code == 200
    assert _uno(amb, "SELECT impronta_testo FROM collegamento_richiesta WHERE cifra_attivita_id = 'att-1'") == det["impronta"]


# ═══════════════════ 4. CA2 aggiornato (A1, dichiarato): senza sostituisci 409, con sostituisci revoca ═══════════════════

def test_ca2_aggiornato(amb, chiamate):
    c1, t1 = _flusso(attivita="att-x")
    cy, ty = _flusso(attivita="att-y")
    assert _chiama("cifra.ricette_per_cifra", t1).get_json()["collegamento"] == c1
    # un altro account sulla stessa attività SENZA sostituisci_account: 409 alla conferma (cortesia)
    r, v = _avvia(attivita="att-x")
    rid = r.get_json()["richiesta_id"]
    risposta = _conferma(rid, _dettagli(rid, S2).get_json(), S2)
    assert risposta.status_code == 409 and risposta.get_json()["codice"] == "account_diverso"
    assert risposta.get_json()["errore"].startswith("Questa attività di Cifra è collegata a un altro account Matter")
    assert _uno(amb, "SELECT stato FROM collegamento WHERE id = %s", (c1,)) == "attivo"
    # CON sostituisci_account (autorizzato in Cifra): il primo è revocato allo scambio
    c2, t2 = _flusso(sess=S2, attivita="att-x", sostituisci=True)
    assert _sql(amb, "SELECT stato, revocato_da, motivo FROM collegamento WHERE id = %s", (c1,)) == \
        [("revocato", "automatica", "sostituito_altro_account")]
    assert _sql(amb, "SELECT tipo_consenso, sostituisce_id FROM collegamento WHERE id = %s", (c2,)) == \
        [("sostituzione", c1)]
    assert _chiama("cifra.ricette_per_cifra", t1).status_code == 401
    assert _chiama("cifra.ricette_per_cifra", t2).get_json()["user_id"] == 2
    assert _chiama("cifra.ricette_per_cifra", ty).status_code == 200


# ═══════════════════ 5. avvia: segreto e dati ═══════════════════

def test_avvia_rifiuti_senza_scrivere_richieste(amb):
    assert _avvia(segreto="sbagliato")[0].status_code == 401
    assert _avvia(segreto=None)[0].status_code == 401
    assert _avvia(ambiti=["prezzi:leggi"])[0].get_json()["codice"] == "ambito_non_concedibile"
    assert _avvia(ambiti=["haccp:leggi", "sicurezza:leggi"])[0].status_code == 400
    assert _avvia(ambiti=["cucina:scrivi"])[0].get_json()["codice"] == "ambito_sconosciuto"
    assert _avvia(ambiti=[])[0].status_code == 400
    assert _avvia(metodo_sfida="plain")[0].status_code == 400
    assert _avvia(sfida="corta")[0].status_code == 400
    assert _avvia(etichetta_attivita="Bar\x00nascosto")[0].status_code == 400
    assert _avvia(cifra_attivita_id="a b?c")[0].status_code == 400
    assert _cl().post("/v1/collegamento/avvia", data="x", headers=_ip()).status_code == 400
    assert _uno(amb, "SELECT count(*) FROM collegamento_richiesta") == 0
    assert _avvia(etichetta_referente=None)[0].status_code == 201


def _limite(nuova, chiave):
    return _sql(nuova, "SELECT coalesce(sum(conteggio), 0) FROM collegamento_limiti WHERE chiave = %s",
                (chiave,))[0][0]


def test_limiti_avvio_ordine_di_grandezza():
    """Tre livelli (revisore 25/12): attività < IP < globale, finestra di 15 minuti."""
    assert C.LIMITE_AVVIO_ATTIVITA < C.LIMITE_AVVIO_IP < C.LIMITE_AVVIO_GLOBALE
    assert C.FINESTRA_IP_SECONDI == 900


def test_attivita_oltre_il_limite_non_blocca_un_altra_dietro_lo_stesso_ip(amb):
    ip = {"X-Real-IP": "10.250.0.1"}
    codici = [_avvia(attivita="att-A", headers=ip)[0] for _ in range(C.LIMITE_AVVIO_ATTIVITA + 1)]
    assert [r.status_code for r in codici[:-1]] == [201] * C.LIMITE_AVVIO_ATTIVITA
    assert codici[-1].status_code == 429 and codici[-1].get_json()["codice"] == "troppe_richieste_attivita"
    assert int(codici[-1].headers["Retry-After"]) >= 1
    r, v = _avvia(attivita="att-B", headers=ip)                      # stessa IP, altra attività
    assert r.status_code == 201
    # stesso id attività sotto un altro conto Cifra: è un'altra attività
    assert _avvia(attivita="att-A", conto="conto-2", headers=ip)[0].status_code == 201
    # scambia conta sull'attività della richiesta: att-A è esaurita, att-B no. A1 R6: ogni
    # avvia ha chiuso la richiesta precedente della stessa attività, vale solo l'ultima
    rid_a = codici[-2].get_json()["richiesta_id"]
    assert _conferma(rid_a, _dettagli(rid_a).get_json()).status_code == 200
    s = _cl().post("/v1/collegamento/scambia", json={"richiesta_id": rid_a, "code_verifier": _verifier(),
                                                     "segreto_client": SEG}, headers=ip)
    assert s.status_code == 429 and s.get_json()["codice"] == "troppe_richieste_attivita"
    assert _uno(amb, "SELECT usata_il FROM collegamento_richiesta WHERE id_sha256 = %s",
                (C.sha256_hex(rid_a),)) is None                      # il 429 non brucia la richiesta
    rid_b = r.get_json()["richiesta_id"]
    assert _conferma(rid_b, _dettagli(rid_b).get_json()).status_code == 200
    s = _cl().post("/v1/collegamento/scambia", json={"richiesta_id": rid_b, "code_verifier": v,
                                                     "segreto_client": SEG}, headers=ip)
    assert s.status_code == 200, s.get_json()
    assert ("non_autorizzato", None, "troppe_richieste_attivita", 429, "rifiutato") in _accessi(amb)


def test_attivita_contata_solo_dopo_il_segreto_client(amb):
    ip = {"X-Real-IP": "10.250.0.2"}
    for _ in range(C.LIMITE_AVVIO_ATTIVITA + 5):
        assert _avvia(attivita="att-A", segreto="sbagliato", headers=ip)[0].status_code == 401
    assert _limite(amb, C.chiave_avvio_attivita("conto-1", "att-A")) == 0
    assert _limite(amb, C.CHIAVE_AVVIO_GLOBALE) == 0
    assert _avvia(attivita="att-A", headers=ip)[0].status_code == 201  # l'attività ha ancora tutto
    assert _limite(amb, C.chiave_avvio_attivita("conto-1", "att-A")) == 1


def test_ip_oltre_il_limite_largo_bloccato_anche_senza_segreto(amb):
    ip = {"X-Real-IP": "10.250.0.3"}
    for _ in range(C.LIMITE_AVVIO_IP):
        assert _avvia(segreto="sbagliato", headers=ip)[0].status_code == 401
    r = _avvia(headers=ip)[0]                                        # anche col segreto giusto
    assert r.status_code == 429 and r.get_json()["codice"] == "troppe_richieste"
    assert int(r.headers["Retry-After"]) >= 1
    r = _cl().post("/v1/collegamento/scambia", json={}, headers=ip)
    assert r.status_code == 429 and r.get_json()["codice"] == "troppe_richieste"
    assert _uno(amb, "SELECT count(*) FROM collegamento_richiesta") == 0
    assert _avvia(headers={"X-Real-IP": "10.250.0.4"})[0].status_code == 201   # altra IP: passa


def test_limite_globale_di_emergenza(amb, monkeypatch):
    monkeypatch.setattr(C, "LIMITE_AVVIO_GLOBALE", 12)              # valore piccolo solo nel test
    esiti = [_avvia(attivita="g-%d" % i)[0] for i in range(12)]     # attività e IP tutte diverse
    assert [r.status_code for r in esiti] == [201] * 12
    r = _avvia(attivita="g-nuova")[0]
    assert r.status_code == 429 and r.get_json()["codice"] == "troppe_richieste_globale"
    assert int(r.headers["Retry-After"]) >= 1
    # il globale rifiutato non consuma il contatore dell'attività (tutti o nessuno)
    assert _limite(amb, C.chiave_avvio_attivita("conto-1", "g-nuova")) == 0


def test_attivita_oltre_il_limite_non_consuma_il_globale(amb, monkeypatch):
    monkeypatch.setattr(C, "LIMITE_AVVIO_GLOBALE", C.LIMITE_AVVIO_ATTIVITA + 1)
    ip = {"X-Real-IP": "10.250.0.5"}
    for _ in range(C.LIMITE_AVVIO_ATTIVITA):
        assert _avvia(attivita="att-A", headers=ip)[0].status_code == 201
    for _ in range(20):                                             # att-A insiste oltre il limite
        assert _avvia(attivita="att-A", headers=ip)[0].get_json()["codice"] == "troppe_richieste_attivita"
    assert _limite(amb, C.CHIAVE_AVVIO_GLOBALE) == C.LIMITE_AVVIO_ATTIVITA
    assert _avvia(attivita="att-B", headers=ip)[0].status_code == 201  # c'è ancora posto per le altre


# ═══════════════════ 6. segreto client (addendum 4) ═══════════════════

def _quando(**delta):
    return (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(**delta)).isoformat()


def test_segreto_corrente_precedente_e_scadenza(amb, monkeypatch):
    assert _avvia(segreto=SEG)[0].status_code == 201
    assert _avvia(segreto=SEG_OLD)[0].status_code == 401
    monkeypatch.setenv("MATTER_CIFRA_SEGRETO_PRECEDENTE", SEG_OLD)
    assert _avvia(segreto=SEG_OLD)[0].status_code == 401                        # senza data: rifiutato
    for data, atteso in ((_quando(hours=1), 201), (_quando(hours=-1), 401), (_quando(days=8), 401),
                         ("domani", 401), (_quando(days=6, hours=23), 201)):
        monkeypatch.setenv("MATTER_CIFRA_SEGRETO_PRECEDENTE_FINO_AL", data)
        assert _avvia(segreto=SEG_OLD)[0].status_code == atteso, data
        assert _avvia(segreto=SEG)[0].status_code == 201
    monkeypatch.delenv("MATTER_CIFRA_SEGRETO")
    assert _avvia(segreto=SEG)[0].status_code == 401                            # variabile mancante
    assert _avvia(segreto="")[0].status_code == 401
    monkeypatch.setenv("MATTER_CIFRA_SEGRETO", "corto")
    assert _avvia(segreto="corto")[0].status_code == 401                        # meno di 32 caratteri


def test_segreto_a_tempo_costante_contro_tutte_le_versioni(monkeypatch):
    confronti = []
    vero = _hmac.compare_digest

    def spia(a, b):
        confronti.append(1)
        return vero(a, b)
    monkeypatch.setattr(R.hmac, "compare_digest", spia)
    monkeypatch.setenv("MATTER_CIFRA_SEGRETO", SEG)
    monkeypatch.delenv("MATTER_CIFRA_SEGRETO_PRECEDENTE", raising=False)
    for valore in (SEG, "sbagliato", "", None):
        confronti.clear()
        R.segreto_client_ok(valore)
        assert len(confronti) == 2                                   # corrente e precedente, sempre


def test_segreto_mai_in_risposte_e_log(amb, monkeypatch, capsys, caplog):
    monkeypatch.setenv("MATTER_CIFRA_SEGRETO_PRECEDENTE", SEG_OLD)
    monkeypatch.setenv("MATTER_CIFRA_SEGRETO_PRECEDENTE_FINO_AL", _quando(hours=1))
    testi = []
    for s in (SEG, SEG_OLD, "sbagliato-" + SEG):
        r, v = _avvia(segreto=s)
        testi.append(r.get_data(as_text=True))
        if r.status_code == 201:
            testi.append(_scambia(r.get_json()["richiesta_id"], v, segreto=s).get_data(as_text=True))
    out = capsys.readouterr()
    tutto = "\n".join(testi) + out.out + out.err + caplog.text
    assert SEG not in tutto and SEG_OLD not in tutto
    assert _uno(amb, "SELECT count(*) FROM collegamento_accessi WHERE motivo = 'segreto_non_valido'") == 1


# ═══════════════════ 7. scambio: PKCE e segreto (CA14) ═══════════════════

def test_scambia_verifier_o_segreto_sbagliati_401(amb):
    r, v = _avvia()
    rid = r.get_json()["richiesta_id"]
    assert _scambia(rid, v).status_code == 400                       # non ancora confermata
    det = _dettagli(rid).get_json()
    assert _conferma(rid, det).status_code == 200
    assert _scambia(rid, v, segreto="sbagliato").status_code == 401  # la richiesta resta valida
    assert _scambia(rid, v[:-1] + ("A" if v[-1] != "A" else "B")).status_code == 401
    assert _scambia(rid, v).status_code == 400                       # verifier sbagliato: richiesta bruciata
    assert _n_token(amb) == 0
    r2, v2 = _avvia(attivita="att-2")
    rid2 = r2.get_json()["richiesta_id"]
    assert _conferma(rid2, _dettagli(rid2).get_json()).status_code == 200
    _sql(amb, "UPDATE collegamento_richiesta SET creata_il = now() - INTERVAL '1 hour', "
              "scade_il = now() - INTERVAL '1 second' WHERE id_sha256 = %s", (C.sha256_hex(rid2),))
    assert _scambia(rid2, v2).status_code == 400                     # scaduta
    assert _scambia("corto", v2).status_code == 400


# ═══════════════════ 8. rinnovo: matrice a–f dell'addendum 1 ═══════════════════

def _testa(nuova, cid):
    return _sql(nuova, "SELECT id FROM collegamento_token WHERE collegamento_id = %s AND revocato_il IS NULL "
                       "AND sostituito_da IS NULL", (cid,))


def _rifiuto_rinnovo(nuova, token, stato, codice, cid):
    prima_tok, prima_reg = _n_token(nuova), len(_accessi(nuova, "rinnovo_revoca"))
    r = _rinnova(token)
    assert r.status_code == stato and r.get_json()["codice"] == codice
    assert "token" not in r.get_json()
    assert _n_token(nuova) == prima_tok                                       # nessun token nuovo
    righe = _accessi(nuova, "rinnovo_revoca")
    assert len(righe) == prima_reg + 1 and righe[-1][1:4] == (cid, codice, stato)


def test_rinnovo_matrice_a_f(amb, chiamate):
    # f. valido → nuovo token di testa; il vecchio in grazia (10 minuti)
    cid, t0 = _flusso()
    r = _rinnova(t0)
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
    t1 = r.get_json()["token"]
    assert t1 != t0 and len(_testa(amb, cid)) == 1
    minuti = _uno(amb, "SELECT extract(epoch FROM grazia_fino_al - now()) / 60 FROM collegamento_token "
                       "WHERE token_sha256 = %s", (C.sha256_hex(t0),))
    assert 9 < float(minuti) <= 10
    # d. in grazia: legge, ma non rinnova
    assert _chiama("cifra.ricette_per_cifra", t0).status_code == 200
    _rifiuto_rinnovo(amb, t0, 409, "gia_rinnovato", cid)
    # c. sostituito con la grazia finita
    _sql(amb, "UPDATE collegamento_token SET grazia_fino_al = now() - INTERVAL '1 second' "
              "WHERE token_sha256 = %s", (C.sha256_hex(t0),))
    _rifiuto_rinnovo(amb, t0, 401, "token_sostituito", cid)
    # e. scaduto: non rinnova, serve un nuovo consenso
    _sql(amb, "UPDATE collegamento_token SET emesso_il = now() - INTERVAL '91 days', "
              "scade_il = now() - INTERVAL '1 second' WHERE token_sha256 = %s", (C.sha256_hex(t1),))
    _rifiuto_rinnovo(amb, t1, 401, "token_scaduto", cid)
    # b. token revocato
    cid2, t2 = _flusso(attivita="att-2")
    _sql(amb, "UPDATE collegamento_token SET revocato_il = now() WHERE token_sha256 = %s", (C.sha256_hex(t2),))
    _rifiuto_rinnovo(amb, t2, 401, "token_revocato", cid2)
    # a. collegamento revocato (prevale su tutto)
    cid3, t3 = _flusso(attivita="att-3")
    _sql(amb, "UPDATE collegamento SET stato = 'revocato', revocato_il = now() WHERE id = %s", (cid3,))
    _rifiuto_rinnovo(amb, t3, 401, "collegamento_revocato", cid3)
    # token sconosciuto o fuori dall'intestazione
    assert _rinnova("mtc1_" + "A" * 43).get_json()["codice"] == "token_sconosciuto"
    # D0 M3: nell'indirizzo lo ferma il filtro WSGI (400, prima di Flask), mai un rinnovo
    assert _cl().post("/v1/collegamento/rinnova?token=" + t3, headers=_ip()).status_code == 400
    assert _cl().post("/v1/collegamento/rinnova", json={"token": t3}, headers=_ip()).status_code == 401


def test_rinnovo_estremo_scade_il_uguale_a_now(amb, monkeypatch):
    """scade_il = now() del database, estremo compreso: 401 token_scaduto. Si ottiene facendo
    girare la rotta nella STESSA transazione che ha messo scade_il = now()."""
    cid, tok = _flusso()
    conn = amb()
    conn.cursor().execute("UPDATE collegamento_token SET scade_il = now() WHERE collegamento_id = %s", (cid,))
    monkeypatch.setattr(dbmod, "_get_conn", lambda: conn)
    r = _rinnova(tok)
    monkeypatch.setattr(dbmod, "_get_conn", amb)
    assert r.status_code == 401 and r.get_json()["codice"] == "token_scaduto"
    assert _n_token(amb) == 1


def test_rinnovo_con_account_disattivato_revoca_automatica(amb):
    cid, tok = _flusso()
    _sql(amb, "UPDATE utenti SET attivo = FALSE WHERE id = 1")
    r = _rinnova(tok)
    assert r.status_code == 401 and r.get_json()["codice"] == "account_non_attivo"
    assert _sql(amb, "SELECT stato, revocato_da, motivo FROM collegamento WHERE id = %s", (cid,)) == \
        [("revocato", "automatica", "account_non_attivo")]
    assert _uno(amb, "SELECT count(*) FROM collegamento_token WHERE revocato_il IS NULL") == 0


# ═══════════════════ 9. CA15: rinnovi concorrenti ═══════════════════

def _in_parallelo(funzioni):
    barriera = threading.Barrier(len(funzioni))
    esiti = [None] * len(funzioni)

    def lavora(i, f):
        barriera.wait()
        esiti[i] = f()
    th = [threading.Thread(target=lavora, args=(i, f)) for i, f in enumerate(funzioni)]
    for t in th:
        t.start()
    for t in th:
        t.join(30)
    return esiti


def test_ca15_rinnovi_concorrenti_un_200_gli_altri_409(amb, chiamate):
    for giro in range(5):
        cid, tok = _flusso(attivita="att-%d" % giro)
        esiti = _in_parallelo([lambda: _rinnova(tok)] * 8)
        codici = sorted(e.status_code for e in esiti)
        assert codici == [200] + [409] * 7, codici
        assert len(_testa(amb, cid)) == 1                            # una sola testa
        nuovo = [e for e in esiti if e.status_code == 200][0].get_json()["token"]
        assert _rinnova(tok).status_code == 409                      # il vecchio non rinnova mai
        # la revoca uccide la testa e il token in grazia: nessuna catena non revocabile
        assert _revoca(tok).status_code == 204
        assert _uno(amb, "SELECT count(*) FROM collegamento_token WHERE collegamento_id = %s "
                         "AND revocato_il IS NULL", (cid,)) == 0
        for t in (tok, nuovo):
            assert _chiama("cifra.ricette_per_cifra", t).status_code == 401
            assert _rinnova(t).status_code == 401


@pytest.mark.parametrize("precontrollo", ["attivo", "neutralizzato"])
def test_rinnovo_limite_401_atomico_sul_confine_29_30(amb, monkeypatch, precontrollo):
    """Correzione del revisore 25/12 sera (stesso difetto del decoratore di M1): rinnovo e revoca
    contano i 401 con il limite applicato dall'UPSERT atomico. Contatore a 29, 16 rinnovi
    simultanei senza token: un solo 401 (29 + 1 = 30), gli altri 429 troppi_rifiuti, contatore
    fermo a 30. «neutralizzato»: il controllo preventivo dice sempre 0 (caso peggiore)."""
    ip = {"X-Real-IP": "10.251.0.%d" % (1 if precontrollo == "attivo" else 2)}
    _lontano_dal_bordo(C.FINESTRA_IP_SECONDI)
    for _ in range(C.LIMITE_401_IP - 1):
        assert _cl().post("/v1/collegamento/rinnova", headers=ip).status_code == 401
    if precontrollo == "neutralizzato":
        monkeypatch.setattr(C, "conteggio", lambda *a, **k: 0)
    esiti = _in_parallelo([lambda: _cl().post("/v1/collegamento/rinnova", headers=ip)] * 16)
    assert sorted(e.status_code for e in esiti) == [401] + [429] * 15
    assert all(e.get_json()["codice"] == "troppi_rifiuti" for e in esiti if e.status_code == 429)
    assert _sql(amb, "SELECT conteggio FROM collegamento_limiti WHERE chiave LIKE 'rif401:%%'") == [
        (C.LIMITE_401_IP,)]


# ═══════════════════ 10. revoca contro rinnovo (addendum 6) ═══════════════════

def _tutto_revocato(nuova, cid):
    return (_uno(nuova, "SELECT stato FROM collegamento WHERE id = %s", (cid,)) == "revocato"
            and _uno(nuova, "SELECT count(*) FROM collegamento_token WHERE collegamento_id = %s "
                            "AND revocato_il IS NULL", (cid,)) == 0)


def _revoche(tok, cid, sess):
    return {
        "cifra": lambda: _revoca(tok),
        "scollega": lambda: _cl().post("/v1/account/collegamenti/scollega", json={"collegamento_id": cid},
                                       headers=_bearer(sess)),
        "totale": lambda: _cl().post("/v1/account/collegamenti/revoca-tutti", json={}, headers=_bearer(sess)),
    }


@pytest.mark.parametrize("tipo", ["cifra", "scollega", "totale"])
def test_revoca_e_rinnovo_simultanei_la_revoca_prevale(amb, chiamate, tipo):
    for giro in range(6):
        cid, tok = _flusso(attivita="att-%s-%d" % (tipo, giro))
        rinnovo, rev = _in_parallelo([lambda: _rinnova(tok), _revoche(tok, cid, S1)[tipo]])
        assert rev.status_code in (200, 204)
        assert rinnovo.status_code in (200, 401), rinnovo.get_json()
        assert _tutto_revocato(amb, cid)
        if rinnovo.status_code == 200:
            assert _chiama("cifra.ricette_per_cifra", rinnovo.get_json()["token"]).status_code == 401
        assert _chiama("cifra.ricette_per_cifra", tok).status_code == 401


def _con_lucchetto(nuova, cid, prima, dopo):
    """Tiene il lucchetto sul collegamento, fa partire `prima` e poi `dopo` (che restano in
    coda dietro il lucchetto, in quell'ordine), poi lo rilascia."""
    tieni = nuova()
    tieni.cursor().execute("SELECT id FROM collegamento WHERE id = %s FOR UPDATE", (cid,))
    esiti = {}
    t1 = threading.Thread(target=lambda: esiti.__setitem__("prima", prima()))
    t2 = threading.Thread(target=lambda: esiti.__setitem__("dopo", dopo()))
    t1.start()
    time.sleep(0.6)
    t2.start()
    time.sleep(0.6)
    tieni.commit()
    tieni.close()
    t1.join(30)
    t2.join(30)
    return esiti["prima"], esiti["dopo"]


@pytest.mark.parametrize("tipo", ["cifra", "totale"])
def test_ordini_forzati_revoca_prevale_in_tutti_e_due(amb, chiamate, tipo):
    # rinnovo prima, revoca dopo: la revoca uccide anche il token appena emesso
    cid, tok = _flusso(attivita="att-o1-" + tipo)
    rinnovo, rev = _con_lucchetto(amb, cid, lambda: _rinnova(tok), _revoche(tok, cid, S1)[tipo])
    assert rinnovo.status_code == 200 and rev.status_code in (200, 204)
    assert _tutto_revocato(amb, cid)
    assert _chiama("cifra.ricette_per_cifra", rinnovo.get_json()["token"]).status_code == 401
    # revoca prima, rinnovo dopo: 401 collegamento_revocato, nessun token
    cid, tok = _flusso(attivita="att-o2-" + tipo)
    prima = _n_token(amb)
    rev, rinnovo = _con_lucchetto(amb, cid, _revoche(tok, cid, S1)[tipo], lambda: _rinnova(tok))
    assert rev.status_code in (200, 204)
    assert rinnovo.status_code == 401 and rinnovo.get_json()["codice"] == "collegamento_revocato"
    assert _n_token(amb) == prima and _tutto_revocato(amb, cid)


# ═══════════════════ 11. revoca da Cifra, Scollega, revoca totale, accesso incrociato ═══════════════════

def test_revoca_da_cifra_anche_in_grazia_poi_401(amb, chiamate):
    cid, t0 = _flusso()
    t1 = _rinnova(t0).get_json()["token"]
    r = _revoca(t0)                                                  # col token in grazia
    assert r.status_code == 204 and r.get_data() == b""
    assert _tutto_revocato(amb, cid)
    assert _sql(amb, "SELECT revocato_da, motivo FROM collegamento") == [("cifra", "revoca_cifra")]
    assert _chiama("cifra.ricette_per_cifra", t1).status_code == 401  # CA3: subito
    assert _revoca(t1).status_code == 401


def test_scollega_accesso_incrociato_404_e_lista_solo_propria(amb, chiamate):
    c1, t1 = _flusso()
    c2, _t2 = _flusso(sess=S2, attivita="att-2", conto="conto-2")
    r = _cl().post("/v1/account/collegamenti/scollega", json={"collegamento_id": c1}, headers=_bearer(S2))
    assert r.status_code == 404 and r.get_json()["codice"] == "non_trovato"
    assert _uno(amb, "SELECT stato FROM collegamento WHERE id = %s", (c1,)) == "attivo"
    assert _cl().post("/v1/account/collegamenti/scollega", json={"collegamento_id": 999},
                      headers=_bearer(S2)).status_code == 404
    lista = _cl().get("/v1/account/collegamenti", headers=_bearer(S2)).get_json()["collegamenti"]
    assert [c["id"] for c in lista] == [c2]
    assert _cl().get("/v1/account/collegamenti").status_code == 401
    assert _cl().get("/v1/account/collegamenti", headers=_bearer(t1)).status_code == 401
    for cattivo in ("1", True, None, -1):
        assert _cl().post("/v1/account/collegamenti/scollega", json={"collegamento_id": cattivo},
                          headers=_bearer(S1)).status_code == 400
    assert _cl().post("/v1/account/collegamenti/scollega", json={"collegamento_id": c1},
                      headers=dict(_bearer(S1), Origin="https://altro.example")).status_code == 403
    r = _cl().post("/v1/account/collegamenti/scollega", json={"collegamento_id": c1}, headers=_bearer(S1))
    assert r.status_code == 200 and r.get_json()["revocati"] == 1
    assert _chiama("cifra.ricette_per_cifra", t1).status_code == 401
    assert _sql(amb, "SELECT revocato_da, motivo FROM collegamento WHERE id = %s", (c1,)) == [("titolare", "scollega")]


def test_revoca_totale_tutti_i_collegamenti_e_i_token_solo_dell_account(amb, chiamate):
    ca, ta = _flusso(attivita="att-a")
    cb, tb0 = _flusso(attivita="att-b")
    tb1 = _rinnova(tb0).get_json()["token"]                          # b ha testa e token in grazia
    cc, tc = _flusso(sess=S2, attivita="att-c")
    r = _cl().post("/v1/account/collegamenti/revoca-tutti", json={}, headers=_bearer(S1))
    assert r.status_code == 200 and r.get_json()["revocati"] == 2
    assert _tutto_revocato(amb, ca) and _tutto_revocato(amb, cb)
    for t in (ta, tb0, tb1):
        assert _chiama("cifra.ricette_per_cifra", t).status_code == 401
    assert _chiama("cifra.ricette_per_cifra", tc).status_code == 200   # l'altro account non cambia
    assert len(_sql(amb, "SELECT 1 FROM collegamento_accessi WHERE categoria = 'azione_titolare' "
                         "AND motivo = 'revoca_totale'")) == 2
    assert _cl().post("/v1/account/collegamenti/revoca-tutti", json={}).status_code == 401


def test_elenco_con_registro_senza_impronte_ip_email_token(amb, chiamate):
    cid, tok = _flusso()
    _chiama("cifra.ricette_per_cifra", tok)
    r = _cl().get("/v1/account/collegamenti", headers=_bearer(S1))
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
    c = r.get_json()["collegamenti"][0]
    assert c["id"] == cid and c["stato"] == "attivo" and c["ultimo_uso_il"]
    assert {a["categoria"] for a in c["accessi"]} >= {"servizio_cifra", "azione_titolare", "rinnovo_revoca"}
    testo = r.get_data(as_text=True)
    for vietato in ("@", "mtc1_", C.impronta(tok), "ip_hmac", "impronta"):
        assert vietato not in testo


# ═══════════════════ 12. CA13: cancellazione dell'account ═══════════════════

def test_ca13_cancellazione_account_righe_cancellate_accessi_anonimizzati(amb, chiamate):
    c1, t1 = _flusso()
    _rinnova(t1)
    _chiama("cifra.ricette_per_cifra", t1)
    r_aperta, _v = _avvia(attivita="att-aperta")
    _dettagli(r_aperta.get_json()["richiesta_id"])
    c2, t2 = _flusso(sess=S2, attivita="att-2", conto="conto-2")
    prima_due = _sql(amb, "SELECT * FROM collegamento_accessi WHERE collegamento_id = %s ORDER BY id", (c2,))
    n_accessi_uno = _uno(amb, "SELECT count(*) FROM collegamento_accessi WHERE collegamento_id = %s", (c1,))
    assert n_accessi_uno >= 3
    r = _cl().delete("/v1/auth/cancella-account", json={"password": PW}, headers=_bearer(S1))
    assert r.status_code == 200, r.get_json()
    assert _uno(amb, "SELECT count(*) FROM collegamento WHERE user_id = 1") == 0
    assert _uno(amb, "SELECT count(*) FROM collegamento_token WHERE collegamento_id = %s", (c1,)) == 0
    assert _uno(amb, "SELECT count(*) FROM collegamento_richiesta WHERE confermata_da = 1") == 0
    assert _uno(amb, "SELECT count(*) FROM collegamento_limiti WHERE chiave LIKE %s", ("coll:%d:%%" % c1,)) == 0
    anonime = _sql(amb, "SELECT impronta, risorsa_id, ip_hmac FROM collegamento_accessi WHERE collegamento_id IS NULL "
                        "AND categoria IN ('servizio_cifra', 'azione_titolare')")
    assert len(anonime) >= 2 and all(a == (None, None, None) for a in anonime)
    assert _sql(amb, "SELECT * FROM collegamento_accessi WHERE collegamento_id = %s ORDER BY id", (c2,)) == prima_due
    assert _chiama("cifra.ricette_per_cifra", t1).status_code == 401
    assert _chiama("cifra.ricette_per_cifra", t2).status_code == 200


# ═══════════════════ 13. nessuna email o token in URL, risposte o log ═══════════════════

def test_nessuna_email_ne_token_in_url_risposte_o_log(amb, chiamate, capsys, caplog):
    cid, t0 = _flusso()
    t1 = _rinnova(t0).get_json()["token"]
    risposte = [
        _cl().get("/v1/account/collegamenti", headers=_bearer(S1)),
        _rinnova(t0), _rinnova("mtc1_" + "B" * 43), _revoca(t1),
        _cl().post("/v1/account/collegamenti/revoca-tutti", json={}, headers=_bearer(S1)),
        _cl().get("/collega"), _cl().get("/account/collegamenti"), _cl().get("/account/sicurezza"),
    ]
    out = capsys.readouterr()
    tutto = "".join(r.get_data(as_text=True) for r in risposte) + out.out + out.err + caplog.text
    for vietato in (t0, t1, "mtc1_", "uno@example.com", S1):
        assert vietato not in tutto
    reg = _sql(amb, "SELECT coalesce(endpoint,''), coalesce(motivo,''), coalesce(impronta,'') FROM collegamento_accessi")
    assert not any("@" in "".join(r) or "?" in "".join(r) or "mtc1_" in "".join(r) for r in reg)
    # nessuna rotta del collegamento prende dati dall'indirizzo
    for regola in APP.url_map.iter_rules():
        if regola.rule.startswith(("/v1/collegamento", "/v1/account/collegamenti", "/collega", "/account/s")):
            assert not regola.arguments, regola.rule


def test_pagine_senza_dati_con_protezioni_e_tre_lingue(amb):
    for percorso, chiavi in (("/collega", ("cl_accedi", "cl_torna")),
                             ("/account/collegamenti", ("co_intro", "co_avviso")),
                             ("/account/sicurezza", ("si_tutti", "si_reset"))):
        r = _cl().get(percorso)
        assert r.status_code == 200
        assert r.headers["Cache-Control"] == "no-store" and r.headers["X-Frame-Options"] == "DENY"
        assert r.headers["Referrer-Policy"] == "no-referrer"
        assert "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]
        html = r.get_data(as_text=True)
        assert "@" not in html.replace("@example", "")
        for k in chiavi:
            riga = [x for x in html.splitlines() if x.strip().startswith(k + ":")][0]
            assert all(("%s:" % lingua) in riga for lingua in ("it", "en", "es")), k
        # le chiamate della pagina: token solo nell'intestazione, nessun indirizzo con «?»
        for frammento in ("?token", "?richiesta=\" +", "matter_token=", "email="):
            assert frammento not in html
        assert 'fetch("/v1/' in html and '?' not in "".join(
            x.split('fetch("')[1].split('"')[0] for x in html.splitlines() if 'fetch("' in x)
