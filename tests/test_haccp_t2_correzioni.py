"""HACCP T2 — correzioni del primo giro della revisione interna #876 (rotte Flask VERE su Postgres VERO).

Ogni test nasce da un difetto del rapporto (P1, P2-1 … P2-10) ed è rosso sul commit 2a28afa (o con la
mutazione indicata, dove il codice era già giusto ma mancava il test) e verde dopo:
  P1    una soglia mostrata senza le sue condizioni di validità (che cosa si misura, su quale alimento,
        chi è obbligato; CF-06/CF-09 mai «LEGGE» fuori dal loro ambito), confronto con il file T0;
  P2-1  le 4 mutazioni sopravvissute (ex membro, controfirma futura, ?giorno= futuro, «al bisogno»);
  P2-2  «tutte fatte» premuto insieme da due persone (ordine forzato con i lucchetti, TEST-3);
  P2-3  la correzione si giudica con la soglia della riga corretta;
  P2-5  «rilasciato dopo valutazione» vincolato anche nel DB;
  P2-6  export: limite di frequenza per locale (atomico, sul confine) e tetto di righe del PDF;
  P2-7  locale chiuso: export dell'ex titolare/responsabile per 5 anni (decisione del titolare, 29/12);
  P2-8  verifica della chiusura delle non conformità (chi e quando, mai chi ha chiuso);
  P2-10 «&» nel piede del PDF.
Usa l'ambiente di tests/test_haccp_t2_registri.py (stessi utenti, locali e punti).
"""
import datetime as dt
import json
import os
import re
import threading
import time

import pytest

import haccp_libreria as LIB
import routes.persone_locale as PL
import routes.registri_haccp as RH

from haccp_t2_ambiente import pg_haccp, sql  # noqa: F401
from test_haccp_t2_registri import (A, B, FREEZER, FRIGO, FRIGO_B, SANIF, _get, _oggi, _post, _testo_pdf,  # noqa: F401
                                    amb, base, chiave, reg)

T0_DOCS = "/home/claude/docs/haccp/T0-LIBRERIA-LIMITI-v1.json"     # il file della tappa T0 (fuori dal repo)


def _domani(nuova):
    return (dt.date.fromisoformat(_oggi(nuova)) + dt.timedelta(days=1)).isoformat()


def _pdf(dati):
    """Testo di tutte le pagine del PDF con gli spazi normalizzati (i Paragraph vanno a capo)."""
    return re.sub(r"\s+", " ", " ".join(_testo_pdf(dati)))


def _voci(percorso):
    return {v["id"]: v for v in json.load(open(percorso, encoding="utf-8"))["voci"]}


# ═══════════════════ P1: condizioni di validità della soglia ═══════════════════

@pytest.mark.parametrize("percorso", [LIB.PERCORSO, T0_DOCS])
def test_ogni_voce_usata_ha_le_condizioni_testuali_della_t0(percorso):
    """Ogni voce adottabile porta misura, alimento e obbligato COPIATI dalla T0 (repo: copia con md5
    controllato; docs: il file originale, se c'è su questa macchina)."""
    if not os.path.exists(percorso):
        pytest.skip("file T0 originale non presente (CI): vale la copia del repo con md5 controllato")
    t0 = _voci(percorso)
    usate = {vid for conf in LIB.TIPI_PUNTO.values() for vid in conf["adottabili"] + conf["riferimenti"]}
    adottabili = {vid for conf in LIB.TIPI_PUNTO.values() for vid in conf["adottabili"]}
    assert adottabili == set(LIB.CONTESTO)
    for vid in sorted(usate):
        assert vid in t0, vid
        sa = t0[vid]["si_applica_a"]
        t = LIB.riferimento(t0[vid], "bar", "it")["testo"]
        assert "«%s»" % sa["temperatura_misurata_su"] in t and "«%s»" % sa["prodotto"] in t, vid
        if vid in adottabili:
            ctx = LIB.CONTESTO[vid]
            assert ctx["misura_t0"] == sa["temperatura_misurata_su"], vid
            assert ctx["alimento_t0"] == sa["prodotto"], vid
            assert ctx["misura_t0"].startswith(ctx["misura"]) and ctx["misura"] in LIB.MISURE, vid
            if ctx["obbligato_t0"] is None:
                assert ctx["obbligati"] == (), vid                      # la T0 non lo dice: nessuna attività
            else:
                assert ctx["obbligato_t0"] in t0[vid][ctx["obbligato_campo"]], vid
    # le letture dichiarate (vedi haccp_libreria.CONTESTO)
    assert LIB.CONTESTO["CF-06"]["obbligati"] == ("produttore",) and LIB.CONTESTO["CF-09"]["obbligati"] == ("produttore",)
    assert "non si applica al commercio al dettaglio" in t0["CF-06"]["note"]
    assert t0["CF-09"]["significato"].startswith("Obbligo del produttore")


