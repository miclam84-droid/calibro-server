"""HACCP T1 — decisioni del titolare del 28/12 (PR #873, quarto tempo).

Il titolare (Michele) ha detto «sì» il 28/12 alle 21:52 alle quattro regole:
  1. «chiudi locale» solo se chi chiude è l'unico titolare attivo (codice e test già nel ramo:
     test_haccp_t1_rifiniture, gruppo 5);
  2. NUOVA: un titolare NON rimuove né declassa un ALTRO titolare; può solo uscire lui o cambiare il
     proprio ruolo; le liti fra titolari vanno all'assistenza → 403 «altro_titolare» IT/EN/ES;
  3. titolare con l'account bloccato: resta titolare, il locale funziona per gli altri, la
     riassegnazione la fa solo l'assistenza (test_haccp_t1_rifiniture, gruppo 5; qui: nemmeno
     l'altro titolare lo può togliere);
  4. l'unico titolare non cancella l'account finché non passa il ruolo o chiude il locale
     (test_haccp_t1_correzioni, gruppo 2).

Rotte Flask VERE, Postgres VERO usa e getta (schema dal file di migrazione vero). Gruppi:
  1. regola 2 su ogni rotta che cambia ruolo o toglie (rossi su bffa7e2: 200), compreso lo scenario
     del verificatore (cotitolare appena entrato declassa o rimuove il fondatore e poi chiude: ora
     403 e 409, niente toccato); ciò che resta permesso (promuovere, declassare sé stessi);
  2. corsa «declassa sé stesso × esci» fra due titolari, ordine forzato con un lucchetto PostgreSQL
     (TEST-3), con e senza il trigger: ne passa una sola, resta un titolare;
  3. i 3 test del verificatore (verifica interna #873 rifiniture, /home/claude/tmp/ver873) che da
     soli uccidono Q1 (riprova anche sul lock_timeout), Q2 (pulizia senza SKIP LOCKED), Q3 (niente
     pulizia dopo un rifiuto), portati nel ramo;
  4. scrubber di Sentry: con una chiave dentro l'altra non resta nessun pezzo in chiaro.
"""
import threading
import time

import pytest

import filtro_credenziali as F
import routes.persone_locale as PL
from app import app as APP

from haccp_t1_ambiente import pg_haccp, sql  # noqa: F401
from test_haccp_t1_correzioni import (BLOCCA_LOCALE, _aspetta, _in_attesa, _titolari, amb2,  # noqa: F401
                                      senza_trigger)
from test_haccp_t1_locale import (A, B, EMAIL, _get, _impronta_dati, _invito_sql, _post,  # noqa: F401
                                  amb, base, membro, prepara)

ALTRO = {None: "un titolare non può togliere o declassare un altro titolare",
         "en": "an owner cannot remove or demote another owner",
         "es": "un titular no puede quitar ni degradar a otro titular"}
ASSISTENZA = {None: "assistenza", "en": "support", "es": "asistencia"}
RUOLI_SOTTO = ["responsabile_haccp", "operatore", "verificatore", "consulente_lettura"]


def _con_lingua(corpo, lingua):
    corpo = dict(corpo)
    if lingua:
        corpo["lang"] = lingua
    return corpo


def _rifiuto_altro_titolare(r, lingua=None):
    assert r.status_code == 403, (r.status_code, r.get_json())
    j = r.get_json()
    assert set(j) == {"errore", "codice"} and j["codice"] == "altro_titolare", j
    assert ALTRO[lingua] in j["errore"].lower() and ASSISTENZA[lingua] in j["errore"].lower(), j


def _declassa(lid, bersaglio_uid, attore, ruolo, nuova, lingua=None):
    return _post("/v1/locali/%d/membri/%d/ruolo" % (lid, membro(nuova, lid, bersaglio_uid)), attore,
                 _con_lingua({"ruolo": ruolo}, lingua))


def _rimuovi(lid, bersaglio_uid, attore, nuova, lingua=None):
    return _post("/v1/locali/%d/membri/%d/rimuovi" % (lid, membro(nuova, lid, bersaglio_uid)), attore,
                 _con_lingua({}, lingua))


# ═══════════════════ 1. regola 2 ═══════════════════

