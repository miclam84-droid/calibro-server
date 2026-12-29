"""HACCP T1 — rifiniture della verifica interna #873 (secondo tempo, APPROVATA con due P3).

Rotte Flask VERE, Postgres VERO usa e getta (schema dal file di migrazione vero). Gruppi:
  1. P3-a stallo: la pulizia degli inviti scaduti gira DOPO il corpo (che ha già preso il lucchetto
     del locale) e prima del COMMIT; 40P01/40001 → una sola riprova controllata, poi 409 pulito.
     Mai 500. Scenario del verificatore riprodotto (rosso su 1dc0ca2: 500).
  2. P3-b trigger in REPEATABLE READ / SERIALIZABLE: due sessioni SQL dirette (niente rotte) nei tre
     isolamenti; la seconda fallisce (23514 in READ COMMITTED, 40001 negli altri), mai zero titolari.
     Il test con i trigger IMMEDIATE fa cadere la mutazione «trigger senza lucchetto» col
     comportamento, non solo con impronta e md5.
  3. Note minori: senza chiave propria anche le GET rispondono 503; lo scrubber di Sentry conosce
     HACCP_LOCALE_CHIAVE e HACCP_LOCALE_CHIAVE_PRECEDENTE.
  4. Copertura: un secondo test indipendente per ogni mutazione del verificatore presa da un solo
     test dell'autore (V3, V4, V5, V6, V8, V9).
  5. DECISIONI DEL TITOLARE 28/12: (a) = regola 1, chiudere solo se si è l'unico titolare rimasto
     (409 IT/EN/ES); (b) titolare con l'account bloccato: resta titolare sulla carta (regressione,
     nessun codice nuovo).
"""
import logging
import threading
import time

import pytest

import filtro_credenziali as F
import routes.persone_locale as PL
from app import app as APP

from haccp_t1_ambiente import pg_haccp, sql  # noqa: F401
from test_haccp_t1_correzioni import _cancella_account, _in_attesa, _titolari, amb2  # noqa: F401
from test_haccp_t1_locale import (A, B, EMAIL, SESS, _cl, _get, _impronta_dati, _invito_sql, _post,  # noqa: F401
                                  amb, base, membro, prepara)

TRIGGER = "locale_membro_titolare_tg"
VINCOLO = "locale_almeno_un_titolare"


def _aspetta(cond, limite=20.0):
    fine = time.time() + limite
    while time.time() < fine:
        if cond():
            return True
        time.sleep(0.02)
    return False


def _tok(r):
    return r.get_json()["link"].split("#invito=")[1]


# ═══════════════════ 1. P3-a: niente stallo dalla pulizia, mai 500 ═══════════════════