def test_libreria_rifiuta_condizioni_diverse_dalla_t0(tmp_path):
    dati = json.load(open(LIB.PERCORSO, encoding="utf-8"))
    for campo, nuovo in (("temperatura_misurata_su", "aria del frigo"), ("prodotto", "tutti gli alimenti")):
        d = json.loads(json.dumps(dati))
        [x for x in d["voci"] if x["id"] == "CF-03"][0]["si_applica_a"][campo] = nuovo
        p = tmp_path / ("lib-%s.json" % campo)
        p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        with pytest.raises(LIB.LibreriaNonValida):
            LIB.carica(str(p))
    d = json.loads(json.dumps(dati))
    [x for x in d["voci"] if x["id"] == "CF-09"][0]["significato"] = "Temperatura massima nel frigo del locale."
    p = tmp_path / "lib-obbligato.json"
    p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(LIB.LibreriaNonValida):
        LIB.carica(str(p))


@pytest.mark.parametrize("lid,tipo,voce", [(B, "freezer", "CF-06"), (B, "frigo", "CF-09"),
                                           (A, "freezer", "CF-06"), (A, "frigo", "CF-09"), (A, "frigo", "CF-04")])
def test_voce_fuori_ambito_mai_legge_sul_punto(amb, lid, tipo, voce):
    """CF-06 (Reg. 853, non vale per il dettaglio né per la somministrazione) e CF-09 (obbligo del
    produttore) non diventano «LEGGE · vigenza verificata» sul punto di un bar (B) o di un forno (A);
    CF-04: la T0 non dice chi è obbligato. Si adottano solo come scelta dell'OSA, con la motivazione."""
    tit = 1 if lid == A else 6
    url = "/v1/locali/%d/haccp/punti" % lid
    r = _post(url, tit, {"tipo": tipo, "nome": "Prova", "soglia": {"origine": "libreria", "voce": voce}})
    assert r.status_code == 400 and r.get_json()["codice"] == "riferimento_non_applicabile", r.get_json()
    lib = _get("/v1/locali/%d/haccp/libreria" % lid, tit).get_json()
    v = [x for x in lib["tipi"][tipo]["adottabili"] if x["id"] == voce][0]
    t = v["riferimento"]["testo"]
    assert v["applicabile"] is False and "non si applica da sola al tuo tipo di attività" in t
    assert v["misura"] == "prodotto" and "vale per: «" in t and "obbligato: " in t
    r = _post(url, tit, {"tipo": tipo, "nome": "Prova", "soglia": {"origine": "riferimento_osa", "voce": voce,
                                                                  "motivazione": "riferimento del piano, da convalidare"}})
    assert r.status_code == 201, r.get_json()
    s = r.get_json()["punto"]["soglia"]
    assert s["origine"] == "riferimento_osa" and s["voce"] == voce and s["misura"] == "prodotto"
    assert "non si applica da sola" in s["riferimento"]["testo"]
    pid = r.get_json()["punto"]["id"]
    # il PDF non la chiama mai «LEGGE» da sola
    oggi = _oggi(amb)
    pdf = _pdf(_get("/v1/locali/%d/haccp/export.pdf?dal=%s&al=%s" % (lid, oggi, oggi), tit).data)
    assert "Riferimento adottato come scelta dell'OSA" in pdf and voce in pdf and "non si applica da sola" in pdf
    # e senza motivazione, o su una voce che si applica da sola, la via «riferimento» non passa
    r = _post(url, tit, {"tipo": tipo, "nome": "Prova", "soglia": {"origine": "riferimento_osa", "voce": voce}})
    assert r.status_code == 400 and r.get_json()["codice"] == "soglia_senza_fonte"
    giusta = "CF-03" if tipo == "frigo" else "CF-05"
    r = _post(url, tit, {"tipo": tipo, "nome": "Prova", "soglia": {"origine": "riferimento_osa", "voce": giusta,
                                                                  "motivazione": "prova"}})
    assert r.status_code == 400
    assert sql(amb, "SELECT count(*) FROM haccp_punto WHERE id > 8")[0][0] == 1 and pid == 9


