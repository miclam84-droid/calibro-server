"""HACCP T2 — secondo e ultimo giro della revisione interna #876 (rotte Flask VERE su Postgres VERO).

Ogni test è rosso su a43e7ac e verde dopo:
  P1   (stessa classe del giro 1: soglia o riferimento mostrato senza le sue condizioni) chiuso PER
       CLASSE: UNA funzione, haccp_libreria.riferimento(), rende una voce della libreria con valore,
       natura (mai «LEGGE» da sola; mai obbligo se la T0 dice «Matter non la chiama obbligo di legge»),
       vigenza esatta della T0, alimento, che cosa si misura, chi è obbligato, se vale per il locale e
       fonte. La usano TUTTE le uscite (scheda del punto, configurazione, JSON, PDF, CSV). Qui: la
       funzione per ogni voce mostrata × attività × lingua; un test che scorre template, script e
       codice e fallisce se un codice della T0 (CF-/RM-/MC-…) o «LEGGE» compaiono fuori da lì; un
       test che percorre TUTTO il JSON delle rotte e i file PDF/CSV e fallisce se un codice esce senza
       il riferimento completo (TEST-5: i controlli statici sono una regressione, non una prova
       d'assenza);
  P2   «mai chi ha chiuso» sulla PERSONA (cambio di ruolo, uscita e nuovo invito), anche nel DB;
       controfirma: la stessa persona non firma due volte la stessa versione, avviso sulle sue righe;
       ex membro uscito PRIMA della chiusura del locale: export 404 (mutazione N6 del verificatore);
       riferimenti tradotti in EN/ES (parole della T0 in italiano tra «»).
Usa l'ambiente di tests/test_haccp_t2_registri.py (stessi utenti, locali e punti).
"""
import json
import os
import re
import tokenize

import pytest

import haccp_libreria as LIB
import routes.registri_haccp as RH

from haccp_t2_ambiente import pg_haccp, sql  # noqa: F401
from test_haccp_t2_registri import (A, B, FRIGO, FRIGO_B, EMAIL, _get, _oggi, _post, _testo_pdf,  # noqa: F401
                                    amb, base, reg)

RADICE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CODICE_T0 = re.compile(r"\b(?:CF|RM|MC|AB|AN|UO|OF|SV|AQ|TR|CO|RG)-\d{2}\b")
LINGUE = ("it", "en", "es")
MOSTRATE = sorted({vid for c in LIB.TIPI_PUNTO.values() for vid in c["adottabili"] + c["riferimenti"]})
CHIUDI = {"azione_correttiva": "spostato in altro frigo", "decisione_prodotto": "smaltito", "quantita": "1 kg"}
# l'unico punto del codice che stampa una voce della T0
FILE_DELLA_FUNZIONE = os.path.join(RADICE, "haccp_libreria.py")
# «LEGGE» ammessa solo qui: la pagina delle norme (routes/norme.py, templates/norme-voce.html) è un'altra
# libreria, già su master e con il suo badge legato alla vigenza; fuori dal perimetro di questa PR (PROC-11)
LEGGE_ALTRA_LIBRERIA = {os.path.join(RADICE, "routes", "norme.py"), os.path.join(RADICE, "templates", "norme-voce.html")}


def _voci():
    return LIB.carica()


# ═══════════════════ P1: la funzione unica, per ogni voce mostrata ═══════════════════