@pytest.mark.parametrize("lingua", [None, "en", "es"])
@pytest.mark.parametrize("attore,bersaglio", [(1, 10), (10, 1)], ids=["fondatore-su-cotitolare", "cotitolare-su-fondatore"])
@pytest.mark.parametrize("ruolo", RUOLI_SOTTO)
def test_regola2_un_titolare_non_declassa_un_altro_titolare(amb, lingua, attore, bersaglio, ruolo):
    """Su bffa7e2: 200 (il bersaglio perdeva il titolo). Ora 403 spiegato, niente scritto."""
    prepara(amb, secondo_titolare=True)
    prima = _impronta_dati(amb)
    _rifiuto_altro_titolare(_declassa(A, bersaglio, attore, ruolo, amb, lingua), lingua)
    assert _impronta_dati(amb) == prima and _titolari(amb) == 2


@pytest.mark.parametrize("lingua", [None, "en", "es"])
@pytest.mark.parametrize("attore,bersaglio", [(1, 10), (10, 1)], ids=["fondatore-su-cotitolare", "cotitolare-su-fondatore"])
def test_regola2_un_titolare_non_rimuove_un_altro_titolare(amb, lingua, attore, bersaglio):
    """Su bffa7e2: 200 (il bersaglio usciva dal locale e perdeva i suoi inviti). Ora 403, niente scritto."""
    prepara(amb, secondo_titolare=True)
    _invito_sql(amb, A, email="resta@example.com", creato_da=bersaglio, n="r2-%d" % bersaglio)
    prima = _impronta_dati(amb)
    _rifiuto_altro_titolare(_rimuovi(A, bersaglio, attore, amb, lingua), lingua)
    assert _impronta_dati(amb) == prima and membro(amb, A, bersaglio) is not None


@pytest.mark.parametrize("gesto", ["declassa", "rimuovi"])
def test_regola2_scenario_del_verificatore_presa_e_chiusura_falliscono(amb, gesto):
    """Verifica interna #873 rifiniture, punto 6: il cotitolare APPENA ENTRATO (invito vero, accettato)
    declassa o rimuove il fondatore, poi chiude il locale per sempre. Su bffa7e2: 200 e 200. Ora il
    primo gesto è 403 (regola 2) e la chiusura 409 «altri_titolari» (regola 1): locale aperto, il
    fondatore resta titolare con la stessa appartenenza."""
    r = _post("/v1/locali/%d/inviti" % A, 1, {"email": EMAIL[10], "ruolo": "titolare_osa"})
    tok = r.get_json()["link"].split("#invito=")[1]
    assert _post("/v1/locali/inviti/accetta", 10, {"token": tok}).status_code == 200
    m1 = membro(amb, A, 1)
    prima = _impronta_dati(amb)
    if gesto == "declassa":
        r = _declassa(A, 1, 10, "consulente_lettura", amb)
    else:
        r = _rimuovi(A, 1, 10, amb)
    _rifiuto_altro_titolare(r)
    r = _post("/v1/locali/%d/chiudi" % A, 10, {"conferma_nome": "Forno A"})
    assert r.status_code == 409 and r.get_json()["codice"] == "altri_titolari"
    assert _impronta_dati(amb) == prima
    assert membro(amb, A, 1) == m1 and _titolari(amb) == 2
    assert sql(amb, "SELECT chiuso_il FROM locale WHERE id = %s", (A,)) == [(None,)]


def test_regola2_il_fondatore_non_e_speciale_vale_per_ogni_titolare(amb):
    """Nessun privilegio del creatore: né il fondatore (1) né un cotitolare (10) toccano un terzo
    titolare (7) che non ha fondato il locale; e il 7 non tocca loro."""
    prepara(amb, secondo_titolare=True)
    sql(amb, "INSERT INTO locale_membro (locale_id, user_id, ruolo) VALUES (%s, 7, 'titolare_osa')", (A,))
    prima = _impronta_dati(amb)
    for attore, bersaglio in ((1, 7), (10, 7), (7, 1), (7, 10), (1, 10)):
        _rifiuto_altro_titolare(_declassa(A, bersaglio, attore, "operatore", amb))
        _rifiuto_altro_titolare(_rimuovi(A, bersaglio, attore, amb))
    assert _impronta_dati(amb) == prima and _titolari(amb) == 3


