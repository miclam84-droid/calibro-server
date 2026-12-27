"""Pagina «Norme» (HACCP), dati: data/normativa/normativa.json.

Unione dei due file di ricerca del 27/12/2026 (Italia + UE, 64 voci; Spagna, Regno Unito,
Irlanda, USA, 67 voci) con uno schema solo. Il test valida OGNI voce: campi obbligatori, url
https senza segnaposto, obbligo e stato di verifica nelle liste chiuse, nessuna voce senza url,
nessuna voce «NON TROVATO», scadenze delle ordinanze coerenti con il testo della vigenza, stato di
verifica mai più forte della nota originale. Nessuna rete, nessun database."""
import datetime
import json
import os
import re
from urllib.parse import urlparse

import pytest

from routes import norme as N

RADICE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(RADICE, "data", "normativa", "normativa.json"), encoding="utf-8") as _f:
    DATI = json.load(_f)
VOCI = DATI["voci"]
IDS = [v["id"] for v in VOCI]

OBBLIGATORI = ("id", "paese", "ambito", "tema", "titolo", "atto", "sintesi", "obbligo",
               "vigenza", "url", "stato_verifica")
CAMPI = set(OBBLIGATORI) | {"area", "data", "articoli", "sintesi_lingua_locale", "lingua_locale",
                            "scadenza", "nota_verifica", "stato_vigenza", "abrogato_da",
                            # scheda dell'atto (revisore esterno 27/12 sera, PR norme-ritocchi)
                            "destinatari", "data_pubblicazione", "entrata_in_vigore", "modificato_da",
                            "sostituito_da", "sostituisce", "abrogato_dal", "pubblicazione_di"}


def test_intestazione_della_raccolta():
    assert DATI["versione"] == 1
    assert datetime.date.fromisoformat(DATI["aggiornato_il"]) == datetime.date(2026, 12, 27)
    assert len(VOCI) == 130                       # 64 + 67 - 1 NON TROVATO
    assert [e["id"] for e in DATI["esclusi"]] == ["GB-23"]
    assert len(set(IDS)) == len(IDS)


def test_conteggi_per_paese():
    conta = {}
    for v in VOCI:
        conta[v["paese"]] = conta.get(v["paese"], 0) + 1
    assert conta == {"UE": 11, "IT": 53, "ES": 19, "GB": 22, "IE": 10, "US": 15}


@pytest.mark.parametrize("v", VOCI, ids=IDS)
def test_ogni_voce_valida(v):
    assert set(v) == CAMPI, set(v) ^ CAMPI
    for k in OBBLIGATORI:
        assert isinstance(v[k], str) and v[k].strip(), k
    assert v["paese"] in N.PAESI
    assert v["ambito"] in N.AMBITI
    assert v["tema"] in N.TEMI
    assert v["obbligo"] in N.OBBLIGHI
    assert v["stato_verifica"] in N.STATI
    for k in ("area", "data", "articoli", "sintesi_lingua_locale", "nota_verifica"):
        assert v[k] is None or (isinstance(v[k], str) and v[k].strip() not in ("", "-", "—")), k
    if v["data"] is not None:
        assert re.fullmatch(r"\d{4}(-\d{2}-\d{2})?", v["data"]), v["data"]


@pytest.mark.parametrize("v", VOCI, ids=IDS)
def test_url_https_vero(v):
    u = v["url"]
    assert u.startswith("https://"), u
    assert not re.search(r"\s", u)
    assert urlparse(u).netloc and "." in urlparse(u).netloc
    assert "xxx" not in u.lower() and "-xx-" not in u.lower(), "url segnaposto: %s" % u


def test_nessuna_voce_non_trovata():
    """Lo stato e la nota di verifica non dicono mai NON TROVATO (la sintesi può dire che un
    singolo dettaglio non è stato trovato, es. GB-17: è un limite dichiarato, non la voce)."""
    for v in VOCI:
        assert "NON TROVATO" not in (v["stato_verifica"] + " " + (v["nota_verifica"] or "")).upper(), v["id"]


def test_url_segnaposto_del_sorgente_sostituito():
    v = next(x for x in VOCI if x["id"] == "it-er-lr-9-2025")
    assert v["url"].startswith("https://demetra.regione.emilia-romagna.it/")


