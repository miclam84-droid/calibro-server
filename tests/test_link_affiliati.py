"""Link affiliati (docs/sprint6/AFFILIATI-STATO-E-PIANO-22-12.md, §4.2).

Regole verificate:
1) il tag Amazon si legge SOLO da AMAZON_TAG; nessun tag nel codice (niente "matterbench-21",
   niente AMAZON_ASSOC_TAG); tag assente = nessun link in nessuna API;
2) link dp/<ASIN> solo per ASIN segnati verificati (oggi nessuno); ASIN con cifra di controllo
   ISBN-10 errata (Suas) rifiutato anche se segnato verificato; link di ricerca solo con tag +
   AMAZON_LINK_RICERCA_ATTIVI=1;
3) negozi vino/ingredienti spenti con l'unica bandiera LINK_NEGOZI_ATTIVI; URL ben formati;
4) nessun prezzo_approx;
5) con un link Amazon la risposta porta il testo di trasparenza esatto e rel senza noreferrer.

Nessun Postgres, nessuna rete, nessuna AI: il grafo è finto."""
import json
import pathlib
from urllib.parse import urlsplit, parse_qs

import flask
import pytest

import affiliati
import affiliati_libri
import db
import routes.api as api
import routes.misc as misc

RADICE = pathlib.Path(__file__).resolve().parent.parent
TESTO_IT = "In qualità di Affiliato Amazon io ricevo un guadagno dagli acquisti idonei"
TAG = "prova-21"
VARIABILI = ("AMAZON_TAG", "AMAZON_ASSOC_TAG", "AMAZON_LINK_RICERCA_ATTIVI", "LINK_NEGOZI_ATTIVI",
             "ABBINA_BEVANDA_LINK_ATTIVI", "TANNICO_TAG", "VIVINO_TAG", "CALLMEWINE_TAG",
             "SPECIAL_INGREDIENTS_TAG")


class _Ris:
    def __init__(self, righe):
        self._righe = righe

    def fetchall(self):
        return self._righe

    def fetchone(self):
        return self._righe[0] if self._righe else None


class _GrafoFinto:
    """Una scheda con fonti che citano McGee (IT), Suas e un testo senza ASIN."""
    def execute(self, sql, params=()):
        if "SELECT data FROM nodes" in sql:
            dati = {"provenienza": {"fonti": [
                "McGee, Il cibo e la cucina (2019)",
                "Suas, Advanced Bread and Pastry",
                "Fennema's Food Chemistry",
                "https://blog.example.com/utm_source=x",
            ]}}
            return _Ris([{"data": dati}])
        return _Ris([])


@pytest.fixture(autouse=True)
def _ambiente_pulito(monkeypatch):
    for v in VARIABILI:
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setattr(db, "carica_grafo", lambda: _GrafoFinto())


@pytest.fixture
def client():
    app = flask.Flask(__name__)
    app.register_blueprint(api.bp)
    app.register_blueprint(misc.bp)
    return app.test_client()


def _tutte_le_risposte(client):
    """Tutte le API che costruivano link affiliati/negozi."""
    urls = [
        "/v1/libro-affiliato?disciplina=cucina",
        "/v1/libro-affiliato?fenomeno=maillard",
        "/v1/scheda/maillard/biblioteca",
        "/v1/attrezzatura/tec-shake",
        "/v1/prodotto?q=agar+agar",
        "/v1/strumenti",
        "/v1/strumenti/bar",
        "/v1/abbina-bevanda?q=Barolo",
        "/v1/abbina-bevanda?q=IPA",
        "/v1/vino-per-piatto?piatto=brasato",
    ]
    out = {}
    for u in urls:
        r = client.get(u)
        assert r.status_code == 200, (u, r.status_code, r.get_data(as_text=True)[:200])
        out[u] = r.get_json()
    return out


def _testo(j):
    return json.dumps(j, ensure_ascii=False).lower()


def _nessun_link(risposte):
    for u, j in risposte.items():
        t = _testo(j)
        for vietato in ("amazon.it", "tag=", "tannico", "vivino", "callmewine",
                        "specialingredients", "matterbench", "trasparenza", "disclosure"):
            assert vietato not in t, (u, vietato)


# ───────────── 1) tag assente: nessun link ─────────────

