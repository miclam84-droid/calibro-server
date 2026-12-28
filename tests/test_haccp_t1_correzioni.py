"""HACCP T1 — correzioni della revisione interna #873 (primo tempo, sicurezza), per CLASSE.

Rotte Flask VERE, Postgres VERO usa e getta (schema dal file di migrazione vero). Ogni gruppo è
rosso su 42a332c e verde dopo (verificato a mano, vedi PR):
  1. invariante «almeno un titolare» su OGNI percorso (P1): la cancellazione dell'account prende lo
     stesso lucchetto delle rotte; coppie concorrenti con l'ordine forzato da lucchetti PostgreSQL
     (TEST-3: una connessione di prova tiene una riga, si aspetta che la richiesta sia IN ATTESA su
     pg_stat_activity, poi si parte con la seconda); seconda difesa in DB (trigger di vincolo);
  2. decisione del titolare 28/12 (regola 4): l'unico titolare non cancella l'account (409 IT/EN/ES),
     prima nomina un altro titolare o chiude il locale; matrice completa del responsabile HACCP;
  3. invito valido solo finché chi l'ha creato può concederlo (P1): ricontrollo all'accettazione,
     revoca alla rimozione / uscita / declassamento / cancellazione;
  4. P2: pulizia degli inviti scaduti, chiave propria con rotazione a due chiavi, minv1_ nel filtro
     degli indirizzi e nello scrubber di Sentry.
"""
import hashlib
import threading
import time

import pytest

import config
import filtro_credenziali as F
import routes.auth_routes as AR
import routes.persone_locale as PL
from app import app as APP

from haccp_t1_ambiente import pg_haccp, sql  # noqa: F401
from test_haccp_t1_locale import (A, B, CHIAVE_FINTA, EMAIL, SESS, _cl, _get, _impronta_dati, _invito_sql,  # noqa: F401
                                  _post, amb, base, membro, prepara)

PASSWORD = "password-finta-123"


@pytest.fixture
def amb2(amb, monkeypatch):  # noqa: F811
    """amb + la rotta di cancellazione dell'account sullo stesso Postgres usa e getta."""
    def chiudi(conn):
        try:
            conn.close()
        except Exception:
            pass
    monkeypatch.setattr(AR, "_get_conn", amb)
    monkeypatch.setattr(AR, "_release_conn", chiudi)
    monkeypatch.setattr(AR, "DATABASE_URL", "postgres://test-locale")
    return amb


def _titolari(nuova, lid=A):
    return sql(nuova, "SELECT count(*) FROM locale_membro WHERE locale_id = %s AND stato = 'attivo' "
                      "AND ruolo = 'titolare_osa'", (lid,))[0][0]


def _cancella_account(n, lang=None):
    corpo = {"password": PASSWORD}
    if lang:
        corpo["lang"] = lang
    return _cl().delete("/v1/auth/cancella-account", json=corpo, headers={"Authorization": "Bearer " + SESS[n]})


def _esiste_utente(nuova, n):
    return sql(nuova, "SELECT count(*) FROM utenti WHERE id = %s", (n,))[0][0] == 1


# ── strumenti per la concorrenza con ordine forzato (TEST-3) ─────────────────────────────────