@pytest.mark.parametrize("v", VOCI, ids=IDS)
def test_lingua_locale(v):
    attesa = {"ES": "es", "GB": "en", "IE": "en", "US": "en"}.get(v["paese"])
    assert v["lingua_locale"] == attesa
    if attesa:
        assert v["sintesi_lingua_locale"], "atto estero senza sintesi in lingua locale"
    else:
        assert v["sintesi_lingua_locale"] is None


@pytest.mark.parametrize("v", VOCI, ids=IDS)
def test_stato_mai_piu_forte_della_nota(v):
    """Lettura prudente: se la nota originale dice SOLO FONTE SECONDARIA (anche per una parte)
    lo stato è SOLO_FONTE_SECONDARIA; se dice copia non ufficiale, lo stato non è VERIFICATO."""
    nota = v["nota_verifica"] or ""
    if "SOLO FONTE SECONDARIA" in nota.upper():
        assert v["stato_verifica"] == "SOLO_FONTE_SECONDARIA"
    if "copia non ufficiale" in nota.lower():
        assert v["stato_verifica"] != "VERIFICATO"
    if re.search(r"\b(decreto|testo) non letto", nota, re.I):
        assert v["stato_verifica"] == "SOLO_FONTE_SECONDARIA"
    # legenda della ricerca estera: testo dell'atto non letto = SOLO FONTE SECONDARIA (es. ES-17)
    if re.search(r"testo[^;)]*non lett", v["vigenza"], re.I):
        assert v["stato_verifica"] == "SOLO_FONTE_SECONDARIA", v["vigenza"]


def _data_da_vigenza(testo):
    m = re.search(r"(?:fino al|scaduta il)\s+(\d{1,2})\.(\d{1,2})\.(\d{4})", testo)
    return datetime.date(int(m.group(3)), int(m.group(2)), int(m.group(1))).isoformat() if m else None


@pytest.mark.parametrize("v", VOCI, ids=IDS)
def test_scadenza_solo_per_ordinanze_e_coerente(v):
    if v["obbligo"] != "ORDINANZA TEMPORANEA":
        assert v["scadenza"] is None
    else:
        assert v["scadenza"] == _data_da_vigenza(v["vigenza"]), v["vigenza"]


def test_ordinanze_censite():
    ordd = {v["id"]: v["scadenza"] for v in VOCI if v["obbligo"] == "ORDINANZA TEMPORANEA"}
    assert ordd == {"it-er-ord-71-2026": "2027-05-31", "it-com-ostellato-ord-26-2025": "2025-09-30",
                    "it-com-rimini-2023": "2024-05-31", "it-com-piano-sorrento-ord-33-2026": None,
                    "it-com-napoli-epatite-2026": None}


def test_regionali_e_comunali_hanno_area():
    for v in VOCI:
        if v["ambito"] in ("regionale", "comunale", "statale"):
            assert v["area"], v["id"]
        if v["ambito"] in ("UE", "nazionale", "federale"):
            assert v["area"] is None, v["id"]


def test_ogni_valore_ha_etichetta_in_tre_lingue():
    for tabella, chiavi in ((N.PAESE_NOME, N.PAESI), (N.OBBLIGO_NOME, N.OBBLIGHI), (N.STATO_NOME, N.STATI),
                            (N.TEMA_NOME, N.TEMI), (N.AMBITO_NOME, N.AMBITI), (N.LIMITI, N.PAESI)):
        for k in chiavi:
            assert set(tabella[k]) == set(N.LINGUE) and all(tabella[k][l] for l in N.LINGUE), k
    for k, d in N.T.items():
        assert set(d) == set(N.LINGUE), k


# ── vigenza strutturata (revisione interna PR #868, D1/D2) ─────────────────────────────

VIGENZE = ("in_vigore", "vigenza_da_verificare", "vigenza_controversa", "revoca_non_verificata",
           "scaduta", "abrogato", "proposta")


