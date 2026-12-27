# -*- coding: utf-8 -*-
"""PR allergeni-procedimento (audit allergeni 27/12 su 1027 ricette di produzione + verifica frontend 27/12).

1. (C1) Il calcolo allergeni di una ricetta legge anche il PROCEDIMENTO: un allergene citato nei passi e
   non negli ingredienti entra tra i POSSIBILI con il motivo «citato nel procedimento: "<frase>"»; non
   toglie mai nulla; negazioni chiare escluse; senza procedimento l'esito è identico (contratto Cifra).
2. (C2) «paneer» = formaggio: Latte certo, niente Glutine.
3. (C3, C4) Nome legale dei solfiti e vini per nome: Solfiti certi.
4. (C5) orecchiette, trofie, noodles… Glutine; scorfano, gallinella, fish sauce: Pesce.
5. (P2a, P2b) «olio di supporto», «Rhum di Martinica»: niente Solfiti finti.
6. (FE-01, FE-02) «aceto» da solo: Solfiti possibili; amari e fernet: prodotto composto da verificare.
Ogni caso «prima» falliva su master 0c3626d. Niente DB: le rotte usano un DB finto."""
import json

import pytest
from flask import Flask

import db
import routes.allergeni as al
from routes.allergeni import analizza_allergeni, analizza_dieta, bp_allergeni


def _certi(ing, **k):
    return set(analizza_allergeni(ing, **k)["allergeni"])


def _poss(ing, **k):
    return {p["id"]: p for p in analizza_allergeni(ing, **k)["possibili"]}


def _da_verificare(nome):
    return analizza_allergeni([nome])["informazione_insufficiente"]


# ── 1. procedimento ──────────────────────────────────────────────────────────────────────────────

# casi reali dell'audit (id della ricetta di produzione, frase del procedimento)
CASI_AUDIT = [
    ("ric-fig-acqua-pazza-alle-vongole", ["vongole", "pomodorini", "aglio", "prezzemolo", "olio"],
     "Servi subito in piatti fondi caldi. Accompagna con pane casereccio tostato per scarpetta.", 1),
    ("ric-fig-bock", ["acqua", "luppolo", "lievito"], "Aggiungi 5 kg di malto e mescola bene per evitare grumi.", 1),
    ("ric-gen-nasi-goreng-saltato-al-wok", ["riso", "carote", "piselli", "cipolla"],
     "Aggiungi le verdure e i gamberetti, cuoci per pochi secondi.", 2),
    ("ric-cls-cassata-siciliana-rivisitata", ["ricotta", "zucchero", "frutta candita"],
     "Ricopri la cassata con la pasta di mandorle e decora con cioccolato fondente fuso.", 8),
    ("ric-fig-bourride", ["merluzzo", "aglio", "olio"],
     "Per il lassi, mescola 200 ml di yogurt, 200 ml d'acqua, 50 g di zucchero.", 7),
]


@pytest.mark.parametrize("rid,ingredienti,passo,aid", CASI_AUDIT, ids=[c[0] for c in CASI_AUDIT])
def test_allergene_citato_nel_procedimento_e_possibile_con_la_frase(rid, ingredienti, passo, aid):
    assert aid not in _certi(ingredienti) and aid not in _poss(ingredienti)        # prima: invisibile
    p = _poss(ingredienti, procedimento=[{"n": 1, "testo": passo}])
    assert aid in p, rid
    assert p[aid]["motivo"].startswith('citato nel procedimento: "')
    assert p[aid]["termine"] and p[aid]["termine"].lower() in passo.lower()
    assert aid not in _certi(ingredienti, procedimento=[passo])                  # mai certo dal procedimento


def test_il_procedimento_non_toglie_mai_nulla():
    ing = ["spaghetti", "vongole", "aglio", "pesto", "zorbaflex"]
    prima = analizza_allergeni(ing)
    dopo = analizza_allergeni(ing, procedimento=["Cuoci senza burro e senza glutine.", "Servi con pane."])
    assert set(prima["allergeni"]) == set(dopo["allergeni"])
    assert {p["id"]: p for p in prima["possibili"]}.items() <= {p["id"]: p for p in dopo["possibili"]}.items()
    assert prima["informazione_insufficiente"] == dopo["informazione_insufficiente"]


def test_un_possibile_degli_ingredienti_resta_col_suo_motivo():
    p = _poss(["pesto"], procedimento=["Aggiungi il parmigiano."])
    assert p[7]["termine"] == "pesto"                       # il motivo degli ingredienti non cambia


