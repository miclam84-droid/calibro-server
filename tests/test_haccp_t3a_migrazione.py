"""HACCP T3a (progetto T3 v2.1, §1.3 e §5.1): i tre file SQL su Postgres VERO (PG16; PG18 con
MATTER_TEST_PG_BIN/LIB), con dati T2 sintetici.

Casi: prima; dopo il comando; comando ripetuto (nessuna modifica); dopo l'annullamento (impronta T2
esatta ddbdc8b…, DRY-RUN T3a «crea», DRY-RUN T2 «nessuna modifica», righe T2 identiche); annullamento
ripetuto (STOP). R1: l'impronta «dopo» contiene haccp_esito2 (una funzione alterata → STOP). STOP su
omonimo, installazione parziale, T3b presente, righe che usano la T3a. DRY-RUN in una sola SELECT, anche
in BEGIN TRANSACTION READ ONLY, uguale prima e dopo. Parità esito() Python / haccp_esito2() installata sui
bordi. Caso del revisore (35 → 8 °C in 40 min con partenza 65 °C → non valutabile). Versione del piano
assegnata dal trigger. Concorrenza sulla soglia. Corpo T2 del trigger byte per byte nell'annullamento.
Giro di correzione 1 (#883): riga «uso_t3a» del DRY-RUN (0 e > 0, stesso conteggio dell'ANNULLA, che con
uso_t3a > 0 si ferma e dice «solo in avanti»); ANNULLA che prende il lucchetto PRIMA di contare (anche con
una scrittura concorrente); CASE di haccp_esito2 copiato nel DRY-RUN uguale a quello del COMANDO.

Con MATTER_T3A_ESITI=<file.json> scrive gli esiti dei casi principali (prove per la PR).
"""
import itertools
import json
import os
import threading
import time
from decimal import Decimal

import pytest

import routes.registri_haccp as RH
from haccp_t3a_ambiente import (COLONNE_T3A, FUNZIONI_T2, FUNZIONI_T3A, IMPRONTA_T2, IMPRONTA_T3A, RADICE,  # noqa: F401
                                SQL_ANNULLA, SQL_COMANDO, SQL_DRYRUN, SQL_T2, SQL_T2_DRYRUN, db_t2_con_dati,
                                esegui_file, impronta, impronta_dati, pg_haccp, psql, sql)

ESITI = {}


@pytest.fixture(scope="module", autouse=True)
def _scrivi_esiti(pg_haccp):  # noqa: F811
    yield
    dove = os.environ.get("MATTER_T3A_ESITI")
    if dove and ESITI:
        with open(dove, "w", encoding="utf-8") as f:
            json.dump({"postgres": pg_haccp.get("versione"), "casi": ESITI}, f, ensure_ascii=False, indent=2)


def _dryrun(nuova, percorso=SQL_DRYRUN):
    righe, _ = esegui_file(nuova, percorso)
    return {r[0]: (r[1], r[2]) for r in righe}, [r[0] for r in righe]


def _uso(d):
    """Il numero della riga informativa «uso_t3a» del DRY-RUN («uso_t3a = N (…»)."""
    testo = d["uso_t3a"][1]
    assert testo.startswith("uso_t3a = "), testo
    return int(testo[len("uso_t3a = "):].split(" ", 1)[0])


def _esegui_errore(nuova, percorso):
    with pytest.raises(Exception) as e:
        esegui_file(nuova, percorso)
    return str(e.value)


def _colonne_t3a(nuova):
    return sql(nuova, "SELECT count(*) FROM information_schema.columns WHERE table_schema = 'public' AND "
                      "(table_name, column_name) IN (" + ", ".join("('%s', '%s')" % c for c in COLONNE_T3A) + ")")[0][0]


def _esito2(nuova):
    return sql(nuova, "SELECT count(*) FROM pg_proc WHERE proname = 'haccp_esito2'")[0][0]


def _registra(nuova):
    """Fotografia leggibile dello stato: impronte, colonne, funzione, righe."""
    return {"impronta_t2_5_funzioni": impronta(nuova, FUNZIONI_T2),
            "impronta_t2_t3a_6_funzioni": impronta(nuova, FUNZIONI_T3A),
            "colonne_t3a": _colonne_t3a(nuova), "haccp_esito2": _esito2(nuova),
            "righe_registrazione": sql(nuova, "SELECT count(*) FROM haccp_registrazione")[0][0]}


# ═══════════════════ il ciclo completo: prima → comando → ripetuto → annulla → annulla ripetuto ═══════════════════

