"""HACCP T3a — PR-A (progetto T3 v2.1, §1.3): rotte Flask VERE su Postgres VERO con la T3a lanciata.

  1. punto «cottura» (temperatura minima al CUORE, tempo minimo facoltativo): solo scelta dell'OSA o «da
     stabilire»; registrazione con i minuti obbligatori quando il limite ha un tempo minimo (R3);
  2. abbattitore con la temperatura di PARTENZA (solo scelta dell'OSA, al cuore, sopra la temperatura
     finale: R4): temperatura d'ingresso obbligatoria; 35 → 8 °C in 40 min con partenza 65 °C → «non
     valutabile» con avviso, mai verde; fuori limite vince; avviso sempre visibile sui limiti SENZA partenza
     (R7 / B6), in IT/EN/ES e nel PDF;
  3. _cambia_soglia scrive sempre tempo minimo e partenza, e li azzera cambiando origine (R2); un punto
     del piano firmato non si cambia a mano: 409 (R6);
  4. correzione giudicata con la soglia (e la partenza) della riga corretta;
  5. interruttore: senza la T3a nel DB la PR-A è spenta (niente cottura, niente partenza, 409 sulle POST);
  6. PDF e CSV con partenza, tempo minimo e avvisi; impronta del registro invariata per le righe T2;
  7. giro di correzione 1 (#883): HACCP_T3A_SPENTO=1 con dati T3a (oggi, PDF, CSV e controfirma intatti,
     configurazione nuova 409, registrazioni sui punti già configurati secondo il loro limite); interruttore
     dello schema che chiede anche haccp_esito2; correzione dopo che il punto ha guadagnato o perso la
     partenza; avviso «senza partenza» che spiega come fissarla.
"""
import pytest

import auth
import config
import db as dbmod
import haccp_libreria as LIB
import routes.persone_locale as PL
import routes.registri_haccp as RH

from haccp_t2_ambiente import db_t2
from haccp_t3a_ambiente import db_t3a, pg_haccp, sql  # noqa: F401
from test_haccp_t2_registri import (A, ABBATTITORE, CHIAVE_FINTA, FRIGO, VIETATE, NOME_DEL_CASO, _get, _oggi,  # noqa: F401
                                    _post, _testo_pdf, prepara, reg)

MOT = "valore di prova dei test, da convalidare"


@pytest.fixture(scope="module")
def base(pg_haccp):  # noqa: F811
    return db_t3a(pg_haccp, "t3arotte")


@pytest.fixture(scope="module")
def base_spenta(pg_haccp):  # noqa: F811
    return db_t2(pg_haccp, "t3aspenta")


def _ambiente(nuova, monkeypatch):
    def chiudi(conn):
        try:
            conn.close()
        except Exception:
            pass
    for mod in (dbmod, auth):
        monkeypatch.setattr(mod, "_get_conn", nuova)
        monkeypatch.setattr(mod, "_release_conn", chiudi)
    monkeypatch.setattr(config, "DATABASE_URL", "postgres://test-locale")
    monkeypatch.setattr(auth, "DATABASE_URL", "postgres://test-locale")
    monkeypatch.setenv(PL.VAR_CHIAVE, CHIAVE_FINTA)
    monkeypatch.delenv(PL.VAR_CHIAVE_PRECEDENTE, raising=False)
    monkeypatch.delenv(RH.T3A_VAR_SPENTO, raising=False)          # i test accendono l'interruttore da soli
    RH.t3a_azzera()
    prepara(nuova)
    return nuova


@pytest.fixture
def amb(base, monkeypatch):
    return _ambiente(base, monkeypatch)


@pytest.fixture
def spenta(base_spenta, monkeypatch):
    return _ambiente(base_spenta, monkeypatch)


def _punto(n, corpo):
    return _post("/v1/locali/%d/haccp/punti" % A, n, corpo)


def _soglia(pid, soglia, n=1):
    return _post("/v1/locali/%d/haccp/punti/%d/soglia" % (A, pid), n, {"soglia": soglia})


def _cottura(tempo_min=2, minimo=75.0):
    r = _punto(1, {"tipo": "cottura", "nome": "Forno (sonda)", "soglia": {"origine": "scelta_osa", "min": minimo,
                                                                          "tempo_min_min": tempo_min, "motivazione": MOT}})
    assert r.status_code == 201, r.get_json()
    return r.get_json()["punto"]


def _abbattitore_da_65():
    r = _soglia(ABBATTITORE, {"origine": "scelta_osa", "max": 10.0, "tempo_max_min": 90, "inizio": 65.0,
                              "misura": "cuore", "motivazione": MOT})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["punto"]


