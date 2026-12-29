"""Allergeni — revisione circoscritta chiesta dal revisore il 19/12 sera (PR #797).

1. Amaretti: albume certo, mandorle possibili, con il motivo esplicito (composizione variabile,
   possibile uso di armelline).
2. Frangelico, torrone, Nutella: il nome generico non basta per dire «certo»; l'allergene va tra
   i possibili con «varia secondo marca/ricetta: verificare l'etichetta del prodotto usato».
3. Menu e PDF: i possibili NON accanto al piatto come se fossero presenti; se si mostrano, in una
   sezione separata marcata «da verificare». Idem per il box allergeni della scheda ricetta.
4. /v1/allergeni/deduci: disclaimer anche in inglese e spagnolo (lang it/en/es, altrimenti it).
5. Scheda nutrizionale (solo certi): avvertenza che non è una verifica completa dell'assenza.

Nessun DB vero, nessuna rete, nessuna AI.
"""
import pathlib

import pytest
from flask import Flask

from routes.allergeni import analizza_allergeni, bp_allergeni

RADICE = pathlib.Path(__file__).resolve().parent.parent
MOTIVO_MARCA = "varia secondo marca/ricetta: verificare l'etichetta del prodotto usato"


def _poss(r):
    return {p["id"]: p["motivo"] for p in r["possibili"]}


@pytest.fixture
def client():
    app = Flask(__name__)
    app.register_blueprint(bp_allergeni)
    app.config["TESTING"] = True
    return app.test_client()


# ── 1. amaretti ─────────────────────────────────────────────────────────────────

def test_amaretti_motivo_esplicito_composizione_variabile_e_armelline():
    r = analizza_allergeni(["amaretti"])
    assert r["allergeni"] == [3]                      # albume certo
    motivo = _poss(r)[8]                              # mandorle possibili
    assert "composizione variabile" in motivo
    assert "armelline" in motivo


def test_amaretto_biscotto_non_dice_piu_che_contiene_sempre_mandorle():
    motivo = _poss(analizza_allergeni(["amaretto"]))[8]
    assert "il biscotto contiene mandorle" not in motivo
    assert "armelline" in motivo and "composizione variabile" in motivo


# ── 2. Frangelico, torrone, Nutella: nome generico → possibili ──────────────────

@pytest.mark.parametrize("ing,ids", [
    ("frangelico", {8}),
    ("Frangelico 2 cl", {8}),
    ("torrone", {3, 8}),
    ("torroncini", {3, 8}),
    ("nutella", {6, 7, 8}),
    ("Nutella", {6, 7, 8}),
])
def test_nome_generico_di_marca_non_e_certo_ma_possibile(ing, ids):
    r = analizza_allergeni([ing])
    assert not (ids & set(r["allergeni"])), r["allergeni"]
    poss = _poss(r)
    for aid in ids:
        assert aid in poss, (ing, aid)
        assert MOTIVO_MARCA in poss[aid], poss[aid]
    assert r["informazione_insufficiente"] == []      # riconosciuti, non «sconosciuti»


def test_torrone_arachidi_possibili():
    # esistono torroni di arachidi: col nome generico va detto
    assert 5 in _poss(analizza_allergeni(["torrone"]))


@pytest.mark.parametrize("ing,certo", [
    (["torrone di mandorle"], 8),        # l'allergene è scritto: resta certo
    (["frangelico", "nocciole"], 8),
    (["nutella", "latte"], 7),
])
def test_allergene_scritto_resta_certo(ing, certo):
    r = analizza_allergeni(ing)
    assert certo in r["allergeni"]
    assert certo not in _poss(r)


# ── 3. menu e PDF: i possibili in una sezione separata «da verificare» ──────────

from test_g1_menu_proprietario import DISP_A, FakeDB, _crea_app  # noqa: E402
from conferma_carta_aiuto import conferma_tutte  # noqa: E402

VOCI_MENU = [
    {"nome": "Crêpe alla Nutella", "prezzo": "6", "ingredienti": ["farina", "latte", "uova", "nutella"]},
    {"nome": "Semifreddo agli amaretti", "prezzo": "7", "ingredienti": ["amaretti", "panna"]},
    {"nome": "Spaghetti alle vongole", "prezzo": "14"},
]