def test_ciclo_completo_prima_dopo_ripetuto_annulla(pg_haccp):  # noqa: F811
    db = db_t2_con_dati(pg_haccp, "ciclo")
    dati_prima = impronta_dati(db)

    # PRIMA
    d, ordine = _dryrun(db)
    assert ordine == ["database", "search_path", "impronta", "t1_struttura", "t2_impronta", "t2_t3a_impronta", "stato",
                      "esito2_omonimo", "t3b_assente", "punto_vincoli_nuovi", "registrazione_vincoli_nuovi",
                      "esito2_parita", "blocchi_in_corso", "uso_t3a", "esito"]
    assert d["esito"][0] is True and d["esito"][1].startswith("crea"), d
    assert d["stato"][1].startswith("prima")
    assert d["uso_t3a"][0] is True and _uso(d) == 0 and "prima del primo uso" in d["uso_t3a"][1]
    assert impronta(db, FUNZIONI_T2) == IMPRONTA_T2
    t2d, _ = _dryrun(db, SQL_T2_DRYRUN)
    assert t2d["esito"][0] is True and t2d["esito"][1].startswith("nessuna modifica")
    ESITI["1_prima"] = {"dryrun_t3a": d["esito"], "dryrun_t2": t2d["esito"], "uso_t3a": d["uso_t3a"][1],
                        **_registra(db)}

    # COMANDO
    _r, avvisi = esegui_file(db, SQL_COMANDO)
    assert any("HACCP-T3a ok" in a for a in avvisi), avvisi
    assert impronta(db, FUNZIONI_T3A) == IMPRONTA_T3A
    assert impronta(db, FUNZIONI_T2) != IMPRONTA_T2
    assert _colonne_t3a(db) == 7 and _esito2(db) == 1
    assert impronta_dati(db)[2:] == dati_prima[2:]        # nc, chiusure, controfirme, verifiche intatte
    # le righe esistenti hanno le colonne nuove a NULL e lo stesso esito
    assert sql(db, "SELECT count(*) FROM haccp_registrazione WHERE esito = haccp_esito2(tipo, valore, durata_min, "
                   "eseguito, soglia_min, soglia_max, tempo_max_min, tempo_min_min, valore_inizio, soglia_inizio)")[0][0] == 7
    d, _ = _dryrun(db)
    assert d["esito"][0] is True and d["esito"][1].startswith("nessuna modifica"), d
    assert _uso(d) == 0 and "prima del primo uso" in d["uso_t3a"][1]      # T3a installata, nessuno la usa
    t2d, _ = _dryrun(db, SQL_T2_DRYRUN)
    assert t2d["esito"][0] is False and t2d["struttura"][0] is False   # il DRY-RUN T2 si ferma da solo (F10)
    ESITI["2_dopo_comando"] = {"notice": [a.strip() for a in avvisi if "HACCP" in a], "dryrun_t3a": d["esito"],
                               "dryrun_t2": t2d["esito"], "uso_t3a": d["uso_t3a"][1], **_registra(db)}

    # COMANDO RIPETUTO: nessuna modifica
    dati_dopo = impronta_dati(db)
    _r, avvisi = esegui_file(db, SQL_COMANDO)
    assert any("GIÀ PRESENTE" in a for a in avvisi), avvisi
    assert impronta(db, FUNZIONI_T3A) == IMPRONTA_T3A and impronta_dati(db) == dati_dopo
    ESITI["3_comando_ripetuto"] = {"notice": [a.strip() for a in avvisi if "HACCP" in a], **_registra(db)}

    # ANNULLA
    _r, avvisi = esegui_file(db, SQL_ANNULLA)
    assert any("ANNULLA ok" in a for a in avvisi), avvisi
    assert impronta(db, FUNZIONI_T2) == IMPRONTA_T2
    assert _colonne_t3a(db) == 0 and _esito2(db) == 0
    assert impronta_dati(db) == dati_prima                # righe T2 identiche a prima della T3a
    d, _ = _dryrun(db)
    assert d["esito"][0] is True and d["esito"][1].startswith("crea"), d   # R1: nessun residuo, nemmeno haccp_esito2
    t2d, _ = _dryrun(db, SQL_T2_DRYRUN)
    assert t2d["esito"][0] is True and t2d["esito"][1].startswith("nessuna modifica")
    assert _uso(d) == 0
    ESITI["4_dopo_annullamento"] = {"notice": [a.strip() for a in avvisi if "HACCP" in a], "dryrun_t3a": d["esito"],
                                    "dryrun_t2": t2d["esito"], "righe_t2_identiche": True, "uso_t3a": d["uso_t3a"][1],
                                    **_registra(db)}

    # ANNULLA RIPETUTO: STOP
    msg = _esegui_errore(db, SQL_ANNULLA)
    assert "lo stato non è «T2 + T3a»" in msg
    assert impronta(db, FUNZIONI_T2) == IMPRONTA_T2
    ESITI["5_annullamento_ripetuto"] = {"errore": msg.splitlines()[0], **_registra(db)}

    # e il comando si rilancia pulito dopo l'annullamento
    esegui_file(db, SQL_COMANDO)
    assert impronta(db, FUNZIONI_T3A) == IMPRONTA_T3A