@pytest.mark.parametrize("lang", LINGUE)
@pytest.mark.parametrize("attivita", sorted(LIB.ATTIVITA_LOCALE) + [None])
def test_riferimento_ha_tutte_le_condizioni_della_t0(lang, attivita):
    voci = _voci()
    vig = {"it": {"da_confermare": "vigenza da confermare", "verificata": "vigenza verificata",
                  "non_applicabile": "vigenza non applicabile"},
           "en": {"da_confermare": "in force: to be confirmed", "verificata": "in force: verified",
                  "non_applicabile": "in force: not applicable"},
           "es": {"da_confermare": "vigencia por confirmar", "verificata": "vigencia verificada",
                  "non_applicabile": "vigencia no aplicable"}}[lang]
    etichette = {"it": ("vale per: «", "si misura: «", "obbligato: ", "fonte: "),
                 "en": ("applies to: «", "measured on: «", "who is bound: ", "source: "),
                 "es": ("se aplica a: «", "se mide: «", "obligado: ", "fuente: ")}[lang]
    for vid in MOSTRATE:
        v = voci[vid]
        r = LIB.riferimento(vid, attivita, lang)
        t = r["testo"]
        assert t.startswith(vid + " «" + v["titolo"] + "»"), vid
        assert vig[v["vigenza"]] in t, (vid, lang)                              # vigenza ESATTA della T0
        assert "«%s»" % v["si_applica_a"]["prodotto"] in t, vid                 # alimento, parole della T0
        assert "«%s»" % v["si_applica_a"]["temperatura_misurata_su"] in t, vid  # misura (es. «prodotto durante il trasporto»)
        for e in etichette:
            assert e in t, (vid, lang, e)
        for f in v["fonti"]:
            assert "%s, %s" % (f["atto"].strip(), f["punto"].strip()) in t, vid
        assert "LEGGE" not in t, vid                                            # mai l'etichetta da sola
        if LIB.FRASE_NON_OBBLIGO in (v.get("note") or ""):
            assert r["natura"] == "legge_non_obbligo", vid
            assert {"it": "che Matter non chiama obbligo di legge", "en": "which Matter does not call a legal requirement",
                    "es": "que Matter no llama obligación legal"}[lang] in t, vid
            assert {"it": " · obbligo di legge · ", "en": " · legal requirement · ",
                    "es": " · obligación legal · "}[lang] not in t, vid
        # le due parti che il punto conserva nel DB sono pezzi dello stesso testo
        assert r["fonte"] in t and r["contesto"] in t


def test_natura_delle_voci_lette_dalla_t0():
    voci = _voci()
    for vid in ("RM-01", "RM-02", "RM-03", "RM-04", "RM-05", "RM-06", "MC-01", "CF-03", "CF-04"):
        assert LIB.natura(voci[vid]) == "legge_non_obbligo", vid
    for vid in ("CF-05", "CF-06", "CF-09"):
        assert LIB.natura(voci[vid]) == "obbligo_di_legge", vid
    assert LIB.natura(voci["CF-01"]) == "norma_di_legge"
    assert LIB.natura(voci["MC-02"]) == "linea_guida_ufficiale" and LIB.natura(voci["RM-07"]) == "scelta_osa"
    # chi è obbligato per i riferimenti: dove la T0 lo dice, con le sue parole; altrimenti «non indicato»
    t = LIB.riferimento("RM-01", "bar", "it")["testo"]
    assert "obbligato: chi trasporta la merce" in t and "L'Allegato C riguarda il TRASPORTO" in t
    assert "obbligato: non indicato nella libreria T0" in LIB.riferimento("MC-01", "bar", "it")["testo"]
    assert "ristorazione scolastica in Campania" in LIB.riferimento("MC-02", "bar", "it")["testo"]
    # una voce senza contesto è un riferimento, non «non applicabile al tuo tipo di attività» (P2-d giro 1)
    assert LIB.riferimento("CF-01", "bar", "it")["applicabile"] is None
    assert "riferimento: mai applicato da solo come soglia" in LIB.riferimento("CF-01", "bar", "it")["testo"]


