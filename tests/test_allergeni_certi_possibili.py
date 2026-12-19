"""Allergeni: presenza CERTA, POSSIBILE, INFORMAZIONE INSUFFICIENTE — decisioni del revisore 19/12 notte.

«349 test superati non dimostrano che 349 ingredienti siano sempre classificabili correttamente
indipendentemente dalla marca e dalla ricetta. La distinzione tra allergene presente per
definizione e allergene possibile in funzione della composizione commerciale è fondamentale.»
«Non deve essere generato un falso senso di sicurezza quando manca l'etichetta del prodotto.»

Compatibilità: la chiave `allergeni` resta = SOLO i certi (menu/PDF, Cifra via /v1/allergeni/deduci).
Le chiavi nuove `allergeni_possibili` e `informazione_insufficiente` si aggiungono; un client
vecchio che legge solo `allergeni` trova nel `disclaimer` (e nel `warning`) la frase esplicita.
"""
import pathlib

import pytest
from flask import Flask

import db
from routes.allergeni import bp_allergeni, deduci_allergeni, deduci_dieta


def _analizza(*ing, nome_piatto=""):
    from routes.allergeni import analizza_allergeni
    return analizza_allergeni(list(ing), nome_piatto=nome_piatto)


def _poss(r):
    return {p["id"] for p in r["possibili"]}


def _motivo(r, aid):
    return next(p["motivo"] for p in r["possibili"] if p["id"] == aid)


# ── decisioni del revisore, alla lettera ───────────────────────────────────────

@pytest.mark.parametrize("ing", ["castagne", "marroni", "farina di castagne", "marron glacé",
                                 "castagne arrosto", "crema di marroni"])
def test_castagne_e_marroni_non_sono_frutta_a_guscio(ing):
    r = _analizza(ing)
    assert 8 not in r["allergeni"]
    assert 8 not in _poss(r)


@pytest.mark.parametrize("ing", ["orzata", "sciroppo di orzata", "orgeat"])
def test_orzata_mandorle_possibili_da_confermare(ing):
    r = _analizza(ing)
    assert 8 not in r["allergeni"]
    assert 8 in _poss(r)
    assert "da confermare" in _motivo(r, 8)


def test_worcestershire_pesce_e_glutine_possibili():
    r = _analizza("salsa worcestershire")
    assert 4 not in r["allergeni"] and 1 not in r["allergeni"]
    assert {1, 4} <= _poss(r)
    assert "acciughe" in _motivo(r, 4)
    assert "formulazione" in _motivo(r, 1)


def test_salsa_di_soia_glutine_possibile_soia_certa():
    r = _analizza("salsa di soia")
    assert r["allergeni"] == [6]
    assert 1 in _poss(r)


@pytest.mark.parametrize("ing", ["pesto", "pesto alla genovese", "pesto rosso"])
def test_pesto_latte_possibile(ing):
    r = _analizza(ing)
    assert 7 not in r["allergeni"]
    assert 7 in _poss(r)


@pytest.mark.parametrize("ing", ["noccioline", "nocciolina", "noccioline tostate"])
def test_noccioline_ambiguo_nessun_certo_entrambi_possibili(ing):
    r = _analizza(ing)
    assert 5 not in r["allergeni"] and 8 not in r["allergeni"]
    assert {5, 8} <= _poss(r)
    assert _motivo(r, 5) == "termine ambiguo: specificare arachidi o frutta a guscio"
    assert _motivo(r, 8) == "termine ambiguo: specificare arachidi o frutta a guscio"


def test_termini_non_ambigui_restano_certi():
    assert _analizza("noccioline americane")["allergeni"] == [5]
    assert _analizza("arachidi")["allergeni"] == [5]
    assert _analizza("nocciole")["allergeni"] == [8]
    r = _analizza("noccioline", "mandorle")   # mandorle certe: la frutta a guscio è certa
    assert 8 in r["allergeni"] and 5 in _poss(r) and 8 not in _poss(r)


def test_amaretti_mandorle_possibili_albume_certo():
    # DM 22/7/2005 art. 5: armelline e mandorle «singolarmente o in combinazione» + albume
    r = _analizza("amaretti")
    assert r["allergeni"] == [3]
    assert 8 in _poss(r)


# ── falsi positivi segnalati: restano nei test di regressione ──────────────────