# ═══════════════════ 1. cottura ═══════════════════

def test_libreria_offre_la_cottura_con_la_t3a(amb):
    j = _get("/v1/locali/%d/haccp/libreria" % A, 1).get_json()
    assert j["t3a"] is True and "cottura" in j["tipi_attivi"] and j["tipi"]["cottura"]["attivo"] is True
    c = j["tipi"]["cottura"]
    assert c["adottabili"] == [] and c["misure"] == ["cuore"]
    assert [v["id"] for v in c["riferimenti"]] == ["CO-01", "RG-01"]
    assert all(v["riferimento"]["testo"] for v in c["riferimenti"])
    o = _get("/v1/locali/%d/haccp/oggi" % A, 1).get_json()
    assert o["t3a"] is True and "cottura" in o["tipi_attivi"]


def test_punto_cottura_solo_scelta_osa_con_minimo_al_cuore(amb):
    p = _cottura()
    assert p["tipo"] == "cottura" and p["registrazione"] == "cottura"
    assert p["soglia"]["min"] == 75.0 and p["soglia"]["tempo_min_min"] == 2 and p["soglia"]["misura"] == "cuore"
    assert p["avvisi"] == []
    cattivi = [({"origine": "scelta_osa", "max": 75.0, "motivazione": MOT}, "soglia_senza_fonte"),
               ({"origine": "scelta_osa", "min": 75.0, "max": 90.0, "motivazione": MOT}, "soglia_senza_fonte"),
               ({"origine": "scelta_osa", "min": 75.0, "misura": "prodotto", "motivazione": MOT}, "misura_mancante"),
               ({"origine": "scelta_osa", "min": 75.0, "tempo_max_min": 5, "motivazione": MOT}, "dati_non_validi"),
               ({"origine": "scelta_osa", "min": 75.0, "tempo_min_min": 0, "motivazione": MOT}, "dati_non_validi"),
               ({"origine": "libreria", "voce": "CF-03"}, "soglia_senza_fonte"),
               ({"origine": "da_stabilire", "tempo_min_min": 2}, "dati_non_validi")]
    for s, cod in cattivi:
        r = _punto(1, {"tipo": "cottura", "nome": "x", "soglia": s})
        assert r.status_code == RH._STATI_T2.get(cod, 400) and r.get_json()["codice"] == cod, (s, r.get_json())
    r = _punto(1, {"tipo": "cottura", "nome": "Da stabilire", "soglia": {"origine": "da_stabilire"}})
    assert r.status_code == 201 and r.get_json()["punto"]["soglia"]["da_stabilire"] is True
    # tempo minimo e partenza su tipi che non li hanno: 400
    assert _punto(1, {"tipo": "frigo", "nome": "x", "soglia": {"origine": "scelta_osa", "max": 4.0, "tempo_min_min": 2,
                                                               "misura": "prodotto", "motivazione": MOT}}).status_code == 400
    assert _punto(2, {"tipo": "cottura", "nome": "y", "soglia": {"origine": "da_stabilire"}}).status_code == 201
    assert _punto(3, {"tipo": "cottura", "nome": "z", "soglia": {"origine": "da_stabilire"}}).status_code == 403


def test_registrazione_cottura_minuti_obbligatori_con_il_tempo_minimo(amb):
    p = _cottura(tempo_min=2)
    r = reg(3, p["id"], valore=80.0, prodotto="salsiccia")
    assert r.status_code == 400 and r.get_json()["codice"] == "durata_mancante"
    r = reg(3, p["id"], valore=80.0, prodotto="salsiccia", durata_min=3)
    assert r.status_code == 201 and r.get_json()["registrazione"]["esito"] == "entro_limite"
    r = reg(3, p["id"], valore=80.0, prodotto="salsiccia", durata_min=1)      # sotto il tempo minimo
    assert r.get_json()["registrazione"]["esito"] == "fuori_limite" and r.get_json()["nc"]["stato"] == "aperta"
    r = reg(3, p["id"], valore=74.9, prodotto="salsiccia", durata_min=3)      # sotto la temperatura minima
    assert r.get_json()["registrazione"]["esito"] == "fuori_limite"
    r = reg(3, p["id"], valore=75.0, prodotto="salsiccia", durata_min=2)      # bordi compresi
    assert r.get_json()["registrazione"]["esito"] == "entro_limite"
    j = r.get_json()["registrazione"]
    assert j["tipo"] == "cottura" and j["soglia"]["tempo_min_min"] == 2 and j["piano_versione_id"] is None
    # senza tempo minimo i minuti non sono previsti; il prodotto sì
    q = _cottura(tempo_min=None)
    assert reg(3, q["id"], valore=80.0, prodotto="arrosto", durata_min=3).status_code == 400
    assert reg(3, q["id"], valore=80.0).status_code == 400
    assert reg(3, q["id"], valore=80.0, prodotto="arrosto").get_json()["registrazione"]["esito"] == "entro_limite"