def test_libreria_rifiuta_una_voce_mostrata_senza_condizioni_o_con_natura_contraddetta(tmp_path):
    dati = json.load(open(LIB.PERCORSO, encoding="utf-8"))
    guasti = {
        "vigenza": lambda v: v.update(vigenza=None),
        "alimento": lambda v: v["si_applica_a"].update(prodotto=""),
        "misura": lambda v: v["si_applica_a"].update(temperatura_misurata_su=None),
        "natura": lambda v: v["mappatura_contratto_cifra"].update(natura_limite="obbligo_legge"),
        "obbligato": lambda v: v.update(note="Il trasporto è libero."),
        "fonte": lambda v: v.update(fonti=[]),
    }
    for nome, guasta in guasti.items():
        d = json.loads(json.dumps(dati))
        guasta([x for x in d["voci"] if x["id"] == "RM-01"][0])
        p = tmp_path / ("lib-%s.json" % nome)
        p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        with pytest.raises(LIB.LibreriaNonValida):
            LIB.carica(str(p))


# ═══════════════════ P1: nessun'altra uscita (scansione di template, script e codice) ═══════════════════

def _file_da_scorrere():
    for cartella, estensioni in (("templates", (".html",)), ("static", (".js", ".html")), (".", (".py",)),
                                 ("routes", (".py",))):
        base_dir = os.path.join(RADICE, cartella)
        for nome in sorted(os.listdir(base_dir)):
            p = os.path.join(base_dir, nome)
            if os.path.isfile(p) and nome.endswith(estensioni):
                yield os.path.normpath(p)
    for radice, _dirs, nomi in os.walk(os.path.join(RADICE, "static")):
        for nome in nomi:
            if nome.endswith(".js") and radice != os.path.join(RADICE, "static"):
                yield os.path.join(radice, nome)


def _stringhe_python(p):
    """Le stringhe (anche docstring e f-string) di un file Python: i commenti non sono un'uscita."""
    with open(p, "rb") as f:
        for tok in tokenize.tokenize(f.readline):
            if tok.type == tokenize.STRING or tok.type == getattr(tokenize, "FSTRING_MIDDLE", -1):
                yield tok.start[0], tok.string


def test_nessun_codice_della_t0_ne_legge_fuori_dalla_funzione_unica():
    trovati = []
    for p in _file_da_scorrere():
        if p == FILE_DELLA_FUNZIONE:
            continue
        if p.endswith(".py"):
            pezzi = list(_stringhe_python(p))
        else:
            pezzi = [(i + 1, riga) for i, riga in enumerate(open(p, encoding="utf-8", errors="replace"))]
        for riga, testo in pezzi:
            if CODICE_T0.search(testo):
                trovati.append((os.path.relpath(p, RADICE), riga, "codice T0", testo.strip()[:80]))
            if "LEGGE" in testo and p not in LEGGE_ALTRA_LIBRERIA:
                trovati.append((os.path.relpath(p, RADICE), riga, "LEGGE", testo.strip()[:80]))
    assert trovati == [], trovati


def test_la_pagina_stampa_le_voci_solo_con_rif():
    """templates/haccp-oggi.html: l'oggetto «riferimento» si legge solo dentro rif(); nessun campo di
    una voce (etichetta, vigenza, fonte, contesto, titolo, valore della T0, alimento) si stampa da solo."""
    pagina = open(os.path.join(RADICE, "templates", "haccp-oggi.html"), encoding="utf-8").read()
    corpo_rif = re.search(r"function rif\(o\)\{[^\n]*\}", pagina)
    assert corpo_rif, "manca la funzione unica rif()"
    resto = pagina.replace(corpo_rif.group(0), "")
    assert ".riferimento" not in resto
    vietati = re.findall(r"\.(etichetta|vigenza|fonte|contesto|titolo|obbligato_t0|alimento|misura_t0|fonti)\b", resto)
    assert vietati == []
    assert not re.search(r"\b(v|so|pt\.soglia)\.voce\s*\+|\+\s*(v|so)\.voce\b", resto)    # niente codice incollato