@pytest.mark.parametrize("ing,vietati", [
    ("melagrana", {1, 7}), ("granatina", {7}), ("succo di melograno", {1}),
    ("farina di riso", {1}), ("farina di mais", {1}), ("farina di ceci", {1}),
    ("farina di grano saraceno", {1}), ("farina di castagne", {1, 8}),
    ("marzapane", {1}), ("stelline", {14}), ("cipolla dorata", {4}),
])
def test_falsi_positivi_restano_tolti(ing, vietati):
    r = _analizza(ing)
    assert not (set(r["allergeni"]) & vietati), ing
    assert not (_poss(r) & vietati), ing


# ── informazione insufficiente ─────────────────────────────────────────────────

def test_ingrediente_sconosciuto_informazione_insufficiente():
    r = _analizza("pomodoro", "zorbaflex")
    voci = r["informazione_insufficiente"]
    assert [v["ingrediente"] for v in voci] == ["zorbaflex"]
    assert "non riconosciuto" in voci[0]["motivo"]


@pytest.mark.parametrize("ing", ["preparato per crema", "dado vegetale", "aroma vaniglia",
                                 "sugo pronto", "brodo granulare", "topping al caramello",
                                 "curry"])
def test_prodotto_composto_senza_etichetta_informazione_insufficiente(ing):
    r = _analizza(ing)
    voci = r["informazione_insufficiente"]
    assert voci and voci[0]["ingrediente"] == ing
    assert "etichetta" in voci[0]["motivo"]


def test_composto_con_allergeni_certi_resta_anche_insufficiente():
    # "preparato per crema pasticcera": latte/uova certi, ma senza etichetta non basta
    r = _analizza("preparato per crema pasticcera")
    assert {3, 7} <= set(r["allergeni"])
    assert r["informazione_insufficiente"]


@pytest.mark.parametrize("ing", ["pomodoro", "basilico", "aglio", "zucchine", "melanzane", "ceci",
                                 "lenticchie", "olio extravergine di oliva", "olio evo", "sale grosso",
                                 "pepe nero", "zucchero", "acqua", "ghiaccio", "succo di limone",
                                 "guanciale", "prosciutto crudo", "funghi porcini", "patate novelle",
                                 "cipolla nuova", "whisky", "vodka", "melagrana", "200 g riso",
                                 "foglie di menta", "farina 00", "burro", "mandorle", "castagne",
                                 "pinoli", "sciroppo di zucchero", "chiodi di garofano"])
def test_ingredienti_noti_non_sono_insufficienti(ing):
    assert _analizza(ing)["informazione_insufficiente"] == [], ing


def test_solo_nome_piatto_senza_ingredienti_e_insufficiente():
    r = _analizza(nome_piatto="Pizza margherita")
    assert 1 in r["allergeni"]
    voci = r["informazione_insufficiente"]
    assert voci and voci[0]["ingrediente"] == "Pizza margherita"
    assert "senza ingredienti" in voci[0]["motivo"]


def test_firma_deduci_allergeni_invariata_e_solo_certi():
    ids, warning = deduci_allergeni(["noccioline", "orzata", "salsa di soia"])
    assert ids == [6]                       # solo i certi
    assert "Possibile" in warning           # i possibili restano leggibili nel warning


def test_warning_riporta_informazione_insufficiente():
    _, warning = deduci_allergeni(["zorbaflex"])
    assert warning and "Informazione insufficiente" in warning and "zorbaflex" in warning


# ── dieta: un "possibile" o un ingrediente senza etichetta non danno il badge ──

@pytest.mark.parametrize("ing,chiave", [
    ("salsa di soia", "senza_glutine"), ("tamari", "senza_glutine"),
    ("salsa worcestershire", "senza_glutine"), ("pesto", "senza_lattosio"),
    ("preparato per dolci", "senza_glutine"), ("preparato per dolci", "senza_lattosio"),
    ("zorbaflex", "senza_glutine"),
])
def test_dieta_niente_badge_se_possibile_o_insufficiente(ing, chiave):
    assert deduci_dieta([ing])[chiave] is False


def test_dieta_badge_resta_se_tutto_noto():
    d = deduci_dieta(["riso", "zucchine", "olio evo", "sale"])
    assert d["senza_glutine"] is True and d["senza_lattosio"] is True


# ── rotte HTTP ────────────────────────────────────────────────────────────────

@pytest.fixture
def client():
    app = Flask(__name__)
    app.register_blueprint(bp_allergeni)
    app.config["TESTING"] = True
    return app.test_client()


class _Riga(dict):
    pass