def test_regola2_con_l_account_bloccato_nemmeno_l_altro_titolare_lo_toglie(amb):
    """Regole 2 + 3: il cotitolare 10 con l'account bloccato resta titolare; l'altro titolare non lo
    rimuove né lo declassa (403), non chiude (409): la riassegnazione la fa solo l'assistenza."""
    prepara(amb, secondo_titolare=True)
    sql(amb, "UPDATE utenti SET attivo = FALSE WHERE id = 10")
    prima = _impronta_dati(amb)
    _rifiuto_altro_titolare(_rimuovi(A, 10, 1, amb))
    _rifiuto_altro_titolare(_declassa(A, 10, 1, "operatore", amb))
    assert _post("/v1/locali/%d/chiudi" % A, 1, {"conferma_nome": "Forno A"}).status_code == 409
    assert _impronta_dati(amb) == prima and _titolari(amb) == 2
    # il locale funziona per gli altri: il titolare attivo lavora nei limiti del suo ruolo
    assert _declassa(A, 9, 1, "verificatore", amb).status_code == 200


def test_regola2_restano_permessi_promuovere_e_declassare_se_stessi(amb):
    """Passare il proprio ruolo: il titolare promuove un altro a titolare, poi declassa sé stesso
    (mai zero titolari). Un titolare promosso può declassare SÉ stesso."""
    assert _declassa(A, 9, 1, "titolare_osa", amb).status_code == 200          # promuove l'operatore 9
    assert _titolari(amb) == 2
    assert _declassa(A, 9, 9, "operatore", amb).status_code == 200             # il 9 torna operatore da sé
    r = _declassa(A, 1, 1, "operatore", amb)                                   # l'1 è di nuovo l'unico
    assert r.status_code == 409 and r.get_json()["codice"] == "ultimo_titolare"
    assert _declassa(A, 2, 1, "titolare_osa", amb).status_code == 200          # passa il ruolo al 2
    r = _declassa(A, 1, 1, "responsabile_haccp", amb)
    assert r.status_code == 200 and r.get_json()["ruolo"] == "responsabile_haccp"
    assert sql(amb, "SELECT user_id FROM locale_membro WHERE locale_id = %s AND stato = 'attivo' "
                    "AND ruolo = 'titolare_osa'", (A,)) == [(2,)]
    # storico: chi ha chiuso il periodo da titolare dell'1 è l'1 stesso
    assert sql(amb, "SELECT chiuso_da FROM locale_membro WHERE locale_id = %s AND user_id = 1 "
                    "AND ruolo = 'titolare_osa'", (A,)) == [(1,)]


def test_regola2_il_responsabile_resta_limitato_ai_ruoli_base(amb):
    """Il responsabile HACCP non tocca titolari né responsabili (403 «ruolo_insufficiente», non il
    messaggio della regola 2, che riguarda i titolari); toglie solo operatore/verificatore/consulente."""
    prepara(amb, secondo_titolare=True)
    r = _rimuovi(A, 10, 2, amb)
    assert r.status_code == 403 and r.get_json()["codice"] == "ruolo_insufficiente"
    r = _declassa(A, 10, 2, "operatore", amb)
    assert r.status_code == 403 and r.get_json()["codice"] == "ruolo_insufficiente"
    assert _rimuovi(A, 9, 2, amb).status_code == 200


def test_regola2_la_pagina_non_offre_rimuovi_su_un_altro_titolare(amb):
    """La matrice restituita alla pagina: il titolare rimuove tutti i ruoli TRANNE titolare (per sé
    c'è «Esci»); il responsabile solo i ruoli base. Su bffa7e2 «rimuove» comprendeva titolare_osa."""
    prepara(amb, secondo_titolare=True)
    assert _get("/v1/locali/%d" % A, 1).get_json()["permessi"]["rimuove"] == sorted(set(PL.RUOLI) - {"titolare_osa"})
    assert _get("/v1/locali/%d" % A, 2).get_json()["permessi"]["rimuove"] == sorted(PL._RUOLI_BASE)


POST_PERSONE = {"persone_locale.crea_locale", "persone_locale.invita", "persone_locale.revoca_invito",
                "persone_locale.accetta_invito", "persone_locale.cambia_ruolo", "persone_locale.rimuovi_membro",
                "persone_locale.esci", "persone_locale.chiudi_locale"}