def test_le_rotte_non_leggono_campi_della_t0_fuori_dalla_funzione_unica():
    """routes/registri_haccp.py: nessun accesso ai campi di una voce della T0; LIB.riferimento solo in _rif."""
    import ast
    src = open(os.path.join(RADICE, "routes", "registri_haccp.py"), encoding="utf-8").read()
    albero = ast.parse(src)
    campi = {"etichetta", "fonti", "si_applica_a", "titolo", "significato", "mappatura_contratto_cifra", "note"}
    for n in ast.walk(albero):
        if isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Constant):
            assert n.slice.value not in campi, (n.lineno, n.slice.value)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "get" and n.args \
                and isinstance(n.args[0], ast.Constant):
            assert n.args[0].value not in campi, (n.lineno, n.args[0].value)
    chiamate = [n for n in ast.walk(albero) if isinstance(n, ast.Attribute) and n.attr in ("riferimento", "scheda",
                                                                                           "fonte_testo", "contesto_testo")
                and isinstance(n.value, ast.Name) and n.value.id == "LIB"]
    assert len(chiamate) == 1                                                     # solo in _rif
    rif = [f for f in albero.body if isinstance(f, ast.FunctionDef) and f.name == "_rif"][0]
    assert chiamate[0] in list(ast.walk(rif))


# ═══════════════════ P1: tutte le uscite vere (JSON, PDF, CSV), in tre lingue ═══════════════════

CAMPI_SCIOLTI = {"fonte", "contesto", "etichetta", "titolo", "alimento", "fonte_testo", "contesto_testo",
                 "obbligato_t0", "misura_t0", "fonti", "vigenza_t0"}


def _atti():
    """Gli atti citati dalle voci mostrate (es. «DPR 26.3.1980 n. 327»): non devono uscire da soli."""
    voci = _voci()
    return {f["atto"].strip() for vid in MOSTRATE for f in voci[vid]["fonti"]}


def _cammina(x, dentro=None):
    """Percorre il JSON: ogni stringa che contiene un codice della T0, un atto citato da una voce o
    «LEGGE» deve stare dentro un oggetto «riferimento» completo (uguale a quello della funzione
    unica), oppure essere esattamente il codice nei campi «voce»/«id»; nessun campo sciolto di una
    voce (fonte, contesto, etichetta, titolo…) fuori dal riferimento."""
    errori = []
    atti = _atti()

    def giro(o, chiave, rif):
        if isinstance(o, dict):
            if "riferimento" in o and o["riferimento"] is not None:
                r = o["riferimento"]
                atteso = LIB.riferimento(r["id"], dentro, r["lingua"])
                if r != atteso:
                    errori.append(("riferimento diverso dalla funzione unica", r["id"]))
            for k, v in o.items():
                if not rif and k in CAMPI_SCIOLTI:
                    errori.append(("campo sciolto", k))
                giro(v, k, rif or k == "riferimento")
        elif isinstance(o, list):
            for v in o:
                giro(v, chiave, rif)
        elif isinstance(o, str):
            if rif:
                return
            if chiave in ("voce", "id") and CODICE_T0.fullmatch(o):
                return
            if CODICE_T0.search(o) or "LEGGE" in o or any(atto in o for atto in atti):
                errori.append((chiave, o[:100]))
    giro(x, None, False)
    return errori


def _punti_di_prova(amb):
    """Un riferimento adottato come scelta dell'OSA (CF-09) e un freezer con CF-05, oltre ai punti base."""
    r = _post("/v1/locali/1/haccp/punti", 1, {"tipo": "frigo", "nome": "Frigo ovoprodotti",
                                              "soglia": {"origine": "riferimento_osa", "voce": "CF-09",
                                                         "motivazione": "uso il riferimento del produttore"}})
    assert r.status_code == 201, r.get_json()
    pid = r.get_json()["punto"]["id"]
    reg(3, FRIGO, valore=3.0)
    reg(3, pid, valore=3.5)
    return pid


