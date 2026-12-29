"""HACCP T2: migrazione sql/haccp_t2_registri.sql, il suo DRY-RUN e il suo ANNULLAMENTO (LOTTO-1,
LOTTO-8, LOTTO-12, LOTTO-13, LOTTO-15), più le regole che il DATABASE garantisce da solo: registro
solo in aggiunta anche in SQL diretto (A6), non conformità aperta da ogni fuori limite (A5), esito
uguale alla regola Python (TEST-9), membro e soglia controllati all'inserimento.

Versione: quella installata (PG16 qui e in CI); per PG18 rilanciare con
MATTER_TEST_PG_BIN=<bin del 18> MATTER_TEST_PG_LIB=<sue librerie>.
"""
import itertools
import re
from decimal import Decimal

import pytest

import haccp_libreria as LIB
import routes.registri_haccp as RH
from haccp_t2_ambiente import (FUNZIONI, SOLO_AGGIUNTA, SQL_ANNULLA, SQL_COMANDO, SQL_DRYRUN, TABELLE,  # noqa: F401
                               catalogo, db_t1, db_t2, esegui_file, nuovo_db, pg_haccp, psql, sql)

ATTESI = set(TABELLE) | {
    "haccp_punto_id_seq", "haccp_registrazione_id_seq", "haccp_nc_id_seq", "haccp_nc_chiusura_id_seq",
    "haccp_controfirma_id_seq", "haccp_punto_pkey", "haccp_punto_id_locale_uq", "haccp_punto_locale_ix",
    "haccp_registrazione_pkey", "haccp_registrazione_id_locale_uq", "haccp_registrazione_id_locale_punto_uq",
    "haccp_registrazione_chiave_uq", "haccp_registrazione_corregge_uq", "haccp_registrazione_giorno_ix",
    "haccp_nc_pkey", "haccp_nc_id_locale_uq", "haccp_nc_registrazione_uq", "haccp_nc_locale_ix",
    "haccp_nc_chiusura_pkey", "haccp_nc_chiusura_nc_uq", "haccp_controfirma_pkey", "haccp_controfirma_uq",
    "haccp_nc_verifica_id_seq", "haccp_nc_verifica_pkey", "haccp_nc_verifica_nc_uq"}


def _relazioni(voci):
    return {v.split()[1] for v in voci if v.startswith("rel ")}


def _dryrun(nuova):
    """Il file vero, eseguito da psql così com'è (una sola SELECT)."""
    return {r[0]: (r[1] == "t", r[2]) for r in psql(nuova, SQL_DRYRUN)}


def _errore(nuova, percorso):
    psycopg2 = pytest.importorskip("psycopg2")
    with pytest.raises(psycopg2.Error) as e:
        esegui_file(nuova, percorso)
    return str(e.value)


@pytest.fixture
def t1(pg_haccp):  # noqa: F811
    return db_t1(pg_haccp, "t2mig")


@pytest.fixture
def t2(pg_haccp):  # noqa: F811
    return db_t2(pg_haccp, "t2mig")


# ═══════════════════ comando ═══════════════════

def test_comando_solo_additivo_e_oggetti_attesi(t1, pg_haccp):  # noqa: F811
    print("PostgreSQL", pg_haccp["versione"])
    sql(t1, "INSERT INTO locale (nome, tipo_attivita) VALUES ('Prova', 'bar')")
    t1_prima = sql(t1, "SELECT md5(string_agg(x::text, ',' ORDER BY x.id)) FROM locale x")
    voci_prima, dati_prima = catalogo(t1)
    _, avvisi = esegui_file(t1, SQL_COMANDO)
    assert any("HACCP-T2 ok" in a for a in avvisi), avvisi
    voci_dopo, dati_dopo = catalogo(t1)
    assert dati_dopo == dati_prima                                     # nodes, utenti, sessioni intatte
    assert sql(t1, "SELECT md5(string_agg(x::text, ',' ORDER BY x.id)) FROM locale x") == t1_prima
    assert set(voci_prima) <= set(voci_dopo)                           # niente di preesistente cambia
    assert _relazioni(voci_dopo) - _relazioni(voci_prima) == ATTESI
    nuove_funzioni = {v.split()[1] for v in voci_dopo if v.startswith("fun ")} - \
        {v.split()[1] for v in voci_prima if v.startswith("fun ")}
    assert nuove_funzioni == set(FUNZIONI)
    # nessuna chiave esterna verso utenti (M8: il registro resta al locale), nessuna riga
    assert sql(t1, "SELECT count(*) FROM pg_constraint WHERE contype = 'f' AND confrelid = 'utenti'::regclass "
                   "AND conrelid::regclass::text LIKE 'haccp%'")[0][0] == 0
    for t in TABELLE:
        assert sql(t1, "SELECT count(*) FROM %s" % t)[0][0] == 0
    # tutte le chiavi esterne verso locale e locale_membro sono RESTRICT (conservazione legata al locale)
    regole = sql(t1, "SELECT confdeltype FROM pg_constraint WHERE contype = 'f' AND conrelid::regclass::text LIKE 'haccp%'")
    assert regole and all(r[0] == "r" for r in regole)


