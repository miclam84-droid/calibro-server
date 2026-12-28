"""HACCP T1: migrazione sql/haccp_t1_locale.sql, il suo DRY-RUN e il suo ANNULLAMENTO (LOTTO-1,
LOTTO-8, LOTTO-12, LOTTO-13, LOTTO-15), su Postgres VERO usa e getta.

Versione: quella installata (PG16 su questa macchina); per PG18 rilanciare con
MATTER_TEST_PG_BIN=<cartella bin del 18> MATTER_TEST_PG_LIB=<sue librerie>.
Prove: solo additiva (niente di preesistente cambia, nascono solo gli oggetti attesi), idempotente,
STOP su impronta sbagliata / installazione parziale / struttura diversa / omonimi; DRY-RUN in sola
lettura che non scrive e dice che cosa farebbe; ANNULLAMENTO che torna allo schema di prima e si
ferma con righe presenti o dipendenze esterne; testi dei file (NON LANCIARE, niente CASCADE).
"""
import re

import pytest

from haccp_t1_ambiente import (SQL_ANNULLA, SQL_COMANDO, SQL_DRYRUN, TABELLE, catalogo, esegui_file,  # noqa: F401
                               nuovo_db, pg_haccp, psql, sql)

ATTESI = {"locale", "locale_invito", "locale_membro", "locale_limiti", "locale_id_seq", "locale_invito_id_seq",
          "locale_membro_id_seq", "locale_pkey", "locale_invito_pkey", "locale_invito_token_uq",
          "locale_invito_aperti_ix", "locale_membro_pkey", "locale_membro_attivo_uq", "locale_membro_utente_ix",
          "locale_limiti_pkey"}


@pytest.fixture
def db(pg_haccp):  # noqa: F811
    return nuovo_db(pg_haccp, "t1mig")


def _relazioni(voci):
    return {v.split()[1] for v in voci if v.startswith("rel ")}


def _dryrun(nuova):
    """Il file vero, eseguito da psql così com'è (BEGIN READ ONLY ... ROLLBACK)."""
    return {r[0]: (r[1] == "t", r[2]) for r in psql(nuova, SQL_DRYRUN)}


def _errore(nuova, percorso):
    psycopg2 = pytest.importorskip("psycopg2")
    with pytest.raises(psycopg2.Error) as e:
        esegui_file(nuova, percorso)
    return str(e.value)


# ═══════════════════ comando ═══════════════════

def test_comando_solo_additivo_e_oggetti_attesi(db):
    voci_prima, dati_prima = catalogo(db)
    _, avvisi = esegui_file(db, SQL_COMANDO)
    assert any("HACCP-T1 ok" in a for a in avvisi), avvisi
    voci_dopo, dati_dopo = catalogo(db)
    assert dati_dopo == dati_prima                                   # nessuna riga esistente toccata
    assert set(voci_prima) <= set(voci_dopo)                         # niente di preesistente sparisce o cambia
    nuove = _relazioni(voci_dopo) - _relazioni(voci_prima)
    assert nuove == ATTESI
    vecchie_dopo = [v for v in voci_dopo if not any(t in v for t in ("locale",))]
    assert sorted(vecchie_dopo) == sorted(v for v in voci_prima)     # le voci vecchie sono identiche
    # nessuna chiave esterna verso utenti (cancellazione_account) e nessuna riga
    assert sql(db, "SELECT count(*) FROM pg_constraint WHERE contype = 'f' AND confrelid = 'utenti'::regclass "
                   "AND conrelid::regclass::text LIKE 'locale%'")[0][0] == 0
    for t in TABELLE:
        assert sql(db, "SELECT count(*) FROM %s" % t)[0][0] == 0


def test_comando_idempotente_la_seconda_volta_non_cambia_niente(db):
    esegui_file(db, SQL_COMANDO)
    sql(db, "INSERT INTO locale (nome, tipo_attivita) VALUES ('Prova', 'bar')")
    prima = catalogo(db), sql(db, "SELECT * FROM locale")
    _, avvisi = esegui_file(db, SQL_COMANDO)
    assert any("GIÀ PRESENTE" in a for a in avvisi), avvisi
    assert (catalogo(db), sql(db, "SELECT * FROM locale")) == prima