def test_tag_assente_nessun_link_in_nessuna_api(client):
    _nessun_link(_tutte_le_risposte(client))


def test_tag_assente_anche_con_bandiera_ricerca_accesa(client, monkeypatch):
    monkeypatch.setenv("AMAZON_LINK_RICERCA_ATTIVI", "1")
    _nessun_link(_tutte_le_risposte(client))


def test_vecchia_variabile_amazon_assoc_tag_ignorata(client, monkeypatch):
    monkeypatch.setenv("AMAZON_ASSOC_TAG", "vecchio-21")
    monkeypatch.setenv("AMAZON_LINK_RICERCA_ATTIVI", "1")
    risposte = _tutte_le_risposte(client)
    _nessun_link(risposte)
    assert "vecchio-21" not in _testo(risposte)


def test_campi_link_dichiarati_null(client):
    j = client.get("/v1/libro-affiliato?disciplina=cucina").get_json()
    assert j["libro"]["titolo"]
    assert j["libro"]["link"] is None and j["libro"]["url"] is None
    assert j["libro"]["verificato"] is False
    p = client.get("/v1/prodotto?q=agar").get_json()
    assert p["url"] is None and p["stores"] == []
    a = client.get("/v1/attrezzatura/tec-shake").get_json()
    assert a["attrezzatura"] and all(i["url"] is None for i in a["attrezzatura"])
    b = client.get("/v1/scheda/maillard/biblioteca").get_json()
    assert b["libri"] and all(l["amazon"] is None for l in b["libri"])


# ───────────── 2) tag presente ma ASIN non verificato ─────────────

def test_tag_presente_asin_non_verificato_nessun_link(client, monkeypatch):
    monkeypatch.setenv("AMAZON_TAG", TAG)
    risposte = _tutte_le_risposte(client)
    # ricerca spenta (default) e nessun ASIN verificato: nessun link Amazon da nessuna parte
    for u, j in risposte.items():
        assert "amazon.it" not in _testo(j), u
        assert "trasparenza" not in j, u


def test_oggi_nessun_asin_verificato():
    assert all(l.get("verificato") is False for l in affiliati_libri.LIBRI.values())
    con_asin = [l for l in misc._BIBLIO_LIBRI.values() if l.get("asin")]
    assert con_asin and all(l.get("verificato") is False for l in con_asin)


def test_asin_suas_sbagliato_e_mcgee_annotati():
    suas = misc._BIBLIO_LIBRI["advanced bread and pastry"]
    assert suas["asin"] == "1418011694" and not affiliati.isbn10_valido(suas["asin"])
    assert "SBAGLIATO" in suas["nota_verifica"]
    assert "CONFLITTO" in misc._BIBLIO_LIBRI["il cibo e la cucina"]["nota_verifica"]
    assert "CONFLITTO" in affiliati_libri.LIBRI["cucina"]["nota_verifica"]
    # gli altri ASIN hanno la cifra di controllo giusta (formato, non identità del libro)
    for l in list(misc._BIBLIO_LIBRI.values()) + list(affiliati_libri.LIBRI.values()):
        if l.get("asin") and l is not suas:
            assert affiliati.isbn10_valido(l["asin"]), l["asin"]


def test_asin_con_cifra_errata_rifiutato_anche_se_verificato(monkeypatch):
    monkeypatch.setenv("AMAZON_TAG", TAG)
    assert affiliati.amazon_dp_url("1418011694", True) is None
    assert affiliati.amazon_dp_url("8865207981", "si") is None        # solo True vale
    assert affiliati.amazon_dp_url("8865207981", True).endswith("?tag=" + TAG)


# ───────────── 3) ASIN verificato (lista finta) + tag ─────────────

def test_asin_verificato_con_tag_link_corretto_e_trasparenza(client, monkeypatch):
    monkeypatch.setenv("AMAZON_TAG", TAG)
    finti = {k: dict(v) for k, v in affiliati_libri.LIBRI.items()}
    finti["cucina"]["verificato"] = True
    monkeypatch.setattr(affiliati_libri, "LIBRI", finti)
    j = client.get("/v1/libro-affiliato?disciplina=cucina").get_json()
    assert j["libro"]["link"] == "https://www.amazon.it/dp/8865207981?tag=" + TAG
    assert j["libro"]["url"] is None                     # ricerca spenta
    assert j["trasparenza"] == TESTO_IT and j["trasparenza_it"] == TESTO_IT
    assert j["rel"] == "sponsored nofollow noopener" and "noreferrer" not in j["rel"]
    # un libro non verificato resta senza link
    j2 = client.get("/v1/libro-affiliato?disciplina=bar").get_json()
    assert j2["libro"]["link"] is None and "trasparenza" not in j2