def test_regola2_ogni_via_di_scrittura_il_cotitolare_non_toglie_il_fondatore(amb):
    """«Ogni altra via»: l'elenco delle rotte POST del modulo è chiuso (una rotta nuova fa cadere il
    test e va guardata con la regola 2). Il cotitolare 10 prova ogni via contro il fondatore 1:
    cambio di ruolo verso ogni ruolo inferiore e rimozione → 403; chiusura → 409; revocare un invito
    del fondatore è permesso ma non tocca la sua appartenenza; la propria uscita tocca solo il 10."""
    rotte = {r.endpoint for r in APP.url_map.iter_rules()
             if r.endpoint.startswith("persone_locale.") and "POST" in (r.methods or ())}
    assert rotte == POST_PERSONE, rotte
    prepara(amb, secondo_titolare=True)
    _t, iid = _invito_sql(amb, A, email="dal-fondatore@example.com", creato_da=1, n="via")
    m1 = membro(amb, A, 1)
    for ruolo in RUOLI_SOTTO:
        _rifiuto_altro_titolare(_declassa(A, 1, 10, ruolo, amb))
    _rifiuto_altro_titolare(_rimuovi(A, 1, 10, amb))
    assert _post("/v1/locali/%d/chiudi" % A, 10, {"conferma_nome": "Forno A"}).status_code == 409
    assert _post("/v1/locali/%d/inviti/%d/revoca" % (A, iid), 10).status_code == 200
    assert _post("/v1/locali/%d/esci" % A, 10).status_code == 200
    assert membro(amb, A, 1) == m1 and _titolari(amb) == 1
    assert sql(amb, "SELECT ruolo, stato, chiuso_da FROM locale_membro WHERE id = %s", (m1,)) == \
        [("titolare_osa", "attivo", None)]


# ═══════════════════ 2. corsa «declassa sé stesso × esci» fra due titolari ═══════════════════

def _corsa_json(nuova, primo, secondo):
    """Come test_haccp_t1_correzioni._corsa (TEST-3: lucchetto del locale tenuto da una connessione di
    prova, prima richiesta IN ATTESA su pg_stat_activity, poi la seconda), ma conserva anche il corpo."""
    blocco = nuova()
    blocco.cursor().execute(BLOCCA_LOCALE)
    esiti = {}

    def esegui(nome, fn):
        r = fn()
        esiti[nome] = (r.status_code, r.get_json())
    f1 = threading.Thread(target=esegui, args=primo)
    f2 = threading.Thread(target=esegui, args=secondo)
    try:
        f1.start()
        assert _aspetta(lambda: _in_attesa(nuova) >= 1), "la prima richiesta non è arrivata al lucchetto"
        f2.start()
        assert _aspetta(lambda: (not f2.is_alive()) or _in_attesa(nuova) >= 2), "seconda richiesta né in attesa né finita"
    finally:
        blocco.rollback()
        blocco.close()
        f1.join(60)
        f2.join(60)
    return esiti


def _op_titolare(nome, nuova):
    m = {1: membro(nuova, A, 1), 10: membro(nuova, A, 10)}
    return {"declassa10": lambda: _post("/v1/locali/%d/membri/%d/ruolo" % (A, m[10]), 10, {"ruolo": "operatore"}),
            "declassa1": lambda: _post("/v1/locali/%d/membri/%d/ruolo" % (A, m[1]), 1, {"ruolo": "verificatore"}),
            "esci1": lambda: _post("/v1/locali/%d/esci" % A, 1),
            "esci10": lambda: _post("/v1/locali/%d/esci" % A, 10)}[nome]


CORSE_TITOLARI = [("declassa10", "esci1"), ("esci1", "declassa10"), ("declassa1", "esci10"), ("esci10", "declassa1")]


def _verifica_corsa(nuova, esiti, primo, secondo):
    stati = sorted(v[0] for v in esiti.values())
    assert stati == [200, 409], esiti                          # mai 500, mai due riuscite
    vinta = primo if esiti[primo][0] == 200 else secondo        # di norma la prima in fila
    persa = secondo if vinta == primo else primo
    assert esiti[persa][1]["codice"] == "ultimo_titolare", esiti
    assert _titolari(nuova) == 1
    resta = 1 if vinta.endswith("10") else 10                  # chi ha perso la corsa resta titolare
    assert sql(nuova, "SELECT user_id FROM locale_membro WHERE locale_id = %s AND stato = 'attivo' "
                      "AND ruolo = 'titolare_osa'", (A,)) == [(resta,)]
    return vinta