def test_dryrun_sola_lettura_prima_e_dopo(pg_haccp, tmp_path):  # noqa: F811
    """Una sola SELECT: gira in BEGIN TRANSACTION READ ONLY con psql (come la console), prima e dopo."""
    db = db_t2_con_dati(pg_haccp, "ro")
    testo = open(SQL_DRYRUN, encoding="utf-8").read()
    corpo = "\n".join(r for r in testo.splitlines() if not r.startswith("--"))
    assert corpo.strip().upper().startswith("WITH") and corpo.count(";") == 1
    for vietato in ("BEGIN", " SET ", "DO $$", "CREATE ", "ALTER ", "DROP ", "INSERT ", "UPDATE ", "DELETE "):
        assert vietato not in corpo.upper().replace("SET_CONFIG", ""), vietato
    ro = tmp_path / "ro_t3a.sql"
    ro.write_text("BEGIN TRANSACTION READ ONLY;\n" + testo + "\nROLLBACK;\n", encoding="utf-8")
    os.chmod(tmp_path, 0o755)
    r1 = psql(db, str(ro))
    assert r1[-1][0] == "esito" and r1[-1][1] == "t" and r1[-1][2].startswith("crea")
    esegui_file(db, SQL_COMANDO)
    r2 = psql(db, str(ro))
    assert r2[-1][1] == "t" and r2[-1][2].startswith("nessuna modifica")
    assert [r[0] for r in r1] == [r[0] for r in r2]
    ESITI["6_dryrun_read_only"] = {"prima": r1[-1], "dopo": r2[-1]}


# ═══════════════════ STOP ═══════════════════

def test_stop_omonimo_haccp_esito2(pg_haccp):  # noqa: F811
    db = db_t2_con_dati(pg_haccp, "omo")
    sql(db, "CREATE FUNCTION haccp_esito2(integer) RETURNS integer LANGUAGE sql AS 'SELECT 1'")
    d, _ = _dryrun(db)
    assert d["esito"][0] is False and d["stato"][0] is False
    msg = _esegui_errore(db, SQL_COMANDO)
    assert "omonima" in msg or "STOP" in msg
    assert _colonne_t3a(db) == 0
    ESITI["7_stop_omonimo"] = {"dryrun": d["esito"], "errore": msg.splitlines()[0]}


def test_stop_installazione_parziale(pg_haccp):  # noqa: F811
    db = db_t2_con_dati(pg_haccp, "parz")
    sql(db, "ALTER TABLE haccp_punto ADD COLUMN tempo_min_min INTEGER")
    d, _ = _dryrun(db)
    assert d["esito"][0] is False
    msg = _esegui_errore(db, SQL_COMANDO)
    assert "STOP" in msg
    assert sql(db, "SELECT count(*) FROM information_schema.columns WHERE column_name = 'piano_versione_id'")[0][0] == 0
    ESITI["8_stop_parziale"] = {"dryrun": d["esito"], "errore": msg.splitlines()[0]}


def test_r1_haccp_esito2_alterata_nello_stato_dopo_e_stop(pg_haccp):  # noqa: F811
    """R1: il corpo di haccp_esito2 è nell'impronta «dopo». Una versione alterata (stessa firma) non
    passa per «nessuna modifica»: DRY-RUN falso, comando e annullamento si fermano."""
    db = db_t2_con_dati(pg_haccp, "r1")
    esegui_file(db, SQL_COMANDO)
    corpo = sql(db, "SELECT pg_get_functiondef('haccp_esito2'::regproc)")[0][0]
    sql(db, corpo.replace("'entro_limite'\n", "'entro_limite' \n", 1).replace("ELSE 'entro_limite'", "ELSE 'entro_limite' "))
    assert impronta(db, FUNZIONI_T3A) != IMPRONTA_T3A
    assert impronta(db, FUNZIONI_T2) != IMPRONTA_T2
    d, _ = _dryrun(db)
    assert d["esito"][0] is False and d["stato"][1].startswith("STOP")
    assert "STOP" in _esegui_errore(db, SQL_COMANDO)
    assert "lo stato non è" in _esegui_errore(db, SQL_ANNULLA)
    ESITI["9_r1_esito2_alterata"] = {"dryrun": d["esito"], "stato": d["stato"]}