def test_voce_nel_suo_ambito_dice_dove_si_applica(amb):
    for lid, tit, att in ((A, 1, "commercio al dettaglio"), (B, 6, "somministrazione")):
        r = _post("/v1/locali/%d/haccp/punti" % lid, tit, {"tipo": "freezer", "nome": "Freezer surgelati",
                                                           "soglia": {"origine": "libreria", "voce": "CF-05"}})
        assert r.status_code == 201, r.get_json()
        s = r.get_json()["punto"]["soglia"]
        t = s["riferimento"]["testo"]
        assert "obbligo di legge · vigenza verificata" in t and "si applica da sola al tuo tipo di attività (%s)" % att in t
        assert s["applicabile"] is True and s["misura"] == "prodotto"
        assert "vale per: «alimenti surgelati" in t and "obbligato: " in t


def test_soglia_porta_che_cosa_si_misura_in_json_pdf_e_csv(amb):
    j = _get("/v1/locali/1/haccp/oggi", 3).get_json()
    frigo = [p for p in j["punti"] if p["id"] == FRIGO][0]["soglia"]
    assert frigo["misura"] == "prodotto" and "sonda nel prodotto" in frigo["testo_misura"]
    assert "non il display" in frigo["testo_misura"]
    assert "vale per: «alimenti deperibili con copertura o farciti con panna" in frigo["riferimento"]["testo"]
    assert "per tutta la conservazione (vendita e somministrazione)" in frigo["riferimento"]["testo"]
    r = reg(3, FRIGO, valore=3.5).get_json()["registrazione"]
    assert r["soglia"]["misura"] == "prodotto" and r["soglia"]["riferimento"] == frigo["riferimento"]
    oggi = _oggi(amb)
    pdf = _pdf(_get("/v1/locali/1/haccp/export.pdf?dal=%s&al=%s" % (oggi, oggi), 1).data)
    assert "max 4,0 °C (prodotto, con sonda) · voce della libreria (fonte [1])" in pdf
    assert "[1] Voce della libreria CF-03" in pdf
    assert "vale per: «alimenti deperibili" in pdf and "obbligato: " in pdf
    csv = _get("/v1/locali/1/haccp/export.csv?dal=%s&al=%s" % (oggi, oggi), 1).data.decode("utf-8-sig")
    import csv as csvmod
    import io
    righe = list(csvmod.reader(io.StringIO(csv), delimiter=";"))
    intest = [x for x in righe if x[0] == "n"][0]
    dato = [x for x in righe if x[0] == str(r["id"])][0]
    assert "sonda nel prodotto" in dato[intest.index("misura")]
    assert "vale per: «alimenti deperibili" in dato[intest.index("fonte_e_condizioni_soglia")]


def test_scelta_osa_dichiara_che_cosa_si_misura(amb):
    url = "/v1/locali/1/haccp/punti"
    r = _post(url, 1, {"tipo": "frigo", "nome": "Frigo bibite", "soglia": {"origine": "scelta_osa", "max": 6.0,
                                                                          "motivazione": "solo bibite chiuse"}})
    assert r.status_code == 400 and r.get_json()["codice"] == "misura_mancante"
    r = _post(url, 1, {"tipo": "frigo", "nome": "Frigo bibite", "soglia": {"origine": "scelta_osa", "max": 6.0,
                                                                          "misura": "cuore", "motivazione": "x" * 5}})
    assert r.status_code == 400 and r.get_json()["codice"] == "misura_mancante"     # non ammessa per un frigo
    r = _post(url, 1, {"tipo": "frigo", "nome": "Frigo bibite", "soglia": {"origine": "scelta_osa", "max": 6.0,
                                                                          "misura": "aria",
                                                                          "motivazione": "solo bibite chiuse"}})
    assert r.status_code == 201 and r.get_json()["punto"]["soglia"]["misura"] == "aria"
    r = _post(url, 1, {"tipo": "friggitrice", "nome": "Friggitrice 2",
                       "soglia": {"origine": "scelta_osa", "max": 24.0, "motivazione": "piano"}})
    assert r.status_code == 201 and r.get_json()["punto"]["soglia"]["misura"] == "bagno"