def test_comando_idempotente_la_seconda_volta_non_cambia_niente(t2):
    sql(t2, "INSERT INTO locale (nome, tipo_attivita) VALUES ('Prova', 'bar')")
    sql(t2, "INSERT INTO locale_membro (locale_id, user_id, ruolo) VALUES (1, 1, 'titolare_osa')")
    sql(t2, "INSERT INTO haccp_punto (locale_id, tipo, nome, frequenza, soglia_origine, creato_da) "
            "VALUES (1, 'sanificazione', 'Piani', 'ogni_giorno', 'non_applicabile', 1)")
    prima = catalogo(t2), sql(t2, "SELECT * FROM haccp_punto")
    _, avvisi = esegui_file(t2, SQL_COMANDO)
    assert any("GIÀ PRESENTE" in a for a in avvisi), avvisi
    assert (catalogo(t2), sql(t2, "SELECT * FROM haccp_punto")) == prima


def test_comando_stop_impronta_sbagliata(t1):
    sql(t1, "DELETE FROM nodes WHERE id = 'n7418'")
    prima = catalogo(t1)
    assert "impronta inattesa" in _errore(t1, SQL_COMANDO)
    assert catalogo(t1) == prima


def test_comando_stop_senza_t1(pg_haccp):  # noqa: F811
    nuova = nuovo_db(pg_haccp, "t2mig")
    prima = catalogo(nuova)
    assert "mancano le tabelle della T1" in _errore(nuova, SQL_COMANDO)
    assert catalogo(nuova) == prima


def test_comando_stop_t1_con_struttura_diversa(t1):
    sql(t1, "ALTER TABLE locale ADD COLUMN extra TEXT")
    prima = catalogo(t1)
    assert "struttura della T1 diversa" in _errore(t1, SQL_COMANDO)
    assert catalogo(t1) == prima


def test_comando_stop_installazione_parziale(t2):
    sql(t2, "DROP TABLE haccp_controfirma")
    prima = catalogo(t2)
    assert "installazione parziale" in _errore(t2, SQL_COMANDO)
    assert catalogo(t2) == prima


@pytest.mark.parametrize("omonimo", ["CREATE SEQUENCE haccp_nc_id_seq", "CREATE TABLE x (a int); "
                                     "CREATE INDEX haccp_punto_locale_ix ON x (a)",
                                     "CREATE FUNCTION haccp_esito() RETURNS int LANGUAGE sql AS 'SELECT 1'",
                                     "CREATE TYPE haccp_nc AS ENUM ('a')"])
def test_comando_stop_omonimi(t1, omonimo):
    sql(t1, omonimo)
    prima = catalogo(t1)
    assert "omonimi" in _errore(t1, SQL_COMANDO)
    assert catalogo(t1) == prima


@pytest.mark.parametrize("guasto", [
    "ALTER TABLE haccp_registrazione ALTER COLUMN nota TYPE varchar(600)",
    "ALTER TABLE haccp_registrazione DISABLE TRIGGER haccp_registrazione_solo_aggiunta_tg",
    "DROP TRIGGER haccp_nc_no_truncate_tg ON haccp_nc",
    "ALTER TABLE haccp_punto DROP CONSTRAINT haccp_punto_soglia_ck",
    "CREATE OR REPLACE FUNCTION haccp_solo_aggiunta() RETURNS trigger LANGUAGE plpgsql AS 'BEGIN RETURN NEW; END'",
    "ALTER TABLE haccp_registrazione ENABLE ROW LEVEL SECURITY",
])
def test_comando_stop_struttura_diversa(t2, guasto):
    sql(t2, guasto)
    prima = catalogo(t2)
    assert "struttura diversa" in _errore(t2, SQL_COMANDO)
    assert catalogo(t2) == prima