def test_stop_annulla_con_t3b_o_righe_che_usano_la_t3a(pg_haccp):  # noqa: F811
    db = db_t2_con_dati(pg_haccp, "ann")
    esegui_file(db, SQL_COMANDO)
    sql(db, "CREATE TABLE haccp_piano (id BIGSERIAL PRIMARY KEY)")
    assert "T3b è presente" in _esegui_errore(db, SQL_ANNULLA)
    sql(db, "DROP TABLE haccp_piano")
    # un punto di cottura (primo uso vero): l'annullamento si ferma, le righe restano
    sql(db, "INSERT INTO haccp_punto (locale_id, tipo, nome, frequenza, soglia_origine, soglia_min, motivazione_osa, "
            "misura, soglia_da, soglia_il, creato_da) VALUES (1, 'cottura', 'Forno', 'al_bisogno', 'scelta_osa', 75, "
            "'valore di prova, da convalidare', 'cuore', 1, now(), 1)")
    msg = _esegui_errore(db, SQL_ANNULLA)
    assert "usano già la T3a" in msg
    assert "SOLO IN AVANTI" in msg and "NON ritirare il deploy" in msg and "interruttore della PR-A" not in msg
    assert impronta(db, FUNZIONI_T3A) == IMPRONTA_T3A
    ESITI["10_stop_annulla_righe_t3a"] = {"errore": msg.splitlines()[0]}
    # anche la T3a non si lancia sopra una T3b
    db2 = db_t2_con_dati(pg_haccp, "t3b")
    sql(db2, "CREATE TABLE haccp_piano_versione (id BIGSERIAL PRIMARY KEY)")
    assert "T3b" in _esegui_errore(db2, SQL_COMANDO)


def test_stop_impronta_database(pg_haccp):  # noqa: F811
    db = db_t2_con_dati(pg_haccp, "nodi")
    sql(db, "INSERT INTO nodes VALUES ('extra', 'Ingrediente', '{}')")
    d, _ = _dryrun(db)
    assert d["impronta"][0] is False and d["esito"][0] is False
    assert "impronta inattesa" in _esegui_errore(db, SQL_COMANDO)


# ═══════════════════ annullamento esatto: corpo T2 byte per byte ═══════════════════

def test_annulla_contiene_il_corpo_t2_byte_per_byte():
    t2 = open(SQL_T2, encoding="utf-8").read()
    an = open(SQL_ANNULLA, encoding="utf-8").read()
    a = t2.index("CREATE FUNCTION haccp_registrazione_controlla() RETURNS trigger")
    corpo = t2[t2.index("AS $f$", a) + 6:t2.index("$f$;", a)]
    assert "AS $f$" + corpo + "$f$;" in an
    # i vincoli riscritti tornano al testo T2 (stessa espressione)
    for nome in ("haccp_punto_tipo_ck", "haccp_punto_misura_ck", "haccp_registrazione_tipo_ck",
                 "haccp_registrazione_campi_ck", "haccp_registrazione_esito_calcolato_ck"):
        i = t2.index("CONSTRAINT %s CHECK" % nome)
        testo = t2[i:t2.index("\n", i)]
        assert ("ADD " + testo.strip()) in an.replace("        ADD", "ADD"), nome
    for f in (SQL_COMANDO, SQL_ANNULLA, SQL_DRYRUN):
        s = open(f, encoding="utf-8").read()
        assert s.startswith("-- NON LANCIARE") and IMPRONTA_T3A in s and IMPRONTA_T2 in s
        assert "migrate_postgres" not in s or "Mai da migrate_postgres.py" in s


# ═══════════════════ esito: parità Python / SQL sui bordi ═══════════════════