@pytest.mark.parametrize("frase,aid", [
    ("Cuoci senza burro.", 7),
    ("Al posto del burro usa olio extravergine.", 7),
    ("Usa olio al posto dell'uovo.", 3),
    ("Se vuoi evitare il latte, usa acqua.", 7),
    ("Non aggiungere uova.", 3),
    ("Prepara senza farina di frumento, solo con amido di mais.", 1),
    ("Senza burro né latte né panna.", 7),
    ("Cook without butter.", 7),
])
def test_negazione_chiara_non_aggiunge(frase, aid):
    assert aid not in _poss(["patate", "sale"], procedimento=[frase])


@pytest.mark.parametrize("frase,aid", [
    ("Cuoci senza bruciare il burro.", 7),            # «senza» + verbo: il burro c'è
    ("Cuoci senza coperchio e aggiungi il latte.", 7),  # la negazione si ferma a «e»
    ("Prepara senza glutine la farina di frumento.", 1),
    ("Usa burro al posto dell'olio.", 7),
    ("Se desideri, aggiungi un goccio di latte.", 7),   # facoltativo: possibile (audit C7)
])
def test_nel_dubbio_resta_possibile(frase, aid):
    assert aid in _poss(["patate", "sale"], procedimento=[frase])


@pytest.mark.parametrize("ingredienti,frase,aid", [
    (["farina di ceci", "acqua"], "Mescola la farina con l'acqua.", 1),
    (["latte di cocco", "riso"], "Aggiungi il latte e cuoci.", 7),
    (["burro di cacao"], "Sciogli il burro a bagnomaria.", 7),
    (["pasta di pistacchio", "zucchero"], "Stendi la pasta sul piatto.", 1),
])
def test_rimando_a_un_ingrediente_gia_in_lista_non_aggiunge(ingredienti, frase, aid):
    assert aid not in _poss(ingredienti, procedimento=[frase])


def test_rimando_con_una_parola_nuova_aggiunge():
    assert 1 in _poss(["farina di riso", "acqua"], procedimento=["Aggiungi la farina di frumento."])


@pytest.mark.parametrize("frase", [
    "Condisci con sale a grana grossa.",
    "Lascia frollare la carne due giorni.",
    "Forma delle palline grandi come una noce.",
    "Impasta a lungo e forma i panetti.",
    "Aggiungi 100 g di zucchero e 220 g di acqua.",
    # dalla rilettura dei 141 possibili della prima versione sulle 1027 ricette
    "Frulla fino a ottenere una pasta liscia.",
    "Lasciale riposare in uno scolapasta.",
    "Gli aromi si integrano in 12 ore.",
    "Il bicchiere deve appannarsi.",
    "Rimuovi il nocciolo e snocciola le olive.",
    "Tosta finché profuma di nocciola, color nocciola.",
    "Versa in una coppetta Martini fredda.",
    "Usa un fusto con carbonazione forzata.",
    "Spennella con olio usando un pennello.",
    "Sgrana il riso con una forchetta.",
    "Metti in congelatore; se usi verdure surgelate, scongelale.",
    "Il tin deve essere ben gelato al tatto.",
    "Cuoci finché si formano delle crepe in superficie.",
    "Il colore deve essere rosa cipria-salmone.",
    "Massaggia la pasta di spezie sulla carne.",
    "Sono solo alcolici, niente succhi o panna.",
    "Filtra il brodo e fai un soffritto; il ragù deve essere denso.",
    "Servi il risotto caldo.",
])
def test_parole_del_procedimento_che_non_sono_ingredienti(frase):
    r = analizza_allergeni(["farina di riso", "acqua", "sale"], procedimento=[frase])
    assert r["possibili"] == [] and r["allergeni"] == []


@pytest.mark.parametrize("lang,inizio", [("en", 'mentioned in the method: "'),
                                          ("es", 'citado en el procedimiento: "')])
def test_motivo_tradotto(lang, inizio):
    p = _poss(["vongole"], procedimento=["Servi con pane tostato."], lang=lang)
    assert p[1]["motivo"].startswith(inizio)


def test_frase_lunga_accorciata():
    p = _poss(["vongole"], procedimento=["Servi con pane " + "molto " * 100 + "buono."])
    assert len(p[1]["motivo"]) < 260 and p[1]["motivo"].endswith('…"')