@pytest.fixture
def menu(monkeypatch):
    db = FakeDB()
    cli = _crea_app(monkeypatch, db)

    def crea(lingua="it"):
        r = cli.post("/v1/menu/crea", json={"titolo": "Carta", "voci": VOCI_MENU, "lingua": lingua},
                     headers=DISP_A)
        assert r.status_code == 200, r.get_json()
        mid = r.get_json()["id"]
        voci = db.righe[mid]["voci"]
        # PR onesta-utente: qui si prova la resa di una carta CONFERMATA dal ristoratore
        conferma_tutte(cli, mid, DISP_A)
        return mid, voci
    return cli, crea


def test_menu_crea_salva_i_possibili_separati_dai_certi(menu):
    _cli, crea = menu
    _mid, voci = crea()
    crepe, semifreddo = voci[0], voci[1]
    assert 8 not in crepe["allergeni"] and 6 not in crepe["allergeni"]
    assert {p["id"] for p in crepe["allergeni_da_verificare"]} == {6, 8}
    assert {p["id"] for p in semifreddo["allergeni_da_verificare"]} == {8}
    assert all(p["motivo"] for p in crepe["allergeni_da_verificare"])
    assert "allergeni_da_verificare" not in voci[2]   # niente possibili, niente chiave


def test_carta_html_possibili_non_accanto_al_piatto_ma_in_sezione_da_verificare(menu):
    cli, crea = menu
    mid, voci = crea()
    html = cli.get(f"/carta/{mid}?template=essenziale").get_data(as_text=True)
    # accanto al piatto solo i certi
    assert '<sup class="al">1,3,7</sup>' in html
    assert '<sup class="al">1,3,6,7,8</sup>' not in html
    # legenda: solo gli allergeni presenti (certi)
    i = html.index('class="foot"')
    legenda = html[i:html.index("</div></div>", i)]
    assert "Frutta a guscio" not in legenda and "Soia" not in legenda
    # sezione separata, marcata «da verificare» (dal terzo giro: riquadro proprio, non «foot»)
    assert 'class="foot-verifica"' in html
    j = html.index('class="foot-verifica"')
    sez = html[j:html.index("<!--/verifica-->", j)]
    assert "Da verificare" in sez
    assert "Crêpe alla Nutella" in sez and "Frutta a guscio" in sez and "Soia" in sez
    assert "Semifreddo agli amaretti" in sez
    assert "Spaghetti alle vongole" not in sez


def test_carta_senza_possibili_nessuna_sezione_da_verificare(monkeypatch):
    db = FakeDB()
    cli = _crea_app(monkeypatch, db)
    r = cli.post("/v1/menu/crea", json={"titolo": "C", "voci": [{"nome": "Spaghetti alle vongole"}]},
                 headers=DISP_A)
    html = cli.get(f"/carta/{r.get_json()['id']}?template=essenziale").get_data(as_text=True)
    assert "foot-verifica" not in html


def _paragrafi_pdf(monkeypatch, cli, mid):
    """PDF di riserva (reportlab, senza PDFShift): raccoglie il testo dei paragrafi."""
    import reportlab.platypus as rp
    testi = []
    originale = rp.Paragraph

    class Registra(originale):
        def __init__(self, text, *a, **k):
            testi.append(str(text))
            super().__init__(text, *a, **k)

    monkeypatch.setattr(rp, "Paragraph", Registra)
    monkeypatch.delenv("PDFSHIFT_API_KEY", raising=False)
    r = cli.get(f"/v1/menu/{mid}/pdf?template=essenziale&font=mono", headers=DISP_A)
    assert r.status_code == 200 and r.data[:4] == b"%PDF"
    return testi