def test_parita_esito_python_e_haccp_esito2_sui_bordi(pg_haccp):  # noqa: F811
    db = db_t2_con_dati(pg_haccp, "par")
    esegui_file(db, SQL_COMANDO)
    D = Decimal
    casi = []
    for tipo in ("temperatura", "abbattimento", "cottura", "sanificazione", "merce", "olio"):
        for valore, durata, smin, smax, tmax, tmin, inizio, sinizio in itertools.product(
                (None, D("8.0"), D("10.0"), D("10.1"), D("75.0")), (None, 2, 90, 91),
                (None, D("75.0")), (None, D("10.0")), (None, 90), (None, 2), (None, D("64.9"), D("65.0")),
                (None, D("65.0"))):
            casi.append((tipo, valore, durata, None, smin, smax, tmax, tmin, inizio, sinizio))
    casi += [("sanificazione", None, None, e, None, None, None, None, None, None) for e in (True, False, None)]
    c = db()
    cur = c.cursor()
    diversi = []
    for k in casi:
        cur.execute("SELECT haccp_esito2(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)", k)
        sq = cur.fetchone()[0]
        py = RH.esito(k[0], k[1], k[2], k[3], k[4], k[5], k[6], k[7], k[8], k[9])
        if sq != py:
            diversi.append((k, sq, py))
        if k[7] is None and k[8] is None and k[9] is None and k[0] != "cottura":   # tipi T2: uguale a haccp_esito
            cur.execute("SELECT haccp_esito(%s, %s, %s, %s, %s, %s, %s)", k[:7])
            assert cur.fetchone()[0] == sq, k
    c.close()
    assert diversi == [], diversi[:5]
    ESITI["11_parita_esito"] = {"casi": len(casi), "diversi": 0}


# ═══════════════════ caso del revisore, versione del piano, concorrenza ═══════════════════

def _punto_abbattitore_con_partenza(db):
    sql(db, "INSERT INTO haccp_punto (locale_id, tipo, nome, frequenza, soglia_origine, soglia_max, tempo_max_min, "
            "soglia_inizio, motivazione_osa, misura, soglia_da, soglia_il, creato_da) VALUES (1, 'abbattitore', "
            "'Abbattitore da 65', 'al_bisogno', 'scelta_osa', 10, 90, 65, 'valore di prova, da convalidare', 'cuore', "
            "1, now(), 1) RETURNING id")
    return sql(db, "SELECT max(id) FROM haccp_punto")[0][0]


def _reg_sql(db, pid, valore, durata, inizio, esito, chiave, versione_client=None, corregge=None):
    sql(db, "INSERT INTO haccp_registrazione (locale_id, punto_id, membro_id, tipo, valore, durata_min, prodotto, "
            "valore_inizio, soglia_origine, soglia_min, soglia_max, tempo_max_min, tempo_min_min, soglia_inizio, "
            "motivazione_osa, misura, esito, chiave, piano_versione_id, corregge_id, motivo_correzione) "
            "SELECT 1, p.id, 2, 'abbattimento', %s, %s, 'ragù', %s, p.soglia_origine, p.soglia_min, p.soglia_max, "
            "p.tempo_max_min, p.tempo_min_min, p.soglia_inizio, p.motivazione_osa, p.misura, %s, %s, %s, %s, %s "
            "FROM haccp_punto p WHERE p.id = %s",
        (valore, durata, inizio, esito, chiave, versione_client, corregge, "errore di battitura" if corregge else None, pid))


def test_caso_del_revisore_partenza_sotto_la_soglia(pg_haccp):  # noqa: F811
    db = db_t2_con_dati(pg_haccp, "rev")
    esegui_file(db, SQL_COMANDO)
    pid = _punto_abbattitore_con_partenza(db)
    _reg_sql(db, pid, 8.0, 40, 35.0, "non_valutabile", "chiave-t3a-rev-00001")     # 35 → 8 °C in 40 min
    _reg_sql(db, pid, 12.0, 40, 70.0, "fuori_limite", "chiave-t3a-rev-00002")      # 70 → 12 °C
    _reg_sql(db, pid, 8.0, 90, 65.0, "entro_limite", "chiave-t3a-rev-00003")       # bordo: partenza = soglia
    _reg_sql(db, pid, 12.0, 40, 35.0, "fuori_limite", "chiave-t3a-rev-00004")      # fuori vince sulla partenza
    assert sql(db, "SELECT count(*) FROM haccp_nc")[0][0] == 2 + 2                # 2 dai dati T2 + 2 fuori limite
    with pytest.raises(Exception) as e:                                           # senza partenza: rifiutata
        _reg_sql(db, pid, 8.0, 40, None, "non_valutabile", "chiave-t3a-rev-00005")
    assert "haccp_registrazione_inizio_ck" in str(e.value)
    with pytest.raises(Exception) as e:                                           # esito «verde» falso: rifiutato
        _reg_sql(db, pid, 8.0, 40, 35.0, "entro_limite", "chiave-t3a-rev-00006")
    assert "esito_calcolato_ck" in str(e.value)
    ESITI["12_caso_revisore"] = {"35->8 in 40": "non_valutabile", "70->12": "fuori_limite", "65->8 in 90": "entro_limite",
                                 "senza partenza": "rifiutata (haccp_registrazione_inizio_ck)"}