# ═══════════════════ 2. partenza del raffreddamento ═══════════════════

def test_abbattitore_partenza_solo_scelta_osa_al_cuore_sopra_il_massimo(amb):
    p = _abbattitore_da_65()
    assert p["soglia"]["inizio"] == 65.0 and p["avvisi"] == []
    base_s = {"origine": "scelta_osa", "max": 10.0, "tempo_max_min": 90, "motivazione": MOT}
    for extra, cod in [({"inizio": 65.0, "misura": "prodotto"}, "dati_non_validi"),     # R4
                       ({"inizio": 10.0, "misura": "cuore"}, "dati_non_validi"),        # non sopra il massimo
                       ({"inizio": 200.0, "misura": "cuore"}, "dati_non_validi")]:      # fuori scala
        r = _soglia(ABBATTITORE, dict(base_s, **extra))
        assert r.status_code == 400 and r.get_json()["codice"] == cod, extra
    assert _soglia(FRIGO, {"origine": "scelta_osa", "max": 4.0, "inizio": 65.0, "misura": "prodotto",
                           "motivazione": MOT}).status_code == 400
    assert _soglia(FRIGO, {"origine": "libreria", "voce": "CF-03", "inizio": 65.0}).status_code == 400


def test_caso_del_revisore_e_avvisi(amb):
    _abbattitore_da_65()
    r = reg(3, ABBATTITORE, valore=8.0, durata_min=40, prodotto="ragù")
    assert r.status_code == 400 and r.get_json()["codice"] == "partenza_mancante"
    r = reg(3, ABBATTITORE, valore=8.0, durata_min=40, prodotto="ragù", valore_inizio=35.0)
    j = r.get_json()
    assert r.status_code == 201 and j["registrazione"]["esito"] == "non_valutabile" and j["nc"] is None
    assert [a["codice"] for a in j["registrazione"]["avvisi"]] == ["partenza_bassa"]
    assert j["registrazione"]["valore_inizio"] == 35.0 and j["registrazione"]["soglia"]["inizio"] == 65.0
    r = reg(3, ABBATTITORE, valore=12.0, durata_min=40, prodotto="ragù", valore_inizio=70.0)
    assert r.get_json()["registrazione"]["esito"] == "fuori_limite" and r.get_json()["nc"]["stato"] == "aperta"
    r = reg(3, ABBATTITORE, valore=12.0, durata_min=40, prodotto="ragù", valore_inizio=35.0)
    assert r.get_json()["registrazione"]["esito"] == "fuori_limite"                 # il fuori limite vince
    assert r.get_json()["registrazione"]["avvisi"] == []
    r = reg(3, ABBATTITORE, valore=10.0, durata_min=90, prodotto="ragù", valore_inizio=65.0)
    assert r.get_json()["registrazione"]["esito"] == "entro_limite"                 # bordi compresi
    # la partenza si chiede solo se il limite ne ha una
    _soglia(ABBATTITORE, {"origine": "scelta_osa", "max": 10.0, "tempo_max_min": 90, "misura": "cuore",
                          "motivazione": MOT})
    assert reg(3, ABBATTITORE, valore=8.0, durata_min=40, prodotto="ragù", valore_inizio=35.0).status_code == 400


@pytest.mark.parametrize("lang", ("it", "en", "es"))
def test_avviso_sempre_visibile_sul_limite_senza_partenza(amb, lang):
    """R7 / B6: abbattitore con una soglia e senza partenza → avviso in pagina, nella lingua chiesta."""
    o = _get("/v1/locali/%d/haccp/oggi?lang=%s" % (A, lang), 1).get_json()
    ab = [p for p in o["punti"] if p["id"] == ABBATTITORE][0]
    assert [a["codice"] for a in ab["avvisi"]] == ["senza_partenza"]
    assert ab["avvisi"][0]["testo"] == RH.AVVISI["senza_partenza"][lang]
    assert all(p["avvisi"] == [] for p in o["punti"] if p["id"] != ABBATTITORE)
    _abbattitore_da_65()
    o = _get("/v1/locali/%d/haccp/oggi?lang=%s" % (A, lang), 1).get_json()
    assert [p for p in o["punti"] if p["id"] == ABBATTITORE][0]["avvisi"] == []


# ═══════════════════ 3. _cambia_soglia (R2, R6) ═══════════════════