@pytest.mark.parametrize("v", VOCI, ids=IDS)
def test_stato_vigenza_coerente_con_il_testo(v):
    sv, testo = v["stato_vigenza"], v["vigenza"]
    assert sv in VIGENZE and sv in N.VIGENZE
    # abrogato_da obbligatorio per le abrogate; ammesso anche con vigenza controversa (DPR 327/1980 art. 31:
    # abrogato dal D.Lgs 27/2021 con clausola di salvezza, sopravvivenza controversa)
    if sv == "abrogato":
        assert v["abrogato_da"] is not None
    if v["abrogato_da"] is not None:
        assert sv in ("abrogato", "vigenza_controversa"), v["id"]
    if sv == "abrogato":
        assert v["abrogato_da"].strip()
    if re.match(r"\s*(abrogat|revocat)", testo, re.I):
        assert sv in ("abrogato", "vigenza_controversa"), testo
    if "controvers" in testo.lower():
        assert sv == "vigenza_controversa"
    if re.search(r"non verificat|non ricontrollat", testo, re.I):
        assert sv != "in_vigore", testo
    if re.match(r"\s*scaduta il", testo, re.I):
        assert sv == "scaduta"
    if v["scadenza"] and v["scadenza"] < DATI["aggiornato_il"]:
        assert sv == "scaduta"


def test_vigenze_decise():
    sv = {v["id"]: v["stato_vigenza"] for v in VOCI}
    da = {v["id"]: v["abrogato_da"] for v in VOCI}
    for vid in ("ES-13", "ES-14", "ES-15"):
        assert sv[vid] == "abrogato" and da[vid].startswith("RD 1021/2022")
    assert sv["ES-16"] == "abrogato" and da["ES-16"].startswith("RD 109/2010")
    assert sv["GB-03"] == "abrogato" and da["GB-03"].startswith("Food Safety and Hygiene (England) Regulations 2013")
    assert sv["it-dpr-327-1980-art31"] == "vigenza_controversa"
    assert sv["it-cam-dd-110-2018"] == "vigenza_controversa"       # Regione: vigente; CdS: illegittimo
    assert sv["it-om-12-05-1992"] == "vigenza_da_verificare"
    assert sv["it-sar-dgr-4-14-2005"] == "proposta"
    assert sv["it-com-napoli-epatite-2026"] == sv["it-com-piano-sorrento-ord-33-2026"] == "revoca_non_verificata"
    assert sv["it-er-ord-71-2026"] == "in_vigore" and sv["ue-reg-852-2004"] == "in_vigore"
    assert [v["id"] for v in VOCI if v["stato_vigenza"] == "abrogato"] == ["ES-13", "ES-14", "ES-15", "ES-16", "GB-03"]


def test_es17_solo_fonte_secondaria():
    assert next(v for v in VOCI if v["id"] == "ES-17")["stato_verifica"] == "SOLO_FONTE_SECONDARIA"


# ── sintesi in lingua locale mai più forti dell'italiano (D6) ─────────────────────────

MODALI = re.compile(r"\b(must|shall|required|requirement|debe|deben|obligatori[oa]s?)\b", re.I)
OBBLIGO_IT = re.compile(r"obblig|\bdeve\b|\bdevono\b|\bDEVE\b|vietat|reato", re.I)


@pytest.mark.parametrize("v", [v for v in VOCI if v["obbligo"] == "LINEA GUIDA UFFICIALE" and v["sintesi_lingua_locale"]],
                         ids=lambda v: v["id"])
def test_linee_guida_locali_senza_obblighi_non_presenti_in_italiano(v):
    loc = v["sintesi_lingua_locale"]
    if loc.startswith("Food Code model:"):
        return                                   # citazione esplicita del modello federale
    if not OBBLIGO_IT.search(v["sintesi"]):
        assert not MODALI.search(loc), (v["id"], loc)


def test_sintesi_locali_corrette():
    loc = {v["id"]: v["sintesi_lingua_locale"] for v in VOCI}
    assert "must" not in loc["GB-17"] and N.NT["en"] in loc["GB-17"]
    assert "prepacked for direct sale" in loc["IE-01"]
    assert "proveedor" in loc["ES-02"]
    assert "una sola vez" in loc["ES-06"]
    assert "Exempt" in loc["GB-02"] or "exempt" in loc["GB-02"]
    assert "14 allergens" not in loc["GB-10"]
    for i in ("US-01", "US-02", "US-03", "US-04", "US-05", "US-06", "US-07"):
        assert loc[i].startswith("Food Code model:"), i


# ── ritocchi del revisore esterno (27/12 sera) e della verifica interna della #868 ────────

DATA_O_ANNO = re.compile(r"\d{4}(-\d{2}-\d{2})?")