def test_comando_stop_impronta_sbagliata(db):
    sql(db, "DELETE FROM nodes WHERE id = 'n7418'")
    prima = catalogo(db)
    assert "impronta inattesa" in _errore(db, SQL_COMANDO)
    assert catalogo(db)[0] == prima[0]


def test_comando_stop_installazione_parziale(db):
    sql(db, "CREATE TABLE locale (id BIGSERIAL PRIMARY KEY)")
    prima = catalogo(db)
    assert "installazione parziale" in _errore(db, SQL_COMANDO)
    assert catalogo(db) == prima


def test_comando_stop_struttura_diversa(db):
    esegui_file(db, SQL_COMANDO)
    sql(db, "ALTER TABLE locale_membro DROP CONSTRAINT locale_membro_account_ck")
    prima = catalogo(db)
    assert "struttura diversa" in _errore(db, SQL_COMANDO)
    assert catalogo(db) == prima


def test_comando_stop_omonimi(db):
    sql(db, "CREATE TABLE altra (x int); CREATE INDEX locale_membro_utente_ix ON altra (x)")
    prima = catalogo(db)
    assert "omonimi" in _errore(db, SQL_COMANDO)
    assert catalogo(db) == prima


def test_vincoli_delle_tabelle_nuove(db):
    psycopg2 = pytest.importorskip("psycopg2")
    esegui_file(db, SQL_COMANDO)
    sql(db, "INSERT INTO locale (nome, tipo_attivita) VALUES ('A', 'bar')")
    cattivi = [
        "INSERT INTO locale (nome, tipo_attivita) VALUES ('  ', 'bar')",
        "INSERT INTO locale (nome, tipo_attivita) VALUES ('B', 'discoteca')",
        "INSERT INTO locale_membro (locale_id, user_id, ruolo) VALUES (1, 1, 'capo')",
        "INSERT INTO locale_membro (locale_id, user_id, ruolo, stato) VALUES (1, NULL, 'operatore', 'attivo')",
        "INSERT INTO locale_membro (locale_id, user_id, ruolo, stato) VALUES (1, 1, 'operatore', 'uscito')",
        "INSERT INTO locale_invito (locale_id, token_sha256, ruolo, scade_il) VALUES (1, repeat('a', 64), 'operatore', now() + interval '1 day')",
        "INSERT INTO locale_invito (locale_id, token_sha256, ruolo, email_hmac, email_mascherata, scade_il) VALUES "
        "(1, 'abc', 'operatore', repeat('b', 64), 'x***@y***.it', now() + interval '1 day')",
        "INSERT INTO locale_invito (locale_id, token_sha256, ruolo, email_hmac, email_mascherata, scade_il) VALUES "
        "(1, repeat('c', 64), 'operatore', repeat('b', 64), 'x***@y***.it', now() + interval '60 days')",
        "INSERT INTO locale_limiti (chiave, finestra, conteggio) VALUES ('Crea:1', now(), 1)",
        "DELETE FROM locale WHERE id = 1",          # con un membro: RESTRICT
    ]
    sql(db, "INSERT INTO locale_membro (locale_id, user_id, ruolo) VALUES (1, 1, 'titolare_osa')")
    for s in cattivi:
        with pytest.raises(psycopg2.Error):
            sql(db, s)
    with pytest.raises(psycopg2.Error):            # due righe attive per la stessa persona nello stesso locale
        sql(db, "INSERT INTO locale_membro (locale_id, user_id, ruolo) VALUES (1, 1, 'operatore')")


# ═══════════════════ DRY-RUN ═══════════════════

def test_dryrun_su_db_vuoto_dice_crea_e_non_scrive(db):
    prima = catalogo(db)
    esito = _dryrun(db)
    assert esito["esito"] == (True, "crea (le 4 tabelle mancano, nessun omonimo)"), esito
    assert esito["impronta"][0] is True
    assert "sola lettura on" in esito["database"][1]
    assert catalogo(db) == prima