def test_stallo_pulizia_e_revoca_dei_doppioni_niente_500(amb, caplog):
    """Scenario del verificatore: un invito E alla stessa email scade FRA l'inizio di T1 e l'inizio
    di T2 (now() è fisso per transazione). T1 (titolare, reinvita la stessa email) tiene il lucchetto
    del locale e aspetta il contatore «invita»; T2 (responsabile, un altro invito) parte dopo la
    scadenza. Su 1dc0ca2 T2 cancellava E nella pulizia PRIMA del corpo, T1 aspettava E nella revoca
    dei doppioni, T2 aspettava il locale → stallo → 500. Ora la pulizia è dopo il corpo: T2 aspetta
    il locale senza aver toccato E."""
    _t, iid = _invito_sql(amb, A, email=EMAIL[7], n="stallo")
    sql(amb, "UPDATE locale_invito SET scade_il = now() + interval '1.5 seconds' WHERE id = %s", (iid,))
    sql(amb, "INSERT INTO locale_limiti (chiave, finestra, conteggio) VALUES "
             "('invita:1', to_timestamp(floor(extract(epoch FROM now()) / 86400) * 86400), 0)")
    blocco = amb()
    blocco.cursor().execute("SELECT 1 FROM locale_limiti WHERE chiave = 'invita:1' FOR UPDATE")
    esiti = {}
    t1 = threading.Thread(target=lambda: esiti.__setitem__("T1", _post(
        "/v1/locali/%d/inviti" % A, 1, {"email": EMAIL[7], "ruolo": "operatore"})))
    t2 = threading.Thread(target=lambda: esiti.__setitem__("T2", _post(
        "/v1/locali/%d/inviti" % A, 2, {"email": EMAIL[10], "ruolo": "operatore"})))
    try:
        t1.start()
        assert _aspetta(lambda: _in_attesa(amb) >= 1)
        time.sleep(2.0)                                     # E ora è scaduto per chi parte adesso
        t2.start()
        assert _aspetta(lambda: _in_attesa(amb) >= 2)
    finally:
        blocco.rollback()
        blocco.close()
        t1.join(30)
        t2.join(30)
    stati = {k: v.status_code for k, v in esiti.items()}
    assert stati == {"T1": 201, "T2": 201}, stati
    # nessuno stallo nemmeno «assorbito» dalla riprova: la pulizia dopo il corpo lo evita da sola
    assert "SQLSTATE 40P01" not in caplog.text, caplog.text
    # E revocato da T1 (doppione) e poi cancellato dalla pulizia di T2; i due inviti nuovi aperti
    assert sql(amb, "SELECT count(*) FROM locale_invito WHERE id = %s", (iid,))[0][0] == 0
    assert sql(amb, "SELECT count(*) FROM locale_invito WHERE usato_il IS NULL AND revocato_il IS NULL")[0][0] == 2


def _stallo_simulato(monkeypatch, quante):
    """Il corpo di «esci» fa fallire le prime `quante` esecuzioni con un 40P01 VERO, alzato dal
    server (DO … RAISE … ERRCODE '40P01'), come farebbe il rilevatore di stalli di Postgres."""
    vero = PL._esci
    chiamate = []

    def finto(cur, uid, d, locale_id):
        chiamate.append(uid)
        if len(chiamate) <= quante:
            cur.execute("DO $$BEGIN RAISE EXCEPTION 'stallo simulato' USING ERRCODE = '40P01'; END$$")
        return vero(cur, uid, d, locale_id)
    monkeypatch.setattr(PL, "_esci", finto)
    return chiamate


def test_stallo_una_volta_si_riprova_e_riesce(amb, monkeypatch):
    prepara(amb, secondo_titolare=True)
    chiamate = _stallo_simulato(monkeypatch, 1)
    r = _post("/v1/locali/%d/esci" % A, 10)
    assert r.status_code == 200, r.get_data(as_text=True)
    assert chiamate == [10, 10]                                     # una sola riprova
    assert membro(amb, A, 10) is None and _titolari(amb) == 1
    assert sql(amb, "SELECT count(*) FROM locale_membro WHERE user_id = 10 AND stato = 'uscito'")[0][0] == 1
    # il primo tentativo è stato annullato per intero: il limite «azione» conta una volta sola
    assert sql(amb, "SELECT conteggio FROM locale_limiti WHERE chiave = 'azione:10'") == [(1,)]


def test_stallo_due_volte_409_pulito_e_niente_scritto(amb, monkeypatch, caplog):
    prepara(amb, secondo_titolare=True)
    chiamate = _stallo_simulato(monkeypatch, 2)
    prima = _impronta_dati(amb)
    for lingua, parola in ((None, "Riprova"), ("en", "Try again"), ("es", "Inténtalo")):
        corpo = {"lang": lingua} if lingua else {}
        del chiamate[:]
        r = _post("/v1/locali/%d/esci" % A, 10, corpo)
        assert r.status_code == 409, r.get_data(as_text=True)
        j = r.get_json()
        assert j["codice"] == "conflitto" and parola in j["errore"] and "rif" not in j
        assert "40P01" not in r.get_data(as_text=True) and "stallo simulato" not in r.get_data(as_text=True)
        assert chiamate == [10, 10]                                 # mai più di due tentativi
    assert _impronta_dati(amb) == prima and membro(amb, A, 10) is not None
    assert sql(amb, "SELECT count(*) FROM locale_limiti")[0][0] == 0


