"""D0 A1 (25/12): vincolo d'identità del consenso (#863 punto 1).

Fonte: D0-VINCOLO-IDENTITA-PER-REVISORE (R1–R6, §6) e l'ADDENDUM (punti A–D, test T1–T4),
approvati «per il codice» dal revisore il 25/12. Applicazione VERA (`from app import app`),
Postgres VERO locale usa e getta (fixture `pg`), schema dal comando vero `flask migra-collegamento`.
Concorrenza: thread con barriera, ripetuti, più ORDINI FORZATI: una seconda connessione tiene il
lucchetto (L1 attività, L2 account, la riga utenti o la riga del collegamento) mentre partono le
due operazioni, che si mettono in coda in quell'ordine (si aspetta di vederle ferme su un
lucchetto in pg_stat_activity), poi lo rilascia. Mai DeadlockDetected: nessun 503 e il contatore
pg_stat_database.deadlocks non cambia. Chiavi e segreti: valori finti messi con monkeypatch.
"""
import base64
import hashlib
import hmac
import itertools
import threading
import time

import pytest

import collegamento as C
import routes.collegamento_rotte as R
from app import app as APP

from test_cancella_account import pg  # noqa: F401  (fixture)
from test_d0_m1_collegamento import chiamate, _chiama, PERIMETRO  # noqa: F401
from test_d0_m2_collegamento import (base, amb, _sql, _uno, _cl, _ip, _avvia, _bearer, _dettagli,  # noqa: F401
                                     _conferma, _scambia, _flusso, _accetta, _rinnova, _revoca, _verifier,
                                     SEG, S1, S2, S3, PW, CHIAVE_REF)

U0, U1, U2 = 1, 2, 3                       # account di prova (uno@, due@, tre@example.com)
SESS = {U0: S1, U1: S2, U2: S3}
MOTIVI_AMMESSI = {"nuovo_consenso", "sostituito_altro_account", "non_accettato"}
_ATT = itertools.count(1)


@pytest.fixture(autouse=True)
def _limiti_larghi(monkeypatch):
    """I test ripetono avvia/scambia sulla stessa attività molte volte: il limite per attività
    (10 ogni 15 minuti, M2) non è l'oggetto di questi test."""
    monkeypatch.setattr(C, "LIMITE_AVVIO_ATTIVITA", 10 ** 6)
    monkeypatch.setattr(C, "LIMITE_AVVIO_GLOBALE", 10 ** 6)


def _att(prefisso="x"):
    return "%s-%d" % (prefisso, next(_ATT))


def _prepara(sess, attivita, sostituisci=False):
    """avvia → dettagli. Restituisce (rid, verifier, dettagli)."""
    r, v = _avvia(attivita=attivita, sostituisci_account=sostituisci)
    assert r.status_code == 201, r.get_json()
    rid = r.get_json()["richiesta_id"]
    det = _dettagli(rid, sess).get_json()
    assert "csrf" in det, det
    return rid, v, det


def _confermata(sess, attivita, sostituisci=False):
    rid, v, det = _prepara(sess, attivita, sostituisci)
    c = _conferma(rid, det, sess)
    assert c.status_code == 200, c.get_json()
    return rid, v


def _annulla(rid, det, sess, csrf=None, headers=None):
    h = dict(_bearer(sess), **{"X-CSRF-Token": det["csrf"] if csrf is None else csrf})
    h.update(headers or {})
    return _cl().post("/v1/collegamento/annulla", json={"richiesta": rid}, headers=h)


def _ric(nuova, rid):
    righe = _sql(nuova, "SELECT esito, collegamento_id, confermata_da, usata_il IS NOT NULL "
                        "FROM collegamento_richiesta WHERE id_sha256 = %s", (C.sha256_hex(rid),))
    return righe[0] if righe else None


def _attivi(nuova, attivita):
    return _sql(nuova, "SELECT id, user_id FROM collegamento WHERE cifra_attivita_id = %s AND stato = 'attivo'",
                (attivita,))


def _stato(nuova, cid):
    return _sql(nuova, "SELECT stato, revocato_da, motivo FROM collegamento WHERE id = %s", (cid,))[0]


def _deadlocks(nuova):
    """Stalli rilevati da Postgres in questo database (le statistiche si scrivono al più ogni
    secondo: si aspetta un po' prima di leggerle)."""
    time.sleep(1.2)
    return _uno(nuova, "SELECT deadlocks FROM pg_stat_database WHERE datname = current_database()")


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
        t.join(60)
    return esiti