class _DBRicetta:
    def __init__(self, ingredienti):
        self._ing = ingredienti

    def execute(self, *a, **k):
        ing = self._ing

        class _Cur:
            def fetchone(self_inner):
                return None if ing is None else _Riga(ingredienti=ing)
        return _Cur()


class _DBCheGuasta:
    def execute(self, *a, **k):
        raise RuntimeError("guasto DB simulato")


def test_deduci_chiavi_nuove_senza_rompere_le_vecchie(client):
    body = client.post("/v1/allergeni/deduci",
                       json={"ingredienti": ["orzata", "zorbaflex", "gamberi"]}).get_json()
    for k in ("allergeni", "dettaglio", "warning", "disclaimer"):
        assert k in body
    assert body["allergeni"] == [2]
    assert [d["id"] for d in body["dettaglio"]] == [2]
    poss = body["allergeni_possibili"]
    assert [p["id"] for p in poss] == [8]
    assert set(poss[0]) >= {"id", "nome", "icona", "motivo"}
    ins = body["informazione_insufficiente"]
    assert ins == [{"ingrediente": "zorbaflex", "motivo": ins[0]["motivo"]}]


def test_ricetta_chiavi_nuove(client, monkeypatch):
    monkeypatch.setattr(db, "carica_grafo", lambda: _DBRicetta('["noccioline", "pomodoro"]'))
    body = client.get("/v1/ricetta/r1/allergeni?lang=en").get_json()
    assert body["allergeni"] == []
    assert {p["id"] for p in body["allergeni_possibili"]} == {5, 8}
    assert {p["nome"] for p in body["allergeni_possibili"]} == {"Peanuts", "Tree nuts"}
    assert body["informazione_insufficiente"] == []


def test_disclaimer_anche_senza_allergeni_dice_che_non_vuol_dire_assenza(client, monkeypatch):
    body = client.post("/v1/allergeni/deduci", json={"ingredienti": ["pomodoro", "basilico"]}).get_json()
    assert body["allergeni"] == [] and body["allergeni_possibili"] == []
    assert "non vuol dire che il piatto ne sia privo" in body["disclaimer"]
    monkeypatch.setattr(db, "carica_grafo", lambda: _DBRicetta('["pomodoro"]'))
    for lang, frase in (("it", "non vuol dire"), ("en", "does not mean"), ("es", "no significa")):
        b = client.get(f"/v1/ricetta/r1/allergeni?lang={lang}").get_json()
        assert frase in b["disclaimer"], lang


@pytest.mark.parametrize("ingredienti", [["orzata"], ["zorbaflex"], ["noccioline"]])
def test_client_vecchio_avvisato_quando_lista_vuota_ma_possibili_o_insufficienti(client, ingredienti):
    # un client che legge solo `allergeni` vede []: il disclaimer deve dirgli che non è "sicuro"
    body = client.post("/v1/allergeni/deduci", json={"ingredienti": ingredienti}).get_json()
    assert body["allergeni"] == []
    assert "solo quelli certi" in body["disclaimer"]
    assert body["warning"]


def test_ricetta_404_ha_disclaimer(client, monkeypatch):
    monkeypatch.setattr(db, "carica_grafo", lambda: _DBRicetta(None))
    r = client.get("/v1/ricetta/manca/allergeni?lang=es")
    assert r.status_code == 404
    body = r.get_json()
    assert "allergeni" not in body
    assert "no significa" in body["disclaimer"]


def test_ricetta_500_ha_disclaimer_e_nessuna_lista(client, monkeypatch):
    monkeypatch.setattr(db, "carica_grafo", lambda: _DBCheGuasta())
    r = client.get("/v1/ricetta/x/allergeni")
    assert r.status_code == 500
    body = r.get_json()
    assert body.get("allergeni") is None    # garanzia esistente: l'errore non è una lista vuota
    assert "non vuol dire che non ce ne siano" in body["disclaimer"]


# ── frontend: il box allergeni non sparisce quando non ci sono certi ────────────

def test_frontend_box_allergeni_sempre_visibile_con_possibili():
    js = (pathlib.Path(__file__).resolve().parent.parent / "static" / "matter.js").read_text()
    i = js.index("async function _caricaAllergeniRicetta")
    corpo = js[i:js.index("\n}\n", i)]
    assert "if(!dett.length && !(j.allergeni||[]).length) return;" not in corpo
    assert "allergeni_possibili" in corpo
    assert "informazione_insufficiente" in corpo