def test_dryrun_dopo_il_comando_dice_nessuna_modifica(db):
    esegui_file(db, SQL_COMANDO)
    prima = catalogo(db)
    esito = _dryrun(db)
    assert esito["esito"][0] is True and esito["esito"][1].startswith("nessuna modifica"), esito
    assert catalogo(db) == prima


@pytest.mark.parametrize("guasto,controllo", [
    ("CREATE TABLE locale (id BIGSERIAL PRIMARY KEY)", "tabelle_presenti"),
    ("CREATE TABLE altra (x int); CREATE INDEX locale_invito_aperti_ix ON altra (x)", "omonimi"),
    ("DELETE FROM nodes WHERE id = 'n1'", "impronta"),
])
def test_dryrun_vede_gli_stop_del_comando(db, guasto, controllo):
    sql(db, guasto)
    prima = catalogo(db)
    esito = _dryrun(db)
    assert esito[controllo][0] is False and esito["esito"][0] is False, esito
    assert catalogo(db) == prima


def test_dryrun_vede_struttura_diversa(db):
    esegui_file(db, SQL_COMANDO)
    sql(db, "ALTER TABLE locale ALTER COLUMN indirizzo TYPE varchar(400)")
    esito = _dryrun(db)
    assert esito["struttura"][0] is False and esito["esito"][0] is False


def test_dryrun_transazione_di_sola_lettura_rifiuta_scritture(db):
    """La stessa testata del DRY-RUN rifiuta davvero una scrittura (il meccanismo funziona)."""
    psycopg2 = pytest.importorskip("psycopg2")
    c = db()
    c.autocommit = True
    cur = c.cursor()
    cur.execute("BEGIN TRANSACTION READ ONLY")
    with pytest.raises(psycopg2.Error):
        cur.execute("CREATE TABLE locale (id int)")
    cur.execute("ROLLBACK")
    c.close()


def _codice_senza_commenti(percorso):
    testo = open(percorso, encoding="utf-8").read()
    return "\n".join(r.split("--")[0] for r in testo.splitlines())


def test_dryrun_testo_solo_select():
    codice = _codice_senza_commenti(SQL_DRYRUN)
    assert re.search(r"^\s*BEGIN TRANSACTION READ ONLY;", codice, re.M)
    assert re.search(r"^\s*ROLLBACK;\s*$", codice, re.M)
    vietate = re.findall(r"\b(CREATE|ALTER|DROP|INSERT|UPDATE|DELETE|TRUNCATE|GRANT|COMMIT|DO|LOCK)\b", codice, re.I)
    assert vietate == []


# ═══════════════════ ANNULLAMENTO ═══════════════════

def test_annullamento_torna_allo_schema_di_prima(db):
    prima = catalogo(db)
    esegui_file(db, SQL_COMANDO)
    _, avvisi = esegui_file(db, SQL_ANNULLA)
    assert any("ANNULLA ok" in a for a in avvisi), avvisi
    assert catalogo(db) == prima


def test_annullamento_stop_con_righe(db):
    esegui_file(db, SQL_COMANDO)
    sql(db, "INSERT INTO locale (nome, tipo_attivita) VALUES ('Vero', 'bar')")
    prima = catalogo(db)
    assert "righe nelle tabelle" in _errore(db, SQL_ANNULLA)
    assert catalogo(db) == prima


def test_annullamento_stop_con_dipendenze_esterne(db):
    esegui_file(db, SQL_COMANDO)
    sql(db, "CREATE TABLE registro_futuro (id int, locale_id bigint REFERENCES locale(id))")
    assert "dipendono" in _errore(db, SQL_ANNULLA)
    sql(db, "DROP TABLE registro_futuro; CREATE VIEW vista_locali AS SELECT id FROM locale")
    assert "dipendono" in _errore(db, SQL_ANNULLA)
    assert {t for t in TABELLE} <= _relazioni(catalogo(db)[0])


def test_annullamento_stop_se_assente_parziale_o_diverso(db):
    assert "installazione assente o parziale" in _errore(db, SQL_ANNULLA)
    esegui_file(db, SQL_COMANDO)
    sql(db, "ALTER TABLE locale_limiti ADD COLUMN extra int")
    assert "struttura diversa" in _errore(db, SQL_ANNULLA)
    sql(db, "ALTER TABLE locale_limiti DROP COLUMN extra; ALTER TABLE locale_limiti RENAME TO locale_limiti_x")
    assert "installazione assente o parziale" in _errore(db, SQL_ANNULLA)