def test_vincoli_punto_r3_r4_e_cottura(pg_haccp):  # noqa: F811
    db = db_t2_con_dati(pg_haccp, "vinc")
    esegui_file(db, SQL_COMANDO)
    base = ("INSERT INTO haccp_punto (locale_id, tipo, nome, frequenza, soglia_origine, soglia_min, soglia_max, "
            "tempo_max_min, tempo_min_min, soglia_inizio, motivazione_osa, misura, soglia_da, soglia_il, creato_da) "
            "VALUES (1, %s, 'x', 'al_bisogno', %s, %s, %s, %s, %s, %s, %s, %s, %s, now(), 1)")
    mot = "valore di prova, da convalidare"
    buoni = [("cottura", "scelta_osa", 75, None, None, 2, None, mot, "cuore", 1),
             ("cottura", "da_stabilire", None, None, None, None, None, None, None, None),
             ("abbattitore", "scelta_osa", None, 10, 90, None, 65, mot, "cuore", 1)]
    cattivi = {"partenza con misura prodotto (R4)": ("abbattitore", "scelta_osa", None, 10, 90, None, 65, mot, "prodotto", 1),
               "partenza sotto il massimo": ("abbattitore", "scelta_osa", None, 10, 90, None, 8, mot, "cuore", 1),
               "partenza su un frigo": ("frigo", "scelta_osa", None, 4, None, None, 65, mot, "prodotto", 1),
               "cottura con misura prodotto": ("cottura", "scelta_osa", 75, None, None, None, None, mot, "prodotto", 1),
               "cottura con un massimo": ("cottura", "scelta_osa", 75, 90, None, None, None, mot, "cuore", 1),
               "cottura senza minimo": ("cottura", "scelta_osa", None, None, None, 2, None, mot, "cuore", 1),
               "tempo minimo su un frigo": ("frigo", "scelta_osa", None, 4, None, 2, None, mot, "prodotto", 1),
               "tempo minimo da stabilire": ("cottura", "da_stabilire", None, None, None, 2, None, None, None, None)}
    for b in buoni:
        sql(db, base, b)
    for nome, c in cattivi.items():
        with pytest.raises(Exception):
            sql(db, base, c)
    # R3: cottura con tempo minimo → durata obbligatoria
    pid = sql(db, "SELECT min(id) FROM haccp_punto WHERE tipo = 'cottura' AND tempo_min_min = 2")[0][0]
    ins = ("INSERT INTO haccp_registrazione (locale_id, punto_id, membro_id, tipo, valore, durata_min, prodotto, "
           "soglia_origine, soglia_min, tempo_min_min, motivazione_osa, misura, esito, chiave) SELECT 1, p.id, 2, "
           "'cottura', %s, %s, 'salsiccia', p.soglia_origine, p.soglia_min, p.tempo_min_min, p.motivazione_osa, "
           "p.misura, %s, %s FROM haccp_punto p WHERE p.id = %s")
    with pytest.raises(Exception) as e:
        sql(db, ins, (80.0, None, "non_valutabile", "chiave-t3a-cot-00001", pid))
    assert "tempo_min_ck" in str(e.value)
    sql(db, ins, (80.0, 3, "entro_limite", "chiave-t3a-cot-00002", pid))
    sql(db, ins, (80.0, 1, "fuori_limite", "chiave-t3a-cot-00003", pid))          # sotto il tempo minimo
    sql(db, ins, (70.0, 3, "fuori_limite", "chiave-t3a-cot-00004", pid))          # sotto la temperatura minima
    ESITI["13_vincoli"] = {"ammessi": len(buoni), "rifiutati": sorted(cattivi), "R3": "cottura senza minuti rifiutata"}


def test_versione_del_piano_assegnata_dal_trigger(pg_haccp):  # noqa: F811
    db = db_t2_con_dati(pg_haccp, "ver")
    esegui_file(db, SQL_COMANDO)
    pid = _punto_abbattitore_con_partenza(db)
    sql(db, "UPDATE haccp_punto SET piano_versione_id = 7 WHERE id = %s", (pid,))
    _reg_sql(db, pid, 8.0, 60, 70.0, "entro_limite", "chiave-t3a-ver-00001", versione_client=99)
    rid = sql(db, "SELECT id FROM haccp_registrazione WHERE chiave = 'chiave-t3a-ver-00001'")[0][0]
    assert sql(db, "SELECT piano_versione_id FROM haccp_registrazione WHERE id = %s", (rid,))[0][0] == 7
    # la correzione prende la versione della riga corretta, anche se il punto nel frattempo è cambiato
    sql(db, "UPDATE haccp_punto SET piano_versione_id = 8 WHERE id = %s", (pid,))
    _reg_sql(db, pid, 7.0, 60, 70.0, "entro_limite", "chiave-t3a-ver-00002", versione_client=8, corregge=rid)
    assert sql(db, "SELECT piano_versione_id FROM haccp_registrazione WHERE chiave = 'chiave-t3a-ver-00002'")[0][0] == 7
    ESITI["14_versione_piano"] = {"client": 99, "salvata": 7, "correzione": 7}