@pytest.mark.parametrize("v", VOCI, ids=IDS)
def test_campi_della_scheda_validi(v):
    """destinatari {it,en,es} o null; date ISO (o anno) o null; atti collegati [{atto, dal}] o null.
    null = non indicato nei dati di ricerca (la pagina scrive «non indicato»): niente valori inventati."""
    d = v["destinatari"]
    assert d is None or (set(d) == set(N.LINGUE) and all(isinstance(d[l], str) and d[l].strip() for l in N.LINGUE))
    if d:
        assert d["en"] != d["it"] and d["es"] != d["it"], v["id"]
    for k in ("data_pubblicazione", "entrata_in_vigore", "abrogato_dal"):
        assert v[k] is None or DATA_O_ANNO.fullmatch(v[k]), (k, v[k])
        if v[k] and len(v[k]) == 10:
            datetime.date.fromisoformat(v[k])
    for k in ("modificato_da", "sostituito_da", "sostituisce"):
        lista = v[k]
        assert lista is None or (isinstance(lista, list) and lista), k
        for a in lista or []:
            assert {"atto", "dal"} <= set(a) <= {"atto", "dal", "articoli"} and a["atto"].strip(), a
            # niente frammenti italiani nel nome dell'atto («(art. 2 sostituito)»): gli articoli in «articoli»
            assert not re.search(r"sostituit|modificat|abrogat|\(artt?\.", a["atto"]), a
            assert a["dal"] is None or DATA_O_ANNO.fullmatch(a["dal"]), a
    if v["abrogato_dal"]:
        assert v["stato_vigenza"] in ("abrogato", "vigenza_controversa")


@pytest.mark.parametrize("v", VOCI, ids=IDS)
def test_abrogato_da_senza_data_dentro(v):
    """P2 #868: la data dell'abrogazione sta in abrogato_dal (formattata per lingua), non nel testo."""
    if v["abrogato_da"]:
        assert not re.search(r"\(dal |\d{2}/\d{2}/\d{4}", v["abrogato_da"]), v["abrogato_da"]


def test_abrogazioni_con_data_separata():
    a = {v["id"]: (v["abrogato_da"], v["abrogato_dal"]) for v in VOCI if v["abrogato_da"]}
    assert a == {"ES-13": ("RD 1021/2022", "2022-12-22"), "ES-14": ("RD 1021/2022", "2022-12-22"),
                 "ES-15": ("RD 1021/2022", "2022-12-22"), "ES-16": ("RD 109/2010", "2010"),
                 "GB-03": ("Food Safety and Hygiene (England) Regulations 2013, Sch. 9", "2013-12-31"),
                 "it-dpr-327-1980-art31": ("D.Lgs 27/2021", "2021-03-26")}           # vigenza controversa


def test_atti_esteri_senza_frammenti_italiani():
    """P2 #868: l'atto US-01 non porta più «(modello; vincolante solo dove adottato)»; il carattere di
    modello è nei destinatari, nelle tre lingue."""
    voci = {v["id"]: v for v in VOCI}
    assert voci["US-01"]["atto"] == "FDA Food Code 2026"
    for v in VOCI:
        if v["paese"] in ("ES", "GB", "IE", "US"):
            assert not re.search(r"\b(modello|vincolante|come modificato|che abroga|edizione|del \d)", v["atto"]), v["atto"]
    for i in ("US-01", "US-02", "US-03", "US-04", "US-05", "US-06", "US-07"):
        d = voci[i]["destinatari"]
        assert "modello federale" in d["it"] and "federal model" in d["en"] and "modelo federal" in d["es"], i


ORDINANZE = ("it-er-ord-71-2026", "it-com-ostellato-ord-26-2025", "it-com-rimini-2023",
             "it-com-piano-sorrento-ord-33-2026", "it-com-napoli-epatite-2026")


@pytest.mark.parametrize("vid", ORDINANZE)
def test_ordinanze_con_destinatari_e_territorio(vid):
    """Ogni ordinanza dice a chi e dove si applica: nessuna generalizzazione a tutti i pubblici
    esercizi italiani. La scadenza resta nel suo campo (test_scadenza_solo_per_ordinanze_e_coerente)."""
    v = next(x for x in VOCI if x["id"] == vid)
    d = v["destinatari"]
    assert d, vid
    assert "solo" in d["it"].lower() and "only" in d["en"].lower() and "solo" in d["es"].lower(), d
    luogo = "Emilia-Romagna" if vid == "it-er-ord-71-2026" else v["area"].split("Comune di ")[1].split(" (")[0]
    assert luogo in d["it"] and luogo in v["sintesi"], (luogo, vid)
    assert re.search(r"\bsol[oe]\b|valida solo", v["sintesi"]), v["sintesi"]