def test_testi_dei_file():
    for p in (SQL_COMANDO, SQL_ANNULLA, SQL_DRYRUN):
        prima_riga = open(p, encoding="utf-8").readline()
        assert prima_riga.startswith("-- NON LANCIARE"), p
    ann = _codice_senza_commenti(SQL_ANNULLA)
    assert not re.search(r"\bCASCADE\b", ann, re.I)
    drop = re.findall(r"DROP\s+TABLE[^;]*;", ann, re.I)
    assert len(drop) == 4 and all("RESTRICT" in d and "IF EXISTS" not in d.upper() for d in drop)
    drop_f = re.findall(r"DROP\s+FUNCTION[^;]*;", ann, re.I)
    assert drop_f == ["DROP FUNCTION locale_almeno_un_titolare() RESTRICT;"]
    # parole ammesse in lista chiusa: FK RESTRICT, il lucchetto del trigger (scrittura senza effetti
    # sulla riga del locale, verifica interna #873 P3-b: SOLO questa istruzione, esatta) e gli eventi
    # del trigger di vincolo
    com = _codice_senza_commenti(SQL_COMANDO)
    assert com.count("UPDATE locale SET id = id WHERE id = OLD.locale_id AND chiuso_il IS NULL;") == 1
    com = (com.replace("ON DELETE RESTRICT", "")
           .replace("UPDATE locale SET id = id WHERE id = OLD.locale_id AND chiuso_il IS NULL;", "")
           .replace("AFTER UPDATE OR DELETE ON locale_membro", ""))
    assert not re.search(r"\b(DROP|TRUNCATE|DELETE|UPDATE|INSERT)\b", com, re.I)
    assert not re.search(r"ALTER\s+TABLE", com, re.I)
    # stessa impronta strutturale attesa nei tre file
    impronte = {re.search(r"'([0-9a-f]{32})'", open(p, encoding="utf-8").read()).group(1)
                for p in (SQL_COMANDO, SQL_ANNULLA, SQL_DRYRUN)}
    assert len(impronte) == 1


def test_nessun_ddl_nel_codice_delle_rotte():
    """Le rotte non creano tabelle: lo schema nasce solo dal file di migrazione autorizzato."""
    import pathlib
    testo = (pathlib.Path(__file__).resolve().parent.parent / "routes" / "persone_locale.py").read_text()
    codice = "\n".join(r for r in testo.splitlines() if not r.lstrip().startswith("#"))
    assert not re.search(r"\b(CREATE|ALTER|DROP|TRUNCATE)\s+(TABLE|INDEX|UNIQUE)", codice, re.I)


# ═══════════════════ revisione interna #873: impronta estesa, trigger di vincolo ═══════════════════

GUASTI_INVISIBILI_PRIMA = [
    # trigger estraneo (il caso provato dal revisore)
    ("CREATE FUNCTION estranea() RETURNS trigger LANGUAGE plpgsql AS $f$ BEGIN RETURN NEW; END $f$; "
     "CREATE TRIGGER estraneo_tg BEFORE INSERT ON locale FOR EACH ROW EXECUTE FUNCTION estranea()"),
    "ALTER TABLE locale_membro ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE locale_invito FORCE ROW LEVEL SECURITY",
    "CREATE POLICY tutti ON locale USING (true)",
    "ALTER TABLE locale_membro DISABLE TRIGGER locale_membro_titolare_tg",
    "CREATE RULE niente AS ON DELETE TO locale_limiti DO INSTEAD NOTHING",
    ("CREATE OR REPLACE FUNCTION locale_almeno_un_titolare() RETURNS trigger LANGUAGE plpgsql "
     "SET search_path = public, pg_catalog AS $f$ BEGIN RETURN NULL; END $f$"),
]


@pytest.mark.parametrize("guasto", GUASTI_INVISIBILI_PRIMA,
                         ids=["trigger_estraneo", "rls", "rls_forzata", "policy", "trigger_disabilitato", "regola",
                              "funzione_cambiata"])