def test_concorrenza_soglia_cambiata_durante_la_registrazione(pg_haccp):  # noqa: F811
    """Il titolare cambia la soglia (transazione aperta); una registrazione con la soglia vecchia aspetta
    il COMMIT e poi viene rifiutata: mai soglia vecchia con versione nuova."""
    db = db_t2_con_dati(pg_haccp, "conc")
    esegui_file(db, SQL_COMANDO)
    pid = _punto_abbattitore_con_partenza(db)
    a = db()
    ca = a.cursor()
    ca.execute("UPDATE haccp_punto SET soglia_inizio = 70, piano_versione_id = 3 WHERE id = %s", (pid,))
    esito = {}

    def registra():
        try:
            _reg_sql(db, pid, 8.0, 60, 70.0, "entro_limite", "chiave-t3a-conc-0001")
            esito["ok"] = True
        except Exception as e:
            esito["errore"] = str(e)
    t = threading.Thread(target=registra)
    t.start()
    time.sleep(0.8)
    assert t.is_alive()              # aspetta il lucchetto del titolare
    a.commit()
    a.close()
    t.join(10)
    assert "la soglia della registrazione non è quella del punto" in esito.get("errore", ""), esito
    ESITI["15_concorrenza"] = {"registrazione_con_soglia_vecchia": "rifiutata dopo il COMMIT (haccp_registrazione_soglia)"}


# ═══════════════════ giro di correzione 1 (#883): ritorno dopo il primo uso ═══════════════════

def _usa_la_t3a(db):
    """Il primo uso vero: un punto cottura con una registrazione e la partenza su un abbattitore."""
    sql(db, "INSERT INTO haccp_punto (locale_id, tipo, nome, frequenza, soglia_origine, soglia_min, motivazione_osa, "
            "misura, soglia_da, soglia_il, creato_da) VALUES (1, 'cottura', 'Forno', 'al_bisogno', 'scelta_osa', 75, "
            "'valore di prova, da convalidare', 'cuore', 1, now(), 1)")
    sql(db, "INSERT INTO haccp_registrazione (locale_id, punto_id, membro_id, tipo, valore, prodotto, soglia_origine, "
            "soglia_min, soglia_max, tempo_max_min, libreria_voce, fonte_testo, motivazione_osa, misura, contesto_testo, "
            "esito, chiave) SELECT 1, p.id, 2, 'cottura', 80, 'salsiccia', p.soglia_origine, p.soglia_min, p.soglia_max, "
            "p.tempo_max_min, p.libreria_voce, p.fonte_testo, p.motivazione_osa, p.misura, p.contesto_testo, "
            "'entro_limite', 'chiave-t3a-uso-1' FROM haccp_punto p WHERE p.tipo = 'cottura'")
    sql(db, "UPDATE haccp_punto SET soglia_inizio = 65 WHERE tipo = 'abbattitore'")