def test_la_pulizia_gira_dopo_il_corpo_col_lucchetto_del_locale_preso(amb, monkeypatch):
    """Ordine: corpo (lucchetto del locale) → pulizia → COMMIT. Dentro la pulizia la riga del
    locale risulta già bloccata da questa transazione (pg_locks/pgrowlocks non servono: un'altra
    connessione con NOWAIT non riesce a prenderla)."""
    vera = PL.pulisci_inviti_scaduti
    visto = []

    def spia(cur, *a, **k):
        c = amb()
        try:
            c.cursor().execute("SELECT id FROM locale WHERE id = %s FOR UPDATE NOWAIT", (A,))
            visto.append("libero")
        except Exception as e:
            visto.append(getattr(e, "pgcode", None))
        finally:
            c.rollback()
            c.close()
        return vera(cur, *a, **k)
    monkeypatch.setattr(PL, "pulisci_inviti_scaduti", spia)
    assert _post("/v1/locali/%d/inviti" % A, 1, {"email": EMAIL[10], "ruolo": "operatore"}).status_code == 201
    assert visto == ["55P03"]                                       # lucchetto già preso dal corpo


# ═══════════════════ 2. P3-b: trigger nei tre isolamenti, due sessioni SQL dirette ═══════════════════

def _sessione(nuova, iso, *istr):
    c = nuova()
    c.set_session(isolation_level=iso)
    cur = c.cursor()
    for s in istr:
        cur.execute(s)
    return c


ESCE_1 = "UPDATE locale_membro SET stato = 'uscito', al = now() WHERE locale_id = 1 AND user_id = 1 AND stato = 'attivo'"
ESCE_10 = "UPDATE locale_membro SET stato = 'uscito', al = now() WHERE locale_id = 1 AND user_id = 10 AND stato = 'attivo'"


@pytest.mark.parametrize("iso,codice", [("READ COMMITTED", "23514"), ("REPEATABLE READ", "40001"),
                                        ("SERIALIZABLE", "40001")])
def test_trigger_due_sessioni_sql_dirette_per_isolamento(amb, iso, codice):
    """Due sessioni SQL (nessuna rotta, nessun lucchetto applicativo) tolgono ciascuna uno dei due
    titolari; entrambe hanno la fotografia prima di ogni COMMIT. La prima conferma, la seconda
    fallisce: in READ COMMITTED il trigger riconta con una fotografia nuova (23514); in REPEATABLE
    READ e SERIALIZABLE la scrittura del trigger sulla riga del locale, già scritta dalla prima,
    dà 40001. Su 1dc0ca2 (SELECT … FOR UPDATE soltanto) REPEATABLE READ lasciava ZERO titolari."""
    prepara(amb, secondo_titolare=True)
    t2 = _sessione(amb, iso, ESCE_10)
    t1 = _sessione(amb, iso, ESCE_1)
    try:
        t1.commit()
        psycopg2 = pytest.importorskip("psycopg2")
        with pytest.raises(psycopg2.Error) as e:
            t2.commit()
        assert e.value.pgcode == codice, (iso, e.value.pgcode, str(e.value))
        if codice == "23514":
            assert e.value.diag.constraint_name == VINCOLO
    finally:
        t1.close()
        t2.close()
    assert _titolari(amb) == 1