def test_impronta_vede_trigger_rls_policy_regole_e_funzione(db, guasto):
    """LOTTO-15 esteso: prima l'impronta guardava solo colonne, vincoli e indici, e con un trigger
    estraneo o la RLS accesa il comando diceva «GIÀ PRESENTE» e il DRY-RUN «nessuna modifica»."""
    esegui_file(db, SQL_COMANDO)
    sql(db, guasto)
    prima = catalogo(db)
    assert "struttura diversa" in _errore(db, SQL_COMANDO)
    assert catalogo(db) == prima
    esito = _dryrun(db)
    assert esito["struttura"][0] is False and esito["esito"][0] is False, esito
    assert "struttura diversa" in _errore(db, SQL_ANNULLA)


def test_comando_crea_il_trigger_di_vincolo_rinviato(db):
    esegui_file(db, SQL_COMANDO)
    r = sql(db, "SELECT tgname, tgdeferrable, tginitdeferred, tgenabled FROM pg_trigger "
                "WHERE tgrelid = 'locale_membro'::regclass AND NOT tgisinternal")
    assert r == [("locale_membro_titolare_tg", True, True, "O")]
    assert sql(db, "SELECT prosecdef, proconfig FROM pg_proc WHERE proname = 'locale_almeno_un_titolare'") == \
        [(False, ["search_path=public, pg_catalog"])]


def test_comando_stop_funzione_omonima(db):
    sql(db, "CREATE FUNCTION locale_almeno_un_titolare() RETURNS int LANGUAGE sql AS 'SELECT 1'")
    prima = catalogo(db)
    assert "omonimi" in _errore(db, SQL_COMANDO)
    assert catalogo(db) == prima
    assert _dryrun(db)["omonimi"][0] is False


def test_vincolo_almeno_un_titolare_e_chiusura(db):
    psycopg2 = pytest.importorskip("psycopg2")
    esegui_file(db, SQL_COMANDO)
    sql(db, "INSERT INTO locale (nome, tipo_attivita) VALUES ('A', 'bar')")
    sql(db, "INSERT INTO locale_membro (locale_id, user_id, ruolo) VALUES (1, 1, 'titolare_osa'), (1, 2, 'operatore')")
    with pytest.raises(psycopg2.Error):
        sql(db, "UPDATE locale_membro SET stato = 'uscito', al = now() WHERE user_id = 1")
    with pytest.raises(psycopg2.Error):
        sql(db, "UPDATE locale_membro SET ruolo = 'operatore' WHERE user_id = 1")
    sql(db, "UPDATE locale_membro SET stato = 'uscito', al = now() WHERE user_id = 2")      # non titolare: libero
    # locale chiuso: le appartenenze si chiudono tutte
    sql(db, "UPDATE locale SET chiuso_il = now(), chiuso_da = 1 WHERE id = 1; "
            "UPDATE locale_membro SET stato = 'locale_chiuso', al = now() WHERE locale_id = 1 AND stato = 'attivo'")
    assert sql(db, "SELECT count(*) FROM locale_membro WHERE stato = 'attivo'")[0][0] == 0
    with pytest.raises(psycopg2.Error):                                            # chiuso_da senza chiuso_il
        sql(db, "INSERT INTO locale (nome, tipo_attivita, chiuso_da) VALUES ('B', 'bar', 1)")


def test_annullamento_toglie_anche_la_funzione_e_si_ferma_se_un_altro_la_usa(db):
    prima = catalogo(db)
    esegui_file(db, SQL_COMANDO)
    sql(db, "CREATE TABLE altra (x int); CREATE CONSTRAINT TRIGGER usa_funzione AFTER DELETE ON altra "
            "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION locale_almeno_un_titolare()")
    assert "dipendono" in _errore(db, SQL_ANNULLA)
    sql(db, "DROP TABLE altra")
    _, avvisi = esegui_file(db, SQL_ANNULLA)
    assert any("ANNULLA ok" in a for a in avvisi), avvisi
    assert catalogo(db) == prima
    assert sql(db, "SELECT count(*) FROM pg_proc WHERE proname = 'locale_almeno_un_titolare'")[0][0] == 0