@pytest.mark.parametrize("lingua,titolo,nome_noci", [
    ("it", "DA VERIFICARE", "Frutta a guscio"),
    ("en", "TO BE CHECKED", "Tree nuts"),
    ("es", "POR VERIFICAR", "Frutos de cáscara"),
])
def test_pdf_possibili_non_accanto_al_piatto_ma_in_sezione_da_verificare(menu, monkeypatch, lingua,
                                                                         titolo, nome_noci):
    cli, crea = menu
    mid, _voci = crea(lingua)
    testi = _paragrafi_pdf(monkeypatch, cli, mid)
    riga_crepe = next(t for t in testi if t.startswith("Crêpe alla Nutella"))
    assert "(1, 3, 7)" in riga_crepe and "(1, 3, 6, 7, 8)" not in riga_crepe
    assert titolo in testi
    k = testi.index(titolo)
    sez = " ".join(testi[k:])
    assert "Crêpe alla Nutella" in sez and nome_noci in sez
    # la legenda (allergeni presenti) viene prima e non contiene i possibili
    legenda = " ".join(testi[:k])
    assert "<b>8</b>" not in legenda and "<b>6</b>" not in legenda


def test_frontend_scheda_ricetta_possibili_in_sezione_separata_da_verificare():
    js = (RADICE / "static" / "matter.js").read_text()
    i = js.index("async function _caricaAllergeniRicetta")
    corpo = js[i:js.index("\n}\n", i)]
    assert "allerg-da-verificare" in corpo
    assert "Da verificare" in corpo
    # i possibili non usano più lo stesso chip dei certi
    assert "_chip(a, true)" not in corpo


# ── 4. /v1/allergeni/deduci: disclaimer in it/en/es ─────────────────────────────

@pytest.mark.parametrize("lang,base,incompleto", [
    ("it", "Deduzione automatica", "elenca solo quelli certi"),
    ("en", "Automatic deduction", "lists only the certain ones"),
    ("es", "Deducción automática", "solo enumera los seguros"),
    ("EN", "Automatic deduction", "lists only the certain ones"),
])
def test_deduci_disclaimer_nella_lingua_richiesta(client, lang, base, incompleto):
    b = client.post("/v1/allergeni/deduci", json={"ingredienti": ["amaretti"], "lang": lang}).get_json()
    assert b["disclaimer"].startswith(base)
    assert incompleto in b["disclaimer"]


@pytest.mark.parametrize("lang,frase", [("en", "does not mean"), ("es", "no significa")])
def test_deduci_disclaimer_lista_vuota_nella_lingua_richiesta(client, lang, frase):
    b = client.post("/v1/allergeni/deduci", json={"ingredienti": ["pomodoro"], "lang": lang}).get_json()
    assert b["allergeni"] == [] and frase in b["disclaimer"]


@pytest.mark.parametrize("lang", ["fr", "de", "", None, 5, ["en"]])
def test_deduci_lingua_non_prevista_vale_italiano(client, lang):
    r = client.post("/v1/allergeni/deduci", json={"ingredienti": ["gamberi"], "lang": lang})
    assert r.status_code == 200
    assert r.get_json()["disclaimer"].startswith("Deduzione automatica")


# ── 5. scheda nutrizionale: avvertenza «non è una verifica completa» ────────────

FRASE_IT = "non è una verifica completa dell'assenza di allergeni"


def test_scheda_nutrizionale_ha_avvertenza_allergeni():
    from routes.nutrizionale import costruisci_scheda
    for nome in ("Parmigiano", "Noccioline", "Pomodoro"):
        s = costruisci_scheda(nome, {})
        assert FRASE_IT in s["avvertenza_allergeni"], nome


def test_scheda_nutrizionale_non_trovata_ha_avvertenza(monkeypatch):
    import routes.nutrizionale as nz
    app = Flask(__name__)
    app.register_blueprint(nz.bp_nutri)
    monkeypatch.setattr(nz, "_cerca_nodo", lambda nome: (None, None))
    b = app.test_client().get("/v1/nutrizionale/zorbaflex").get_json()
    assert b["trovato"] is False and FRASE_IT in b["avvertenza_allergeni"]


@pytest.mark.parametrize("pagina", ["scheda-nuovo.html", "nutrizione.html"])
def test_pagine_scheda_mostrano_avvertenza_in_tre_lingue(pagina):
    html = (RADICE / "templates" / pagina).read_text()
    assert FRASE_IT in html
    assert "this is not a complete check that allergens are absent" in html
    assert "no es una verificación completa de la ausencia de alérgenos" in html