def test_cambia_soglia_azzera_partenza_e_tempo_minimo(amb):
    _abbattitore_da_65()
    assert sql(amb, "SELECT soglia_inizio FROM haccp_punto WHERE id = %s", (ABBATTITORE,))[0][0] == 65
    assert _soglia(ABBATTITORE, {"origine": "da_stabilire"}).status_code == 200
    assert sql(amb, "SELECT soglia_inizio, soglia_origine FROM haccp_punto WHERE id = %s",
               (ABBATTITORE,))[0] == (None, "da_stabilire")
    _abbattitore_da_65()
    assert _soglia(ABBATTITORE, {"origine": "scelta_osa", "max": 8.0, "tempo_max_min": 60, "misura": "cuore",
                                 "motivazione": MOT}).status_code == 200
    assert sql(amb, "SELECT soglia_inizio FROM haccp_punto WHERE id = %s", (ABBATTITORE,))[0][0] is None
    p = _cottura(tempo_min=2)
    assert _soglia(p["id"], {"origine": "scelta_osa", "min": 72.0, "motivazione": MOT}).status_code == 200
    assert sql(amb, "SELECT tempo_min_min, soglia_min FROM haccp_punto WHERE id = %s", (p["id"],))[0][0] is None
    assert _soglia(p["id"], {"origine": "da_stabilire"}).status_code == 200
    assert sql(amb, "SELECT soglia_origine, soglia_min FROM haccp_punto WHERE id = %s",
               (p["id"],))[0] == ("da_stabilire", None)


def test_punto_del_piano_non_si_cambia_a_mano(amb):
    sql(amb, "UPDATE haccp_punto SET piano_versione_id = 5 WHERE id = %s", (FRIGO,))
    r = _soglia(FRIGO, {"origine": "scelta_osa", "max": 3.0, "misura": "prodotto", "motivazione": MOT})
    assert r.status_code == 409 and r.get_json()["codice"] == "punto_del_piano"
    assert sql(amb, "SELECT soglia_max FROM haccp_punto WHERE id = %s", (FRIGO,))[0][0] == 4
    r = _post("/v1/locali/%d/haccp/punti/%d/disattiva" % (A, FRIGO), 1, {})
    assert r.status_code == 409 and r.get_json()["codice"] == "punto_del_piano"
    assert sql(amb, "SELECT disattivato_il FROM haccp_punto WHERE id = %s", (FRIGO,))[0][0] is None
    # la registrazione prende la versione dal punto (assegnata dal DB): il campo del client non conta
    j = reg(3, FRIGO, valore=3.0, piano_versione_id=99).get_json()
    assert j["registrazione"]["piano_versione_id"] == 5
    assert sql(amb, "SELECT piano_versione_id FROM haccp_registrazione")[-1][0] == 5


# ═══════════════════ 4. correzione ═══════════════════

def test_correzione_giudicata_con_la_partenza_della_riga_corretta(amb):
    _abbattitore_da_65()
    r = reg(3, ABBATTITORE, valore=8.0, durata_min=40, prodotto="ragù", valore_inizio=35.0).get_json()
    rid = r["registrazione"]["id"]
    # il limite cambia: partenza 70
    _soglia(ABBATTITORE, {"origine": "scelta_osa", "max": 10.0, "tempo_max_min": 90, "inizio": 70.0,
                          "misura": "cuore", "motivazione": MOT})
    c = reg(3, ABBATTITORE, valore=8.0, durata_min=40, prodotto="ragù", valore_inizio=66.0, corregge_id=rid,
            motivo_correzione="partenza scritta male")
    j = c.get_json()
    assert c.status_code == 201, j
    assert j["registrazione"]["soglia"]["inizio"] == 65.0 and j["registrazione"]["esito"] == "entro_limite"
    c2 = reg(3, ABBATTITORE, valore=8.0, durata_min=40, prodotto="ragù", corregge_id=j["registrazione"]["id"],
             motivo_correzione="senza partenza")
    assert c2.status_code == 400 and c2.get_json()["codice"] == "partenza_mancante"


# ═══════════════════ 5. interruttore: senza la T3a la PR-A è spenta ═══════════════════