# ═══════════════════ DRY-RUN ═══════════════════

def test_dryrun_una_sola_select_in_sola_lettura(t1):
    testo = open(SQL_DRYRUN, encoding="utf-8").read()
    codice = "\n".join(r for r in testo.splitlines() if not r.lstrip().startswith("--"))
    assert codice.count(";") == 1 and codice.strip().endswith(";")                  # una sola istruzione
    assert re.match(r"\s*WITH\b", codice)
    assert not re.search(r"\b(INSERT|UPDATE|DELETE|CREATE|DROP|ALTER|TRUNCATE|GRANT|DO|SET|BEGIN|COMMIT)\b",
                         codice.replace("SET search_path", ""), re.I)
    # eseguita dentro una transazione READ ONLY: Postgres rifiuterebbe ogni scrittura
    psycopg2 = pytest.importorskip("psycopg2")
    prima = catalogo(t1)
    c = t1()
    c.set_session(readonly=True)
    cur = c.cursor()
    cur.execute(testo)
    righe = {r[0]: (r[1], r[2]) for r in cur.fetchall()}
    c.rollback()
    c.close()
    assert righe["esito"] == (True, "crea (le 6 tabelle mancano, nessun omonimo)")
    assert catalogo(t1) == prima
    assert psycopg2 is not None


def test_dryrun_dice_cosa_farebbe(t1):
    r = _dryrun(t1)
    assert r["esito"][0] is True and r["esito"][1].startswith("crea")
    assert all(ok for ok, _ in r.values()), r
    esegui_file(t1, SQL_COMANDO)
    r = _dryrun(t1)
    assert r["esito"] == (True, "nessuna modifica (già presenti con la struttura attesa)")


def test_dryrun_vede_gli_stop(t2):
    sql(t2, "ALTER TABLE haccp_nc DISABLE TRIGGER haccp_nc_solo_aggiunta_tg")
    r = _dryrun(t2)
    assert r["struttura"][0] is False and r["esito"][0] is False
    sql(t2, "ALTER TABLE haccp_nc ENABLE TRIGGER haccp_nc_solo_aggiunta_tg")
    sql(t2, "DELETE FROM nodes WHERE id = 'n1'")
    r = _dryrun(t2)
    assert r["impronta"][0] is False and r["esito"][0] is False


def test_dryrun_vede_omonimi_e_t1_mancante(pg_haccp):  # noqa: F811
    nuova = nuovo_db(pg_haccp, "t2mig")
    r = _dryrun(nuova)
    assert r["t1_presente"][0] is False and r["esito"][0] is False
    esegui_file(nuova, __import__("haccp_t2_ambiente").SQL_T1)
    sql(nuova, "CREATE SEQUENCE haccp_punto_id_seq")
    r = _dryrun(nuova)
    assert r["omonimi"][0] is False and "haccp_punto_id_seq" in r["omonimi"][1]


# ═══════════════════ ANNULLAMENTO ═══════════════════

def test_annulla_torna_allo_schema_di_prima(t1):
    prima = catalogo(t1)
    esegui_file(t1, SQL_COMANDO)
    _, avvisi = esegui_file(t1, SQL_ANNULLA)
    assert any("ANNULLA ok" in a for a in avvisi)
    assert catalogo(t1) == prima
    esegui_file(t1, SQL_COMANDO)                                       # e si può rifare
    assert _dryrun(t1)["esito"][1].startswith("nessuna modifica")


def test_annulla_si_ferma_con_righe_presenti(t2):
    sql(t2, "INSERT INTO locale (nome, tipo_attivita) VALUES ('Prova', 'bar')")
    sql(t2, "INSERT INTO locale_membro (locale_id, user_id, ruolo) VALUES (1, 1, 'titolare_osa')")
    sql(t2, "INSERT INTO haccp_punto (locale_id, tipo, nome, frequenza, soglia_origine, creato_da) "
            "VALUES (1, 'sanificazione', 'Piani', 'ogni_giorno', 'non_applicabile', 1)")
    prima = catalogo(t2)
    assert "righe nelle tabelle" in _errore(t2, SQL_ANNULLA)
    assert catalogo(t2) == prima