def test_trigger_repeatable_read_contro_una_rotta(amb):
    """Una sessione SQL in REPEATABLE READ toglie il titolare 10; intanto il titolare 1 esce dalla
    rotta (READ COMMITTED, col lucchetto: vede ancora 10 attivo, 200). Al COMMIT della sessione
    il trigger trova la riga del locale scritta da una transazione confermata dopo la sua
    fotografia → 40001. Su 1dc0ca2: COMMIT riuscito, zero titolari."""
    prepara(amb, secondo_titolare=True)
    t2 = _sessione(amb, "REPEATABLE READ", ESCE_10)
    try:
        assert _post("/v1/locali/%d/esci" % A, 1).status_code == 200
        psycopg2 = pytest.importorskip("psycopg2")
        with pytest.raises(psycopg2.Error) as e:
            t2.commit()
        assert e.value.pgcode == "40001"
    finally:
        t2.close()
    assert _titolari(amb) == 1


def test_trigger_immediato_la_seconda_sessione_aspetta_il_lucchetto_e_cade(amb):
    """Trigger reso IMMEDIATE in due sessioni READ COMMITTED: il trigger della prima prende il
    lucchetto sul locale e conta (vede 10 attivo); il trigger della seconda deve ASPETTARE quel
    lucchetto e poi contare con una fotografia nuova → 23514. Senza lucchetto nel trigger (mutazione
    V1) la seconda non aspetta, conta prima del COMMIT della prima, ed entrambe confermano: zero
    titolari."""
    prepara(amb, secondo_titolare=True)
    t1 = _sessione(amb, "READ COMMITTED", "SET CONSTRAINTS %s IMMEDIATE" % TRIGGER, ESCE_1)
    t2 = _sessione(amb, "READ COMMITTED", "SET CONSTRAINTS %s IMMEDIATE" % TRIGGER)
    esito = {}

    def seconda():
        try:
            t2.cursor().execute(ESCE_10)
            esito["e"] = None
        except Exception as e:
            esito["e"] = e
    f = threading.Thread(target=seconda)
    try:
        f.start()
        in_attesa = _aspetta(lambda: (not f.is_alive()) or _in_attesa(amb) >= 1) and f.is_alive()
        t1.commit()
        f.join(30)
        if esito.get("e") is None:
            try:
                t2.commit()
            except Exception as e:
                esito["e"] = e
    finally:
        t1.close()
        t2.close()
    assert in_attesa, "il trigger della seconda sessione non ha aspettato il lucchetto del locale"
    assert esito["e"] is not None and esito["e"].diag.constraint_name == VINCOLO
    assert _titolari(amb) == 1


# ═══════════════════ 3. note minori ═══════════════════

@pytest.mark.parametrize("valore", [None, "x" * (PL.LUNGHEZZA_MINIMA_CHIAVE - 1)])
def test_senza_chiave_anche_le_get_503(amb, monkeypatch, valore):
    """Scelta (SEC-3, fail-closed): senza chiave propria il servizio Persone è spento per intero,
    anche il dettaglio in sola lettura (su 1dc0ca2: 200). Nessun dettaglio nel corpo."""
    if valore is None:
        monkeypatch.delenv(PL.VAR_CHIAVE, raising=False)
    else:
        monkeypatch.setenv(PL.VAR_CHIAVE, valore)
    for url in ("/v1/locali/%d" % A, "/v1/locali", "/v1/locali/999999"):
        r = _get(url, 1)
        assert r.status_code == 503, (url, r.status_code)
        assert r.get_json()["codice"] == "servizio_non_disponibile" and r.headers["Retry-After"] == "30"
        assert "CHIAVE" not in r.get_data(as_text=True).upper()
    assert _get("/v1/locali/%d" % A, None).status_code == 401          # senza sessione resta 401