def test_ordinanza_er_non_vale_per_tutti_i_pubblici_esercizi():
    v = next(x for x in VOCI if x["id"] == "it-er-ord-71-2026")
    assert "Non vale per tutti i pubblici esercizi" in v["sintesi"]
    assert "non tutti i pubblici esercizi" in v["destinatari"]["it"]
    assert v["data_pubblicazione"] == "2026-06-01" and v["scadenza"] == "2027-05-31"
    assert v["entrata_in_vigore"] is None          # non indicata nei documenti di ricerca: non si inventa


def test_l75_chiusura_solo_nei_casi_gravi_o_di_recidiva():
    """La L. 75/2026 non prevede la chiusura come sanzione automatica (Normattiva, art. 1: 517-octies
    e 518.1 c.p., letti il 27.12.2026)."""
    v = next(x for x in VOCI if x["id"] == "it-l-75-2026")
    s = v["sintesi"]
    assert "chiusura temporanea del locale fino a 3 mesi" not in s
    assert "non è automatica" in s and "particolare gravità" in s and "recidiva specifica" in s
    assert "da 5 giorni a 3 mesi" in s and "da 1 a 12 mesi" in s and "518.1" in s
    assert v["url"].startswith("https://www.normattiva.it/") and v["entrata_in_vigore"] == "2026-05-29"
    assert v["data_pubblicazione"] == "2026-05-14"


def test_rintracciabilita_6000_48000_solo_sull_atto_giusto():
    """6.000-48.000 € = D.Lgs 190/2006 art. 2 come sostituito dalla L. 75/2026 art. 8 (letto sulla GU
    n. 110 del 14.5.2026; Normattiva non mostrava l'art. 8). Non va attribuito alla L. 75/2026 in sé."""
    con = [v["id"] for v in VOCI if "6.000-48.000" in v["sintesi"]]
    assert con == ["it-dlgs-190-2006-art2"]
    v = next(x for x in VOCI if x["id"] == "it-dlgs-190-2006-art2")
    assert "D.Lgs 5 aprile 2006, n. 190, art. 2" in v["atto"] and "L. 75/2026 art. 8" in v["atto"]
    assert v["modificato_da"] == [{"atto": "L. 75/2026, art. 8", "dal": "2026-05-29"}]
    if v["stato_verifica"] == "VERIFICATO":
        assert "Gazzetta Ufficiale n. 110 del 14.5.2026" in v["nota_verifica"]
        assert v["url"].startswith("https://www.gazzettaufficiale.it/")
    else:
        assert v["stato_verifica"] == "SOLO_FONTE_SECONDARIA"


def test_es02_trattamenti_specifici_con_condizioni_ed_eccezioni():
    v = next(x for x in VOCI if x["id"] == "ES-02")
    assert "trattamenti di congelamento specifici" in v["sintesi"] and "condizioni ed eccezioni" in v["sintesi"]
    assert "tratamientos de congelación específicos" in v["sintesi_lingua_locale"]
    assert "condiciones y excepciones" in v["sintesi_lingua_locale"]
    assert "congelamento obbligatorio" not in v["titolo"]
    assert "acquacoltura" in v["sintesi"] and "60 °C" in v["sintesi"]


@pytest.mark.parametrize("v", VOCI, ids=IDS)
def test_nessun_non_trovato_nelle_sintesi(v):
    """Stesso principio dei limiti: «nessuna disposizione specifica individuata nella ricerca
    effettuata (27/12/2026); verifica da completare», mai «non trovato» (che fa pensare all'assenza)."""
    for testo in (v["sintesi"], v["sintesi_lingua_locale"] or ""):
        assert not re.search(r"non trovat|not found|no se ha encontrado", testo, re.I), (v["id"], testo)


def test_sintesi_riformulate_con_la_formula():
    voci = {v["id"]: v for v in VOCI}
    assert N.NT["it"] in voci["it-sar-dgr-4-14-2005"]["sintesi"]
    assert N.NT["it"] in voci["GB-17"]["sintesi"] and N.NT["en"] in voci["GB-17"]["sintesi_lingua_locale"]