def _in_coda(nuova, n, limite=20.0):
    """Aspetta che `n` sessioni di questo database siano ferme su un lucchetto."""
    fine = time.time() + limite
    while time.time() < fine:
        if _uno(nuova, "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                       "AND wait_event_type = 'Lock'") >= n:
            return
        time.sleep(0.03)
    raise AssertionError("operazioni non arrivate in coda sul lucchetto")


def _ordine_forzato(nuova, sql_tieni, par, prima, dopo):
    """Una seconda connessione tiene il lucchetto (`sql_tieni`); parte `prima`, la si vede in
    coda, parte `dopo`, la si vede in coda, si rilascia. Restituisce (esito prima, esito dopo)."""
    tieni = nuova()
    tieni.cursor().execute(sql_tieni, par)
    esiti = {}
    t1 = threading.Thread(target=lambda: esiti.__setitem__("prima", prima()))
    t2 = threading.Thread(target=lambda: esiti.__setitem__("dopo", dopo()))
    t1.start()
    _in_coda(nuova, 1)
    t2.start()
    _in_coda(nuova, 2)
    tieni.commit()
    tieni.close()
    t1.join(60)
    t2.join(60)
    return esiti["prima"], esiti["dopo"]


def _tieni_l1(attivita, conto="conto-1"):
    return "SELECT pg_advisory_xact_lock(%s, %s)", (C.CLASSE_ATTIVITA, C.chiave_attivita(conto, attivita))


def _tieni_l2(uid):
    return "SELECT pg_advisory_xact_lock(%s, %s)", (C.CLASSE_ACCOUNT, uid)


def _nessun_503(*risposte):
    for r in risposte:
        assert r.status_code != 503, r.get_json()


def _revoche_coerenti(nuova, attivita):
    """Ogni collegamento revocato in automatico per l'attività ha il motivo ammesso e un
    successore coerente (sostituisce_id), nato da una richiesta scambiata e sigillata."""
    righe = _sql(nuova, "SELECT id, user_id, motivo, accettato_il FROM collegamento WHERE cifra_attivita_id = %s "
                        "AND revocato_da = 'automatica'", (attivita,))
    _k_ref, k_sig = C.chiavi_identita()
    for cid, uid, motivo, accettato in righe:
        assert motivo in MOTIVI_AMMESSI, motivo
        succ = _sql(nuova, "SELECT id, user_id, tipo_consenso FROM collegamento WHERE sostituisce_id = %s", (cid,))
        assert len(succ) == 1, (cid, succ)
        nid, nuid, tipo = succ[0]
        q = _sql(nuova, "SELECT " + ", ".join(R._CHIAVI_RICHIESTA) + " FROM collegamento_richiesta "
                        "WHERE collegamento_id = %s", (nid,))
        assert len(q) == 1
        ric = dict(zip(R._CHIAVI_RICHIESTA, q[0]))
        assert ric["esito"] == "scambiata" and ric["confermata_da"] == nuid
        assert hmac.compare_digest(C.sigillo_consenso(ric, k_sig), ric["sigillo_consenso"])
        if motivo == "nuovo_consenso":
            assert nuid == uid
        elif motivo == "non_accettato":
            assert accettato is None
        else:
            assert nuid != uid and ric["sostituisci_account"] is True and tipo == "sostituzione"


# ═══════════════════ sicurezza (§6) ═══════════════════

def test_conferma_non_crea_ne_revoca(amb, chiamate):
    a = _att()
    c0, t0 = _flusso(attivita=a)
    rid, _v = _confermata(S1, a)                                        # stesso account, ricollega
    rid2, _v2 = _confermata(S2, _att())                                 # altra attività, altro account
    assert _stato(amb, c0) == ("attivo", None, None)
    assert _uno(amb, "SELECT count(*) FROM collegamento") == 1
    assert _uno(amb, "SELECT count(*) FROM collegamento_token WHERE revocato_il IS NULL") == 1
    assert _chiama("cifra.ricette_per_cifra", t0).status_code == 200
    assert _ric(amb, rid) == (None, None, U0, False) and _ric(amb, rid2) == (None, None, U1, False)


def test_intruso_su_attivita_collegata_409_senza_effetti(amb, chiamate):
    a = _att()
    c0, t0 = _flusso(attivita=a)                                        # titolare, accettato
    # alla conferma (cortesia): 409 con il messaggio fisso, niente cambia
    rid, v, det = _prepara(S2, a)
    r = _conferma(rid, det, S2)
    assert r.status_code == 409 and r.get_json()["codice"] == "account_diverso"
    assert "@" not in r.get_data(as_text=True)                         # non rivela quale account
    assert _ric(amb, rid) == (None, None, None, False) and _scambia(rid, v).status_code == 400
    # allo scambio (decisivo): il titolare accetta DOPO la conferma dell'intruso
    b = _att()
    c1, t1 = _flusso(attivita=b, accetta=False)
    rid, v = _confermata(S2, b)                                          # c1 non era ancora accettato
    assert _accetta(t1).status_code == 200
    n_token = _uno(amb, "SELECT count(*) FROM collegamento_token")
    s = _scambia(rid, v)
    assert s.status_code == 409 and s.get_json()["codice"] == "account_diverso" and "token" not in s.get_json()
    assert _ric(amb, rid) == ("account_diverso", None, U1, True)
    assert _attivi(amb, b) == [(c1, U0)] and _uno(amb, "SELECT count(*) FROM collegamento_token") == n_token
    assert _chiama("cifra.ricette_per_cifra", t1).status_code == 200
    assert _chiama("cifra.ricette_per_cifra", t0).status_code == 200


def test_vincolo_deciso_allo_scambio(amb):
    a = _att()
    rid, v = _confermata(S2, a)                                          # attività libera alla conferma
    # un collegamento accettato di un altro account nasce dopo la conferma (scritto nel database)
    _sql(amb, "INSERT INTO collegamento (user_id, cifra_conto_id, cifra_attivita_id, etichetta_attivita, "
              "etichetta_conto, ambiti, versione_ambiti, versione_testo, lingua, impronta_testo, account_ref, "
              "etichetta_account, tipo_consenso, accettato_il) VALUES (1, 'conto-1', %s, 'Bar', 'Conto', "
              "ARRAY['ricette:leggi'], 'ambiti-v1', 'consenso-d0-v2', 'it', %s, %s, 'un•••@example.com', "
              "'ordinario', now())", (a, "a" * 64, "r1." + "b" * 32))
    s = _scambia(rid, v)
    assert s.status_code == 409 and s.get_json()["codice"] == "account_diverso"
    assert [u for _i, u in _attivi(amb, a)] == [U0] and _ric(amb, rid)[0] == "account_diverso"


def test_sostituzione_esplicita(amb, chiamate):
    a = _att()
    c0, t0 = _flusso(attivita=a)
    rid, v, det = _prepara(S2, a, sostituisci=True)
    t = det["testo"]
    assert det["tipo_consenso"] == "sostituzione"
    assert t["titolo"] == "Richiesta di SOSTITUZIONE dell'account Matter collegato"
    assert t["sostituzione"][0] == ("Se questa attività è collegata a un altro account Matter, quel "
                                    "collegamento sarà revocato.")
    assert "anche se poi, in Cifra, rispondi «No»" in t["sostituzione"][1]
    assert t["si"] == "Sì, sostituisci e collega"
    # testo indipendente dallo stato: su un'attività libera è identico (non rivela niente)
    _rid2, _v2, det2 = _prepara(S2, _att(), sostituisci=True)
    assert (det2["testo"]["titolo"], det2["testo"]["sostituzione"]) == (t["titolo"], t["sostituzione"])
    assert _conferma(rid, det, S2).status_code == 200
    assert _stato(amb, c0) == ("attivo", None, None)                     # niente alla conferma
    s = _scambia(rid, v)
    assert s.status_code == 200 and s.get_json()["account_matter"]["tipo_consenso"] == "sostituzione"
    c1 = s.get_json()["collegamento_id"]
    assert _stato(amb, c0) == ("revocato", "automatica", "sostituito_altro_account")
    assert _sql(amb, "SELECT sostituisce_id, tipo_consenso, accettato_il FROM collegamento WHERE id = %s",
                (c1,)) == [(c0, "sostituzione", None)]
    assert _chiama("cifra.ricette_per_cifra", t0).status_code == 401
    assert ("rinnovo_revoca", c0, "sostituito_altro_account") in _sql(
        amb, "SELECT categoria, collegamento_id, motivo FROM collegamento_accessi")


def test_stesso_account_ricollega_senza_sostituisci(amb, chiamate):
    a = _att()
    rid, v = _confermata(S1, a)
    s0 = _scambia(rid, v).get_json()
    assert _accetta(s0["token"]).status_code == 200
    rid, v = _confermata(S1, a)
    s1 = _scambia(rid, v)
    assert s1.status_code == 200
    assert s1.get_json()["account_matter"]["ref"] == s0["account_matter"]["ref"]
    assert _stato(amb, s0["collegamento_id"]) == ("revocato", "automatica", "nuovo_consenso")
    assert _uno(amb, "SELECT sostituisce_id FROM collegamento WHERE id = %s",
                (s1.get_json()["collegamento_id"],)) == s0["collegamento_id"]


def test_account_matter_nello_scambio(amb, monkeypatch):
    # RFC 5869, Test Case 1 (SHA-256): l'HKDF è quello della norma
    okm = C.hkdf_sha256(b"\x0b" * 22, bytes(range(13)), bytes(range(0xf0, 0xfa)), 42)
    assert okm.hex() == ("3cb25f25faacd57a90434f64d0362f2a2d2d0a90cf1a5a4c5db02d56ecc4c5bf"
                         "34007208d5b887185865")
    risposte = {}
    for uid in (U0, U0, U1):
        rid, v = _confermata(SESS[uid], _att())
        risposte.setdefault(uid, []).append(_scambia(rid, v).get_json()["account_matter"])
    r0, r0b, r1 = risposte[U0][0]["ref"], risposte[U0][1]["ref"], risposte[U1][0]["ref"]
    for ref in (r0, r1):
        assert C._RE_REF.fullmatch(ref) and ref.startswith("r1.") and len(ref) == 35 and "mtc1_" not in ref
    assert r0 == r0b and r0 != r1                                       # stabile; diverso tra account
    assert r0 == C.account_ref(U0) and "uno" not in r0 and r0[3:] != "%032x" % U0
    assert risposte[U0][0]["etichetta"] == "un•••@example.com" and risposte[U1][0]["etichetta"] == "du•••@example.com"
    # input esatto, chiave dedicata con HKDF (salt e info espliciti), ADMIN_SECRET non entra
    ikm = base64.urlsafe_b64decode(CHIAVE_REF + "=" * (-len(CHIAVE_REF) % 4))
    k_ref = C.hkdf_sha256(ikm, b"matter-d0-collegamento", b"cifra|account-ref|v1")
    assert r0 == "r1." + hmac.new(k_ref, b"v1|cifra|1", hashlib.sha256).digest()[:16].hex()
    monkeypatch.setenv("ADMIN_SECRET", "un-altro-admin-secret")
    assert C.account_ref(U0) == r0
    monkeypatch.setenv("MATTER_CIFRA_REF_CHIAVE", base64.urlsafe_b64encode(b"k" * 32).decode())
    assert C.account_ref(U0) != r0                                      # cambia con la chiave
    assert C.chiavi_identita()[0] != C.chiavi_identita()[1]             # info diverse, chiavi diverse
    assert C.etichetta_account("AB@X.IT") == "a•••@x.it" and C.etichetta_account("Mìchele@Gmail.com") == "mì•••@gmail.com"
    # chiave mancante, illeggibile o corta: 503 a richiesta, conferma e scambio, niente nasce
    a = _att()
    rid, v = _confermata(S2, a)
    rid2, _v2, det2 = _prepara(S2, _att())
    for valore in (None, "", "non base64 !", base64.urlsafe_b64encode(b"k" * 31).decode()):
        if valore is None:
            monkeypatch.delenv("MATTER_CIFRA_REF_CHIAVE")
        else:
            monkeypatch.setenv("MATTER_CIFRA_REF_CHIAVE", valore)
        assert _scambia(rid, v).status_code == 503
        assert _conferma(rid2, det2, S2).status_code == 503
        assert _dettagli(rid2, S2).status_code == 503
    assert _uno(amb, "SELECT count(*) FROM collegamento WHERE cifra_attivita_id = %s", (a,)) == 0
    assert _ric(amb, rid) == (None, None, U1, False)                    # la richiesta non è bruciata


def test_pagina_mostra_account_della_sessione(amb):
    a = _att()
    rid, v, det = _prepara(S2, a)
    assert det["testo"]["righe"][3] == ["Account Matter che autorizza", "due@example.com"]
    assert det["testo"]["non_tu"] == "Non è il tuo account? Esci e accedi con quello giusto."
    assert "identificativo anonimo" in det["testo"]["cifra_riceve"]
    assert det["versione_testo"] == "consenso-d0-v2"
    # l'impronta dipende dal ref, non dall'email: cambiare l'email non la cambia
    _sql(amb, "UPDATE utenti SET email = 'altra@example.com' WHERE id = 2")
    det_b = _dettagli(rid, S2).get_json()
    assert det_b["testo"]["righe"][3][1] == "altra@example.com" and det_b["impronta"] == det["impronta"]
    _sql(amb, "UPDATE utenti SET email = 'due@example.com' WHERE id = 2")
    assert _conferma(rid, det, S2).status_code == 200
    assert _scambia(rid, v).status_code == 200
    # l'email non va in nessuna tabella del collegamento né nel registro
    for tabella in C.TABELLE:
        testo = repr(_sql(amb, "SELECT * FROM %s" % tabella))
        assert "due@example.com" not in testo and "due@" not in testo, tabella


def test_annulla_csrf_e_chiusura(amb):
    rid, v, det = _prepara(S1, _att())
    det2 = _dettagli(rid, S2).get_json()
    assert _annulla(rid, det, S1, csrf="").status_code == 403
    assert _annulla(rid, det, S1, csrf=det2["csrf"]).status_code == 403            # CSRF di un'altra sessione
    assert _annulla(rid, det, S1, headers={"Origin": "https://altro.example"}).status_code == 403
    assert _cl().post("/v1/collegamento/annulla", json={"richiesta": rid}).status_code == 401
    assert _ric(amb, rid) == (None, None, None, False)
    r = _annulla(rid, det, S1)
    assert r.status_code == 200 and _ric(amb, rid) == ("annullata", None, None, True)
    assert _conferma(rid, det, S1).status_code == 400 and _scambia(rid, v).status_code == 400
    assert _annulla(rid, det, S1).status_code == 400
    assert ("azione_titolare", "annullamento", None) in _sql(
        amb, "SELECT categoria, motivo, ip_hmac FROM collegamento_accessi")


def test_nuovo_avvio_chiude_aperte_e_confermate(amb):
    a = _att()
    ra, va, deta = _prepara(S1, a)                                       # aperta
    rb, vb = _confermata(S1, a)                                          # confermata, non scambiata
    altra, v_altra = _confermata(S1, _att())                             # altra attività
    assert _ric(amb, ra) == ("sostituita", None, None, True)            # chiusa dall'avvio di rb
    rc, vc, detc = _prepara(S1, a)                                       # nuovo avvio
    assert _ric(amb, rb) == ("sostituita", None, U0, True)
    assert _conferma(ra, deta, S1).status_code == 400
    assert _scambia(rb, vb).status_code == 400 and _scambia(ra, va).status_code == 400
    assert _ric(amb, altra) == (None, None, U0, False)                  # l'altra attività non cambia
    assert _conferma(rc, detc, S1).status_code == 200 and _scambia(rc, vc).status_code == 200
    assert _scambia(altra, v_altra).status_code == 200


def test_scaduta_dopo_conferma_nessun_collegamento(amb):
    rid, v = _confermata(S1, _att())
    _sql(amb, "UPDATE collegamento_richiesta SET creata_il = now() - INTERVAL '1 hour', scade_il = now() - "
              "INTERVAL '1 second' WHERE id_sha256 = %s", (C.sha256_hex(rid),))
    assert _scambia(rid, v).status_code == 400
    assert _uno(amb, "SELECT count(*) FROM collegamento") == 0


def test_ripetizioni_conferma_scambio_ritorno(amb):
    rid, v, det = _prepara(S1, _att())
    assert _conferma(rid, det, S1).status_code == 200
    assert _conferma(rid, det, S1).status_code == 400                    # seconda conferma
    assert _dettagli(rid, S2).status_code == 400                           # confermata: nessun testo per altri
    assert _conferma(rid, det, S2).status_code == 403                    # e nessun CSRF valido
    assert _scambia(rid, v).status_code == 200
    assert _scambia(rid, v).status_code == 400                           # secondo scambio / ritorno ripetuto
    assert _uno(amb, "SELECT count(*) FROM collegamento") == 1 and _uno(amb, "SELECT count(*) FROM collegamento_token") == 1


def test_verifier_sbagliato_esito_verifica_fallita(amb):
    rid, v = _confermata(S1, _att())
    assert _scambia(rid, _verifier()).status_code == 401
    assert _ric(amb, rid) == ("verifica_fallita", None, U0, True)
    assert _scambia(rid, v).status_code == 400 and _uno(amb, "SELECT count(*) FROM collegamento") == 0


def test_account_disattivato_o_cancellato_tra_conferma_e_scambio(amb):
    rid, v = _confermata(S2, _att())
    _sql(amb, "UPDATE utenti SET attivo = FALSE WHERE id = 2")
    s = _scambia(rid, v)
    assert s.status_code == 401 and s.get_json()["codice"] == "account_non_attivo"
    assert _ric(amb, rid)[3] is True and _uno(amb, "SELECT count(*) FROM collegamento") == 0
    rid, v = _confermata(S1, _att())
    r = _cl().delete("/v1/auth/cancella-account", json={"password": PW}, headers=_bearer(S1))
    assert r.status_code == 200, r.get_json()
    assert _ric(amb, rid) is None                                        # cancellata con l'account
    assert _scambia(rid, v).status_code == 400 and _uno(amb, "SELECT count(*) FROM collegamento") == 0


def test_registro_ricostruisce_chi_ha_autorizzato(amb):
    a = _att()
    rid, v = _confermata(S2, a)
    s = _scambia(rid, v).get_json()
    cid, ref, etichetta = s["collegamento_id"], s["account_matter"]["ref"], s["account_matter"]["etichetta"]
    assert _accetta(s["token"]).status_code == 200
    # collegamento → richiesta → chi ha confermato, quando, da quale IP (HMAC), con quale testo
    q = _sql(amb, "SELECT q.confermata_da, q.confermata_il IS NOT NULL, q.ip_hmac_conferma ~ '^[0-9a-f]{64}$', "
                  "q.versione_testo, q.impronta_testo = c.impronta_testo, q.esito FROM collegamento c "
                  "JOIN collegamento_richiesta q ON q.collegamento_id = c.id WHERE c.id = %s", (cid,))
    assert q == [(U1, True, True, "consenso-d0-v2", True, "scambiata")]
    reg = repr(_sql(amb, "SELECT * FROM collegamento_accessi"))
    assert "@" not in reg and ref not in reg and ref[3:] not in reg and etichetta not in reg
    motivi = {m for (m,) in _sql(amb, "SELECT motivo FROM collegamento_accessi")}
    assert {"avvio", "consenso_dato", "scambio", "accettazione"} <= motivi


def test_m3_ponte_si_chiude_allo_scambio(amb, chiamate, monkeypatch):
    import datetime
    import ponte_cifra
    chiave = "chiave-servizio-finta-solo-test-a1-" + "k" * 10
    monkeypatch.setenv("MATTER_SERVICE_KEY", chiave)
    monkeypatch.setenv("MATTER_CIFRA_EMAIL_CONSENTITE", "uno@example.com")
    monkeypatch.setenv(ponte_cifra.VARIABILE, ponte_cifra.PONTE_DATA_MASSIMA.isoformat())
    monkeypatch.setattr(ponte_cifra, "adesso", lambda: datetime.datetime(2026, 12, 26, 12, tzinfo=datetime.timezone.utc))
    h = {"Authorization": "Bearer " + chiave, "X-User-Email": "uno@example.com"}
    assert _chiama("cifra.ricette_per_cifra", headers=dict(h, **_ip())).status_code == 200
    rid, v = _confermata(S1, _att())
    assert _chiama("cifra.ricette_per_cifra", headers=dict(h, **_ip())).status_code == 200   # la conferma non conta
    assert _scambia(rid, v).status_code == 200
    r = _chiama("cifra.ricette_per_cifra", headers=dict(h, **_ip()))                         # chiuso allo scambio
    assert r.status_code == 401
    assert _uno(amb, "SELECT motivo FROM collegamento_accessi WHERE meccanismo = 'ponte' ORDER BY id DESC LIMIT 1") \
        == "ponte_account_collegato"


# ═══════════════════ concorrenza (§6) ═══════════════════

def test_conferme_concorrenti_una_sola(amb):
    for _giro in range(20):
        rid, _v, det1 = _prepara(S2, _att())
        det2 = _dettagli(rid, S3).get_json()
        e = _in_parallelo([lambda: _conferma(rid, det1, S2), lambda: _conferma(rid, det2, S3)])
        assert sorted(x.status_code for x in e) == [200, 400], [x.get_json() for x in e]
        assert _ric(amb, rid)[2] in (U1, U2)


def test_scambi_concorrenti_un_solo_token(amb):
    for _giro in range(10):
        rid, v = _confermata(S1, _att())
        e = _in_parallelo([lambda: _scambia(rid, v)] * 6)
        assert sorted(x.status_code for x in e) == [200] + [400] * 5
    assert _uno(amb, "SELECT count(*) FROM collegamento_token") == 10


def test_scambio_e_nuovo_avvio(amb):
    for _giro in range(20):
        a = _att()
        rid, v = _confermata(S1, a)
        s, r = _in_parallelo([lambda: _scambia(rid, v), lambda: _avvia(attivita=a)[0]])
        _nessun_503(s, r)
        esito = _ric(amb, rid)
        assert (s.status_code, esito[0]) in ((200, "scambiata"), (400, "sostituita")), (s.status_code, esito)
        assert not (esito[0] == "sostituita" and esito[1] is not None)


def test_scambio_e_revoca_totale_due_ordini(amb):
    prima = _deadlocks(amb)
    totale = lambda: _cl().post("/v1/account/collegamenti/revoca-tutti", json={}, headers=_bearer(S2))  # noqa: E731
    for ordine in ("scambio_prima", "revoca_prima", "libero", "libero"):
        a = _att()
        rid, v = _confermata(S2, a)
        if ordine == "libero":
            s, t = _in_parallelo([lambda: _scambia(rid, v), totale])
        elif ordine == "scambio_prima":
            s, t = _ordine_forzato(amb, *_tieni_l2(U1), lambda: _scambia(rid, v), totale)
            assert s.status_code == 200
        else:
            t, s = _ordine_forzato(amb, *_tieni_l2(U1), totale, lambda: _scambia(rid, v))
            assert s.status_code == 400 and _ric(amb, rid)[0] == "revocata_dal_titolare"
        _nessun_503(s, t)
        assert t.status_code == 200 and s.status_code in (200, 400)
        assert _attivi(amb, a) == []                                     # nessun attivo
        assert _uno(amb, "SELECT count(*) FROM collegamento_richiesta WHERE confermata_da = 2 AND usata_il IS NULL") == 0
    assert _deadlocks(amb) == prima


def test_scambio_e_cancellazione_account_due_ordini(amb):
    prima = _deadlocks(amb)
    for ordine in ("scambio_prima", "cancellazione_prima"):
        _sql(amb, "INSERT INTO utenti (email, password_h, attivo) SELECT 'c-%s@example.com', password_h, TRUE "
                  "FROM utenti WHERE id = 1 RETURNING id" % ordine)
        uid = _uno(amb, "SELECT id FROM utenti WHERE email = 'c-%s@example.com'" % ordine)
        sess = "sessione-finta-canc-%s-" % ordine + "9" * 10
        _sql(amb, "INSERT INTO sessioni (token, user_id) VALUES (%s, %s)", (sess, uid))
        rid, v = _confermata(sess, _att())
        canc = lambda: _cl().delete("/v1/auth/cancella-account", json={"password": PW}, headers=_bearer(sess))  # noqa: E731
        tieni = ("SELECT id FROM utenti WHERE id = %s FOR UPDATE", (uid,))
        if ordine == "scambio_prima":
            s, c = _ordine_forzato(amb, *tieni, lambda: _scambia(rid, v), canc)
            assert s.status_code == 200
        else:
            c, s = _ordine_forzato(amb, *tieni, canc, lambda: _scambia(rid, v))
            assert s.status_code == 400
        _nessun_503(s, c)
        assert c.status_code == 200, c.get_json()
        assert _uno(amb, "SELECT count(*) FROM collegamento WHERE user_id = %s", (uid,)) == 0
        assert _uno(amb, "SELECT count(*) FROM collegamento_richiesta WHERE confermata_da = %s", (uid,)) == 0
    assert _deadlocks(amb) == prima


def test_sostituzione_e_scollega_concorrenti(amb):
    prima = _deadlocks(amb)
    for ordine in ("libero", "libero", "scambio_prima", "scollega_prima"):
        a = _att()
        c0, _t0 = _flusso(attivita=a)
        rid, v = _confermata(S2, a, sostituisci=True)
        scollega = lambda: _cl().post("/v1/account/collegamenti/scollega", json={"collegamento_id": c0},  # noqa: E731
                                      headers=_bearer(S1))
        if ordine == "libero":
            s, x = _in_parallelo([lambda: _scambia(rid, v), scollega])
        elif ordine == "scambio_prima":
            s, x = _ordine_forzato(amb, "SELECT id FROM collegamento WHERE id = %s FOR UPDATE", (c0,),
                                   lambda: _scambia(rid, v), scollega)
            assert _stato(amb, c0)[2] == "sostituito_altro_account" and x.get_json()["revocati"] == 0
        else:
            x, s = _ordine_forzato(amb, "SELECT id FROM collegamento WHERE id = %s FOR UPDATE", (c0,),
                                   scollega, lambda: _scambia(rid, v))
            assert _stato(amb, c0)[2] == "scollega"
        _nessun_503(s, x)
        assert s.status_code == 200 and x.status_code == 200
        assert [u for _i, u in _attivi(amb, a)] == [U1]                  # un solo attivo
        assert _stato(amb, c0)[0] == "revocato"
        assert _uno(amb, "SELECT count(*) FROM collegamento_token t JOIN collegamento c ON c.id = t.collegamento_id "
                         "WHERE c.cifra_attivita_id = %s AND t.revocato_il IS NULL AND t.sostituito_da IS NULL",
                    (a,)) == 1                                           # una sola testa
    assert _deadlocks(amb) == prima


def test_conferma_e_annulla_concorrenti(amb):
    for _giro in range(20):
        rid, _v, det = _prepara(S1, _att())
        c, n = _in_parallelo([lambda: _conferma(rid, det, S1), lambda: _annulla(rid, det, S1)])
        assert sorted((c.status_code, n.status_code)) == [200, 400]
        esito = _ric(amb, rid)
        assert esito == ((None, None, U0, False) if c.status_code == 200 else ("annullata", None, None, True))


# ═══════════════════ T1–T4 dell'addendum ═══════════════════

@pytest.mark.parametrize("sostituisci", [False, True])
def test_due_account_confermano_insieme_stessa_attivita(amb, chiamate, sostituisci):
    """T1. C'è già un collegamento ACCETTATO di U0 sull'attività X.
    Caso 1: la stessa richiesta confermata insieme da U1 e U2. Caso 2: Ra confermata da U1 mentre
    /avvia(Rb) e la conferma di Rb da U2. Corsa libera ×20 per caso, più ordini forzati tenendo L1.
    Alla fine: al massimo un attivo per X; U0 ancora attivo salvo una sostituzione sigillata; ogni
    revoca con motivo ammesso e richiesta coerente; nessuno stallo."""
    prima = _deadlocks(amb)

    def verifica(a, c0):
        attivi = _attivi(amb, a)
        assert len(attivi) <= 1
        if _stato(amb, c0)[0] == "revocato":
            assert sostituisci and _stato(amb, c0)[2] == "sostituito_altro_account"
        else:
            assert attivi == [(c0, U0)]
        _revoche_coerenti(amb, a)

    def caso_1(a, forzato):
        rid, v, det1 = _prepara(S2, a, sostituisci)
        det2 = _dettagli(rid, S3).get_json()
        f1, f2 = (lambda: _conferma(rid, det1, S2)), (lambda: _conferma(rid, det2, S3))
        e = _ordine_forzato(amb, *_tieni_l1(a), f1, f2) if forzato else _in_parallelo([f1, f2])
        _nessun_503(*e)
        codici = sorted(x.status_code for x in e)
        assert codici == ([200, 400] if sostituisci else [409, 409]), codici
        if sostituisci and forzato:
            assert e[0].status_code == 200 and _ric(amb, rid)[2] == U1           # chi è in coda per primo
        _nessun_503(_scambia(rid, v))

    def caso_2(a, forzato):
        ra, va, deta = _prepara(S2, a, sostituisci)
        esiti = {}

        def avvia_e_conferma_b():
            r, vb = _avvia(attivita=a, sostituisci_account=sostituisci)
            rb = r.get_json()["richiesta_id"]
            detb = _dettagli(rb, S3).get_json()
            esiti["b"] = (rb, vb, _conferma(rb, detb, S3) if "csrf" in detb else None)
            return r
        fa = lambda: _conferma(ra, deta, S2)  # noqa: E731
        e = _ordine_forzato(amb, *_tieni_l1(a), fa, avvia_e_conferma_b) if forzato else \
            _in_parallelo([fa, avvia_e_conferma_b])
        _nessun_503(*e)
        rb, vb, cb = esiti["b"]
        sa, sb = _scambia(ra, va), _scambia(rb, vb)
        _nessun_503(sa, sb)
        assert sa.status_code != 200                                     # Ra chiusa dall'avvio di Rb (R6)
        assert _ric(amb, ra)[0] == "sostituita" and _ric(amb, ra)[1] is None
        if cb is not None and cb.status_code == 200:
            assert sb.status_code == (200 if sostituisci else 409)

    for caso in (caso_1, caso_2):
        for giro in range(22):
            a = _att("t1")
            c0, _t0 = _flusso(attivita=a)
            caso(a, forzato=giro >= 20)
            verifica(a, c0)
    assert _deadlocks(amb) == prima


def test_avvia_e_scambia_concorrenti_sostituita_senza_collegamento(amb):
    """T2. Esiti ammessi: (Ra scambiata, collegamento creato, Rb aperta) oppure (Ra sostituita,
    400, nessun collegamento da Ra). Due ordini forzati (L1 tenuto) più la corsa libera ×20."""
    prima = _deadlocks(amb)
    visti = set()
    for giro in range(22):
        a = _att("t2")
        ra, va = _confermata(S1, a)
        scambia, avvia = (lambda: _scambia(ra, va)), (lambda: _avvia(attivita=a)[0])
        if giro == 20:
            s, r = _ordine_forzato(amb, *_tieni_l1(a), scambia, avvia)
            assert s.status_code == 200
        elif giro == 21:
            r, s = _ordine_forzato(amb, *_tieni_l1(a), avvia, scambia)
            assert s.status_code == 400
        else:
            s, r = _in_parallelo([scambia, avvia])
        _nessun_503(s, r)
        assert r.status_code == 201
        rb = r.get_json()["richiesta_id"]
        esito_a, coll_a, _c, _u = _ric(amb, ra)
        n_coll = _uno(amb, "SELECT count(*) FROM collegamento WHERE cifra_attivita_id = %s", (a,))
        if s.status_code == 200:
            assert (esito_a, n_coll, _ric(amb, rb)[0]) == ("scambiata", 1, None) and coll_a is not None
            visti.add("scambiata")
        else:
            assert s.status_code == 400 and (esito_a, coll_a, n_coll) == ("sostituita", None, 0)
            visti.add("sostituita")
    assert visti == {"scambiata", "sostituita"}
    assert _uno(amb, "SELECT count(*) FROM collegamento_richiesta WHERE esito = 'sostituita' "
                     "AND collegamento_id IS NOT NULL") == 0
    assert _deadlocks(amb) == prima


def test_sostituisci_cambiato_dopo_consenso_scambio_fallisce(amb, chiamate):
    """T3. UPDATE diretto di sostituisci_account dopo /conferma, nei due versi: 409
    consenso_cambiato, esito consenso_alterato, nessun collegamento, nessuna revoca, il vecchio
    token vale. Varianti: tipo_consenso diverso alla conferma (409); sigillo alterato (409)."""
    def dopo_conferma(sess, a, sostituisci, sql):
        rid, v = _confermata(sess, a, sostituisci)
        _sql(amb, sql, (C.sha256_hex(rid),))
        n = _uno(amb, "SELECT count(*) FROM collegamento")
        s = _scambia(rid, v)
        assert s.status_code == 409 and s.get_json()["codice"] == "consenso_cambiato"
        assert _ric(amb, rid) == ("consenso_alterato", None, SESS_INV[sess], True)
        assert _uno(amb, "SELECT count(*) FROM collegamento") == n

    SESS_INV = {v: k for k, v in SESS.items()}
    a = _att("t3")
    c0, t0 = _flusso(attivita=a)
    # ordinario → sostituzione (confermata da U0 stesso: la conferma ordinaria di un altro è 409)
    dopo_conferma(S1, a, False, "UPDATE collegamento_richiesta SET sostituisci_account = TRUE WHERE id_sha256 = %s")
    # sostituzione → ordinario (U2, che avrebbe revocato U0)
    dopo_conferma(S3, a, True, "UPDATE collegamento_richiesta SET sostituisci_account = FALSE WHERE id_sha256 = %s")
    # sigillo alterato
    dopo_conferma(S3, a, True, "UPDATE collegamento_richiesta SET sigillo_consenso = repeat('0', 64) "
                               "WHERE id_sha256 = %s")
    # altri campi sigillati alterati (ambiti, impronta)
    dopo_conferma(S1, a, False, "UPDATE collegamento_richiesta SET ambiti = ARRAY['sicurezza:leggi'] "
                                "WHERE id_sha256 = %s")
    assert _stato(amb, c0) == ("attivo", None, None)
    assert _chiama("cifra.ricette_per_cifra", t0).status_code == 200      # il vecchio token vale
    # tipo_consenso diverso da quello fissato a /avvia: 409 alla conferma, niente scritto
    for sostituisci, tipo in ((False, "sostituzione"), (True, "ordinario")):
        rid, _v, det = _prepara(S3, a, sostituisci)
        r = _conferma(rid, det, S3, tipo_consenso=tipo)
        assert r.status_code == 409 and r.get_json()["codice"] == "consenso_cambiato"
        assert _ric(amb, rid) == (None, None, None, False)
    rid, _v, det = _prepara(S3, a)
    assert _conferma(rid, det, S3, tipo_consenso="altro").status_code == 400


def test_primo_collegamento_senza_accettazione_nessuna_rotta_usa_il_token(amb, chiamate):
    """T4. Dopo lo scambio ognuna delle 6 rotte (tutte le regole di AMBITI) col token nuovo → 403
    accettazione_mancante, nessuna riga servizio_cifra «ok», vista mai eseguita; rinnovo 403.
    Dopo /accetta: 200. Dopo 24 ore senza /accetta: /accetta rifiutata; un nuovo scambio di un
    altro account revoca il collegamento (non_accettato)."""
    a = _att("t4")
    rid, v = _confermata(S1, a)
    s = _scambia(rid, v).get_json()
    tok, cid = s["token"], s["collegamento_id"]
    assert s["stato"] == "da_accettare"
    regole = {(r.endpoint, r.rule) for r in APP.url_map.iter_rules()
              if r.endpoint in C.AMBITI[C.VERSIONE_AMBITI_CORRENTE]["sicurezza:leggi"]
              | C.AMBITI[C.VERSIONE_AMBITI_CORRENTE]["ricette:leggi"]}
    assert {e for e, _r in regole} == set(PERIMETRO)                    # le 6 rotte, nessuna esclusa
    for ep in PERIMETRO:
        r = _chiama(ep, tok)
        assert r.status_code == 403 and r.get_json()["codice"] == "accettazione_mancante", ep
        assert r.get_json()["azione"] == "collega_matter"
    assert chiamate == []                                                 # nessuna vista eseguita
    assert _uno(amb, "SELECT count(*) FROM collegamento_accessi WHERE categoria = 'servizio_cifra' "
                     "AND esito = 'ok'") == 0
    r = _rinnova(tok)
    assert r.status_code == 403 and r.get_json()["codice"] == "accettazione_mancante"
    assert _uno(amb, "SELECT count(*) FROM collegamento_token WHERE collegamento_id = %s", (cid,)) == 1
    assert _uno(amb, "SELECT count(*) FROM collegamento_limiti WHERE chiave LIKE 'rif401:%%' OR chiave LIKE %s",
                ("coll:%d:rif401" % cid,)) == 0                          # i 403 non contano come 401
    r = _accetta(tok)
    assert r.status_code == 200 and r.get_json()["stato"] == "accettato"
    primo = r.get_json()["accettato_il"]
    assert _accetta(tok).get_json()["accettato_il"] == primo            # idempotente
    for ep in PERIMETRO:
        assert _chiama(ep, tok).status_code == 200, ep
    assert _rinnova(tok).status_code == 200
    # 24 ore senza /accetta
    b = _att("t4")
    rid, v = _confermata(S1, b)
    s = _scambia(rid, v).get_json()
    _sql(amb, "UPDATE collegamento SET creato_il = now() - make_interval(hours => %s, mins => 1) WHERE id = %s",
         (C.DURATA_ACCETTAZIONE_ORE, s["collegamento_id"]))
    r = _accetta(s["token"])
    assert r.status_code == 403 and r.get_json()["codice"] == "accettazione_scaduta"
    assert _chiama("cifra.ricette_per_cifra", s["token"]).status_code == 403
    rid, v = _confermata(S2, b)                                          # non accettato: non blocca U1
    s2 = _scambia(rid, v)
    assert s2.status_code == 200
    assert _stato(amb, s["collegamento_id"]) == ("revocato", "automatica", "non_accettato")
    # la revoca da Cifra resta sempre permessa, anche prima dell'accettazione
    c = _att("t4")
    rid, v = _confermata(S1, c)
    s3 = _scambia(rid, v).get_json()
    assert _revoca(s3["token"]).status_code == 204