def test_senza_la_t3a_tutto_spento(spenta):
    j = _get("/v1/locali/%d/haccp/libreria" % A, 1).get_json()
    assert j["t3a"] is False and "cottura" not in j["tipi_attivi"] and j["tipi"]["cottura"]["attivo"] is False
    o = _get("/v1/locali/%d/haccp/oggi" % A, 1).get_json()
    assert o["t3a"] is False and all(p["avvisi"] == [] for p in o["punti"])
    r = _punto(1, {"tipo": "cottura", "nome": "Forno", "soglia": {"origine": "da_stabilire"}})
    assert r.status_code == 409 and r.get_json()["codice"] == "funzione_non_attiva"
    r = _soglia(ABBATTITORE, {"origine": "scelta_osa", "max": 10.0, "tempo_max_min": 90, "inizio": 65.0,
                              "misura": "cuore", "motivazione": MOT})
    assert r.status_code == 409 and r.get_json()["codice"] == "funzione_non_attiva"
    r = reg(3, ABBATTITORE, valore=8.0, durata_min=40, prodotto="ragù", valore_inizio=35.0)
    assert r.status_code == 409 and r.get_json()["codice"] == "funzione_non_attiva"
    r = reg(3, ABBATTITORE, valore=8.0, durata_min=40, prodotto="ragù")       # il registro T2 funziona uguale
    assert r.status_code == 201 and r.get_json()["registrazione"]["esito"] == "entro_limite"
    assert "valore_inizio" in r.get_json()["registrazione"] and r.get_json()["registrazione"]["valore_inizio"] is None


def test_controllo_di_presenza_in_cache_per_database(amb, base_spenta):
    c = amb()
    cur = c.cursor()
    RH.t3a_azzera()
    assert RH.t3a_attiva(cur) is True
    c2 = base_spenta()
    assert RH.t3a_attiva(c2.cursor()) is False                # un altro database: un'altra risposta
    assert RH.t3a_attiva(cur) is True                          # in cache, senza query
    c.close(); c2.close()


# ═══════════════════ 6. PDF, CSV, impronta, testi ═══════════════════

def test_pdf_e_csv_con_partenza_tempo_minimo_e_avvisi(amb):
    oggi = _oggi(amb)
    o = _get("/v1/locali/%d/haccp/oggi" % A, 1).get_json()                    # abbattitore ancora senza partenza
    pdf0 = " ".join(" ".join(_testo_pdf(_get("/v1/locali/%d/haccp/export.pdf?dal=%s&al=%s" % (A, oggi, oggi), 1).data))
                    .split())
    assert "AVVISO: Questo limite non ha una temperatura di partenza" in pdf0, pdf0[:800]
    _abbattitore_da_65()
    p = _cottura(tempo_min=2)
    reg(3, ABBATTITORE, valore=8.0, durata_min=40, prodotto="ragù", valore_inizio=35.0)
    reg(3, p["id"], valore=80.0, prodotto="salsiccia", durata_min=3)
    testo = " ".join(" ".join(_testo_pdf(_get("/v1/locali/%d/haccp/export.pdf?dal=%s&al=%s" % (A, oggi, oggi),
                                              1).data)).split())
    assert "partenza da 65,0" in testo and "da 35,0" in testo and "per almeno 2 min" in testo
    assert "La misura non parte dal punto fissato nel limite" in testo and "Cottura (al cuore)" in testo
    csv = _get("/v1/locali/%d/haccp/export.csv?dal=%s&al=%s" % (A, oggi, oggi), 1).data.decode("utf-8-sig")
    righe = [r.split(";") for r in csv.splitlines()]
    intest = [r for r in righe if r[0] == "n"][0]
    assert intest[-4:] == ["partenza_misurata", "partenza_limite", "tempo_min_min", "versione_piano"]
    abb = [r for r in righe if len(r) == len(intest) and r[4] == "abbattimento"][0]
    assert abb[-4:-1] == ["35,0", "65,0", ""]
    assert o["t3a"] is True


def test_impronta_del_registro_invariata_per_le_righe_t2():
    """Una riga T2 (colonne T3a tutte NULL) ha la stessa forma canonica di prima: le controfirme già date
    restano valide dopo la T3a."""
    import datetime as dt
    from decimal import Decimal
    t = dt.datetime(2026, 12, 30, 10, 0, tzinfo=dt.timezone.utc)
    riga_t2 = (1, 1, "Frigo", "frigo", "temperatura", t, dt.date(2026, 12, 30), "2026-12-30 11:00", Decimal("3.0"),
               None, None, None, None, None, None, None, None, "scelta_osa", None, Decimal("4.0"), None, None, None,
               "motivo", "entro_limite", None, None, 3, "operatore", "a@example.com", None, None, "prodotto", None)
    vecchia = RH.impronta(1, dt.date(2026, 12, 30), dt.date(2026, 12, 30), [riga_t2], [])
    nuova = RH.impronta(1, dt.date(2026, 12, 30), dt.date(2026, 12, 30), [riga_t2 + (None, None, None, None)], [])
    assert vecchia == nuova
    con_t3a = RH.impronta(1, dt.date(2026, 12, 30), dt.date(2026, 12, 30),
                          [riga_t2 + (Decimal("35.0"), Decimal("65.0"), None, None)], [])
    assert con_t3a != vecchia