def test_scrubber_di_sentry_oscura_le_chiavi_haccp(monkeypatch):
    corrente = "chiave-haccp-corrente-solo-test-0123456789abcdef"
    precedente = "chiave-haccp-precedente-solo-test-0123456789abcdef"
    monkeypatch.setenv(PL.VAR_CHIAVE, corrente)
    monkeypatch.setenv(PL.VAR_CHIAVE_PRECEDENTE, precedente)
    evento = {"message": "configurazione %s / %s" % (corrente, precedente),
              "exception": {"values": [{"stacktrace": {"frames": [
                  {"vars": {"corrente": "'%s'" % corrente, "chiavi": [precedente.encode().decode()]}}]}}]},
              "extra": {"env": {"HACCP_LOCALE_CHIAVE": corrente}}}
    assert F.VAR_CHIAVI_LOCALE == (PL.VAR_CHIAVE, PL.VAR_CHIAVE_PRECEDENTE)
    testo = repr(F.pulisci_evento(evento))
    assert corrente not in testo and precedente not in testo
    assert "[OSCURATO]" in testo and "HACCP_LOCALE_CHIAVE" in testo   # il nome della variabile resta
    assert F.pulisci_transazione({"transaction": "/v1/locali", "extra": {"k": corrente}}) is not None
    assert corrente not in repr(F.pulisci_transazione({"transaction": "/v1/locali", "extra": {"k": corrente}}))


# ═══════════════════ 4. copertura: un secondo test indipendente per V3–V9 del verificatore ═══════════════════

def test_v4_declassamento_a_operatore_revoca_ogni_suo_invito(amb):
    """V4 (il declassamento non revoca). Un operatore non può concedere nessun ruolo: declassato,
    tutti i suoi inviti aperti si chiudono, con l'email svuotata, e non si accettano. Il 10 si
    declassa da sé (regola 2, decisione del titolare 28/12: l'1 non può declassarlo)."""
    prepara(amb, secondo_titolare=True)
    t_op = _tok(_post("/v1/locali/%d/inviti" % A, 10, {"email": EMAIL[7], "ruolo": "operatore"}))
    _post("/v1/locali/%d/inviti" % A, 10, {"email": "seconda@example.com", "ruolo": "verificatore"})
    assert _post("/v1/locali/%d/membri/%d/ruolo" % (A, membro(amb, A, 10)), 10, {"ruolo": "operatore"}).status_code == 200
    assert sql(amb, "SELECT count(*) FROM locale_invito WHERE creato_da = 10 AND revocato_il IS NULL")[0][0] == 0
    assert sql(amb, "SELECT count(*) FROM locale_invito WHERE creato_da = 10 AND email_hmac IS NOT NULL")[0][0] == 0
    assert _post("/v1/locali/inviti/accetta", 7, {"token": t_op}).status_code == 404


@pytest.mark.parametrize("n", [2, 3, 4, 5])
def test_v5_chiudere_rifiutato_ai_non_titolari_e_niente_cambia(amb, n):
    """V5 (chiudi senza controllo del ruolo): R/O/V/C → 403, locale aperto, membri e inviti intatti."""
    _invito_sql(amb, A, email="resta@example.com", n="v5")
    prima = _impronta_dati(amb)
    r = _post("/v1/locali/%d/chiudi" % A, n, {"conferma_nome": "Forno A"})
    assert r.status_code == 403 and r.get_json()["codice"] == "ruolo_insufficiente"
    assert _impronta_dati(amb) == prima


def test_v6_chiusura_revoca_e_svuota_ogni_invito_aperto(amb):
    """V6 (la chiusura non revoca). Inviti del titolare e del responsabile: dopo la chiusura
    nessuno è più aperto e nessuno conserva HMAC o forma mascherata dell'email (DATI)."""
    _invito_sql(amb, A, email="uno@example.com", creato_da=1, n="v6a")
    _invito_sql(amb, A, email="due@example.com", creato_da=2, n="v6b")
    _t, altro = _invito_sql(amb, B, email="tre@example.com", creato_da=6, n="v6c")
    assert _post("/v1/locali/%d/chiudi" % A, 1, {"conferma_nome": "Forno A"}).status_code == 200
    assert sql(amb, "SELECT count(*) FROM locale_invito WHERE locale_id = %s AND (revocato_il IS NULL "
                    "OR email_hmac IS NOT NULL OR email_mascherata IS NOT NULL)", (A,))[0][0] == 0
    assert sql(amb, "SELECT revocato_il IS NULL FROM locale_invito WHERE id = %s", (altro,)) == [(True,)]   # B intatto