@pytest.mark.parametrize("primo,secondo", CORSE_TITOLARI, ids=["%s-poi-%s" % c for c in CORSE_TITOLARI])
def test_corsa_declassa_ed_esci_fra_due_titolari(amb, primo, secondo):
    prepara(amb, secondo_titolare=True)
    esiti = _corsa_json(amb, (primo, _op_titolare(primo, amb)), (secondo, _op_titolare(secondo, amb)))
    assert _verifica_corsa(amb, esiti, primo, secondo) == primo, esiti     # ordine forzato dal lucchetto


@pytest.mark.parametrize("primo,secondo", CORSE_TITOLARI[:2], ids=["%s-poi-%s" % c for c in CORSE_TITOLARI[:2]])
def test_corsa_declassa_ed_esci_senza_trigger_regge_il_controllo_applicativo(senza_trigger, primo, secondo):
    """La difesa applicativa da sola (trigger disabilitato): stesso esito, quindi non è il trigger a
    salvare la corsa (il 409 viene dalla rotta, con il lucchetto del locale)."""
    nuova = senza_trigger
    prepara(nuova, secondo_titolare=True)
    esiti = _corsa_json(nuova, (primo, _op_titolare(primo, nuova)), (secondo, _op_titolare(secondo, nuova)))
    _verifica_corsa(nuova, esiti, primo, secondo)


# ═══════════════════ 3. test del verificatore che uccidono Q1, Q2, Q3 ═══════════════════
# Copiati da /home/claude/tmp/ver873/test_ver873b_tmp.py (verifica interna #873 rifiniture):
# nel giro del verificatore erano i soli a far cadere le tre mutazioni.

def test_ver_q1_lock_timeout_409_pulito_senza_riprova(amb, caplog, monkeypatch):
    """Q1 (riprova anche sul lock_timeout): 55P03 → 409 «conflitto» dopo 5 s, UNA sola esecuzione
    del corpo, niente SQLSTATE nel corpo, niente scritto (contatori compresi)."""
    prepara(amb, secondo_titolare=True)
    vero = PL._esci
    chiamate = []
    monkeypatch.setattr(PL, "_esci", lambda cur, uid, d, lid: (chiamate.append(1), vero(cur, uid, d, lid))[1])
    prima = _impronta_dati(amb)
    blocco = amb()
    blocco.cursor().execute("SELECT id FROM locale WHERE id = %s FOR UPDATE", (A,))
    t0 = time.time()
    try:
        r = _post("/v1/locali/%d/esci" % A, 10, {"lang": "en"})
    finally:
        blocco.rollback()
        blocco.close()
    dt = time.time() - t0
    assert r.status_code == 409, r.get_data(as_text=True)
    j = r.get_json()
    assert j["codice"] == "conflitto" and "Try again" in j["errore"] and set(j) == {"errore", "codice"}
    assert "55P03" not in r.get_data(as_text=True) and "lock" not in r.get_data(as_text=True).lower()
    assert chiamate == [1] and 4.5 < dt < 9, (chiamate, dt)          # niente riprova sul lock_timeout
    assert "55P03" in caplog.text and "@example.com" not in caplog.text
    assert _impronta_dati(amb) == prima and sql(amb, "SELECT count(*) FROM locale_limiti")[0][0] == 0


def _scaduto(nuova, lid, n, creato_da=1):
    _t, iid = _invito_sql(nuova, lid, email="scad%s@example.com" % n, creato_da=creato_da, n="scad%s" % n)
    sql(nuova, "UPDATE locale_invito SET creato_il = now() - interval '9 days', scade_il = now() - interval '1 day' "
               "WHERE id = %s", (iid,))
    return iid


def _scaduti_con_hmac(nuova):
    return sql(nuova, "SELECT count(*) FROM locale_invito WHERE scade_il <= now() AND usato_il IS NULL")[0][0]