@pytest.mark.parametrize("lang", LINGUE)
def test_json_delle_rotte_nessun_codice_senza_il_riferimento_completo(amb, lang):
    _punti_di_prova(amb)
    oggi = _oggi(amb)
    q = "lang=%s" % lang
    for url in ("/v1/locali/1/haccp/oggi?" + q, "/v1/locali/1/haccp/libreria?" + q,
                "/v1/locali/1/haccp/registro?dal=%s&al=%s&%s" % (oggi, oggi, q)):
        j = _get(url, 1).get_json()
        assert _cammina(j, "panificio_pasticceria") == [], url
    lib = _get("/v1/locali/1/haccp/libreria?" + q, 1).get_json()
    n = sum(1 for t in lib["tipi"].values() for v in t["adottabili"] + t["riferimenti"] if v["riferimento"]["lingua"] == lang)
    assert n == sum(len(c["adottabili"]) + len(c["riferimenti"]) for c in LIB.TIPI_PUNTO.values())
    # e nelle risposte dei POST (punto creato, soglia cambiata, registrazione)
    r = _post("/v1/locali/1/haccp/punti?" + q, 1, {"tipo": "freezer", "nome": "Freezer 2",
                                                   "soglia": {"origine": "libreria", "voce": "CF-05"}})
    assert _cammina(r.get_json(), "panificio_pasticceria") == [] and r.get_json()["punto"]["soglia"]["riferimento"]
    assert _cammina(reg(3, FRIGO, valore=2.0).get_json(), "panificio_pasticceria") == []


def _normale(t):
    return re.sub(r"\s+", " ", t)


def test_pdf_e_csv_ogni_codice_esce_solo_dentro_il_riferimento_completo(amb):
    pid = _punti_di_prova(amb)
    oggi = _oggi(amb)
    pdf = _normale(" ".join(_testo_pdf(_get("/v1/locali/1/haccp/export.pdf?dal=%s&al=%s&lang=en" % (oggi, oggi), 1).data)))
    csv = _get("/v1/locali/1/haccp/export.csv?dal=%s&al=%s&lang=es" % (oggi, oggi), 1).data.decode("utf-8-sig")
    assert "LEGGE" not in pdf and "LEGGE" not in csv
    for nome, testo, conv in (("pdf", pdf, lambda s: _normale(RH._pdf_piano(s))), ("csv", csv, lambda s: s)):
        teste = set(re.findall(r"\b((?:CF|RM|MC|AB|AN|UO|OF|SV|AQ|TR|CO|RG)-\d{2}) «", testo))
        assert {"CF-03", "CF-09"} <= teste, nome
        resto = testo
        for vid in teste:
            completo = conv(LIB.riferimento(vid, "panificio_pasticceria", "it")["testo"])   # PDF e CSV in italiano
            assert completo in resto, (nome, vid)
            resto = resto.replace(completo, "")
        # tolti i testi completi, non resta nessun codice: nessuna voce è uscita senza le sue condizioni
        assert CODICE_T0.findall(resto) == [], (nome, CODICE_T0.findall(resto))
    assert pid


def test_pdf_la_riga_rinvia_alla_fonte_numerata(amb):
    _punti_di_prova(amb)
    oggi = _oggi(amb)
    pdf = _normale(" ".join(_testo_pdf(_get("/v1/locali/1/haccp/export.pdf?dal=%s&al=%s" % (oggi, oggi), 1).data)))
    assert "voce della libreria (fonte [1])" in pdf and "(fonte [2])" in pdf
    assert "[1] Voce della libreria CF-03" in pdf and "[2] Riferimento adottato come scelta dell'OSA" in pdf


# ═══════════════════ P2: contesto e fonte tradotti (EN, ES) ═══════════════════