def test_v8_cancellazione_revoca_gli_inviti_aperti_creati_dall_account(amb2):
    """V8 (la cancellazione non revoca gli inviti creati). Il cotitolare 10 invita e poi cancella
    l'account: i suoi inviti aperti sono revocati con l'email svuotata (non basta che il ricontrollo
    del creatore li renda inaccettabili)."""
    prepara(amb2, secondo_titolare=True)
    _post("/v1/locali/%d/inviti" % A, 10, {"email": EMAIL[7], "ruolo": "operatore"})
    _post("/v1/locali/%d/inviti" % A, 10, {"email": "altra@example.com", "ruolo": "titolare_osa"})
    assert _cancella_account(10).status_code == 200
    righe = sql(amb2, "SELECT revocato_il IS NOT NULL, email_hmac, email_mascherata, creato_da FROM locale_invito")
    assert righe == [(True, None, None, None)] * 2, righe


def test_v9_filtro_minv1_nel_percorso_o_nella_query_revoca_l_invito(amb):
    """V9 (400 ma invito non revocato): il token d'invito intero in un indirizzo è compromesso
    (sta nei log dell'edge) → l'invito aperto si chiude; uno già usato resta usato."""
    tok, iid = _invito_sql(amb, A, email=EMAIL[7], n="v9")
    tok2, iid2 = _invito_sql(amb, A, email=EMAIL[10], n="v9b")
    assert _post("/v1/locali/inviti/accetta", 10, {"token": tok2}).status_code == 200
    assert APP.test_client().post("/v1/locali/inviti/accetta?t=" + tok + "&u=" + tok2).status_code == 400
    assert sql(amb, "SELECT id, revocato_il IS NOT NULL, usato_il IS NOT NULL FROM locale_invito "
                    "WHERE id IN (%s, %s) ORDER BY id", (iid, iid2)) == [(iid, True, False), (iid2, False, True)]
    rifiuta, trovati = F.esamina({"PATH_INFO": "/x/" + tok, "QUERY_STRING": ""})
    assert rifiuta and trovati == [tok]


# ═══════════════════ 5. decisioni del titolare 28/12 (regole 1 e 3) ═══════════════════

@pytest.mark.parametrize("lingua,parola", [(None, "unico titolare rimasto"), ("en", "only remaining owner"),
                                           ("es", "único titular que queda")])
def test_a_chiudere_con_altri_titolari_409_e_niente_toccato(amb, lingua, parola):
    """(a) DECISIONE DEL TITOLARE 28/12, regola 1: con più titolari attivi nessuno chiude (409 spiegato);
    prima gli altri escono o passano il ruolo. Su 1dc0ca2: 200 (un cotitolare appena entrato
    chiudeva per sempre e faceva uscire gli altri titolari)."""
    prepara(amb, secondo_titolare=True)
    _invito_sql(amb, A, email="resta@example.com", n="a")
    prima = _impronta_dati(amb)
    corpo = {"conferma_nome": "Forno A"}
    if lingua:
        corpo["lang"] = lingua
    for n in (1, 10):
        r = _post("/v1/locali/%d/chiudi" % A, n, corpo)
        assert r.status_code == 409, r.get_json()
        assert r.get_json()["codice"] == "altri_titolari" and parola in r.get_json()["errore"]
    assert _impronta_dati(amb) == prima


