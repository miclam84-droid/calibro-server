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
                            "scadenza", "nota_verifica"}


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
