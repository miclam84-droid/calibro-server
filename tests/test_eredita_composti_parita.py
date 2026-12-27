"""PR #847, revisore 26/12 sezione 6: parita' fra dato_bloccante() (Python) e la funzione SQL del
trigger matter_composti_bloccati_dato(d, rigoroso), sullo STESSO insieme di valori.

Ogni caso e' un valore salvato nella colonna JSONB nodes.data. La funzione SQL lo legge come jsonb;
Python lo riceve come lo restituisce psycopg2 leggendo la stessa riga (giro vero su Postgres usa e
getta, nessuna simulazione), e anche come bytes utf-8 del suo testo. Esito atteso scritto a mano:
  B = bloccato (in entrambe le modalita'), L = libero, I = illeggibile (bloccato se rigoroso).
Nessun database del progetto, nessuna rete, nessuna AI."""
import json
import unicodedata

import psycopg2
import pytest

import eredita_composti as ec
from test_eredita_composti_bloccata import db, pg  # noqa: F401  (fixture)

ND = {"composti_stato": "non_disponibile"}
OK = {"composti_stato": "verificato"}


def o(x):
    """valore jsonb = questo oggetto/numero/lista."""
    return json.dumps(x, ensure_ascii=False)


def t(s):
    """valore jsonb = una STRINGA con questo contenuto (testo JSON salvato come stringa)."""
    return json.dumps(s, ensure_ascii=False)


PROFONDO = '{"composti_stato": "non_disponibile", "a": ' + "[" * 2000 + "]" * 2000 + "}"
# 5000 cifre: oltre il limite di int() di Python (4300), dentro quello di numeric
CIFRE_5000 = '{"composti_stato": "verificato", "n": ' + "9" * 5000 + "}"

# (etichetta, valore jsonb come testo oppure None = NULL SQL, esito)
CASI = [
    # ── oggetto (dict in Python)
    ("dict non_disponibile", o(ND), "B"),
    ("dict spazi e maiuscole", o({"composti_stato": "  Non_Disponibile \t\n"}), "B"),
    ("dict spazi non ASCII (U+3000, U+00A0)", o({"composti_stato": "\u3000NON_DISPONIBILE\u00a0"}), "B"),
    ("dict separatore U+001C ai bordi", o({"composti_stato": "\x1cnon_disponibile\u2029"}), "B"),
    ("dict spazio largo zero U+200B (non e' uno spazio)", o({"composti_stato": "non_disponibile\u200b"}), "L"),
    ("dict I turca maiuscola U+0130", o({"composti_stato": "NON_D\u0130SPON\u0130B\u0130LE"}), "L"),
    ("dict verificato", o(OK), "L"),
    ("dict vuoto", o({}), "L"),
    ("dict stato null", o({"composti_stato": None}), "L"),
    ("dict chiave doppia (vale l'ultima)", '{"composti_stato": "non_disponibile", "composti_stato": "x"}', "L"),
    ("dict stato lista", o({"composti_stato": ["non_disponibile"]}), "I"),
    ("dict stato numero", o({"composti_stato": 1}), "I"),
    ("dict stato booleano", o({"composti_stato": True}), "I"),
    ("dict con emoji (coppia surrogata valida)", o(dict(ND, e="\U0001f600")), "B"),
    ("dict annidato 2000 livelli", PROFONDO, "B"),
    # ── null e tipi non oggetto
    ("NULL SQL", None, "L"),
    ("JSON null", "null", "L"),
    ("lista", "[1, 2]", "I"),
    ("numero", "7", "I"),
    ("booleano", "true", "I"),
    # ── testo JSON (stringa jsonb: str in Python), un livello
    ("testo JSON non_disponibile", t(o(ND)), "B"),
    ("testo JSON verificato", t(o(OK)), "L"),
    ("testo JSON con spazi JSON ai bordi", t('\t{"composti_stato": "non_disponibile"}\n'), "B"),
    ("testo JSON null", t("null"), "L"),
    ("testo JSON lista", t("[1]"), "I"),
    ("testo JSON numero di 5000 cifre", t(CIFRE_5000), "L"),
    ("testo JSON annidato 2000 livelli", t(PROFONDO), "B"),
    # ── doppio JSON: il caso del revisore (prima Python lo leggeva, SQL no)
    ("doppio JSON non_disponibile", t(t(o(ND))), "B"),
    ("doppio JSON verificato", t(t(o(OK))), "L"),
    ("doppio JSON vuoto", t(t("{}")), "L"),
    ("doppio JSON null", t(t("null")), "L"),
    ("doppio JSON con spazio prima", t(" " + t(o(ND))), "B"),
    ("doppio JSON lista", t(t("[1]")), "I"),
    # ── oltre LIVELLI_TESTO: ancora testo dopo due livelli
    ("triplo JSON non_disponibile", t(t(t(o(ND)))), "I"),
    ("triplo JSON verificato", t(t(t(o(OK)))), "I"),
    # ── testo non JSON o JSON che l'input jsonb di Postgres rifiuta
    ("testo non JSON", t("non e json"), "I"),
    ("testo vuoto", t(""), "I"),
    ("testo di soli spazi", t("   "), "I"),
    ("JSON troncato", t('{"composti_stato": "non_disp'), "I"),
    ("apici singoli", t("{'composti_stato': 'non_disponibile'}"), "I"),
    ("NaN dentro l'oggetto", t('{"composti_stato": "verificato", "x": NaN}'), "I"),
    ("Infinity da solo", t("Infinity"), "I"),
    ("\\u0000 nel valore", t('{"composti_stato": "verificato\\u0000"}'), "I"),
    ("\\u0000 nella chiave", t('{"\\u0000": 1}'), "I"),
    ("surrogato isolato \\ud800", t('{"composti_stato": "x", "k": "\\ud800"}'), "I"),
    ("numero oltre numeric (1e131072)", t('{"composti_stato": "verificato", "n": 1e131072}'), "I"),
    ("decimali oltre numeric (1e-16384)", t('{"composti_stato": "verificato", "n": 1e-16384}'), "I"),
    ("decimali al limite (1e-16383)", t('{"composti_stato": "verificato", "n": 1e-16383}'), "L"),
    ("BOM in testa", t("\ufeff{}"), "I"),
    ("form feed in testa (non e' spazio JSON)", t("\x0c{}"), "I"),
    ("tab crudo dentro una stringa", t('{"composti_stato": "non\tdisponibile"}'), "I"),
    ("annidato 30000 livelli (oltre i limiti di entrambi)", t("[" * 30000 + "]" * 30000), "I"),
    ("doppio JSON con NaN dentro", t(t('{"composti_stato": "non_disponibile", "x": NaN}')), "I"),
]
ATTESO = {"B": (True, True), "L": (False, False), "I": (True, False)}