@pytest.mark.parametrize("procedimento", [
    "Servi con pane.",                                   # testo
    ["Servi con pane."],                                 # lista di testi
    [{"n": 1, "numero_chiave": None, "testo": "Servi con pane."}],   # passi della ricetta
    [[{"testo": "Servi con pane."}]],                    # it + en/es concatenati dal client
])
def test_forme_del_procedimento(procedimento):
    assert 1 in _poss(["vongole"], procedimento=procedimento)


@pytest.mark.parametrize("procedimento", [None, [], "", [{"testo": ""}], [None, 3]])
def test_senza_procedimento_esito_identico(procedimento):
    for ing in (["vongole", "aglio"], ["pesto", "zorbaflex"], ["gamberi", "vino"]):
        assert analizza_allergeni(ing, procedimento=procedimento) == analizza_allergeni(ing)


def test_dieta_dal_procedimento_al_piu_non_determinabile():
    ing = ["riso", "zucchine", "olio evo", "sale"]
    assert analizza_dieta(ing)["stato"]["senza_glutine"] == "si"
    st = analizza_dieta(ing, procedimento=["Servi con crostini di pane."])["stato"]
    assert st["senza_glutine"] == "non_determinabile"
    assert analizza_dieta(ing, procedimento=None) == analizza_dieta(ing)


# ── rotte ────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def client():
    app = Flask(__name__)
    app.register_blueprint(bp_allergeni)
    app.config["TESTING"] = True
    return app.test_client()


def test_deduci_con_procedimento(client):
    b = client.post("/v1/allergeni/deduci", json={
        "ingredienti": ["vongole", "aglio"], "procedimento": [{"testo": "Accompagna con pane tostato."}]}).get_json()
    assert b["allergeni"] == [14]
    poss = {p["id"]: p for p in b["allergeni_possibili"]}
    assert poss[1]["motivo"] == 'citato nel procedimento: "Accompagna con pane tostato."'
    assert "solo quelli certi" in b["disclaimer"]


@pytest.mark.parametrize("ingredienti", [["vongole", "aglio"], ["orzata", "zorbaflex", "gamberi"], ["pomodoro"]])
def test_deduci_senza_procedimento_risposta_di_sempre(client, ingredienti):
    # contratto Cifra (matter-cifra/v0): chi passa solo gli ingredienti riceve la stessa risposta
    a = client.post("/v1/allergeni/deduci", json={"ingredienti": ingredienti}).get_json()
    r = analizza_allergeni(ingredienti)
    atteso = al._risposta_allergeni(r, "it")
    atteso["disclaimer"] = al._disclaimer("it", r)
    assert a == atteso


@pytest.mark.parametrize("valore", [{"testo": "pane"}, 3, True])
def test_deduci_procedimento_di_tipo_sbagliato_400(client, valore):
    r = client.post("/v1/allergeni/deduci", json={"ingredienti": ["vongole"], "procedimento": valore})
    assert r.status_code == 400 and "procedimento" in r.get_json()["errore"]


def test_deduci_procedimento_troppo_lungo_400(client):
    r = client.post("/v1/allergeni/deduci", json={"ingredienti": ["vongole"], "procedimento": ["x" * 100_001]})
    assert r.status_code == 400


class _Riga(dict):
    pass


class _DB:
    def __init__(self, riga):
        self.riga = riga
        self.sql = None

    def execute(self, sql, params=()):
        self.sql = sql
        riga = self.riga

        class _Cur:
            def fetchone(self_inner):
                return riga
        return _Cur()


def test_rotta_ricetta_legge_il_procedimento(client, monkeypatch):
    finto = _DB(_Riga(ingredienti='["vongole", "aglio"]',
                      procedimento=json.dumps([{"n": 1, "testo": "Servi con crostini di pane."}])))
    monkeypatch.setattr(db, "carica_grafo", lambda: finto)
    b = client.get("/v1/ricetta/r1/allergeni").get_json()
    assert b["allergeni"] == [14]
    assert [p["id"] for p in b["allergeni_possibili"]] == [1]
    assert "crostini di pane" in b["allergeni_possibili"][0]["motivo"]


def test_rotta_ricetta_legge_anche_en_es_se_ci_sono(client, monkeypatch):
    finto = _DB(_Riga(ingredienti=["vongole"], procedimento=[{"testo": "Servi."}],
                      procedimento_en=None, procedimento_es=[{"testo": "Sirve con pan y salsa de soia."}]))
    monkeypatch.setattr(db, "carica_grafo", lambda: finto)
    b = client.get("/v1/ricetta/r1/allergeni").get_json()
    assert 6 in {p["id"] for p in b["allergeni_possibili"]}