def test_riferimenti_tradotti_con_le_parole_della_t0_tra_virgolette(amb):
    for lang, vig, misura, obblig in (("en", "in force: to be confirmed", "measured on: «prodotto durante il trasporto»",
                                       "who is bound: whoever transports the goods"),
                                      ("es", "vigencia por confirmar", "se mide: «prodotto durante il trasporto»",
                                       "obligado: quien transporta la mercancía")):
        lib = _get("/v1/locali/1/haccp/libreria?lang=%s" % lang, 1).get_json()
        rm = [v for v in lib["tipi"]["ricevimento_merci"]["riferimenti"] if v["id"] == "RM-01"][0]["riferimento"]
        t = rm["testo"]
        assert rm["lingua"] == lang and vig in t and misura in t and obblig in t
        assert "«DPR 26.3.1980 n. 327, art. 51 e Allegato C»" in t and "«latte pastorizzato in confezione»" in t
        assert "vigenza" not in t and "si misura" not in t and "obbligato:" not in t      # niente spiegazioni in italiano
        frigo = [p for p in _get("/v1/locali/1/haccp/oggi?lang=%s" % lang, 3).get_json()["punti"] if p["id"] == FRIGO][0]
        assert frigo["soglia"]["riferimento"]["lingua"] == lang and vig in frigo["soglia"]["riferimento"]["testo"]
        assert frigo["soglia"]["testo_misura"] == LIB.testo_misura("prodotto", lang) != LIB.testo_misura("prodotto", "it")


# ═══════════════════ P2: «mai chi ha chiuso» sulla PERSONA ═══════════════════

def _membro_attivo(nuova, uid, lid=1):
    return sql(nuova, "SELECT id FROM locale_membro WHERE locale_id = %s AND user_id = %s AND stato = 'attivo'",
               (lid, uid))[0][0]


def test_chi_ha_chiuso_non_verifica_neanche_dopo_un_cambio_di_ruolo(amb):
    psycopg2 = pytest.importorskip("psycopg2")
    nc = reg(3, FRIGO, valore=9.0).get_json()["nc"]["id"]
    assert _post("/v1/locali/1/haccp/nc/%d/chiudi" % nc, 3, CHIUDI).status_code == 200
    vecchio = _membro_attivo(amb, 3)
    assert _post("/v1/locali/1/membri/%d/ruolo" % vecchio, 1, {"ruolo": "verificatore"}).status_code == 200
    nuovo = _membro_attivo(amb, 3)
    assert nuovo != vecchio                                                # riga di appartenenza nuova
    da_ver = _get("/v1/locali/1/haccp/oggi", 3).get_json()["nc_da_verificare"]
    assert [n["chiusa_da_te"] for n in da_ver if n["id"] == nc] == [True]
    assert [n["chiusa_da_te"] for n in _get("/v1/locali/1/haccp/oggi", 4).get_json()["nc_da_verificare"]
            if n["id"] == nc] == [False]
    r = _post("/v1/locali/1/haccp/nc/%d/verifica" % nc, 3, {})
    assert r.status_code == 409 and r.get_json()["codice"] == "verifica_stessa_persona"
    with pytest.raises(psycopg2.Error) as e:                                # anche in SQL diretto
        sql(amb, "INSERT INTO haccp_nc_verifica (locale_id, nc_id, membro_id) VALUES (1, %s, %s)", (nc, nuovo))
    assert "haccp_nc_verifica_persona" in str(e.value) or "non può verificarne" in str(e.value)
    assert sql(amb, "SELECT count(*) FROM haccp_nc_verifica")[0][0] == 0
    assert _post("/v1/locali/1/haccp/nc/%d/verifica" % nc, 4, {}).status_code == 201   # un'altra persona sì


def test_chi_ha_chiuso_non_verifica_neanche_dopo_uscita_e_nuovo_invito(amb):
    psycopg2 = pytest.importorskip("psycopg2")
    nc = reg(3, FRIGO, valore=9.0).get_json()["nc"]["id"]
    assert _post("/v1/locali/1/haccp/nc/%d/chiudi" % nc, 3, CHIUDI).status_code == 200
    assert _post("/v1/locali/1/esci", 3, {}).status_code == 200
    r = _post("/v1/locali/1/inviti", 1, {"email": EMAIL[3], "ruolo": "verificatore"})
    assert r.status_code == 201, r.get_json()
    tok = r.get_json()["link"].split("#invito=")[1]
    assert _post("/v1/locali/inviti/accetta", 3, {"token": tok}).status_code in (200, 201)
    nuovo = _membro_attivo(amb, 3)
    r = _post("/v1/locali/1/haccp/nc/%d/verifica" % nc, 3, {})
    assert r.status_code == 409 and r.get_json()["codice"] == "verifica_stessa_persona"
    with pytest.raises(psycopg2.Error):
        sql(amb, "INSERT INTO haccp_nc_verifica (locale_id, nc_id, membro_id) VALUES (1, %s, %s)", (nc, nuovo))
    assert sql(amb, "SELECT count(*) FROM haccp_nc_verifica")[0][0] == 0