def test_a_chiudere_riesce_quando_gli_altri_titolari_sono_usciti_o_declassati(amb):
    prepara(amb, secondo_titolare=True)
    sql(amb, "INSERT INTO locale_membro (locale_id, user_id, ruolo) VALUES (%s, 7, 'titolare_osa')", (A,))
    u = "/v1/locali/%d/chiudi" % A
    assert _post(u, 1, {"conferma_nome": "Forno A"}).status_code == 409
    assert _post("/v1/locali/%d/esci" % A, 10).status_code == 200                       # esce
    assert _post(u, 1, {"conferma_nome": "Forno A"}).status_code == 409                 # resta 7
    assert _post("/v1/locali/%d/membri/%d/ruolo" % (A, membro(amb, A, 7)), 7, {"ruolo": "operatore"}).status_code == 200
    assert _post(u, 1, {"conferma_nome": "Forno A"}).status_code == 200                 # ora è l'unico
    assert sql(amb, "SELECT chiuso_da FROM locale WHERE id = %s", (A,)) == [(1,)]


def test_a_cotitolare_con_account_bloccato_conta_come_titolare_per_chiudere(amb):
    """(a)+(b): il cotitolare bloccato è titolare sulla carta, quindi chiudere resta 409 (la
    riassegnazione passa dall'assistenza, come per il locale con unico titolare bloccato)."""
    prepara(amb, secondo_titolare=True)
    sql(amb, "UPDATE utenti SET attivo = FALSE WHERE id = 10")
    assert _post("/v1/locali/%d/chiudi" % A, 1, {"conferma_nome": "Forno A"}).status_code == 409


def test_b_titolare_bloccato_resta_sulla_carta_e_il_locale_funziona_per_gli_altri(amb):
    """(b) DECISIONE DEL TITOLARE 28/12, regola 3 — regressione (comportamento già così su 1dc0ca2, ora
    dichiarato): l'unico titolare con l'account bloccato (utenti.attivo = FALSE) resta titolare
    sulla carta; lui riceve 401 su ogni operazione (SEC-23); gli altri lavorano nei limiti del loro
    ruolo; le operazioni da titolare non le può fare nessuno (sola lettura per quelle) e i suoi
    inviti non valgono finché è bloccato. La riassegnazione è dell'assistenza (nessuna rotta qui)."""
    t_suo, _ = _invito_sql(amb, A, ruolo="operatore", email=EMAIL[7], creato_da=1, n="b")
    sql(amb, "UPDATE utenti SET attivo = FALSE WHERE id = 1")
    assert _titolari(amb) == 1
    assert _get("/v1/locali/%d" % A, 1).status_code == 401
    assert _post("/v1/locali/%d/esci" % A, 1).status_code == 401
    d = _get("/v1/locali/%d" % A, 2).get_json()                                         # il responsabile vede
    assert [m["ruolo"] for m in d["membri"]].count("titolare_osa") == 1
    assert _post("/v1/locali/%d/inviti" % A, 2, {"email": EMAIL[10], "ruolo": "operatore"}).status_code == 201
    for corpo, url in (({"email": "t@example.com", "ruolo": "titolare_osa"}, "/v1/locali/%d/inviti" % A),
                       ({"ruolo": "responsabile_haccp"}, "/v1/locali/%d/membri/%d/ruolo" % (A, membro(amb, A, 3))),
                       ({"conferma_nome": "Forno A"}, "/v1/locali/%d/chiudi" % A)):
        assert _post(url, 2, corpo).status_code == 403                                  # operazioni da titolare
    assert _post("/v1/locali/%d/membri/%d/rimuovi" % (A, membro(amb, A, 1)), 2).status_code == 403
    assert _post("/v1/locali/inviti/accetta", 7, {"token": t_suo}).status_code == 404     # suo invito: non vale
    assert _titolari(amb) == 1 and sql(amb, "SELECT chiuso_il FROM locale WHERE id = %s", (A,)) == [(None,)]


def test_niente_500_nei_log_dei_test_di_conflitto(amb, monkeypatch, caplog):
    """Il 409 «conflitto» lascia nel log solo una riga tecnica (codice SQLSTATE), senza email."""
    caplog.set_level(logging.INFO)
    prepara(amb, secondo_titolare=True)
    _stallo_simulato(monkeypatch, 2)
    assert _post("/v1/locali/%d/esci" % A, 10).status_code == 409
    assert "40P01" in caplog.text and "@example.com" not in caplog.text