def test_il_database_rifiuta_una_soglia_numerica_senza_misura(amb):
    psycopg2 = pytest.importorskip("psycopg2")
    fonte = LIB.soglia_da_voce("frigo", "CF-03", tipo_attivita="panificio_pasticceria")["fonte"]
    with pytest.raises(psycopg2.Error):
        sql(amb, "INSERT INTO haccp_punto (locale_id, tipo, nome, frequenza, soglia_origine, soglia_max, libreria_voce, "
                 "fonte_testo, soglia_da, soglia_il, creato_da) VALUES (1, 'frigo', 'X', 'ogni_giorno', 'libreria', "
                 "4.0, 'CF-03', %s, 1, now(), 1)", (fonte,))
    with pytest.raises(psycopg2.Error):
        sql(amb, "INSERT INTO haccp_punto (locale_id, tipo, nome, frequenza, soglia_origine, soglia_max, "
                 "motivazione_osa, soglia_da, soglia_il, creato_da) VALUES (1, 'frigo', 'X', 'ogni_giorno', "
                 "'scelta_osa', 4.0, 'scelta interna', 1, now(), 1)")
    assert sql(amb, "SELECT count(*) FROM haccp_punto")[0][0] == 8


# ═══════════════════ P2-1: le mutazioni sopravvissute ═══════════════════

def test_ex_membro_non_legge_il_registro(amb):
    """M5: un'appartenenza chiusa (rimosso, uscito, ruolo cambiato) non legge né esporta (404)."""
    oggi = _oggi(amb)
    for stato in ("rimosso", "uscito", "ruolo_cambiato"):
        sql(amb, "UPDATE locale_membro SET stato = %s, al = now() WHERE locale_id = 1 AND user_id = 3", (stato,))
        for url in ("/v1/locali/1/haccp/oggi", "/v1/locali/1/haccp/libreria",
                    "/v1/locali/1/haccp/registro?dal=%s&al=%s" % (oggi, oggi),
                    "/v1/locali/1/haccp/export.csv?dal=%s&al=%s" % (oggi, oggi)):
            r = _get(url, 3)
            assert r.status_code == 404 and r.get_json()["codice"] == "non_trovato", (stato, url)
        assert reg(3, FRIGO, valore=3.0).status_code == 404
        sql(amb, "UPDATE locale_membro SET stato = 'attivo', al = NULL WHERE locale_id = 1 AND user_id = 3")


def test_controfirma_di_un_giorno_futuro_rifiutata_anche_dal_database(amb):
    psycopg2 = pytest.importorskip("psycopg2")
    reg(3, FRIGO, valore=3.0)
    r = _post("/v1/locali/1/haccp/controfirma", 4, {"giorno": _domani(amb), "impronta": "a" * 64})
    assert r.status_code == 400 and r.get_json()["codice"] == "dati_non_validi"           # M4
    with pytest.raises(psycopg2.Error) as e:
        sql(amb, "INSERT INTO haccp_controfirma (locale_id, giorno, membro_id, impronta, n_registrazioni, n_nc) "
                 "VALUES (1, %s, 4, %s, 0, 0)", (_domani(amb), "a" * 64))
    assert "giorno futuro" in str(e.value)
    assert sql(amb, "SELECT count(*) FROM haccp_controfirma")[0][0] == 0


def test_oggi_con_giorno_futuro_rifiutato(amb):
    r = _get("/v1/locali/1/haccp/oggi?giorno=%s" % _domani(amb), 3)                        # M9
    assert r.status_code == 400 and r.get_json()["codice"] == "periodo_non_valido"
    assert _get("/v1/locali/1/haccp/oggi?giorno=%s" % _oggi(amb), 3).status_code == 200


def test_tutte_fatte_non_tocca_i_punti_al_bisogno(amb):
    r = _post("/v1/locali/1/haccp/punti", 1, {"tipo": "sanificazione", "nome": "Cappa (quando serve)",
                                              "frequenza": "al_bisogno"})
    assert r.status_code == 201
    al_bisogno = r.get_json()["punto"]["id"]
    r = _post("/v1/locali/1/haccp/sanificazioni-fatte", 3, {"chiave": chiave()})            # M8
    assert r.status_code == 200 and r.get_json()["registrate"] == 1
    assert sql(amb, "SELECT punto_id FROM haccp_registrazione") == [(SANIF,)]
    assert al_bisogno not in [x[0] for x in sql(amb, "SELECT punto_id FROM haccp_registrazione")]


# ═══════════════════ P2-2: «tutte fatte» premuto insieme da due persone ═══════════════════