@pytest.mark.parametrize("caso", ["successo", "rifiuto_corpo", "revoca_dello_scaduto"])
def test_ver_q3_pulizia_dopo_il_corpo_non_lascia_scaduti(amb, caso):
    """Q3 (niente pulizia dopo un rifiuto del corpo): anche un 403 deciso nel corpo cancella gli
    scaduti (di ogni locale) prima del COMMIT."""
    prepara(amb)
    ids = [_scaduto(amb, A, 1), _scaduto(amb, B, 2, creato_da=6), _scaduto(amb, A, 3)]
    assert _scaduti_con_hmac(amb) == 3
    if caso == "successo":
        r = _post("/v1/locali/%d/inviti" % A, 1, {"email": EMAIL[10], "ruolo": "operatore"})
        atteso = 201
    elif caso == "rifiuto_corpo":
        r = _post("/v1/locali/%d/inviti" % A, 3, {"email": EMAIL[10], "ruolo": "titolare_osa"})
        atteso = 403
    else:
        r = _post("/v1/locali/%d/inviti/%d/revoca" % (A, ids[0]), 1)
        atteso = r.status_code
        assert atteso in (200, 404, 409)
    assert r.status_code == atteso
    assert _scaduti_con_hmac(amb) == 0
    assert sql(amb, "SELECT count(*) FROM locale_invito WHERE email_hmac IS NOT NULL AND scade_il <= now()")[0][0] == 0


def test_ver_q2_pulizia_salta_lo_scaduto_bloccato_e_non_aspetta(amb):
    """Q2 (pulizia senza SKIP LOCKED): uno scaduto bloccato da un'altra transazione si salta senza
    aspettare; lo cancella la scrittura dopo."""
    prepara(amb)
    iid = _scaduto(amb, B, 9, creato_da=6)
    blocco = amb()
    blocco.cursor().execute("SELECT 1 FROM locale_invito WHERE id = %s FOR UPDATE", (iid,))
    t0 = time.time()
    try:
        r = _post("/v1/locali/%d/inviti" % A, 1, {"email": EMAIL[10], "ruolo": "operatore"})
    finally:
        blocco.rollback()
        blocco.close()
    assert r.status_code == 201 and time.time() - t0 < 3
    assert _scaduti_con_hmac(amb) == 1                                # resta, la prende la prossima scrittura
    assert _post("/v1/locali/%d/inviti" % A, 1, {"email": EMAIL[7], "ruolo": "operatore"}).status_code == 201
    assert _scaduti_con_hmac(amb) == 0


# Secondo test indipendente per ciascuna (funzioni diverse, nessuna attesa di 5 s).

def test_q1_bis_55p03_alzato_dal_server_una_sola_esecuzione(amb, monkeypatch):
    """Q1: un 55P03 VERO (DO … RAISE … ERRCODE '55P03') nel corpo → 409 al primo colpo, il corpo gira
    una volta sola (la riprova è solo per 40P01/40001), niente scritto."""
    prepara(amb, secondo_titolare=True)
    vero = PL._esci
    chiamate = []

    def finto(cur, uid, d, locale_id):
        chiamate.append(uid)
        cur.execute("DO $$BEGIN RAISE EXCEPTION 'attesa simulata' USING ERRCODE = '55P03'; END$$")
        return vero(cur, uid, d, locale_id)
    monkeypatch.setattr(PL, "_esci", finto)
    prima = _impronta_dati(amb)
    r = _post("/v1/locali/%d/esci" % A, 10)
    assert r.status_code == 409 and r.get_json()["codice"] == "conflitto", r.get_json()
    assert chiamate == [10] and _impronta_dati(amb) == prima


def test_q2_bis_la_pulizia_non_aspetta_una_riga_bloccata(amb):
    """Q2: pulisci_inviti_scaduti chiamata da sola, con lock_timeout di 1 s, mentre un'altra
    connessione tiene uno scaduto: niente errore, niente attesa, cancella solo gli altri."""
    prepara(amb)
    bloccato, libero = _scaduto(amb, A, 21), _scaduto(amb, B, 22, creato_da=6)
    blocco = amb()
    blocco.cursor().execute("SELECT 1 FROM locale_invito WHERE id = %s FOR UPDATE", (bloccato,))
    c = amb()
    try:
        cur = c.cursor()
        cur.execute("SET lock_timeout = '1s'")
        t0 = time.time()
        assert PL.pulisci_inviti_scaduti(cur) == 1
        assert time.time() - t0 < 1
        c.commit()
    finally:
        c.close()
        blocco.rollback()
        blocco.close()
    assert sql(amb, "SELECT id FROM locale_invito WHERE id IN (%s, %s)", (bloccato, libero)) == [(bloccato,)]