def test_trasparenza_tradotta_ma_ufficiale_italiana(client, monkeypatch):
    monkeypatch.setenv("AMAZON_TAG", TAG)
    finti = {k: dict(v) for k, v in affiliati_libri.LIBRI.items()}
    finti["cucina"]["verificato"] = True
    monkeypatch.setattr(affiliati_libri, "LIBRI", finti)
    j = client.get("/v1/libro-affiliato?disciplina=cucina&lang=en").get_json()
    assert j["trasparenza"] == "As an Amazon Associate I earn from qualifying purchases"
    assert j["trasparenza_it"] == TESTO_IT
    assert affiliati.TRASPARENZA_UFFICIALE_LINGUA == "it"


def test_biblioteca_asin_verificato_con_tag(client, monkeypatch):
    monkeypatch.setenv("AMAZON_TAG", TAG)
    finti = {k: dict(v) for k, v in misc._BIBLIO_LIBRI.items()}
    finti["il cibo e la cucina"]["verificato"] = True
    finti["advanced bread and pastry"]["verificato"] = True   # ASIN sbagliato: deve restare None
    monkeypatch.setattr(misc, "_BIBLIO_LIBRI", finti)
    j = client.get("/v1/scheda/maillard/biblioteca").get_json()
    per_titolo = {l["titolo"]: l["amazon"] for l in j["libri"]}
    assert per_titolo["Il cibo e la cucina"] == "https://www.amazon.it/dp/8865207108?tag=" + TAG
    assert per_titolo["Advanced Bread and Pastry"] is None
    assert per_titolo["Fennema's Food Chemistry"] is None
    assert j["trasparenza"] == TESTO_IT and j["rel"] == "sponsored nofollow noopener"


def test_ricerca_accesa_con_tag(client, monkeypatch):
    monkeypatch.setenv("AMAZON_TAG", TAG)
    monkeypatch.setenv("AMAZON_LINK_RICERCA_ATTIVI", "1")
    a = client.get("/v1/attrezzatura/tec-shake").get_json()
    u = urlsplit(a["attrezzatura"][0]["url"])
    assert (u.scheme, u.netloc, u.path) == ("https", "www.amazon.it", "/s")
    assert parse_qs(u.query) == {"k": ["shaker boston professionale"], "tag": [TAG]}
    assert a["trasparenza"] == TESTO_IT
    s = client.get("/v1/strumenti/bar").get_json()
    assert all(parse_qs(urlsplit(x["amazon"]).query)["tag"] == [TAG] for x in s["strumenti"])
    assert s["trasparenza"] == TESTO_IT
    p = client.get("/v1/prodotto?q=agar").get_json()
    assert [st["store"] for st in p["stores"]] == ["Amazon"]   # Special Ingredients spento
    assert p["trasparenza"] == TESTO_IT
    # libro: con la ricerca accesa esce il link di ricerca, mai il dp non verificato
    l = client.get("/v1/libro-affiliato?disciplina=cucina").get_json()
    assert l["libro"]["link"] is None and "tag=" + TAG in l["libro"]["url"]


# ───────────── 4) vino e ingredienti: bandiera unica, URL ben formati ─────────────

def test_negozi_spenti_anche_con_tag_dei_negozi(client, monkeypatch):
    monkeypatch.setenv("TANNICO_TAG", "?ref=matterlab")
    monkeypatch.setenv("SPECIAL_INGREDIENTS_TAG", "abc")
    monkeypatch.setenv("ABBINA_BEVANDA_LINK_ATTIVI", "1")   # vecchia bandiera: non conta più
    _nessun_link(_tutte_le_risposte(client))
    assert api._link_vino_birra("Barolo", "vino") == []