def test_rotta_ricetta_senza_colonna_procedimento_come_prima(client, monkeypatch):
    finto = _DB(_Riga(ingredienti='["noccioline", "pomodoro"]'))
    monkeypatch.setattr(db, "carica_grafo", lambda: finto)
    b = client.get("/v1/ricetta/r1/allergeni").get_json()
    assert b["allergeni"] == [] and {p["id"] for p in b["allergeni_possibili"]} == {5, 8}


def test_menu_voce_con_procedimento(monkeypatch):
    from routes import menu_builder as mb
    voce = {"nome": "Acqua pazza", "ingredienti": ["vongole", "aglio"],
            "procedimento": ["Servi con pane casereccio."]}
    senza = {"nome": "Acqua pazza", "ingredienti": ["vongole", "aglio"]}
    mb._analizza_voci_allergeni([voce, senza], "it")
    assert [d["id"] for d in voce.get("allergeni_da_verificare", [])] == [1]
    assert "allergeni_da_verificare" not in senza
    assert voce["dieta"]["senza_glutine"] is False
    # le voci di prima (senza procedimento) mantengono la stessa impronta
    assert mb._impronta_voce({"nome": "x", "ingredienti": ["a"]}) == \
        mb._impronta_voce({"nome": "x", "ingredienti": ["a"], "procedimento": []})
    assert mb._impronta_voce({"nome": "x", "ingredienti": ["a"]}) != \
        mb._impronta_voce({"nome": "x", "ingredienti": ["a"], "procedimento": ["Servi con pane."]})


# ── 2-6. parole ──────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("nome", ["paneer", "palak paneer", "paneer fritto", "Paneer"])
def test_paneer_e_formaggio_non_pane(nome):
    c = _certi([nome])
    assert 7 in c and 1 not in c, nome


@pytest.mark.parametrize("nome", ["anidride solforosa", "SO2", "SO2 (anidride solforosa)", "E220", "e-224", "E228",
                                  "metabisolfito di potassio", "bisolfito di sodio", "solfito di sodio",
                                  "Barolo", "Nebbiolo", "Chardonnay", "Nero d'Avola", "Lillet Blanc", "Dubonnet",
                                  "Risotto al Barolo", "Affinamento in Barrique di Nebbiolo",
                                  "Porto", "Porto tawny", "martini dry", "Martini Bianco"])
def test_solfiti_certi(nome):
    assert 12 in _certi([nome]), nome


@pytest.mark.parametrize("nome", ["olio di supporto", "olio di semi di supporto", "trasporto", "Rhum di Martinica",
                                  "rum agricolo della Martinica", "funghi portobello", "E 2200", "e229"])
def test_falsi_solfiti_corretti(nome):
    assert 12 not in _certi([nome]) and 12 not in _poss([nome]), nome


@pytest.mark.parametrize("nome", ["orecchiette", "orecchiette con cime di rapa", "trofie", "trofie al pesto",
                                  "fusilli", "farfalle", "ditalini", "ziti", "pasta ziti", "cavatelli", "pici",
                                  "fregola", "udon", "noodles", "egg noodles", "baguette"])
def test_glutine_certo(nome):
    assert 1 in _certi([nome]), nome


@pytest.mark.parametrize("nome", ["noodles di riso", "rice noodles", "glass noodles", "noodles di vetro",
                                  "noodles di patata dolce", "noodles di konjac", "shirataki noodles"])
def test_noodles_non_di_grano_senza_glutine_certo(nome):
    assert 1 not in _certi([nome]), nome


def test_noodles_resta_da_verificare():
    assert _da_verificare("noodles") and _da_verificare("egg noodles")
    assert 3 in _certi(["egg noodles"])


@pytest.mark.parametrize("nome", ["scorfano", "filetti di scorfano", "gallinella", "gallinella di mare",
                                  "fish sauce", "nam pla", "nuoc mam"])
def test_pesce_certo(nome):
    assert 4 in _certi([nome]), nome


def test_gallinella_d_acqua_non_e_pesce():
    assert 4 not in _certi(["gallinella d'acqua"])


@pytest.mark.parametrize("nome", ["buttermilk", "latticello"])
def test_latticello_latte(nome):
    assert 7 in _certi([nome])


@pytest.mark.parametrize("nome", ["aceto", "Aceto", "aceto bianco", "aceto di mele", "aceto di riso", "aceto di malto",
                                  "vinegar", "rice vinegar"])
def test_aceto_solfiti_almeno_possibili(nome):
    p = _poss([nome])
    assert 12 in p or 12 in _certi([nome]), nome
    if 12 in p:
        assert "1333/2008" in p[12]["motivo"]