@pytest.mark.parametrize("dipendenza", [
    "CREATE TABLE y (p BIGINT REFERENCES haccp_punto(id))",
    "CREATE VIEW v AS SELECT id FROM haccp_nc",
    "CREATE TABLE z (a text, b numeric, CHECK (haccp_esito(a, b, NULL, NULL, NULL, NULL, NULL) <> 'x'))",
])
def test_annulla_si_ferma_con_dipendenze_esterne(t2, dipendenza):
    sql(t2, dipendenza)
    prima = catalogo(t2)
    assert "dipendono" in _errore(t2, SQL_ANNULLA)
    assert catalogo(t2) == prima


def test_annulla_si_ferma_senza_installazione_o_con_struttura_diversa(t1):
    assert "installazione assente o parziale" in _errore(t1, SQL_ANNULLA)
    esegui_file(t1, SQL_COMANDO)
    sql(t1, "ALTER TABLE haccp_punto ADD COLUMN extra int")
    assert "struttura diversa" in _errore(t1, SQL_ANNULLA)


def test_t1_annulla_si_ferma_se_c_e_la_t2(t2):
    """Dopo la T2 l'annullamento della T1 non può più togliere locale e locale_membro (dipendenze)."""
    from haccp_t1_ambiente import SQL_ANNULLA as ANNULLA_T1
    prima = catalogo(t2)
    assert "dipendono" in _errore(t2, ANNULLA_T1)
    assert catalogo(t2) == prima


def test_testi_dei_file():
    for p in (SQL_COMANDO, SQL_DRYRUN, SQL_ANNULLA):
        testo = open(p, encoding="utf-8").read()
        assert testo.startswith("-- NON LANCIARE")
        assert "migrate_postgres" not in testo.replace("Mai da migrate_postgres.py", "")
        codice = "\n".join(r for r in testo.splitlines() if not r.lstrip().startswith("--"))
        assert not re.search(r"\bCASCADE\b", codice)
    annulla = open(SQL_ANNULLA, encoding="utf-8").read()
    codice_annulla = "\n".join(r for r in annulla.splitlines() if not r.lstrip().startswith("--"))
    assert "IF EXISTS" not in codice_annulla and codice_annulla.count("RESTRICT;") == 11
    comando = open(SQL_COMANDO, encoding="utf-8").read()
    codice = "\n".join(r for r in comando.splitlines() if not r.lstrip().startswith("--"))
    assert codice.count("DO $$") == 1
    for t in ("nodes", "locale"):
        assert not re.search(r"\b(UPDATE|DELETE FROM|ALTER TABLE|DROP TABLE)\s+%s\b" % t, codice)
    # le impronte attese coincidono nei tre file
    imp = set(re.findall(r"'([0-9a-f]{32})'", comando)) - {"ef540076ab0c53fbd138992d2232d5fd"}
    assert len(imp) == 1
    assert imp <= set(re.findall(r"([0-9a-f]{32})", open(SQL_DRYRUN).read()))
    assert imp <= set(re.findall(r"([0-9a-f]{32})", annulla))


# ═══════════════════ regole garantite dal database ═══════════════════

def _dati_minimi(nuova):
    sql(nuova, "INSERT INTO locale (nome, tipo_attivita) VALUES ('A', 'bar'), ('B', 'bar')")
    for lid, uid, ruolo in [(1, 1, "titolare_osa"), (1, 2, "operatore"), (1, 3, "consulente_lettura"),
                            (2, 4, "titolare_osa"), (1, 5, "verificatore")]:
        sql(nuova, "INSERT INTO locale_membro (locale_id, user_id, ruolo) VALUES (%s, %s, %s)", (lid, uid, ruolo))
    s03 = LIB.soglia_da_voce("frigo", "CF-03", tipo_attivita="bar")
    sql(nuova, "INSERT INTO haccp_punto (locale_id, tipo, nome, frequenza, soglia_origine, soglia_max, libreria_voce, "
               "fonte_testo, misura, contesto_testo, soglia_da, soglia_il, creato_da) VALUES (1, 'frigo', 'Frigo', "
               "'ogni_giorno', 'libreria', 4.0, 'CF-03', %s, 'prodotto', %s, 1, now(), 1)", (s03["fonte"], s03["contesto"]))
    return s03["fonte"]