def test_testi_nuovi_in_tre_lingue_senza_parole_vietate():
    for cod in ("funzione_non_attiva", "punto_del_piano", "partenza_mancante", "durata_mancante"):
        assert set(RH._TESTI_T2[cod]) == {"it", "en", "es"}
    for cod, t in RH.AVVISI.items():
        assert set(t) == {"it", "en", "es"}, cod
        for lang in ("it", "en", "es"):
            assert not VIETATE.search(NOME_DEL_CASO.sub("", t[lang])), (cod, lang)
    import re
    assert not re.search(r"\b(?:CF|RM|MC|AB|AN|UO|OF|SV|CO|RG|LM|BO|SL|ES|PE)-\d{2}\b",
                         " ".join(v for t in RH.AVVISI.values() for v in t.values()))
    assert LIB.TIPI_T3A == ("cottura",) and LIB.MISURE_PER_TIPO["cottura"] == ("cuore",)


# ═══════════════════ giro di correzione 1 (#883) ═══════════════════

def _csv_righe(testo):
    """Righe del CSV senza la prima (ha l'ora di generazione, che cambia da un export all'altro)."""
    return testo.splitlines()[1:]


def test_interruttore_spento_legge_ed_esporta_i_registri_t3a(amb, monkeypatch):
    """P1 (d): HACCP_T3A_SPENTO=1 con dati T3a nel DB. Le funzioni nuove da configurare spariscono (niente
    cottura nuova, niente partenza o tempo minimo da fissare), ma /haccp/oggi, PDF e CSV leggono ed
    esportano i registri già scritti come a interruttore acceso (stessa impronta: le controfirme restano
    valide) e le registrazioni sui punti già configurati seguono il limite scritto nel punto."""
    oggi = _oggi(amb)
    _abbattitore_da_65()
    p = _cottura(tempo_min=2)
    assert reg(3, ABBATTITORE, valore=8.0, durata_min=40, prodotto="ragù", valore_inizio=35.0).status_code == 201
    assert reg(3, p["id"], valore=80.0, prodotto="salsiccia", durata_min=3).status_code == 201
    acceso = _get("/v1/locali/%d/haccp/oggi" % A, 1).get_json()
    f = _post("/v1/locali/%d/haccp/controfirma" % A, 1, {"giorno": oggi, "impronta": acceso["impronta_giorno"]})
    assert f.status_code == 201, f.get_json()
    acceso = _get("/v1/locali/%d/haccp/oggi" % A, 1).get_json()
    assert len(acceso["controfirme"]) == 1
    csv_acceso = _get("/v1/locali/%d/haccp/export.csv?dal=%s&al=%s" % (A, oggi, oggi), 1).data.decode("utf-8-sig")
    pdf_acceso = " ".join(" ".join(_testo_pdf(_get("/v1/locali/%d/haccp/export.pdf?dal=%s&al=%s" % (A, oggi, oggi),
                                                   1).data)).split())

    monkeypatch.setenv(RH.T3A_VAR_SPENTO, "1")
    c = amb()
    assert RH.t3a_schema(c.cursor()) is True and RH.t3a_attiva(c.cursor()) is False
    c.close()
    r = _get("/v1/locali/%d/haccp/oggi" % A, 1)
    assert r.status_code == 200
    spento = r.get_json()
    assert spento["t3a"] is False and "cottura" not in spento["tipi_attivi"]
    assert spento["impronta_giorno"] == acceso["impronta_giorno"]              # controfirma ancora valida
    f = _post("/v1/locali/%d/haccp/controfirma" % A, 1, {"giorno": oggi, "impronta": acceso["impronta_giorno"]})
    assert f.status_code == 200 and f.get_json()["gia_presente"] is True
    assert spento["registrazioni_del_giorno"] == acceso["registrazioni_del_giorno"] == 2
    punti_s = {q["id"]: q for q in spento["punti"]}
    assert punti_s[ABBATTITORE]["soglia"]["inizio"] == 65.0 and punti_s[p["id"]]["soglia"]["tempo_min_min"] == 2
    ab = punti_s[ABBATTITORE]["registrazioni"][0]
    assert ab["valore_inizio"] == 35.0 and ab["soglia"]["inizio"] == 65.0 and ab["esito"] == "non_valutabile"
    assert [a["codice"] for a in ab["avvisi"]] == ["partenza_bassa"]           # la lettura del registro resta intera
    assert punti_s[p["id"]]["registrazioni"][0]["durata_min"] == 3
    assert [f["giorno"] for f in spento["controfirme"]] == [f["giorno"] for f in acceso["controfirme"]]
    r = _get("/v1/locali/%d/haccp/export.csv?dal=%s&al=%s" % (A, oggi, oggi), 1)
    assert r.status_code == 200
    csv_spento = r.data.decode("utf-8-sig")
    assert _csv_righe(csv_spento) == _csv_righe(csv_acceso)
    r = _get("/v1/locali/%d/haccp/export.pdf?dal=%s&al=%s" % (A, oggi, oggi), 1)
    assert r.status_code == 200
    pdf_spento = " ".join(" ".join(_testo_pdf(r.data)).split())
    for pezzo in ("partenza da 65,0", "da 35,0", "per almeno 2 min", "Cottura (al cuore)",
                  "La misura non parte dal punto fissato nel limite"):
        assert pezzo in pdf_spento and pezzo in pdf_acceso, pezzo
    # libreria: niente cottura da creare
    j = _get("/v1/locali/%d/haccp/libreria" % A, 1).get_json()
    assert j["t3a"] is False and j["tipi"]["cottura"]["attivo"] is False
    # configurare le funzioni nuove: 409, nessuna modifica
    r = _punto(1, {"tipo": "cottura", "nome": "Forno 2", "soglia": {"origine": "da_stabilire"}})
    assert r.status_code == 409 and r.get_json()["codice"] == "funzione_non_attiva"
    prima = sql(amb, "SELECT soglia_inizio, soglia_max, tempo_max_min FROM haccp_punto WHERE id = %s", (ABBATTITORE,))
    r = _soglia(ABBATTITORE, {"origine": "scelta_osa", "max": 8.0, "tempo_max_min": 60, "misura": "cuore",
                              "motivazione": MOT})
    assert r.status_code == 409 and r.get_json()["codice"] == "funzione_non_attiva"   # perderebbe la partenza
    assert sql(amb, "SELECT soglia_inizio, soglia_max, tempo_max_min FROM haccp_punto WHERE id = %s",
               (ABBATTITORE,)) == prima
    r = _soglia(p["id"], {"origine": "scelta_osa", "min": 72.0, "motivazione": MOT})
    assert r.status_code == 409 and r.get_json()["codice"] == "funzione_non_attiva"
    r = _soglia(FRIGO, {"origine": "scelta_osa", "max": 4.0, "inizio": 65.0, "misura": "prodotto", "motivazione": MOT})
    assert r.status_code == 409 and r.get_json()["codice"] == "funzione_non_attiva"
    # le registrazioni sui punti già configurati seguono il limite scritto nel punto (niente 500 dal trigger)
    r = reg(3, ABBATTITORE, valore=8.0, durata_min=40, prodotto="ragù")
    assert r.status_code == 400 and r.get_json()["codice"] == "partenza_mancante"
    r = reg(3, ABBATTITORE, valore=8.0, durata_min=40, prodotto="ragù", valore_inizio=66.0)
    assert r.status_code == 201 and r.get_json()["registrazione"]["esito"] == "entro_limite"
    r = reg(3, p["id"], valore=80.0, prodotto="salsiccia", durata_min=3)
    assert r.status_code == 201 and r.get_json()["registrazione"]["esito"] == "entro_limite"
    r = reg(3, FRIGO, valore=3.0)
    assert r.status_code == 201
    # un punto T2 si configura come prima (le colonne nuove si scrivono NULL)
    assert _soglia(FRIGO, {"origine": "scelta_osa", "max": 3.0, "misura": "prodotto", "motivazione": MOT}).status_code == 200