@pytest.mark.parametrize("nome", ["aceto balsamico", "aceto di vino rosso", "glassa di aceto balsamico"])
def test_aceto_di_vino_e_balsamico_restano_certi(nome):
    assert 12 in _certi([nome])


def test_insalata_con_aceto_niente_bollino_di_assenza_solfiti():
    r = analizza_allergeni(["lattuga, olio, aceto", "Insalata verde"], nome_piatto="Insalata verde")
    assert 12 in {p["id"] for p in r["possibili"]}
    assert r["warning"]


@pytest.mark.parametrize("nome", ["acetosella", "acetosa"])
def test_acetosella_e_un_erba(nome):
    assert 12 not in _poss([nome]) and 12 not in _certi([nome])


def test_madre_di_aceto_resta_da_verificare():
    assert _da_verificare("madre di aceto")


@pytest.mark.parametrize("nome", ["amaro", "Amaro", "amaro del capo", "amari", "fernet", "Fernet-Branca", "bitter"])
def test_amari_prodotto_composto(nome):
    ins = _da_verificare(nome)
    assert ins and ins[0]["motivo"] == al._MOTIVO_COMPOSTO, nome


@pytest.mark.parametrize("nome", ["cacao amaro", "cioccolato amaro", "mandorle amare"])
def test_amaro_aggettivo_non_e_un_liquore(nome):
    assert all(v["motivo"] != al._MOTIVO_COMPOSTO for v in _da_verificare(nome)), nome


def test_infarinare_non_rimanda_alla_farina_in_lista():
    # audit 27/12, ric-cls-torta-caprese-rivisitata: farina di mandorle in lista, tortiera infarinata
    p = _poss(["farina di mandorle", "burro", "uova"], procedimento=["Versa l'impasto in una tortiera imburrata e infarinata."])
    assert 1 in p


# ── scheda ricetta (static/matter.js): il procedimento va a /v1/allergeni/deduci ──────────────────

def _corpo_inviato_dalla_scheda(dati):
    import shutil
    import subprocess
    from js_funzioni import estrai_funzione, leggi
    node = shutil.which("node")
    if not node:
        pytest.skip("node non disponibile")
    f = estrai_funzione(leggi("static/matter.js"), "async function _caricaAllergeniRicetta(")
    script = ("var _corpi=[]; var _box=[]; var _lang='it'; var _ALLERG_ERR_BOX='ERR';\n"
              "function _statoHeaders(h){ return h||{}; } function _escV(s){ return String(s); }\n"
              "function _L(o){ return o.it; } function _mostraBoxAllerg(h){ _box.push(h); }\n"
              "async function fetch(url, opz){ _corpi.push({url:url, corpo:JSON.parse(opz.body)});\n"
              "  return {ok:true, status:200, json: async function(){ return {allergeni:[], dettaglio:[],"
              " allergeni_possibili:[{id:1,nome:'Glutine',motivo:'citato nel procedimento: \"Servi con pane.\"'}],"
              " informazione_insufficiente:[], warning:'w', disclaimer:'d'}; }}; }\n"
              + f + "\n(async function(){ await _caricaAllergeniRicetta(" + json.dumps(dati) + ");"
              " console.log(JSON.stringify({corpi:_corpi, box:_box})); })();\n")
    p = subprocess.run([node, "-"], input=script, capture_output=True, text=True, timeout=30)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout.strip().splitlines()[-1])


def test_scheda_manda_il_procedimento():
    import os, sys
    sys.path.insert(0, os.path.dirname(__file__))
    out = _corpo_inviato_dalla_scheda({"ingredienti": [{"nome": "vongole"}],
                                       "procedimento": [{"n": 1, "testo": "Servi con pane."}]})
    corpo = out["corpi"][0]["corpo"]
    assert out["corpi"][0]["url"] == "/v1/allergeni/deduci"
    assert corpo["ingredienti"] == ["vongole"] and corpo["procedimento"] == [{"n": 1, "testo": "Servi con pane."}]
    assert "citato nel procedimento" in out["box"][0]          # il motivo arriva nel riquadro «Da verificare»


def test_scheda_senza_procedimento_corpo_di_sempre():
    import os, sys
    sys.path.insert(0, os.path.dirname(__file__))
    out = _corpo_inviato_dalla_scheda({"ingredienti": ["vongole"]})
    assert out["corpi"][0]["corpo"] == {"ingredienti": ["vongole"], "lang": "it"}