_N = itertools.count(1)


def _ins(nuova, valore, membro=2, esito=None, locale=1, punto=1, **extra):
    s03 = LIB.soglia_da_voce("frigo", "CF-03", tipo_attivita="bar")
    es = esito or RH.esito("temperatura", Decimal(str(valore)), None, None, None, Decimal("4.0"), None)
    campi = {"locale_id": locale, "punto_id": punto, "membro_id": membro, "tipo": "temperatura", "valore": valore,
             "soglia_origine": "libreria", "soglia_max": 4.0, "libreria_voce": "CF-03", "fonte_testo": s03["fonte"],
             "misura": "prodotto", "contesto_testo": s03["contesto"],
             "esito": es, "chiave": "chiave-sql-diretto-%06d" % next(_N)}
    campi.update(extra)
    cols = ", ".join(campi)
    sql(nuova, "INSERT INTO haccp_registrazione (%s) VALUES (%s)" % (cols, ", ".join(["%s"] * len(campi))),
        tuple(campi.values()))


def test_solo_aggiunta_anche_in_sql_diretto(t2):
    psycopg2 = pytest.importorskip("psycopg2")
    _dati_minimi(t2)
    _ins(t2, 9.0)                                            # fuori limite → nc
    sql(t2, "INSERT INTO haccp_nc_chiusura (locale_id, nc_id, membro_id, azione_correttiva, decisione_prodotto, "
            "quantita) VALUES (1, 1, 2, 'spostato in altro frigo', 'bloccato', '2 kg')")
    sql(t2, "INSERT INTO haccp_controfirma (locale_id, giorno, membro_id, impronta, n_registrazioni, n_nc) "
            "VALUES (1, current_date, 5, %s, 1, 1)", ("c" * 64,))
    sql(t2, "INSERT INTO haccp_nc_verifica (locale_id, nc_id, membro_id) VALUES (1, 1, 5)")
    prima = {t: sql(t2, "SELECT md5(string_agg(x::text, ',' ORDER BY x.id)) FROM %s x" % t) for t in SOLO_AGGIUNTA}
    for t in SOLO_AGGIUNTA:
        for istr in ("UPDATE %s SET id = id" % t, "DELETE FROM %s" % t, "TRUNCATE %s CASCADE" % t):
            with pytest.raises(psycopg2.Error) as e:
                sql(t2, istr)
            assert "solo in aggiunta" in str(e.value), (t, istr)
    with pytest.raises(psycopg2.Error):
        sql(t2, "UPDATE haccp_registrazione SET valore = 3.0, esito = 'entro_limite'")
    assert {t: sql(t2, "SELECT md5(string_agg(x::text, ',' ORDER BY x.id)) FROM %s x" % t) for t in SOLO_AGGIUNTA} == prima
    # il locale e il membro che hanno registrato non si cancellano (M8)
    with pytest.raises(psycopg2.Error):
        sql(t2, "DELETE FROM locale_membro WHERE id = 2")
    with pytest.raises(psycopg2.Error):
        sql(t2, "DELETE FROM locale WHERE id = 1")


def test_fuori_limite_apre_la_nc_nel_database(t2):
    _dati_minimi(t2)
    _ins(t2, 4.0)
    _ins(t2, 4.1)
    assert sql(t2, "SELECT r.valore, n.id IS NOT NULL FROM haccp_registrazione r LEFT JOIN haccp_nc n "
                   "ON n.registrazione_id = r.id ORDER BY r.id") == [(Decimal("4.0"), False), (Decimal("4.1"), True)]