def test_interruttore_spento_valori_letti():
    import os
    vecchio = os.environ.pop(RH.T3A_VAR_SPENTO, None)
    try:
        assert RH.t3a_spenta() is False
        for v, atteso in (("1", True), ("true", True), (" SI ", True), ("on", True), ("0", False), ("", False),
                          ("no", False)):
            os.environ[RH.T3A_VAR_SPENTO] = v
            assert RH.t3a_spenta() is atteso, v
    finally:
        os.environ.pop(RH.T3A_VAR_SPENTO, None)
        if vecchio is not None:
            os.environ[RH.T3A_VAR_SPENTO] = vecchio


def test_interruttore_schema_chiede_anche_haccp_esito2(pg_haccp):  # noqa: F811
    """P2-1 (P3): le 7 colonne senza haccp_esito2 (o haccp_esito2 senza tutte le colonne) non accendono la T3a."""
    nuova = db_t2(pg_haccp, "t3asenzaesito2")
    sql(nuova, "ALTER TABLE haccp_punto ADD COLUMN tempo_min_min INTEGER, ADD COLUMN soglia_inizio NUMERIC(5,1), "
               "ADD COLUMN piano_versione_id BIGINT")
    sql(nuova, "ALTER TABLE haccp_registrazione ADD COLUMN valore_inizio NUMERIC(5,1), ADD COLUMN soglia_inizio "
               "NUMERIC(5,1), ADD COLUMN tempo_min_min INTEGER, ADD COLUMN piano_versione_id BIGINT")
    c = nuova()
    try:
        RH.t3a_azzera()
        assert RH.t3a_schema(c.cursor()) is False and RH.t3a_attiva(c.cursor()) is False
        c.cursor().execute("CREATE FUNCTION haccp_esito2(integer) RETURNS integer LANGUAGE sql AS 'SELECT 1'")
        c.cursor().execute("ALTER TABLE haccp_registrazione DROP COLUMN piano_versione_id")
        c.commit()
        RH.t3a_azzera()
        assert RH.t3a_schema(c.cursor()) is False                              # 6 colonne + haccp_esito2
        c.cursor().execute("ALTER TABLE haccp_registrazione ADD COLUMN piano_versione_id BIGINT")
        c.commit()
        RH.t3a_azzera()
        assert RH.t3a_schema(c.cursor()) is True                               # 7 colonne + haccp_esito2
    finally:
        c.close()
        RH.t3a_azzera()