@pytest.mark.parametrize("caso", ["ultimo_titolare", "non_trovato", "altro_titolare"])
def test_q3_bis_ogni_rifiuto_del_corpo_pulisce_gli_scaduti(amb, caso):
    """Q3: altri rifiuti decisi nel corpo (409 esci dell'unico titolare, 404 membro inesistente, 403
    regola 2) cancellano gli scaduti prima del COMMIT, come il 403 dell'invito."""
    prepara(amb, secondo_titolare=caso == "altro_titolare")
    _scaduto(amb, A, 31)
    _scaduto(amb, B, 32, creato_da=6)
    if caso == "ultimo_titolare":
        r, atteso = _post("/v1/locali/%d/esci" % B, 6), 409
    elif caso == "non_trovato":
        r, atteso = _post("/v1/locali/%d/membri/%d/rimuovi" % (A, 999999), 1), 404
    else:
        r, atteso = _rimuovi(A, 10, 1, amb), 403
    assert r.status_code == atteso and r.get_json()["codice"] == caso, r.get_json()
    assert _scaduti_con_hmac(amb) == 0


# ═══════════════════ 4. scrubber di Sentry: chiavi una dentro l'altra ═══════════════════

CORTA = "chiave-corta-0123456789abcdef-solo-test"                  # ≥ 32 caratteri
CODA = "-CODA-che-non-deve-restare"
TESTA = "TESTA-che-non-deve-restare-"


@pytest.mark.parametrize("corrente,precedente", [
    (CORTA, CORTA + CODA),            # la corrente (sostituita per prima su bffa7e2) è un prefisso dell'altra
    (CORTA + CODA, CORTA),
    (CORTA, TESTA + CORTA),           # suffisso
    (CORTA, TESTA + CORTA + CODA),    # nel mezzo
], ids=["prefisso", "prefisso-invertito", "suffisso", "mezzo"])
def test_scrubber_chiave_dentro_l_altra_niente_pezzi_in_chiaro(monkeypatch, corrente, precedente):
    """Su bffa7e2 si sostituivano nell'ordine di configurazione: se la corrente sta dentro la
    precedente, dopo la prima sostituzione la precedente non si trova più e il resto («-CODA…»,
    «TESTA…») restava in chiaro. Ora dalla più lunga."""
    monkeypatch.setenv(PL.VAR_CHIAVE, corrente)
    monkeypatch.setenv(PL.VAR_CHIAVE_PRECEDENTE, precedente)
    evento = {"message": "a %s b" % precedente, "extra": {"v": [precedente, corrente]},
              "exception": {"values": [{"value": "chiave=%s;" % precedente}]}}
    testo = repr(F.pulisci_evento(evento))
    for pezzo in (corrente, precedente, CODA, TESTA, "CODA", "TESTA"):
        assert pezzo not in testo, (pezzo, testo)
    assert "a [OSCURATO] b" in testo and "chiave=[OSCURATO];" in testo
    assert "CODA" not in repr(F.pulisci_transazione({"transaction": "/v1/locali", "extra": {"k": precedente}}))


def test_scrubber_chiave_di_servizio_che_contiene_la_chiave_haccp(monkeypatch):
    """Stesso caso fra liste diverse: la chiave di servizio di Cifra (prima nell'elenco) contiene la
    chiave HACCP, o il contrario."""
    import cifra_utils
    lunga = TESTA + CORTA + CODA
    for servizio, haccp in ((CORTA, lunga), (lunga, CORTA)):
        monkeypatch.setattr(cifra_utils, "chiavi_servizio_configurate", lambda s=servizio: [s])
        monkeypatch.setenv(PL.VAR_CHIAVE, haccp)
        monkeypatch.delenv(PL.VAR_CHIAVE_PRECEDENTE, raising=False)
        testo = repr(F.pulisci_evento({"message": "x %s y" % lunga}))
        assert "x [OSCURATO] y" in testo and "CODA" not in testo and "TESTA" not in testo, testo