@pytest.mark.parametrize("caso,errore", [
    ({"membro": 3}, "ruolo che registra"),                       # consulente
    ({"membro": 4}, "ruolo che registra"),                       # membro di un altro locale
    ({"membro": 5}, "ruolo che registra"),                       # verificatore
    ({"soglia_max": 5.0, "esito": "entro_limite"}, "soglia della registrazione"),
    ({"esito": "entro_limite", "valore": 9.0}, "esito_calcolato"),
    ({"locale": 2, "membro": 4}, "punto"),                       # punto di A con locale B (chiave composta)
    ({"tipo": "sanificazione", "valore": None, "eseguito": True, "esito": "entro_limite"}, "non ammesso"),
])
def test_il_database_rifiuta_inserimenti_incoerenti(t2, caso, errore):
    psycopg2 = pytest.importorskip("psycopg2")
    _dati_minimi(t2)
    caso = dict(caso)
    membro, locale = caso.pop("membro", 2), caso.pop("locale", 1)
    valore = caso.pop("valore", 3.0)
    with pytest.raises(psycopg2.Error) as e:
        _ins(t2, valore, membro=membro, locale=locale, **caso)
    assert errore in str(e.value), str(e.value)
    assert sql(t2, "SELECT count(*) FROM haccp_registrazione")[0][0] == 0


def test_chiusura_e_controfirma_controllate_nel_database(t2):
    psycopg2 = pytest.importorskip("psycopg2")
    _dati_minimi(t2)
    _ins(t2, 9.0)
    with pytest.raises(psycopg2.Error):                          # consulente non chiude
        sql(t2, "INSERT INTO haccp_nc_chiusura (locale_id, nc_id, membro_id, azione_correttiva, decisione_prodotto) "
                "VALUES (1, 1, 3, 'prova', 'nessun_prodotto')")
    with pytest.raises(psycopg2.Error):                          # smaltito senza quantità
        sql(t2, "INSERT INTO haccp_nc_chiusura (locale_id, nc_id, membro_id, azione_correttiva, decisione_prodotto) "
                "VALUES (1, 1, 2, 'prova', 'smaltito')")
    with pytest.raises(psycopg2.Error):                          # operatore non controfirma
        sql(t2, "INSERT INTO haccp_controfirma (locale_id, giorno, membro_id, impronta, n_registrazioni, n_nc) "
                "VALUES (1, current_date, 2, %s, 1, 0)", ("d" * 64,))
    assert sql(t2, "SELECT count(*) FROM haccp_nc_chiusura")[0][0] == 0


def test_soglia_senza_fonte_rifiutata_dal_database(t2):
    psycopg2 = pytest.importorskip("psycopg2")
    _dati_minimi(t2)
    for valori in ("'libreria', 4.0, NULL, NULL", "'scelta_osa', 4.0, NULL, NULL", "'da_stabilire', 4.0, NULL, NULL",
                   "'libreria', 4.0, 'CF-03', NULL"):
        with pytest.raises(psycopg2.Error):
            sql(t2, "INSERT INTO haccp_punto (locale_id, tipo, nome, frequenza, soglia_origine, soglia_max, "
                    "libreria_voce, fonte_testo, soglia_da, soglia_il, creato_da) VALUES (1, 'frigo', 'X', 'ogni_giorno', "
                    + valori + ", 1, now(), 1)")


def test_esito_parita_python_e_funzione_installata(t2):
    """TEST-9: la regola Python e haccp_esito() installata danno lo stesso esito, bordi compresi."""
    D = Decimal
    valori = [None, D("-18.1"), D("-18.0"), D("-17.9"), D("0.0"), D("3.9"), D("4.0"), D("4.1"), D("10.0"), D("10.1"),
              D("64.9"), D("65.0"), D("65.1")]
    soglie = [(None, None, None), (None, D("4.0"), None), (D("65.0"), None, None), (D("-18.0"), D("4.0"), None),
              (None, D("10.0"), 90), (None, None, 90), (None, D("10.0"), None)]
    durate = [None, 1, 89, 90, 91]
    casi = []
    for tipo in ("temperatura", "merce", "olio", "abbattimento"):
        for v in valori:
            for smin, smax, tmax in soglie:
                for du in (durate if tipo == "abbattimento" else [None]):
                    casi.append((tipo, v, du, None, smin, smax, tmax))
    for es in (True, False, None):
        casi.append(("sanificazione", None, None, es, None, None, None))
    c = t2()
    cur = c.cursor()
    diversi = []
    for caso in casi:
        cur.execute("SELECT haccp_esito(%s, %s, %s, %s, %s, %s, %s)", caso)
        if cur.fetchone()[0] != RH.esito(*caso):
            diversi.append(caso)
    c.close()
    assert len(casi) > 400 and diversi == []