def _in_attesa(nuova):
    return sql(nuova, "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                      "AND wait_event_type = 'Lock'")[0][0]


def _aspetta(cond, limite=20.0):
    fine = time.time() + limite
    while time.time() < fine:
        if cond():
            return True
        time.sleep(0.02)
    return False


def _corsa(nuova, blocco_sql, primo, secondo):
    """Una connessione di prova tiene il lucchetto di `blocco_sql`; parte `primo` e si aspetta che
    sia IN ATTESA (pg_stat_activity); parte `secondo` e si aspetta che sia in attesa oppure finito;
    poi si rilascia. primo/secondo = (nome, funzione che restituisce la risposta)."""
    blocco = nuova()
    blocco.cursor().execute(blocco_sql)
    esiti = {}

    def esegui(nome, fn):
        r = fn()
        esiti[nome] = r.status_code
    f1 = threading.Thread(target=esegui, args=primo)
    f2 = threading.Thread(target=esegui, args=secondo)
    try:
        f1.start()
        assert _aspetta(lambda: _in_attesa(nuova) >= 1), "la prima richiesta non è arrivata al lucchetto"
        assert primo[0] not in esiti
        f2.start()
        assert _aspetta(lambda: (not f2.is_alive()) or _in_attesa(nuova) >= 2), "seconda richiesta né in attesa né finita"
    finally:
        blocco.rollback()
        blocco.close()
        f1.join(60)
        f2.join(60)
    return esiti


BLOCCA_SESSIONI_10 = "SELECT 1 FROM sessioni WHERE user_id = 10 FOR UPDATE"    # cancellazione di 10 a metà
BLOCCA_LOCALE = "SELECT id FROM locale WHERE id = %d FOR UPDATE" % A
BLOCCA_MEMBRO_10 = "SELECT id FROM locale_membro WHERE user_id = 10 AND stato = 'attivo' FOR UPDATE"


def _op(nome, n_titolari=None):
    """Operazioni che possono togliere un titolare (titolari 1 e 10 nel locale A)."""
    if nome == "canc10":
        return lambda: _cancella_account(10)
    if nome == "canc1":
        return lambda: _cancella_account(1)
    if nome == "esci1":
        return lambda: _post("/v1/locali/%d/esci" % A, 1)
    if nome == "esci10":
        return lambda: _post("/v1/locali/%d/esci" % A, 10)
    if nome == "declassa1_da1":
        return lambda: _post("/v1/locali/%d/membri/%d/ruolo" % (A, MEMBRI[1]), 1, {"ruolo": "operatore"})
    if nome == "declassa10_da10":
        return lambda: _post("/v1/locali/%d/membri/%d/ruolo" % (A, MEMBRI[10]), 10, {"ruolo": "operatore"})
    if nome == "declassa10_da1":
        return lambda: _post("/v1/locali/%d/membri/%d/ruolo" % (A, MEMBRI[10]), 1, {"ruolo": "operatore"})
    if nome == "rimuovi10_da1":
        return lambda: _post("/v1/locali/%d/membri/%d/rimuovi" % (A, MEMBRI[10]), 1)
    if nome == "rimuovi1_da10":
        return lambda: _post("/v1/locali/%d/membri/%d/rimuovi" % (A, MEMBRI[1]), 10)
    raise AssertionError(nome)


MEMBRI = {}

# (blocco, primo, secondo, esiti attesi dopo la correzione). Le prime cinque sono le coppie che su
# 42a332c lasciano il locale senza titolare o fanno fallire la cancellazione (rosse sulla base).
CORSE = [
    ("sessioni10", "canc10", "esci1", {"canc10": 200, "esci1": 409}),            # difetto 1 del revisore
    ("sessioni10", "canc10", "declassa1_da1", {"canc10": 200, "declassa1_da1": 409}),
    ("sessioni10", "canc10", "canc1", {"canc10": 200, "canc1": 409}),            # i due titolari insieme
    # difetto 6 (declassamento del 10 durante la sua cancellazione): con la regola 2 (decisione del
    # titolare 28/12) l'1 non declassa più il 10 → 403 anche in corsa; il 10 può declassare sé stesso
    ("membro10", "declassa10_da1", "canc10", {"declassa10_da1": 403, "canc10": 200}),
    ("membro10", "declassa10_da10", "canc10", {"declassa10_da10": 200, "canc10": 200}),
    # regola 2: il 10 non rimuove l'1 (prima 200, poi la cancellazione del 10, unico, 409)
    ("locale", "rimuovi1_da10", "canc10", {"rimuovi1_da10": 403, "canc10": 200}),
    # su 42a332c qui «almeno un titolare» teneva già (le rotte erano in fila); le due con canc10 per
    # seconda cambiano esito perché ora la cancellazione aspetta il lucchetto del locale
    ("sessioni10", "canc10", "rimuovi10_da1", {"canc10": 200, "rimuovi10_da1": 404}),
    ("sessioni10", "canc10", "declassa10_da1", {"canc10": 200, "declassa10_da1": 404}),
    ("locale", "esci1", "canc10", {"esci1": 200, "canc10": 409}),
    ("locale", "declassa1_da1", "canc10", {"declassa1_da1": 200, "canc10": 409}),
    ("locale", "esci1", "esci10", {"esci1": 200, "esci10": 409}),
    ("locale", "rimuovi10_da1", "declassa1_da1", {"rimuovi10_da1": 403, "declassa1_da1": 200}),   # regola 2
    ("locale", "declassa10_da10", "declassa1_da1", {"declassa10_da10": 200, "declassa1_da1": 409}),
]
_BLOCCHI = {"sessioni10": BLOCCA_SESSIONI_10, "locale": BLOCCA_LOCALE, "membro10": BLOCCA_MEMBRO_10}


# ═══════════════════ 1. invariante «almeno un titolare» su ogni percorso ═══════════════════

@pytest.mark.parametrize("blocco,primo,secondo,attesi", CORSE,
                         ids=["%s-%s-poi-%s" % (b, p, s) for b, p, s, _a in CORSE])
def test_coppie_concorrenti_resta_sempre_un_titolare(amb2, blocco, primo, secondo, attesi):
    prepara(amb2, secondo_titolare=True)
    MEMBRI.update({1: membro(amb2, A, 1), 10: membro(amb2, A, 10)})
    esiti = _corsa(amb2, _BLOCCHI[blocco], (primo, _op(primo)), (secondo, _op(secondo)))
    assert 500 not in esiti.values(), esiti
    assert _titolari(amb2) >= 1, ("locale senza titolare", esiti)
    assert esiti == attesi
    # chi è stato cancellato non compare più in nessuna riga attiva (niente riga appesa)
    assert sql(amb2, "SELECT count(*) FROM locale_membro m WHERE m.stato = 'attivo' "
                     "AND NOT EXISTS (SELECT 1 FROM utenti u WHERE u.id = m.user_id)")[0][0] == 0


def test_corsa_cancellazione_del_creatore_e_accettazione_del_suo_invito(amb2):
    """Il titolare 10 ha invitato il 7 come titolare e cancella l'account; il 7 accetta mentre la
    cancellazione è a metà. Dopo la cancellazione l'invito non vale più (404)."""
    prepara(amb2, secondo_titolare=True)
    tok, iid = _invito_sql(amb2, A, ruolo="titolare_osa", email=EMAIL[7], creato_da=10)
    esiti = _corsa(amb2, BLOCCA_SESSIONI_10, ("canc10", lambda: _cancella_account(10)),
                   ("accetta7", lambda: _post("/v1/locali/inviti/accetta", 7, {"token": tok})))
    assert esiti == {"canc10": 200, "accetta7": 404}
    assert membro(amb2, A, 7) is None


def test_cancellazione_prende_il_lucchetto_del_locale_prima_di_toccare_le_righe(amb2):
    """Con il lucchetto del locale tenuto da un'altra transazione, la cancellazione di un membro
    qualunque (anche non creatore) resta in attesa e non ha ancora toccato locale_membro."""
    prepara(amb2, secondo_titolare=True)
    blocco = amb2()
    blocco.cursor().execute(BLOCCA_LOCALE)
    esiti = {}
    f = threading.Thread(target=lambda: esiti.__setitem__("canc9", _cancella_account(9).status_code))
    try:
        f.start()
        assert _aspetta(lambda: _in_attesa(amb2) >= 1)
        assert membro(amb2, A, 9) is not None
    finally:
        blocco.rollback()
        blocco.close()
        f.join(60)
    assert esiti == {"canc9": 200} and membro(amb2, A, 9) is None


# ── seconda difesa: trigger di vincolo in DB ─────────────────────────────────────────────

def _errore_pg(fn):
    psycopg2 = pytest.importorskip("psycopg2")
    with pytest.raises(psycopg2.Error) as e:
        fn()
    return e.value


def test_trigger_rifiuta_il_commit_con_zero_titolari(amb):
    def togli():
        c = amb()
        try:
            c.cursor().execute("UPDATE locale_membro SET stato = 'uscito', al = now() WHERE locale_id = %s "
                               "AND user_id = 1 AND stato = 'attivo'", (A,))
            c.commit()
        finally:
            c.close()
    e = _errore_pg(togli)
    assert e.diag.constraint_name == "locale_almeno_un_titolare" and e.pgcode == "23514"
    assert _titolari(amb) == 1
    e = _errore_pg(lambda: sql(amb, "DELETE FROM locale_membro WHERE locale_id = %s AND user_id = 1", (A,)))
    assert e.diag.constraint_name == "locale_almeno_un_titolare"
    # un altro titolare entra nella stessa transazione: ammesso
    sql(amb, "UPDATE locale_membro SET stato = 'ruolo_cambiato', al = now() WHERE locale_id = %s AND user_id = 1 "
             "AND stato = 'attivo'; INSERT INTO locale_membro (locale_id, user_id, ruolo) VALUES (%s, 10, 'titolare_osa')",
        (A, A))
    assert _titolari(amb) == 1 and membro(amb, A, 10) is not None


def test_trigger_vale_anche_tra_due_transazioni_che_saltano_il_lucchetto(amb):
    """Due transazioni SQL grezze (senza il lucchetto delle rotte) tolgono ciascuna uno dei due
    titolari: la prima va, la seconda viene rifiutata al COMMIT (il trigger prende il lucchetto e
    riconta con una fotografia nuova)."""
    prepara(amb, secondo_titolare=True)
    c1, c2 = amb(), amb()
    try:
        c1.cursor().execute("UPDATE locale_membro SET stato = 'uscito', al = now() WHERE user_id = 1 AND stato = 'attivo'")
        c2.cursor().execute("UPDATE locale_membro SET stato = 'uscito', al = now() WHERE user_id = 10 AND stato = 'attivo'")
        c1.commit()
        e = _errore_pg(c2.commit)
        assert e.diag.constraint_name == "locale_almeno_un_titolare"
    finally:
        c1.close()
        c2.close()
    assert _titolari(amb) == 1


def test_trigger_risponde_409_se_il_controllo_applicativo_manca(amb, monkeypatch):
    """Mutazione del controllo applicativo: la seconda difesa tiene, la rotta risponde 409
    «ultimo_titolare» e non resta niente (contatori compresi)."""
    monkeypatch.setattr(PL, "_resta_un_titolare", lambda *a: True)
    prima = _impronta_dati(amb)
    r = _post("/v1/locali/%d/esci" % A, 1)
    assert r.status_code == 409 and r.get_json()["codice"] == "ultimo_titolare"
    r = _post("/v1/locali/%d/membri/%d/ruolo" % (A, membro(amb, A, 1)), 1, {"ruolo": "operatore"})
    assert r.status_code == 409 and r.get_json()["codice"] == "ultimo_titolare"
    assert _impronta_dati(amb) == prima and _titolari(amb) == 1
    assert sql(amb, "SELECT count(*) FROM locale_limiti")[0][0] == 0        # tutto annullato


@pytest.fixture
def senza_trigger(amb2):
    """La difesa applicativa da sola: trigger di vincolo disabilitato per la durata del test."""
    sql(amb2, "ALTER TABLE locale_membro DISABLE TRIGGER locale_membro_titolare_tg")
    yield amb2
    sql(amb2, "ALTER TABLE locale_membro ENABLE TRIGGER locale_membro_titolare_tg")


def test_controllo_applicativo_da_solo_senza_trigger(senza_trigger):
    """L'altra difesa, da sola: con il trigger disabilitato la rotta rifiuta lo stesso."""
    amb = senza_trigger
    r = _post("/v1/locali/%d/esci" % A, 1)
    assert r.status_code == 409 and r.get_json()["codice"] == "ultimo_titolare"
    assert _post("/v1/locali/%d/membri/%d/ruolo" % (A, membro(amb, A, 1)), 1,
                 {"ruolo": "operatore"}).status_code == 409
    assert _titolari(amb) == 1


def test_senza_trigger_con_due_titolari_il_secondo_non_esce(senza_trigger):
    amb = senza_trigger
    prepara(amb, secondo_titolare=True)
    assert _post("/v1/locali/%d/esci" % A, 10).status_code == 200
    assert _post("/v1/locali/%d/membri/%d/ruolo" % (A, membro(amb, A, 1)), 1, {"ruolo": "verificatore"}).status_code == 409
    assert _titolari(amb) == 1


def test_senza_trigger_concorrenza_due_titolari_in_fila(senza_trigger):
    amb = senza_trigger
    prepara(amb, secondo_titolare=True)
    esiti = _corsa(amb, BLOCCA_LOCALE, ("esci10", lambda: _post("/v1/locali/%d/esci" % A, 10)),
                   ("esci1", lambda: _post("/v1/locali/%d/esci" % A, 1)))
    assert esiti == {"esci10": 200, "esci1": 409} and _titolari(amb) == 1


def test_il_rifiuto_applicativo_conta_il_tentativo(amb):
    """Il 409 deciso dalla rotta (prima del COMMIT) lascia consumato il limite «azione», come ogni
    rifiuto deciso nel corpo; il 409 della seconda difesa (trigger) annulla tutto. Così il test
    distingue chi ha rifiutato: con il trigger soltanto il contatore resterebbe a zero."""
    assert _post("/v1/locali/%d/esci" % A, 1).status_code == 409
    assert sql(amb, "SELECT conteggio FROM locale_limiti WHERE chiave = 'azione:1'") == [(1,)]


def test_cancellazione_senza_trigger_si_ferma_lo_stesso(amb2):
    sql(amb2, "ALTER TABLE locale_membro DISABLE TRIGGER locale_membro_titolare_tg")
    try:
        r = _cancella_account(1)
        assert r.status_code == 409 and r.get_json()["codice"] == "ultimo_titolare"
        assert _titolari(amb2) == 1 and _esiste_utente(amb2, 1)
    finally:
        sql(amb2, "ALTER TABLE locale_membro ENABLE TRIGGER locale_membro_titolare_tg")


# ═══════════════════ 2. l'unico titolare non cancella l'account (decisione del titolare 28/12) ═══════════════════

TESTI_UNICO = {None: "Sei l'unico titolare", "it": "Sei l'unico titolare", "en": "You are the only owner",
               "es": "Eres el único titular"}


@pytest.mark.parametrize("lang", [None, "it", "en", "es"])
def test_unico_titolare_non_cancella_l_account_409_chiaro(amb2, lang):
    prima = _impronta_dati(amb2)
    r = _cancella_account(1, lang)
    assert r.status_code == 409, r.get_json()
    j = r.get_json()
    assert j["codice"] == "ultimo_titolare" and j["errore"].startswith(TESTI_UNICO[lang])
    assert ("chiudi il locale" in j["errore"] or "close the business" in j["errore"]
            or "cierra el local" in j["errore"])
    assert _esiste_utente(amb2, 1) and _impronta_dati(amb2) == prima
    assert sql(amb2, "SELECT count(*) FROM sessioni WHERE user_id = 1")[0][0] == 1     # niente toccato


def test_unico_titolare_di_un_secondo_locale_si_ferma_anche_se_nel_primo_non_lo_e(amb2):
    prepara(amb2, secondo_titolare=True)
    sql(amb2, "INSERT INTO locale (nome, tipo_attivita, creato_da) VALUES ('Solo di 10', 'bar', 10)")
    lid = sql(amb2, "SELECT id FROM locale WHERE nome = 'Solo di 10'")[0][0]
    sql(amb2, "INSERT INTO locale_membro (locale_id, user_id, ruolo) VALUES (%s, 10, 'titolare_osa')", (lid,))
    assert _cancella_account(10).status_code == 409
    assert membro(amb2, A, 10) is not None and membro(amb2, lid, 10) is not None


def test_passa_il_ruolo_poi_cancella(amb2):
    assert _cancella_account(1).status_code == 409
    assert _post("/v1/locali/%d/membri/%d/ruolo" % (A, membro(amb2, A, 2)), 1, {"ruolo": "titolare_osa"}).status_code == 200
    assert _cancella_account(1).status_code == 200
    assert _titolari(amb2) == 1 and not _esiste_utente(amb2, 1)


def test_chiude_il_locale_poi_cancella(amb2):
    """Unica persona del locale: chiude il locale (nome esatto come conferma), poi cancella."""
    sql(amb2, "INSERT INTO locale (nome, tipo_attivita, creato_da) VALUES ('Solo mio', 'bar', 7)")
    lid = sql(amb2, "SELECT id FROM locale WHERE nome = 'Solo mio'")[0][0]
    sql(amb2, "INSERT INTO locale_membro (locale_id, user_id, ruolo) VALUES (%s, 7, 'titolare_osa')", (lid,))
    _tok, iid = _invito_sql(amb2, lid, email="qualcuno@example.com", creato_da=7)
    assert _cancella_account(7).status_code == 409
    assert _post("/v1/locali/%d/chiudi" % lid, 7, {"conferma_nome": "solo mio"}).status_code == 400   # nome esatto
    assert _post("/v1/locali/%d/chiudi" % lid, 7, {}).status_code == 400
    assert _post("/v1/locali/%d/chiudi" % lid, 7, {"conferma_nome": " Solo mio "}).status_code == 200
    assert sql(amb2, "SELECT chiuso_il IS NOT NULL, chiuso_da FROM locale WHERE id = %s", (lid,)) == [(True, 7)]
    assert sql(amb2, "SELECT stato FROM locale_membro WHERE locale_id = %s", (lid,)) == [("locale_chiuso",)]
    assert sql(amb2, "SELECT revocato_il IS NOT NULL, email_hmac FROM locale_invito WHERE id = %s", (iid,)) == [(True, None)]
    assert _get("/v1/locali/%d" % lid, 7).status_code == 404               # nessuno ne è più membro
    assert _cancella_account(7).status_code == 200
    assert sql(amb2, "SELECT nome, chiuso_da FROM locale WHERE id = %s", (lid,)) == [("Solo mio", None)]   # M8: resta


def test_chiudere_solo_il_titolare(amb):
    for n, atteso in ((2, 403), (3, 403), (5, 403), (6, 404), (7, 404)):
        assert _post("/v1/locali/%d/chiudi" % A, n, {"conferma_nome": "Forno A"}).status_code == atteso, n
    assert sql(amb, "SELECT chiuso_il FROM locale WHERE id = %s", (A,)) == [(None,)]


# ── matrice del responsabile HACCP (e di tutti) per ogni ruolo bersaglio ──────────────────

RUOLI = list(PL.RUOLI)
ATTORI = {"titolare": 1, "responsabile": 2, "operatore": 3, "verificatore": 4, "consulente": 5,
          "estraneo": 6, "nessuno": 7}
BASE = {"operatore", "verificatore", "consulente_lettura"}


def _atteso(attore, ruolo, ok, regola2=False):
    if attore in ("estraneo", "nessuno"):
        return 404
    if regola2 and attore == "titolare" and ruolo == "titolare_osa":
        return 403                       # regola 2 (decisione del titolare 28/12): un altro titolare no
    if attore == "titolare" or (attore == "responsabile" and ruolo in BASE):
        return ok
    return 403


@pytest.mark.parametrize("ruolo", RUOLI)
@pytest.mark.parametrize("attore", sorted(ATTORI))
def test_matrice_invita_per_ogni_ruolo(amb, attore, ruolo):
    prima = _impronta_dati(amb)
    r = _post("/v1/locali/%d/inviti" % A, ATTORI[attore], {"email": "nuovo@example.com", "ruolo": ruolo})
    assert r.status_code == _atteso(attore, ruolo, 201), (attore, ruolo, r.get_json())
    if r.status_code != 201:
        assert _impronta_dati(amb) == prima


@pytest.mark.parametrize("ruolo", RUOLI)
@pytest.mark.parametrize("attore", sorted(ATTORI))
def test_matrice_revoca_per_ogni_ruolo(amb, attore, ruolo):
    _tok, iid = _invito_sql(amb, A, ruolo=ruolo, n="m-" + attore + ruolo)
    r = _post("/v1/locali/%d/inviti/%d/revoca" % (A, iid), ATTORI[attore])
    assert r.status_code == _atteso(attore, ruolo, 200), (attore, ruolo, r.get_json())
    aperto = sql(amb, "SELECT revocato_il IS NULL FROM locale_invito WHERE id = %s", (iid,))[0][0]
    assert aperto == (r.status_code != 200)


@pytest.mark.parametrize("ruolo", RUOLI)
@pytest.mark.parametrize("attore", sorted(ATTORI))
def test_matrice_rimuovi_per_ogni_ruolo(amb, attore, ruolo):
    """Il bersaglio è sempre la persona 10, con il ruolo indicato (mai l'attore stesso)."""
    sql(amb, "INSERT INTO locale_membro (locale_id, user_id, ruolo) VALUES (%s, 10, %s)", (A, ruolo))
    prima = _impronta_dati(amb)
    r = _post("/v1/locali/%d/membri/%d/rimuovi" % (A, membro(amb, A, 10)), ATTORI[attore])
    assert r.status_code == _atteso(attore, ruolo, 200, regola2=True), (attore, ruolo, r.get_json())
    if attore == "titolare" and ruolo == "titolare_osa":
        assert r.get_json()["codice"] == "altro_titolare"
    assert (membro(amb, A, 10) is None) == (r.status_code == 200)
    if r.status_code != 200:
        assert _impronta_dati(amb) == prima


# ═══════════════════ 3. invito valido solo finché chi l'ha creato può concederlo ═══════════════════

def test_scenario_del_revisore_invito_sopravvive_alla_rimozione(amb):
    """Il titolare 10 invita come titolare una sua seconda email (account 7), poi esce (con la regola
    2, decisione del titolare 28/12, l'1 non può più rimuoverlo: 403): la seconda email NON entra
    (404 neutro) e non può togliere l'1. La rimozione con revoca resta provata sul responsabile."""
    prepara(amb, secondo_titolare=True)
    r = _post("/v1/locali/%d/inviti" % A, 10, {"email": EMAIL[7], "ruolo": "titolare_osa"})
    assert r.status_code == 201
    tok = r.get_json()["link"].split("#invito=")[1]
    assert _post("/v1/locali/%d/membri/%d/rimuovi" % (A, membro(amb, A, 10)), 1).status_code == 403
    assert _post("/v1/locali/%d/esci" % A, 10).status_code == 200
    r = _post("/v1/locali/inviti/accetta", 7, {"token": tok})
    assert r.status_code == 404
    assert r.get_json() == _post("/v1/locali/inviti/accetta", 7, {"token": PL.PREFISSO_INVITO + "z" * 43}).get_json()
    assert membro(amb, A, 7) is None and membro(amb, A, 1) is not None


@pytest.mark.parametrize("caso", ["rimosso", "uscito", "declassato", "account_disattivato", "account_cancellato",
                                  "ruolo_mai_concedibile", "membro_di_un_altro_locale"])
def test_accettazione_ricontrolla_chi_ha_creato_l_invito(amb, caso):
    """Seconda difesa, indipendente dalla revoca: l'invito è scritto a mano e lo stato del creatore
    cambia senza passare dalle rotte (quindi nessuna revoca). All'accettazione: 404 neutro."""
    prepara(amb, secondo_titolare=True)
    ruolo, creatore = "operatore", 2                          # il responsabile invita un operatore
    if caso == "ruolo_mai_concedibile":
        ruolo = "titolare_osa"                                # un responsabile non può concedere titolare
    if caso == "membro_di_un_altro_locale":
        creatore = 6                                          # titolare di B, invito nel locale A
    tok, iid = _invito_sql(amb, A, ruolo=ruolo, email=EMAIL[7], creato_da=creatore)
    if caso in ("rimosso", "uscito"):
        sql(amb, "UPDATE locale_membro SET stato = %s, al = now() WHERE user_id = 2 AND stato = 'attivo'", (caso,))
    elif caso == "declassato":
        sql(amb, "UPDATE locale_membro SET stato = 'ruolo_cambiato', al = now() WHERE user_id = 2 AND stato = 'attivo'; "
                 "INSERT INTO locale_membro (locale_id, user_id, ruolo) VALUES (%s, 2, 'consulente_lettura')", (A,))
    elif caso == "account_disattivato":
        sql(amb, "UPDATE utenti SET attivo = FALSE WHERE id = 2")
    elif caso == "account_cancellato":
        sql(amb, "UPDATE locale_invito SET creato_da = NULL WHERE id = %s", (iid,))
    r = _post("/v1/locali/inviti/accetta", 7, {"token": tok})
    assert r.status_code == 404, (caso, r.get_json())
    assert membro(amb, A, 7) is None
    assert sql(amb, "SELECT usato_il FROM locale_invito WHERE id = %s", (iid,)) == [(None,)]


def test_accettazione_valida_se_il_creatore_puo_ancora(amb):
    tok, _ = _invito_sql(amb, A, ruolo="verificatore", email=EMAIL[7], creato_da=2)
    assert _post("/v1/locali/inviti/accetta", 7, {"token": tok}).status_code == 200
    # declassato a un ruolo che può ancora concedere quel ruolo: l'invito resta valido
    prepara(amb, secondo_titolare=True)
    tok, _ = _invito_sql(amb, A, ruolo="operatore", email=EMAIL[7], creato_da=10, n="r")
    assert _post("/v1/locali/%d/membri/%d/ruolo" % (A, membro(amb, A, 10)), 10,      # da sé (regola 2)
                 {"ruolo": "responsabile_haccp"}).status_code == 200
    assert _post("/v1/locali/inviti/accetta", 7, {"token": tok}).status_code == 200


def _aperto(nuova, iid):
    r = sql(nuova, "SELECT revocato_il IS NULL AND usato_il IS NULL, email_hmac IS NOT NULL, email_mascherata IS NOT NULL "
                   "FROM locale_invito WHERE id = %s", (iid,))[0]
    assert r[0] == r[1] == r[2], r                              # revocato ⇔ email svuotata
    return r[0]


def test_rimozione_uscita_declassamento_revocano_gli_inviti_aperti(amb):
    prepara(amb, secondo_titolare=True)
    _t, i_tit = _invito_sql(amb, A, ruolo="titolare_osa", email="a@example.com", creato_da=10, n="1")
    _t, i_op10 = _invito_sql(amb, A, ruolo="operatore", email="b@example.com", creato_da=10, n="2")
    _t, i_op2 = _invito_sql(amb, A, ruolo="operatore", email="c@example.com", creato_da=2, n="3")
    _t, i_op1 = _invito_sql(amb, A, ruolo="operatore", email="d@example.com", creato_da=1, n="4")
    # declassamento a responsabile (da sé, regola 2): via l'invito da titolare, resta quello da operatore
    assert _post("/v1/locali/%d/membri/%d/ruolo" % (A, membro(amb, A, 10)), 10,
                 {"ruolo": "responsabile_haccp"}).status_code == 200
    assert (_aperto(amb, i_tit), _aperto(amb, i_op10)) == (False, True)
    # rimozione del responsabile 2: via i suoi inviti, non quelli degli altri
    assert _post("/v1/locali/%d/membri/%d/rimuovi" % (A, membro(amb, A, 2)), 1).status_code == 200
    assert (_aperto(amb, i_op2), _aperto(amb, i_op1)) == (False, True)
    # uscita di 10: via i suoi
    assert _post("/v1/locali/%d/esci" % A, 10).status_code == 200
    assert (_aperto(amb, i_op10), _aperto(amb, i_op1)) == (False, True)


def test_corsa_rimozione_del_creatore_e_accettazione(amb):
    """Il titolare 1 rimuove il responsabile 2 mentre il 7 accetta l'invito del 2: in fila sul
    lucchetto del locale; rimozione prima → l'invito non vale più."""
    tok, _ = _invito_sql(amb, A, ruolo="operatore", email=EMAIL[7], creato_da=2)
    esiti = _corsa(amb, BLOCCA_LOCALE,
                   ("rimuovi2", lambda: _post("/v1/locali/%d/membri/%d/rimuovi" % (A, membro(amb, A, 2)), 1)),
                   ("accetta7", lambda: _post("/v1/locali/inviti/accetta", 7, {"token": tok})))
    assert esiti == {"rimuovi2": 200, "accetta7": 404}
    assert membro(amb, A, 7) is None


# ═══════════════════ 4. P2 ═══════════════════

def test_inviti_scaduti_cancellati_alla_prima_scrittura_non_dalle_get(amb):
    tok, iid = _invito_sql(amb, A, email="scaduto@example.com")
    sql(amb, "UPDATE locale_invito SET creato_il = now() - interval '40 days', scade_il = now() - interval '33 days' "
             "WHERE id = %s", (iid,))
    _t, aperto = _invito_sql(amb, A, email="aperto@example.com", n="aperto")
    assert _get("/v1/locali/%d" % A, 1).status_code == 200            # la GET non scrive (SEC-5)
    assert sql(amb, "SELECT count(*) FROM locale_invito WHERE id = %s", (iid,))[0][0] == 1
    assert _post("/v1/locali", 7, {"nome": "Altro", "tipo_attivita": "bar"}).status_code == 201   # qualunque POST
    assert sql(amb, "SELECT count(*) FROM locale_invito WHERE id = %s", (iid,))[0][0] == 0
    assert sql(amb, "SELECT count(*) FROM locale_invito WHERE id = %s", (aperto,))[0][0] == 1
    assert _post("/v1/locali/inviti/accetta", 10, {"token": tok}).status_code == 404


def test_inviti_scaduti_cancellati_dal_comando_e_dalla_cancellazione(amb2, monkeypatch):
    _t, i1 = _invito_sql(amb2, A, email="x1@example.com", n="c1")
    _t, i2 = _invito_sql(amb2, A, email="x2@example.com", n="c2")
    sql(amb2, "UPDATE locale_invito SET creato_il = now() - interval '9 days', scade_il = now() - interval '2 days'")
    runner = APP.test_cli_runner()
    monkeypatch.setattr(config, "DATABASE_URL", "postgres://test-locale")
    out = runner.invoke(args=["pulisci-inviti-locale", "--prova"])
    assert "PROVA: da cancellare 2" in out.output, out.output
    assert sql(amb2, "SELECT count(*) FROM locale_invito")[0][0] == 2
    out = runner.invoke(args=["pulisci-inviti-locale"])
    assert "OK: cancellati 2" in out.output, out.output
    assert sql(amb2, "SELECT count(*) FROM locale_invito")[0][0] == 0
    # anche la cancellazione di un account qualunque pulisce gli scaduti di tutti
    _t, i3 = _invito_sql(amb2, B, email="x3@example.com", creato_da=6, n="c3")
    sql(amb2, "UPDATE locale_invito SET creato_il = now() - interval '9 days', scade_il = now() - interval '2 days'")
    assert _cancella_account(9).status_code == 200
    assert sql(amb2, "SELECT count(*) FROM locale_invito")[0][0] == 0


def test_chiave_propria_non_derivata_da_admin_secret(amb, monkeypatch):
    tok, _ = _invito_sql(amb, A, email=EMAIL[7])
    csrf = PL.csrf_per(7, SESS[7])
    monkeypatch.setenv("ADMIN_SECRET", "admin-ruotato-" + "y" * 30)    # rotazione della chiave admin
    assert PL.csrf_per(7, SESS[7]) == csrf
    assert _post("/v1/locali/inviti/accetta", 7, {"token": tok}).status_code == 200
    # la sottochiave non è l'HMAC di ADMIN_SECRET con l'etichetta vecchia
    import hmac as _h
    vecchia = _h.new(_h.new(b"admin-finto-solo-test-haccp-t1", b"matter-locale-email-v1", hashlib.sha256).digest(),
                     EMAIL[7].encode(), hashlib.sha256).hexdigest()
    assert PL.email_hmac(EMAIL[7]) != vecchia


NUOVA_CHIAVE = "chiave-locale-NUOVA-solo-test-haccp-t1-9876543210"


def _ruota(monkeypatch):
    monkeypatch.setenv(PL.VAR_CHIAVE, NUOVA_CHIAVE)
    monkeypatch.setenv(PL.VAR_CHIAVE_PRECEDENTE, CHIAVE_FINTA)


def test_rotazione_accettazione_e_csrf_con_la_chiave_precedente(amb, monkeypatch):
    tok7, _ = _invito_sql(amb, A, email=EMAIL[7], n="rot7")
    csrf_vecchio = PL.csrf_per(7, SESS[7])
    _ruota(monkeypatch)
    assert PL.csrf_per(7, SESS[7]) != csrf_vecchio
    # pagina aperta prima della rotazione, invito fatto con la chiave vecchia: si accetta
    assert _post("/v1/locali/inviti/accetta", 7, {"token": tok7}, csrf=csrf_vecchio).status_code == 200


def test_rotazione_la_cancellazione_trova_gli_inviti_della_chiave_precedente(amb2, monkeypatch):
    _tok9, i9 = _invito_sql(amb2, B, email=EMAIL[9], creato_da=6, n="rot9")
    _ruota(monkeypatch)
    assert _cancella_account(9).status_code == 200
    assert sql(amb2, "SELECT count(*) FROM locale_invito WHERE id = %s", (i9,))[0][0] == 0


def test_rotazione_un_nuovo_invito_revoca_quello_della_chiave_precedente(amb, monkeypatch):
    tok_v, i_v = _invito_sql(amb, A, email=EMAIL[10], n="rotdup")
    _ruota(monkeypatch)
    assert _post("/v1/locali/%d/inviti" % A, 1, {"email": EMAIL[10], "ruolo": "verificatore"}).status_code == 201
    assert sql(amb, "SELECT revocato_il IS NOT NULL FROM locale_invito WHERE id = %s", (i_v,)) == [(True,)]
    assert _post("/v1/locali/inviti/accetta", 10, {"token": tok_v}).status_code == 404


def test_fine_rotazione_l_invito_della_chiave_vecchia_non_vale_piu(amb, monkeypatch):
    import hmac as _h
    _ruota(monkeypatch)
    tok10, i10 = _invito_sql(amb, A, email=EMAIL[10], n="rot10")
    vecchia = _h.new(CHIAVE_FINTA.encode(), b"matter-locale-email-v2", hashlib.sha256).digest()
    sql(amb, "UPDATE locale_invito SET email_hmac = %s WHERE id = %s", (PL._email_hmac_con(vecchia, EMAIL[10]), i10))
    monkeypatch.delenv(PL.VAR_CHIAVE_PRECEDENTE)
    assert _post("/v1/locali/inviti/accetta", 10, {"token": tok10}).status_code == 404
    monkeypatch.setenv(PL.VAR_CHIAVE_PRECEDENTE, CHIAVE_FINTA)               # era proprio la chiave
    assert _post("/v1/locali/inviti/accetta", 10, {"token": tok10}).status_code == 200


def test_funzioni_di_chiave_senza_chiave_propria_rifiutano(monkeypatch):
    """Ripiego sicuro: senza HACCP_LOCALE_CHIAVE (o corta) nessuna chiave, anche con ADMIN_SECRET lungo."""
    monkeypatch.setenv("ADMIN_SECRET", "admin-lunghissimo-" + "k" * 40)
    for valore in (None, "x" * (PL.LUNGHEZZA_MINIMA_CHIAVE - 1)):
        if valore is None:
            monkeypatch.delenv(PL.VAR_CHIAVE, raising=False)
        else:
            monkeypatch.setenv(PL.VAR_CHIAVE, valore)
        for fn in (lambda: PL.csrf_per(1, "s" * 40), lambda: PL.email_hmac("a@example.com"),
                   lambda: PL.email_hmac_tutte("a@example.com")):
            with pytest.raises(PL._ChiaveMancante):
                fn()


# ── minv1_ negli indirizzi e in Sentry ───────────────────────────────────────────────────

def test_token_d_invito_nell_indirizzo_400_prima_di_flask_e_invito_revocato(amb, monkeypatch):
    import oss
    visti = []
    vero = APP.full_dispatch_request
    monkeypatch.setattr(APP, "full_dispatch_request", lambda: visti.append("flask") or vero())
    monkeypatch.setattr(oss, "log_write", lambda *a, **k: visti.append("app_logs"))
    tok, iid = _invito_sql(amb, A, email=EMAIL[7])
    from urllib.parse import quote
    for percorso in ("/account/persone?invito=" + tok, "/account/persone?x=" + quote(quote(tok, safe=""), safe=""),
                     "/v1/locali/inviti/accetta/" + tok, "/qualunque?x=MINV1_corto"):
        r = APP.test_client().get(percorso)
        assert r.status_code == 400 and r.data == F.TESTO_RIFIUTO, percorso
        assert tok not in r.get_data(as_text=True)
    assert visti == []
    assert sql(amb, "SELECT revocato_il IS NOT NULL, email_hmac FROM locale_invito WHERE id = %s", (iid,)) == [(True, None)]
    assert _post("/v1/locali/inviti/accetta", 7, {"token": tok}).status_code == 404
    assert F.PREFISSO_INVITO == PL.PREFISSO_INVITO


def test_scrubber_di_sentry_oscura_e_scarta_minv1(monkeypatch):
    tok = PL.PREFISSO_INVITO + "Ab_-" * 10 + "xyz"
    evento = {"request": {"url": "https://matterlab.app/account/persone?invito=" + tok},
              "exception": {"values": [{"stacktrace": {"frames": [
                  {"vars": {"link": "'https://matterlab.app/account/persone#invito=%s'" % tok,
                            "d": "{'token': '%s', 'email': 'uno@example.com'}" % tok}}]}}]},
              "message": "errore con " + tok.upper() + " chiave " + CHIAVE_FINTA}
    monkeypatch.setenv(PL.VAR_CHIAVE, CHIAVE_FINTA)          # verifica interna #873: anche la chiave propria
    e = F.pulisci_evento(evento)
    testo = repr(e)
    for vietato in (tok, tok.upper(), tok[6:], "minv1_", "MINV1_", "@example", CHIAVE_FINTA):
        assert vietato not in testo, vietato
    assert F.pulisci_transazione({"transaction": "/account/persone", "request": {"url": "/account/persone?i=" + tok}}) is None


# ═══════════════════ 5. copertura: ogni protezione con almeno due test indipendenti ═══════════════════

def test_link_usato_non_fa_rientrare_dopo_l_uscita(amb):
    """Monouso: chi è entrato con un invito ed è uscito non rientra con lo stesso link."""
    r = _post("/v1/locali/%d/inviti" % A, 1, {"email": EMAIL[10], "ruolo": "operatore"})
    tok = r.get_json()["link"].split("#invito=")[1]
    assert _post("/v1/locali/inviti/accetta", 10, {"token": tok}).status_code == 200
    assert _post("/v1/locali/%d/esci" % A, 10).status_code == 200
    assert _post("/v1/locali/inviti/accetta", 10, {"token": tok}).status_code == 404
    assert membro(amb, A, 10) is None


def _senza_pulizia(monkeypatch):
    monkeypatch.setattr(PL, "pulisci_inviti_scaduti", lambda *a, **k: 0)


def test_scadenza_controllata_all_accettazione_anche_senza_pulizia(amb, monkeypatch):
    """La scadenza vale da sola, non solo perché la pulizia cancella gli scaduti."""
    _senza_pulizia(monkeypatch)
    tok, iid = _invito_sql(amb, A, email=EMAIL[10])
    sql(amb, "UPDATE locale_invito SET creato_il = now() - interval '8 days', scade_il = now() - interval '1 minute' "
             "WHERE id = %s", (iid,))
    assert _post("/v1/locali/inviti/accetta", 10, {"token": tok}).status_code == 404
    assert sql(amb, "SELECT usato_il FROM locale_invito WHERE id = %s", (iid,)) == [(None,)]


def test_invito_scaduto_si_vede_come_scaduto_e_non_si_accetta(amb, monkeypatch):
    _senza_pulizia(monkeypatch)
    tok, iid = _invito_sql(amb, A, email=EMAIL[10], n="vis")
    sql(amb, "UPDATE locale_invito SET creato_il = now() - interval '8 days', scade_il = now() - interval '1 second' "
             "WHERE id = %s", (iid,))
    assert [i["scaduto"] for i in _get("/v1/locali/%d" % A, 1).get_json()["inviti"]] == [True]
    assert _post("/v1/locali/inviti/accetta", 10, {"token": tok}).status_code == 404
    assert membro(amb, A, 10) is None


@pytest.mark.parametrize("url,corpo", [("/v1/locali/%d/esci" % A, {}),
                                       ("/v1/locali/%d/chiudi" % A, {"conferma_nome": "Forno A"}),
                                       ("/v1/locali/inviti/accetta", {"token": PL.PREFISSO_INVITO + "c" * 43})])
def test_csrf_di_un_altra_sessione_rifiutato_sulle_rotte_nuove(amb, url, corpo):
    sql(amb, "INSERT INTO sessioni (token, user_id) VALUES ('sessione-altra-di-uno-yyyyyyyyyyyyyyyyy', 1)")
    prima = _impronta_dati(amb)
    for csrf in ("", PL.csrf_per(1, "sessione-altra-di-uno-yyyyyyyyyyyyyyyyy"), PL.csrf_per(2, SESS[2])):
        r = _post(url, 1, corpo, csrf=csrf)
        assert r.status_code == 403 and r.get_json()["codice"] == "csrf_non_valido", (url, csrf)
    assert _impronta_dati(amb) == prima


def test_account_cancellato_dopo_la_lettura_della_sessione_401_e_nessuna_scrittura(amb, monkeypatch):
    """SEC-23: la sessione era valida alla lettura, ma l'account non esiste più quando parte la
    transazione: blocca_account (prima istruzione) lo vede, nessun invito accettato."""
    tok, iid = _invito_sql(amb, A, email=EMAIL[10])
    vero = PL._sessione

    def sessione_poi_cancella():
        esito = vero()
        sql(amb, "DELETE FROM sessioni WHERE user_id = 10; DELETE FROM utenti WHERE id = 10")
        return esito
    monkeypatch.setattr(PL, "_sessione", sessione_poi_cancella)
    r = _post("/v1/locali/inviti/accetta", 10, {"token": tok})
    assert r.status_code == 401
    assert sql(amb, "SELECT count(*) FROM locale_membro WHERE user_id = 10")[0][0] == 0
    assert sql(amb, "SELECT usato_il FROM locale_invito WHERE id = %s", (iid,)) == [(None,)]


def test_senza_trigger_cancellazioni_concorrenti_dei_due_titolari(senza_trigger):
    """La difesa applicativa della cancellazione, da sola: i due titolari cancellano l'account
    insieme; il secondo trova di essere rimasto l'unico (409)."""
    amb = senza_trigger
    prepara(amb, secondo_titolare=True)
    esiti = _corsa(amb, BLOCCA_SESSIONI_10, ("canc10", lambda: _cancella_account(10)),
                   ("canc1", lambda: _cancella_account(1)))
    assert esiti == {"canc10": 200, "canc1": 409} and _titolari(amb) == 1


def test_invito_di_un_creatore_bloccato_non_vale_finche_resta_bloccato(amb):
    """Il ricontrollo è al momento dell'accettazione (non una revoca): account del creatore
    bloccato → 404; sbloccato → l'invito torna valido."""
    tok, iid = _invito_sql(amb, A, ruolo="operatore", email=EMAIL[7], creato_da=2)
    sql(amb, "UPDATE utenti SET attivo = FALSE WHERE id = 2")
    assert _post("/v1/locali/inviti/accetta", 7, {"token": tok}).status_code == 404
    sql(amb, "UPDATE utenti SET attivo = TRUE WHERE id = 2")
    assert _post("/v1/locali/inviti/accetta", 7, {"token": tok}).status_code == 200


def test_dopo_la_rimozione_gli_inviti_del_rimosso_spariscono_dalla_lista(amb):
    r = _post("/v1/locali/%d/inviti" % A, 2, {"email": "nuova@example.com", "ruolo": "operatore"})
    iid = r.get_json()["invito"]["id"]
    assert [i["id"] for i in _get("/v1/locali/%d" % A, 1).get_json()["inviti"]] == [iid]
    assert _post("/v1/locali/%d/membri/%d/rimuovi" % (A, membro(amb, A, 2)), 1).status_code == 200
    assert _get("/v1/locali/%d" % A, 1).get_json()["inviti"] == []


def test_cancellazione_senza_controllo_applicativo_la_ferma_il_trigger_con_409(amb2, monkeypatch):
    """Seconda difesa sulla cancellazione: senza il controllo applicativo il trigger rifiuta il
    COMMIT e la rotta risponde lo stesso 409 chiaro (non 500); nessun dato cancellato."""
    import cancellazione_account as CA
    monkeypatch.setattr(CA, "_blocca_locali_e_controlla", lambda *a: None)
    r = _cancella_account(1, "en")
    assert r.status_code == 409 and r.get_json()["codice"] == "ultimo_titolare"
    assert r.get_json()["errore"].startswith("You are the only owner")
    assert _esiste_utente(amb2, 1) and _titolari(amb2) == 1