def _in_attesa(nuova, n, limite=20.0):
    fine = time.time() + limite
    while time.time() < fine:
        if sql(nuova, "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                      "AND wait_event_type = 'Lock'")[0][0] >= n:
            return True
        time.sleep(0.05)
    return False


def test_tutte_fatte_due_persone_insieme_una_riga_per_punto(amb):
    """TEST-3, ordine forzato con i lucchetti di Postgres: un'altra transazione blocca gli INSERT nel
    registro; titolare e operatore premono «tutte fatte» insieme e restano entrambi in attesa; al
    rilascio, ogni punto «ogni giorno» ha UNA registrazione (prima del fix: due)."""
    r = _post("/v1/locali/1/haccp/punti", 1, {"tipo": "sanificazione", "nome": "Pavimenti"})
    assert r.status_code == 201
    blocco = amb()
    cur = blocco.cursor()
    cur.execute("LOCK TABLE haccp_registrazione IN SHARE MODE")      # le letture passano, gli INSERT aspettano
    esiti = {}
    fili = [threading.Thread(target=lambda n=n: esiti.setdefault(n, _post("/v1/locali/1/haccp/sanificazioni-fatte", n,
                                                                       {"chiave": chiave()})))
            for n in (1, 3)]
    for f in fili:
        f.start()
    try:
        assert _in_attesa(amb, 2), "le due richieste non sono arrivate al lucchetto"
    finally:
        blocco.rollback()
        blocco.close()
    for f in fili:
        f.join(30)
    assert sorted(e.status_code for e in esiti.values()) == [200, 200]
    assert sorted(e.get_json()["registrate"] for e in esiti.values()) == [0, 2]
    assert sql(amb, "SELECT punto_id, count(*) FROM haccp_registrazione GROUP BY punto_id ORDER BY 1") == \
        [(SANIF, 1), (9, 1)]


# ═══════════════════ P2-3: correzione con la soglia della riga corretta ═══════════════════

def test_correzione_giudicata_con_la_soglia_della_riga_corretta(amb):
    psycopg2 = pytest.importorskip("psycopg2")
    r = reg(3, FRIGO, valore=9.0).get_json()["registrazione"]                  # CF-03, max 4,0 → fuori limite
    assert r["esito"] == "fuori_limite"
    assert _post("/v1/locali/1/haccp/punti/%d/soglia" % FRIGO, 1,
                 {"soglia": {"origine": "scelta_osa", "max": 10.0, "misura": "prodotto",
                             "motivazione": "solo bibite"}}).status_code == 200
    c = reg(3, FRIGO, valore=8.0, corregge_id=r["id"], motivo_correzione="errore di battitura").get_json()
    corr = c["registrazione"]
    assert corr["soglia"]["voce"] == "CF-03" and corr["soglia"]["max"] == 4.0 and corr["soglia"]["misura"] == "prodotto"
    assert corr["esito"] == "fuori_limite" and c["nc"]["stato"] == "aperta"      # 8,0 > 4,0: il limite di allora
    # il database rifiuta una correzione con la soglia ATTUALE del punto
    with pytest.raises(psycopg2.Error) as e:
        sql(amb, "INSERT INTO haccp_registrazione (locale_id, punto_id, membro_id, tipo, valore, soglia_origine, "
                 "soglia_max, motivazione_osa, misura, esito, corregge_id, motivo_correzione, chiave) "
                 "SELECT 1, 1, 3, 'temperatura', 2.0, soglia_origine, soglia_max, motivazione_osa, misura, "
                 "'entro_limite', %s, 'seconda prova', %s FROM haccp_punto WHERE id = 1", (corr["id"], chiave()))
    assert "registrazione corretta" in str(e.value)


# ═══════════════════ P2-5: rilascio vincolato nel database ═══════════════════

def test_rilascio_dopo_valutazione_vincolato_nel_database(amb):
    psycopg2 = pytest.importorskip("psycopg2")
    nc = reg(3, FRIGO, valore=9.0).get_json()["nc"]["id"]
    with pytest.raises(psycopg2.Error) as e:                         # operatore (membro 3), in SQL diretto
        sql(amb, "INSERT INTO haccp_nc_chiusura (locale_id, nc_id, membro_id, azione_correttiva, decisione_prodotto, "
                 "quantita) VALUES (1, %s, 3, 'valutato da me', 'rilasciato_dopo_valutazione', '2 kg')", (nc,))
    assert "ruolo richiesto" in str(e.value)
    r = _post("/v1/locali/1/haccp/nc/%d/chiudi" % nc, 3, {"azione_correttiva": "valutato", "quantita": "2 kg",
                                                         "decisione_prodotto": "rilasciato_dopo_valutazione"})
    assert r.status_code == 403
    r = _post("/v1/locali/1/haccp/nc/%d/chiudi" % nc, 2, {"azione_correttiva": "valutato", "quantita": "2 kg",
                                                         "decisione_prodotto": "rilasciato_dopo_valutazione"})
    assert r.status_code == 200


# ═══════════════════ P2-6: limite di frequenza e tetto degli export ═══════════════════

def _riempi_contatore(nuova, ident, conteggio, nome="esporta"):
    sql(nuova, "INSERT INTO locale_limiti (chiave, finestra, conteggio) VALUES (%s, to_timestamp(floor(extract(epoch "
               "FROM now()) / %s) * %s), %s)", ("%s:%d" % (nome, ident), PL.LIMITI[nome][1],
                                                PL.LIMITI[nome][1], conteggio))


def _contatore(nuova, chiave):
    r = sql(nuova, "SELECT conteggio FROM locale_limiti WHERE chiave = %s", (chiave,))
    return r[0][0] if r else 0


def test_export_limite_di_frequenza_per_locale(amb):
    """Tetto del LOCALE (30/ora): conta solo i ruoli senza quota riservata (operatore, verificatore,
    consulente). Oltre: 429 senza incremento, e nemmeno il contatore della persona si muove (stessa
    transazione annullata). Titolare e responsabile HACCP non lo consumano e non ne sono bloccati."""
    oggi = _oggi(amb)
    limite = PL.LIMITI["esporta"][0]
    _riempi_contatore(amb, A, limite - 1)
    url = "/v1/locali/1/haccp/export.csv?dal=%s&al=%s" % (oggi, oggi)
    assert _get(url, 5).status_code == 200                                     # l'ultimo ammesso (29 → 30)
    r = _get(url, 3)
    assert r.status_code == 429 and r.get_json()["codice"] == "troppi_tentativi"
    assert _get(url.replace("csv", "pdf"), 4).status_code == 429
    assert _contatore(amb, "esporta:1") == limite                               # niente oltre
    assert _contatore(amb, "espersona:3") == 0 and _contatore(amb, "espersona:4") == 0   # atomico: annullato
    assert _get(url, 1).status_code == 200 and _get(url.replace("csv", "pdf"), 2).status_code == 200   # quota riservata
    assert _contatore(amb, "esporta:1") == limite and _contatore(amb, "espersona:1") == 1
    assert _get("/v1/locali/2/haccp/export.csv?dal=%s&al=%s" % (oggi, oggi), 6).status_code == 200    # B non c'entra
    # chi non è del locale non consuma il limite di quel locale (né il suo personale)
    assert _get("/v1/locali/2/haccp/export.csv?dal=%s&al=%s" % (oggi, oggi), 1).status_code == 404
    assert _contatore(amb, "esporta:2") == 0 and _contatore(amb, "espersona:1") == 1


def test_export_limite_per_persona_il_consulente_non_blocca_il_titolare(amb):
    """Secondo giro #876 (P2): un consulente che esporta di continuo si ferma al SUO tetto (10/ora) e
    il titolare continua a esportare. Il tetto personale vale anche per titolare e responsabile."""
    oggi = _oggi(amb)
    url = "/v1/locali/1/haccp/export.csv?dal=%s&al=%s" % (oggi, oggi)
    per_persona = PL.LIMITI["espersona"][0]
    assert per_persona < PL.LIMITI["esporta"][0]
    for _ in range(per_persona):
        assert _get(url, 5).status_code == 200
    r = _get(url, 5)
    assert r.status_code == 429 and r.get_json()["codice"] == "troppi_tentativi"
    assert _contatore(amb, "espersona:5") == per_persona and _contatore(amb, "esporta:1") == per_persona
    assert _get(url, 3).status_code == 200                                     # un operatore non è bloccato
    _riempi_contatore(amb, 1, per_persona - 1, "espersona")                    # il titolare: 9 export già fatti
    assert _get(url, 1).status_code == 200                                     # non bloccato dal consulente (9 → 10)
    assert _get(url, 1).status_code == 429                                     # ma ha anche lui il suo tetto
    assert _contatore(amb, "espersona:1") == per_persona and _contatore(amb, "esporta:1") == per_persona + 1


def test_export_limite_sul_confine_sotto_concorrenza(amb):
    """TEST-3: due export simultanei sull'ultimo posto del locale → uno passa, l'altro 429 (e il suo
    contatore personale non si muove)."""
    oggi = _oggi(amb)
    _riempi_contatore(amb, A, PL.LIMITI["esporta"][0] - 1)
    blocco = amb()
    cur = blocco.cursor()
    cur.execute("SELECT conteggio FROM locale_limiti WHERE chiave = 'esporta:1' FOR UPDATE")
    esiti = {}
    url = "/v1/locali/1/haccp/export.csv?dal=%s&al=%s" % (oggi, oggi)
    fili = [threading.Thread(target=lambda n=n: esiti.setdefault(n, _get(url, n))) for n in (3, 5)]
    for f in fili:
        f.start()
    try:
        assert _in_attesa(amb, 2)
    finally:
        blocco.rollback()
        blocco.close()
    for f in fili:
        f.join(30)
    assert sorted(e.status_code for e in esiti.values()) == [200, 429]
    assert _contatore(amb, "esporta:1") == PL.LIMITI["esporta"][0]
    assert sorted((_contatore(amb, "espersona:3"), _contatore(amb, "espersona:5"))) == [0, 1]


def test_export_tetto_di_righe_dichiarato(amb, monkeypatch):
    monkeypatch.setattr(RH, "MAX_RIGHE_PDF", 5)
    for i in range(6):
        reg(3, FREEZER, valore=-20.0)
    oggi = _oggi(amb)
    r = _get("/v1/locali/1/haccp/export.pdf?dal=%s&al=%s" % (oggi, oggi), 1)
    assert r.status_code == 400 and r.get_json()["codice"] == "periodo_troppo_grande"
    assert "3.000" in r.get_json()["errore"]
    assert _get("/v1/locali/1/haccp/export.csv?dal=%s&al=%s" % (oggi, oggi), 1).status_code == 200
    assert RH.MAX_RIGHE_CSV == RH.MAX_RIGHE_PERIODO


def test_tetto_pdf_vero_dichiarato_nei_testi():
    assert RH.MAX_RIGHE_PDF == 3000 and "3.000" in RH._TESTI_T2["periodo_troppo_grande"]["it"]


# ═══════════════════ P2-7: locale chiuso, export dell'ex titolare (decisione del titolare, 29/12) ═══

def _chiudi_locale_a(nuova):
    r = _post("/v1/locali/1/chiudi", 1, {"conferma_nome": "Forno A"})
    assert r.status_code == 200, r.get_json()


def test_locale_chiuso_ex_titolare_e_responsabile_esportano_per_5_anni(amb):
    reg(3, FRIGO, valore=3.0)
    oggi = _oggi(amb)
    _chiudi_locale_a(amb)
    pdf = "/v1/locali/1/haccp/export.pdf?dal=%s&al=%s" % (oggi, oggi)
    csv = "/v1/locali/1/haccp/export.csv?dal=%s&al=%s" % (oggi, oggi)
    for n in (1, 2):                                                   # titolare e responsabile alla chiusura
        assert _get(pdf, n).status_code == 200 and _get(csv, n).status_code == 200
        el = _get("/v1/haccp/locali-chiusi", n).get_json()
        assert [l["id"] for l in el["locali_chiusi"]] == [1] and el["anni_dopo_la_chiusura"] == 5
    for n in (3, 4, 5, 6, 7):                                          # operatore, verificatore, consulente, estranei
        assert _get(csv, n).status_code == 404
        assert _get("/v1/haccp/locali-chiusi", n).get_json()["locali_chiusi"] == []
    # solo l'export: niente pagina, niente registro JSON, niente scritture
    assert _get("/v1/locali/1/haccp/oggi", 1).status_code == 404
    assert _get("/v1/locali/1/haccp/registro?dal=%s&al=%s" % (oggi, oggi), 1).status_code == 404
    assert reg(1, FRIGO, valore=3.0).status_code == 404
    assert _post("/v1/locali/1/haccp/punti", 1, {"tipo": "sanificazione", "nome": "X"}).status_code == 404
    # dopo 5 anni dalla chiusura, più niente
    sql(amb, "UPDATE locale SET chiuso_il = now() - interval '5 years 1 day' WHERE id = 1")
    assert _get(csv, 1).status_code == 404
    assert _get("/v1/haccp/locali-chiusi", 1).get_json()["locali_chiusi"] == []


# ═══════════════════ P2-8: verifica della chiusura delle non conformità ═══════════════════

def test_verifica_della_chiusura_chi_e_quando_mai_chi_ha_chiuso(amb):
    psycopg2 = pytest.importorskip("psycopg2")
    nc1 = reg(3, FRIGO, valore=9.0).get_json()["nc"]["id"]
    nc2 = reg(3, FRIGO, valore=9.5).get_json()["nc"]["id"]
    url = "/v1/locali/1/haccp/nc/%d/verifica"
    r = _post(url % nc1, 4, {})
    assert r.status_code == 409 and r.get_json()["codice"] == "nc_non_chiusa"
    chiudi = {"azione_correttiva": "spostato in altro frigo", "decisione_prodotto": "smaltito", "quantita": "1 kg"}
    assert _post("/v1/locali/1/haccp/nc/%d/chiudi" % nc1, 3, chiudi).status_code == 200
    assert _post("/v1/locali/1/haccp/nc/%d/chiudi" % nc2, 1, chiudi).status_code == 200
    da_ver = _get("/v1/locali/1/haccp/oggi", 4).get_json()["nc_da_verificare"]
    assert sorted(n["id"] for n in da_ver) == [nc1, nc2]
    assert _get("/v1/locali/1/haccp/oggi", 3).get_json()["nc_da_verificare"] == []      # l'operatore non verifica
    for n, atteso in ((3, 403), (5, 403), (2, 403), (6, 404)):
        assert _post(url % nc1, n, {}).status_code == atteso, n
    r = _post(url % nc2, 1, {})                                            # il titolare l'ha chiusa: un altro verifica
    assert r.status_code == 409 and r.get_json()["codice"] == "verifica_stessa_persona"
    r = _post(url % nc1, 4, {"nota": "frigo 2 controllato, prodotto smaltito"})
    assert r.status_code == 201
    v = r.get_json()["nc"]
    assert v["verificata"] is True and v["verificata_da"]["ruolo"] == "verificatore" and v["verificata_il"]
    assert _post(url % nc1, 1, {}).status_code == 409                      # una sola verifica
    assert _post(url % nc2, 4, {}).status_code == 201
    oggi = _oggi(amb)
    pdf = _pdf(_get("/v1/locali/1/haccp/export.pdf?dal=%s&al=%s" % (oggi, oggi), 1).data)
    assert "Verifica della chiusura" in pdf and "frigo 2 controllato" in pdf
    csv = _get("/v1/locali/1/haccp/export.csv?dal=%s&al=%s" % (oggi, oggi), 1).data.decode("utf-8-sig")
    assert "nc_verificata_da" in csv and "Verificatore" in csv
    # il database: chi ha chiuso non verifica, l'operatore non verifica, niente si cambia
    nc3 = reg(3, FRIGO, valore=9.9).get_json()["nc"]["id"]
    assert _post("/v1/locali/1/haccp/nc/%d/chiudi" % nc3, 3, chiudi).status_code == 200
    for membro in (3, 2):
        with pytest.raises(psycopg2.Error):
            sql(amb, "INSERT INTO haccp_nc_verifica (locale_id, nc_id, membro_id) VALUES (1, %s, %s)", (nc3, membro))
    with pytest.raises(psycopg2.Error):
        sql(amb, "UPDATE haccp_nc_verifica SET nota = 'cambiata'")


def test_verifica_non_cambia_l_impronta_del_giorno(amb):
    nc = reg(3, FRIGO, valore=9.0).get_json()["nc"]["id"]
    _post("/v1/locali/1/haccp/nc/%d/chiudi" % nc, 3, {"azione_correttiva": "spostato", "decisione_prodotto": "nessun_prodotto"})
    prima = _get("/v1/locali/1/haccp/oggi", 4).get_json()["impronta_giorno"]
    assert _post("/v1/locali/1/haccp/nc/%d/verifica" % nc, 4, {}).status_code == 201
    assert _get("/v1/locali/1/haccp/oggi", 4).get_json()["impronta_giorno"] == prima


# ═══════════════════ P2-10: «&» nel piede del PDF ═══════════════════

def test_piede_del_pdf_con_la_e_commerciale(amb):
    sql(amb, "UPDATE locale SET nome = 'Bar & Forno <Uno>' WHERE id = 1")
    reg(3, FRIGO, valore=3.0)
    oggi = _oggi(amb)
    r = _get("/v1/locali/1/haccp/export.pdf?dal=%s&al=%s" % (oggi, oggi), 1)
    pagine = [re.sub(r"\s+", " ", t) for t in _testo_pdf(r.data)]
    assert pagine and all("Bar & Forno <Uno> · pagina" in t for t in pagine), pagine[0][-300:]
    assert not any("&amp;" in t or "&lt;" in t for t in pagine)