def test_controfirma_sulla_persona(amb):
    """Stessa classe: la stessa persona non firma due volte la stessa versione del giorno (anche con un
    altro ruolo) e l'avviso «hai registrato anche tu» conta le righe della PERSONA."""
    reg(3, FRIGO, valore=3.0)
    vecchio = _membro_attivo(amb, 3)
    assert _post("/v1/locali/1/membri/%d/ruolo" % vecchio, 1, {"ruolo": "verificatore"}).status_code == 200
    d = _get("/v1/locali/1/haccp/oggi", 3).get_json()
    r = _post("/v1/locali/1/haccp/controfirma", 3, {"giorno": d["giorno"], "impronta": d["impronta_giorno"]})
    assert r.status_code == 201 and r.get_json()["avviso_registrate_da_te"] == 1
    assert [f["mia"] for f in _get("/v1/locali/1/haccp/oggi", 3).get_json()["controfirme"]] == [True]
    assert [f["mia"] for f in _get("/v1/locali/1/haccp/oggi", 1).get_json()["controfirme"]] == [False]
    vecchio = _membro_attivo(amb, 3)
    assert _post("/v1/locali/1/membri/%d/ruolo" % vecchio, 1, {"ruolo": "titolare_osa"}).status_code == 200
    r = _post("/v1/locali/1/haccp/controfirma", 3, {"giorno": d["giorno"], "impronta": d["impronta_giorno"]})
    assert r.status_code == 200 and r.get_json()["gia_presente"] is True
    assert sql(amb, "SELECT count(*) FROM haccp_controfirma")[0][0] == 1


# ═══════════════════ P2: ex membro uscito PRIMA della chiusura (mutazione N6) ═══════════════════

def test_ex_responsabile_uscito_o_rimosso_prima_della_chiusura_non_esporta(amb):
    reg(3, FRIGO, valore=3.0)
    oggi = _oggi(amb)
    # il responsabile esce, il verificatore promosso responsabile viene poi rimosso: entrambi PRIMA
    assert _post("/v1/locali/1/esci", 2, {}).status_code == 200
    assert _post("/v1/locali/1/membri/%d/ruolo" % _membro_attivo(amb, 4), 1,
                 {"ruolo": "responsabile_haccp"}).status_code == 200
    assert _post("/v1/locali/1/membri/%d/rimuovi" % _membro_attivo(amb, 4), 1, {}).status_code == 200
    assert _post("/v1/locali/1/chiudi", 1, {"conferma_nome": "Forno A"}).status_code == 200
    assert sql(amb, "SELECT stato FROM locale_membro WHERE locale_id = 1 AND user_id = 2") == [("uscito",)]
    assert ("rimosso",) in sql(amb, "SELECT stato FROM locale_membro WHERE locale_id = 1 AND user_id = 4")
    for fmt in ("pdf", "csv"):
        url = "/v1/locali/1/haccp/export.%s?dal=%s&al=%s" % (fmt, oggi, oggi)
        assert _get(url, 1).status_code == 200                              # titolare alla chiusura
        for n in (2, 4):
            assert _get(url, n).status_code == 404, (fmt, n)
    for n in (2, 4):
        assert _get("/v1/haccp/locali-chiusi", n).get_json()["locali_chiusi"] == []
    assert sql(amb, "SELECT count(*) FROM locale_limiti WHERE chiave IN ('espersona:2', 'espersona:4')")[0][0] == 0