def test_correzione_dopo_che_il_punto_ha_guadagnato_la_partenza(amb):
    """P2-1 (P8): gli obblighi della correzione vengono dalla soglia della RIGA corretta, non dal punto."""
    r = reg(3, ABBATTITORE, valore=8.0, durata_min=40, prodotto="ragù").get_json()   # limite senza partenza
    rid = r["registrazione"]["id"]
    _abbattitore_da_65()                                                            # il punto guadagna la partenza
    c = reg(3, ABBATTITORE, valore=9.0, durata_min=40, prodotto="ragù", valore_inizio=70.0, corregge_id=rid,
            motivo_correzione="partenza in più")
    assert c.status_code == 400 and c.get_json()["codice"] == "dati_non_validi"     # la riga non la prevede
    c = reg(3, ABBATTITORE, valore=9.0, durata_min=40, prodotto="ragù", corregge_id=rid,
            motivo_correzione="errore di battitura")
    j = c.get_json()
    assert c.status_code == 201, j
    assert j["registrazione"]["soglia"]["inizio"] is None and j["registrazione"]["valore_inizio"] is None
    assert j["registrazione"]["esito"] == "entro_limite"


def test_correzione_dopo_che_il_punto_ha_perso_la_partenza(amb):
    _abbattitore_da_65()
    r = reg(3, ABBATTITORE, valore=8.0, durata_min=40, prodotto="ragù", valore_inizio=66.0).get_json()
    rid = r["registrazione"]["id"]
    assert _soglia(ABBATTITORE, {"origine": "scelta_osa", "max": 10.0, "tempo_max_min": 90, "misura": "cuore",
                                 "motivazione": MOT}).status_code == 200            # il punto perde la partenza
    c = reg(3, ABBATTITORE, valore=9.0, durata_min=40, prodotto="ragù", corregge_id=rid,
            motivo_correzione="errore di battitura")
    assert c.status_code == 400 and c.get_json()["codice"] == "partenza_mancante"    # la riga la prevede
    c = reg(3, ABBATTITORE, valore=9.0, durata_min=40, prodotto="ragù", valore_inizio=67.0, corregge_id=rid,
            motivo_correzione="errore di battitura")
    j = c.get_json()
    assert c.status_code == 201, j
    assert j["registrazione"]["soglia"]["inizio"] == 65.0 and j["registrazione"]["valore_inizio"] == 67.0


def test_avviso_senza_partenza_spiega_come_fissarla():
    """P2-2: l'avviso dice che la partenza si fissa con la scelta dell'OSA (la stessa etichetta della pagina)."""
    import os
    import re
    tpl = open(os.path.join(os.path.dirname(RH.__file__), "..", "templates", "haccp-oggi.html"), encoding="utf-8").read()
    m = re.search(r'scelta_mia:\{it:"([^"]+)", en:"([^"]+)", es:"([^"]+)"\}', tpl)
    assert m, "etichetta scelta_mia non trovata"
    etichette = dict(zip(("it", "en", "es"), m.groups()))
    for lang, testo in RH.AVVISI["senza_partenza"].items():
        assert ("«%s»" % etichette[lang].split(" (")[0]) in testo, lang