def test_uso_t3a_zero_e_maggiore_di_zero_dryrun_e_annulla(pg_haccp):  # noqa: F811
    """P1 (a, b): la riga «uso_t3a» del DRY-RUN conta le righe che usano la T3a con lo stesso criterio
    dell'ANNULLA; con uso_t3a > 0 l'ANNULLA si ferma e dice che il ritorno è solo in avanti."""
    db = db_t2_con_dati(pg_haccp, "uso")
    esegui_file(db, SQL_COMANDO)
    d0, _ = _dryrun(db)
    assert _uso(d0) == 0 and d0["uso_t3a"][0] is True and "ritiro del deploy" in d0["uso_t3a"][1]
    _usa_la_t3a(db)
    d, _ = _dryrun(db)
    assert _uso(d) == 3, d["uso_t3a"]                 # punto cottura, partenza sull'abbattitore, registrazione cottura
    assert "cottura 1" in d["uso_t3a"][1] and "partenza 1" in d["uso_t3a"][1]
    assert "registrazioni con la T3a 1" in d["uso_t3a"][1]
    assert d["uso_t3a"][0] is True and "SOLO IN AVANTI" in d["uso_t3a"][1] and "MAI ritirare il deploy" in d["uso_t3a"][1]
    # informativa: il resto del DRY-RUN è quello dello stato «dopo» (anche la parità con righe cottura e partenza)
    assert d["esito"][0] is True and d["esito"][1].startswith("nessuna modifica"), d
    assert d["esito2_parita"][0] is True and d["registrazione_vincoli_nuovi"][0] is True
    dati = impronta_dati(db)
    msg = _esegui_errore(db, SQL_ANNULLA)
    assert msg.splitlines()[0].startswith("HACCP-T3a ANNULLA: %d righe usano già la T3a" % _uso(d)), msg
    assert "SOLO IN AVANTI" in msg and "NON ritirare il deploy" in msg and "interruttore della PR-A" not in msg
    assert impronta(db, FUNZIONI_T3A) == IMPRONTA_T3A and impronta_dati(db) == dati and _colonne_t3a(db) == 7
    ESITI["16_uso_t3a"] = {"dopo_senza_uso": d0["uso_t3a"][1], "dopo_con_uso": d["uso_t3a"][1],
                           "dryrun_esito_con_uso": d["esito"], "annulla_con_uso": msg.splitlines()[0]}


def test_annulla_prende_il_lock_prima_di_contare(pg_haccp):  # noqa: F811
    """P2-1 (S5): una scrittura T3a ancora aperta mentre parte l'ANNULLA. Con il lucchetto esclusivo preso
    PRIMA di contare, l'ANNULLA aspetta il COMMIT, vede la riga e si ferma. Senza, conterebbe 0 e poi
    toglierebbe le colonne con il dato appena scritto."""
    an = open(SQL_ANNULLA, encoding="utf-8").read()
    corpo = an[an.index("DO $$"):]
    i_lock = corpo.index("LOCK TABLE haccp_punto, haccp_registrazione IN ACCESS EXCLUSIVE MODE;")
    i_conta = corpo.index("SELECT (SELECT count(*) FROM haccp_punto")
    i_alter = corpo.index("ALTER TABLE")
    assert i_lock < i_conta < i_alter
    db = db_t2_con_dati(pg_haccp, "lock")
    esegui_file(db, SQL_COMANDO)
    a = db()
    cur = a.cursor()
    cur.execute("UPDATE haccp_punto SET soglia_inizio = 65 WHERE tipo = 'abbattitore'")      # non confermata
    esito = {}

    def annulla():
        try:
            esegui_file(db, SQL_ANNULLA)
            esito["ok"] = True
        except Exception as e:  # noqa: BLE001
            esito["errore"] = str(e)
    t = threading.Thread(target=annulla)
    t.start()
    try:
        for _ in range(60):                       # aspetta che l'ANNULLA sia fermo su un lucchetto
            if sql(db, "SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' "
                       "AND datname = current_database()")[0][0]:
                break
            time.sleep(0.05)
        a.commit()
    finally:
        t.join(20)
        a.close()
    assert "errore" in esito and "usano già la T3a" in esito["errore"], esito
    assert _colonne_t3a(db) == 7 and impronta(db, FUNZIONI_T3A) == IMPRONTA_T3A
    assert sql(db, "SELECT soglia_inizio FROM haccp_punto WHERE tipo = 'abbattitore'")[0][0] == 65


def _corpo_case(testo, inizio, fine):
    i = testo.index(inizio)
    j = testo.index(fine, i)
    return " ".join(testo[i:j].split())


def test_dryrun_copia_di_haccp_esito2_uguale_al_comando():
    """P2-1 (S7): il CASE di haccp_esito2 copiato nel DRY-RUN (parità «esito2_parita») è lo stesso del
    COMANDO, parola per parola (spazi a parte)."""
    cmd = open(SQL_COMANDO, encoding="utf-8").read()
    dry = open(SQL_DRYRUN, encoding="utf-8").read()
    f = cmd.index("CREATE FUNCTION haccp_esito2(")
    nel_comando = _corpo_case(cmd[f:], "SELECT CASE", "\n    $f$;")
    g = dry.index("AS p_soglia_inizio)")                      # la CTE «a» della parità, poi il CASE copiato
    nel_dryrun = _corpo_case(dry[g:], "SELECT CASE", " FROM a)")
    assert nel_comando.endswith("END") and nel_dryrun.endswith("END")
    assert nel_comando == nel_dryrun
    assert "p_durata < p_tempo_min" in nel_dryrun and "p_inizio < p_soglia_inizio" in nel_dryrun