def test_url_vino_ben_formato(monkeypatch):
    monkeypatch.setenv("LINK_NEGOZI_ATTIVI", "1")
    monkeypatch.setenv("TANNICO_TAG", "?ref=matterlab")
    monkeypatch.setenv("VIVINO_TAG", "abc")
    links = {l["store"]: l["url"] for l in api._link_vino_birra("Nero d'Avola & co?", "vino")}
    for store, url in links.items():
        assert url.count("?") == 1, url
    t = urlsplit(links["Tannico"])
    assert parse_qs(t.query) == {"q": ["Nero d'Avola & co?"], "ref": ["matterlab"]}
    assert parse_qs(urlsplit(links["Vivino"]).query) == {"q": ["Nero d'Avola & co?"], "ref": ["abc"]}
    assert parse_qs(urlsplit(links["Callmewine"]).query) == {"q": ["Nero d'Avola & co?"]}
    # birra: niente Amazon senza tag
    assert [l["store"] for l in api._link_vino_birra("IPA", "birra")] == ["Vivino"]


def test_url_special_ingredients_ben_formato(client, monkeypatch):
    monkeypatch.setenv("LINK_NEGOZI_ATTIVI", "1")
    monkeypatch.setenv("SPECIAL_INGREDIENTS_TAG", "ref=xyz")
    p = client.get("/v1/prodotto?q=agar agar").get_json()
    assert [st["store"] for st in p["stores"]] == ["Special Ingredients"]   # Amazon: niente tag
    u = urlsplit(p["stores"][0]["url"])
    assert u.netloc == "www.specialingredients.it" and u.query.count("?") == 0
    assert parse_qs(u.query) == {"controller": ["search"], "s": ["agar agar"], "ref": ["xyz"]}
    assert "trasparenza" not in p        # nessun link Amazon
    assert p["rel"] == "sponsored nofollow noopener"


def test_vino_per_piatto_con_negozi_accesi(client, monkeypatch):
    monkeypatch.setenv("LINK_NEGOZI_ATTIVI", "1")
    j = client.get("/v1/vino-per-piatto?piatto=brasato").get_json()
    dove = j["suggerimenti"][0]["vini_consigliati"][0]["dove_comprarlo"]
    assert dove and all(l["url"].count("?") == 1 for l in dove)
    assert "trasparenza" not in j and "disclosure" not in j   # nessun tag: niente promessa
    assert j["rel"] == "sponsored nofollow noopener"


def test_ricette_link_vino_solo_con_bandiera():
    sorgente = (RADICE / "routes" / "api.py").read_text(encoding="utf-8")
    i = sorgente.index('vb_arricchito["vino_links"]')
    blocco = sorgente[i - 600:i]
    assert "affiliati.negozi_attivi()" in blocco


# ───────────── 5) niente prezzi, niente tag nel codice ─────────────

def test_nessun_prezzo_approx(client):
    for u in ("/v1/strumenti", "/v1/strumenti/bar", "/v1/strumenti/gelateria"):
        t = client.get(u).get_data(as_text=True)
        assert "prezzo" not in t and "€" not in t, u
    assert "prezzo_approx" not in (RADICE / "routes" / "api.py").read_text(encoding="utf-8")


def _file_serviti():
    for cartella, estensioni in (("", (".py",)), ("routes", (".py",)),
                                 ("templates", (".html",)), ("static", (".js", ".html", ".json"))):
        base = RADICE / cartella if cartella else RADICE
        it = base.glob("*") if cartella == "" else base.rglob("*")
        for f in it:
            if f.is_file() and f.suffix in estensioni:
                yield f


def test_nessun_tag_scritto_nel_codice_servito():
    trovati = []
    for f in _file_serviti():
        t = f.read_text(encoding="utf-8", errors="ignore")
        if "matterbench-21" in t or "AMAZON_ASSOC_TAG" in t:
            trovati.append(str(f.relative_to(RADICE)))
    assert trovati == []


def test_link_amazon_costruiti_solo_in_affiliati_py():
    trovati = []
    for f in list((RADICE / "routes").glob("*.py")) + [RADICE / "affiliati_libri.py"]:
        t = f.read_text(encoding="utf-8")
        if "amazon.it/dp/" in t or "amazon.it/s?" in t:
            trovati.append(f.name)
    assert trovati == []