# ── revisione interna #869: modifiche e abrogazioni della ricerca sempre nella scheda (P2-1) ──

RELAZIONE = re.compile(r"abrog|sostitui|modificat|\bmodifica\b|\bmodifiche\b|revoc|integrat[oa] dal|derog|"
                       r"repeal|revoked|amend|supersed|replac", re.I)
# voci dove la parola compare ma la ricerca non indica un atto collegato (motivo dichiarato)
SENZA_ATTO_COLLEGATO = {
    "it-dlgs-193-2007-art6": "«nessuna modifica successiva»",
    "it-cortecost-162-2004": "«sostituirlo» si riferisce al libretto sanitario, non a un atto",
    "it-com-piano-sorrento-ord-33-2026": "«revoca non verificata»: nessun atto di revoca noto",
    "it-com-napoli-epatite-2026": "«revoca non verificati»: nessun atto di revoca noto",
    "ES-01": "«senza modifiche»",
    "ES-10": "«ultima modifica 04/07/2018»: atto modificante non indicato nella ricerca",
    "ES-19": "«modifiche e cessazioni» dell'impresa; «modifiche successive non verificate»",
    "GB-08": "«Revocation» è nel nome dell'atto",
    "GB-11": "«Amendment» nel nome: atto modificato non indicato nella ricerca",
    "IE-03": "«as amended 2009, 2010, 2018, 2020»: atti modificanti non identificati nella ricerca",
    "IE-05": "«revoca» della chiusura, non di un atto",
}


@pytest.mark.parametrize("v", VOCI, ids=IDS)
def test_ogni_relazione_della_ricerca_ha_il_suo_campo(v):
    """Se titolo, atto, sintesi, articoli o vigenza parlano di abrogazioni, sostituzioni o modifiche,
    la scheda deve mostrarle (modificato_da, sostituito_da, sostituisce o abrogato_da), salvo i casi
    dichiarati sopra. Controllo lessicale: regressione, non prova di completezza (TEST-5)."""
    testo = " ".join(v[k] or "" for k in ("titolo", "atto", "sintesi", "articoli", "vigenza"))
    collegati = [k for k in ("modificato_da", "sostituito_da", "sostituisce", "abrogato_da") if v[k]]
    if v["id"] in SENZA_ATTO_COLLEGATO:
        assert RELAZIONE.search(testo), "eccezione non più necessaria: " + v["id"]
    elif RELAZIONE.search(testo):
        assert collegati, (v["id"], RELAZIONE.search(testo).group(0))


def test_relazioni_segnalate_dalla_revisione_interna():
    voci = {v["id"]: v for v in VOCI}
    assert voci["it-dpr-327-1980-art31"]["abrogato_da"] == "D.Lgs 27/2021"
    assert voci["it-dpr-327-1980-art31"]["stato_vigenza"] == "vigenza_controversa"
    assert [a["atto"] for a in voci["it-er-lr-9-2025"]["sostituisce"]] == ["L.R. 11/2003"]
    assert [a["atto"] for a in voci["ES-05"]["sostituisce"]] == ["RD 3484/2000", "RD 1420/2006", "RD 1254/1991", "RD 1376/2003"]
    l75 = voci["it-l-75-2026"]["sostituisce"]
    assert {"atto": "D.Lgs 190/2006", "articoli": "2", "dal": "2026-05-29"} in l75
    assert {"atto": "D.Lgs 231/2017", "articoli": "3, 8, 9, 13, 27", "dal": "2026-05-29"} in l75
    assert voci["it-dlgs-190-2006-art2"]["modificato_da"] == [{"atto": "L. 75/2026, art. 8", "dal": "2026-05-29"}]
    assert voci["it-dlgs-190-2006-art2"]["pubblicazione_di"] == "L. 75/2026"


def test_l75_destinatari_con_importazione_ed_esportazione():
    d = next(v for v in VOCI if v["id"] == "it-l-75-2026")["destinatari"]
    assert "importa" in d["it"] and "esporta" in d["it"]
    assert "import" in d["en"] and "export" in d["en"] and "importa" in d["es"] and "exporta" in d["es"]
    s = next(v for v in VOCI if v["id"] == "it-l-75-2026")["sintesi"]
    assert "416-bis" in s and "quarto comma" in s