def _come_bytes(v):
    """Il testo che Python ricava dai bytes: per una stringa jsonb il suo contenuto, altrimenti il JSON."""
    return (v if isinstance(v, str) else json.dumps(v)).encode("utf-8")


def esiti_su_postgres(conn, funzione=ec.FUNZIONE_DATO, casi=CASI):
    """[(etichetta, esito, (py_rig, py_non_rig), (sql_rig, sql_non_rig), bytes_rig)] su un giro vero."""
    cur = conn.cursor()
    cur.execute("CREATE TEMP TABLE parita (k int PRIMARY KEY, d jsonb) ON COMMIT DROP")
    for k, (_, testo, _) in enumerate(casi):
        cur.execute("INSERT INTO parita VALUES (%s, %s::jsonb)", (k, testo))
    cur.execute(f"SELECT k, d, {funzione}(d, true), {funzione}(d, false) FROM parita ORDER BY k")
    righe = cur.fetchall()
    assert [r[0] for r in righe] == list(range(len(casi)))
    out = []
    for (k, d, sql_r, sql_n), (etichetta, _, esito) in zip(righe, casi):
        py = (ec.dato_bloccante(d, True), ec.dato_bloccante(d, False))
        by = None if d is None else ec.dato_bloccante(_come_bytes(d))
        out.append((etichetta, esito, py, (sql_r, sql_n), by))
    conn.rollback()
    return out


@pytest.fixture
def con_funzione(db):
    ec.assicura_difesa(db.cursor())
    db.commit()
    return db


def test_tabella_python_uguale_sql(con_funzione):
    righe = esiti_su_postgres(con_funzione)
    assert len(righe) == len(CASI)
    sbagliati = [(e, es, py, sql, by) for e, es, py, sql, by in righe
                 if not (py == sql == ATTESO[es] and by in (None, py[0]))]
    assert sbagliati == []
    # tutti e tre gli esiti sono rappresentati, con i casi chiesti dal revisore
    assert {es for _, _, es in CASI} == {"B", "L", "I"}
    etichette = {e for e, _, _ in CASI}
    for c in ("dict non_disponibile", "testo JSON non_disponibile", "doppio JSON verificato", "JSON troncato"):
        assert c in etichette


def test_bytes_e_memoryview_come_il_testo():
    for _, testo, esito in CASI:
        if testo is None:
            continue
        v = json.loads(testo)   # come psycopg2
        b = _come_bytes(v)
        assert ec.dato_bloccante(b) is ec.dato_bloccante(memoryview(b)) is ec.dato_bloccante(bytearray(b))
        assert ec.dato_bloccante(b) is ATTESO[esito][0], testo[:60]
    # solo Python (un jsonb non puo' contenerli): bytes non utf-8 -> illeggibile
    assert ec.dato_bloccante(b"\xff\xfe{}") is True and ec.dato_bloccante(b"\xff", rigoroso=False) is False


def test_la_tabella_scopre_la_differenza_segnalata(con_funzione):
    """Contro-prova: con UN solo livello nella funzione SQL (il codice di d5396c9) la tabella fallisce
    proprio sui doppi JSON; idem con btrim() senza elenco di spazi e con lower() al posto di translate."""
    cur = con_funzione.cursor()
    varianti = {
        "un_livello": ec._CORPO_DATO.replace(f"1..{ec.LIVELLI_TESTO}", "1..1"),
        "btrim_semplice": ec._CORPO_DATO.replace(", " + ec._letterale_sql(ec._SPAZI) + ")", ")"),
    }
    assert all(v != ec._CORPO_DATO for v in varianti.values())
    for nome, corpo in varianti.items():
        cur.execute(f"CREATE FUNCTION prova_{nome}(d jsonb, rigoroso boolean) RETURNS boolean "
                    f"LANGUAGE plpgsql IMMUTABLE AS $fn${corpo}$fn$")
    con_funzione.commit()
    diversi = {nome: [e for e, _, py, sql, _ in esiti_su_postgres(con_funzione, f"prova_{nome}") if py != sql]
               for nome in varianti}
    assert diversi["un_livello"] == ["doppio JSON non_disponibile", "doppio JSON verificato", "doppio JSON vuoto",
                                     "doppio JSON null", "doppio JSON con spazio prima"]
    assert set(diversi["btrim_semplice"]) == {"dict spazi e maiuscole", "dict spazi non ASCII (U+3000, U+00A0)",
                                              "dict separatore U+001C ai bordi"}


def test_python_con_un_livello_o_json_permissivo_fallirebbe(con_funzione, monkeypatch):
    monkeypatch.setattr(ec, "LIVELLI_TESTO", 1)
    assert [e for e, _, py, sql, _ in esiti_su_postgres(con_funzione) if py != sql][:1] == ["doppio JSON non_disponibile"]
    monkeypatch.setattr(ec, "LIVELLI_TESTO", 2)
    monkeypatch.setattr(ec, "_json_come_jsonb", json.loads)   # json.loads puro: accetta NaN, \u0000, ...
    diversi = {e for e, _, py, sql, _ in esiti_su_postgres(con_funzione) if py != sql}
    assert diversi == ATTESI_JSON_PURO


ATTESI_JSON_PURO = {"NaN dentro l'oggetto", "\\u0000 nel valore", "\\u0000 nella chiave", "surrogato isolato \\ud800",
                    "numero oltre numeric (1e131072)", "decimali oltre numeric (1e-16384)",
                    "testo JSON numero di 5000 cifre", "doppio JSON con NaN dentro"}


def test_costanti_condivise():
    # _SPAZI = esattamente cio' che toglie str.strip() di questo Python
    assert ec._SPAZI == "".join(c for c in map(chr, range(0x110000)) if c.isspace()), unicodedata.unidata_version
    # nessun carattere non ASCII diventa, con lower(), una lettera di 'non_disponibile': per questo
    # confronto il minuscolo solo ASCII equivale a str.lower() (la lettura di prima)
    lettere = set(ec.STATO_NON_DISPONIBILE)
    assert [hex(i) for i in range(128, 0x110000) if set(chr(i).lower()) <= lettere] == []
    assert f"FOR i IN 1..{ec.LIVELLI_TESTO} LOOP" in ec._CORPO_DATO and ec.LIVELLI_TESTO == 2
    assert ec._letterale_sql(ec._SPAZI) in ec._CORPO_DATO


def test_database_non_utf8_ferma_la_migrazione(pg):
    """In un database SQL_ASCII i letterali E'\\uXXXX' non valgono: la migrazione non deve risultare
    riuscita (errore alla creazione o differenza in verifica_difesa), e il comando annulla tutto."""
    conn = psycopg2.connect(pg)
    conn.autocommit = True
    conn.cursor().execute("DROP DATABASE IF EXISTS prova_ascii")
    conn.cursor().execute("CREATE DATABASE prova_ascii ENCODING 'SQL_ASCII' LC_COLLATE 'C' LC_CTYPE 'C' "
                          "TEMPLATE template0")
    conn.close()
    a = psycopg2.connect(pg.replace("dbname=postgres", "dbname=prova_ascii"))
    cur = a.cursor()
    cur.execute("CREATE TABLE nodes (id text PRIMARY KEY, type text, name text, data jsonb); "
                "CREATE TABLE edges (from_id text, to_id text, relation text, data jsonb)")
    try:
        ec.assicura_difesa(cur)
        diff = ec.verifica_difesa(cur)
        assert diff and any("non eseguibile" in d or "esito diverso" in d for d in diff), diff
    except psycopg2.Error:
        pass   # rifiutata gia' alla creazione: va bene uguale, non resta niente
    a.rollback()
    cur.execute("SELECT count(*) FROM pg_proc WHERE proname = %s", (ec.FUNZIONE_DATO,))
    assert cur.fetchone()[0] == 0
    a.close()
