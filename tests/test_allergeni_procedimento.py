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
Ogni caso «prima» falliva su master 0c3626d. Niente DB: le rotte usano un DB finto.
Revisione interna #871 (in fondo al file, sezione «#871»): A1 paneer accanto a una parola ignota, A2 ReDoS e
limite di lunghezza, A3 negazione che si ferma a «o/e/ma/poi», A4 variante senza allergene in lista, A5 Oporto,
A6 formati di riso/mais e torta Madeira.
Verifica interna #871, secondo giro (sezioni «N1», «871b»): N1 ogni parola della voce deve essere riconosciuta
(test su tutte le sostituzioni e le radici, tests/dati/nomi_classe_n1.py), A2 parentesi lineari e tempo di TUTTE
le regex del modulo (tests/dati/regex_allergeni.py), N2 negazione solo dell'ingrediente intero, N3 «senza» + verbo."""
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
    ("Non aggiungere uova.", 3),                        # giro 3 (N2bis): «non aggiungere» non è una forma chiusa
])
def test_nel_dubbio_resta_possibile(frase, aid):
    assert aid in _poss(["patate", "sale"], procedimento=[frase])


@pytest.mark.parametrize("ingredienti,frase,aid", [
    (["farina 00", "acqua"], "Mescola la farina con l'acqua.", 1),
    (["latte intero", "riso"], "Aggiungi il latte e cuoci.", 7),
    (["burro", "zucchero"], "Ungi lo stampo con il burro.", 7),
])
def test_rimando_a_una_voce_che_porta_gia_l_allergene_non_lo_duplica(ingredienti, frase, aid):
    # l'allergene è già certo dagli ingredienti: il procedimento non aggiunge un possibile in più
    r = analizza_allergeni(ingredienti, procedimento=[frase])
    assert aid in r["allergeni"] and aid not in {p["id"] for p in r["possibili"]}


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

@pytest.mark.parametrize("nome", ["paneer", "Paneer", "paneer e spinaci"])     # #871 A1: col resto riconosciuto
def test_paneer_e_formaggio_non_pane(nome):
    c = _certi([nome])
    assert 7 in c and 1 not in c, nome


@pytest.mark.parametrize("nome", ["anidride solforosa", "SO2", "SO2 (anidride solforosa)", "E220", "e-224", "E228",
                                  "metabisolfito di potassio", "bisolfito di sodio", "solfito di sodio",
                                  "Barolo", "Nebbiolo", "Chardonnay", "Nero d'Avola", "Lillet Blanc", "Dubonnet",
                                  "Risotto al Barolo", "Affinamento in Barrique di Nebbiolo",
                                  "Porto", "Porto tawny", "martini dry", "Martini Bianco",
                                  "Madeira", "vino Madeira"])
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


# ── revisione interna #871 ──────────────────────────────────────────────────────────────────────
import time  # noqa: E402

# A1 (ALTA): «paneer» accanto a una parola che il motore non conosce (spesso un pane) non perde il Glutine
# certo che master 0c3626d dava e non dà «senza glutine: sì»; la parola ignota resta da verificare.
PANEER_CON_PAROLA_IGNOTA = ["naan al paneer", "paneer tikka con naan", "paneer paratha", "paneer samosa",
                            "paneer roti", "paneer wrap", "paneer kulcha", "paneer e naan", "palak paneer"]


@pytest.mark.parametrize("nome", PANEER_CON_PAROLA_IGNOTA)
def test_871_a1_paneer_accanto_a_parola_ignota_tiene_il_glutine(nome):
    r = analizza_allergeni([nome])
    assert {1, 7} <= set(r["allergeni"]), nome
    assert r["informazione_insufficiente"], nome
    assert analizza_dieta([nome])["stato"]["senza_glutine"] == "no", nome


def test_871_a1_pane_e_paneer():
    assert {1, 7} <= _certi(["pane e paneer"])
    assert analizza_dieta(["pane e paneer"])["stato"]["senza_glutine"] == "no"


def test_871_a1_nome_del_piatto_con_paneer():
    assert 1 in _certi(["paneer", "yogurt"], nome_piatto="Paneer tikka con naan")
    assert 1 not in _certi(["paneer", "spinaci"], nome_piatto="Paneer e spinaci")


def test_871_a1_paneer_sostituisce_solo_la_sua_parola():
    # cade con la mutazione M7 (r"\bpaneer\b.*": la sostituzione si mangia il resto della voce)
    assert {2, 7} <= _certi(["paneer e gamberi"])
    assert {7, 8} <= _certi(["paneer e mandorle"])


# A2 (ALTA, SEC): ReDoS e lunghezza. Testi ostili da 100.000 caratteri: meno di 1 s di CPU, e la risposta dice
# che il procedimento non è stato letto tutto.
_N = 100_000
_OSTILI = {
    "senza_spazi": "a" * _N,
    "appan_ripetuto": "appan" * (_N // 5),
    "parola_lunga_grano": "x" * (_N - 4) + "gran",
    "gela_ripetuto": "gela" * (_N // 4),
    "ingredienti_attaccati": "pastaburrolattefarinapane" * (_N // 25),
    "frasi_uniche": "".join(f"p{i}. " for i in range(_N // 6)),
    "negazioni": "senza " * (_N // 6),
    "negazioni_virgole": "senza burro, " * (_N // 13),
    "uova_di": "uova di " * (_N // 8),
    "pasta_di": "pasta di " * (_N // 9),
    "apostrofi": "dell'" * (_N // 5),
    "noodles_di": "noodles di " * (_N // 11),
}


@pytest.mark.parametrize("nome", sorted(_OSTILI))
def test_871_a2_procedimento_ostile_100k_sotto_un_secondo(nome):
    t = time.process_time()
    r = analizza_allergeni(["farina di riso"], procedimento=[_OSTILI[nome]])
    assert time.process_time() - t < 1.0, nome
    assert any(v["ingrediente"] == "procedimento" and "troppo lungo" in v["motivo"]
               for v in r["informazione_insufficiente"]), nome


def _regex_nuove():
    # tutte le regex nuove della PR (procedimento, parole, formati, negazioni): nessuna deve avere costo
    # quadratico su un testo lungo, indipendentemente dal limite di lunghezza
    import re as _re
    pats = [p for p, _r in al._RE_FF_PROCEDIMENTO]
    pats += [p for aid in (1, 4, 7, 12) for p in al._MAPPA_PAROLA[aid]]
    for nome in ("_RE_NOODLES_NON_GRANO", "_RE_FORMATI_NUOVI_SG", "_RE_PANEER_FF"):
        if hasattr(al, nome):
            pats.append(getattr(al, nome))
    for nome in ("_RE_INIZIO_NEGAZIONE", "_RE_PAROLA_NEG", "_RE_FRASI", "_RE_POSSIBILI_NON_PROC", "_RE_FORMATI_NUOVI",
                 "_RE_FORMATO_PASTA", "_RE_TESTA_AMARO", "_RE_COMPOSTO_LIQUORI", "_RE_SOLO_ACETO", "_RE_NOODLES"):
        pats.append(getattr(al, nome).pattern)
    return [_re.compile(p) for p in pats]


def test_871_a2_regex_nuove_lineari_su_100k():
    lenti = []
    for rx in _regex_nuove():
        for nome, testo in _OSTILI.items():
            t = time.process_time()
            for _m in rx.finditer(testo):
                pass
            if time.process_time() - t > 0.25:
                lenti.append((rx.pattern[:60], nome))
    assert not lenti, lenti


def test_871_a2_il_procedimento_letto_conta_ancora():
    r = analizza_allergeni(["vongole"], procedimento=["Servi con pane tostato. " + "Mescola. " * 5000])
    assert 1 in {p["id"] for p in r["possibili"]}
    assert any(v["ingrediente"] == "procedimento" for v in r["informazione_insufficiente"])


def test_871_a2_oltre_il_limite_non_si_cerca_ma_si_dice():
    passi = [f"Passo {i}: mescola." for i in range(400)] + ["Aggiungi il latte."]
    r = analizza_allergeni(["riso"], procedimento=passi)
    assert 7 not in {p["id"] for p in r["possibili"]}
    assert any(v["ingrediente"] == "procedimento" for v in r["informazione_insufficiente"])
    assert analizza_dieta(["riso"], procedimento=passi)["stato"]["senza_lattosio"] == "non_determinabile"


def test_871_a2_ricetta_lunga_vera_non_e_tagliata():
    # il procedimento più lungo delle 1027 ricette ha 5.317 caratteri e 37 frasi
    passi = [{"n": i, "testo": f"Passo {i}: mescola con cura per un minuto. Poi lascia riposare un poco."}
             for i in range(40)]
    r = analizza_allergeni(["riso"], procedimento=passi)
    assert r["informazione_insufficiente"] == []


def test_871_a2_lista_annidata_profonda_non_rompe():
    p = ["Servi con pane."]
    for _ in range(3000):
        p = [p]
    r = analizza_allergeni(["vongole"], procedimento=p)
    assert any(v["ingrediente"] == "procedimento" for v in r["informazione_insufficiente"])


def test_871_a2_rotta_deduci_99k_sotto_un_secondo(client):
    t = time.process_time()
    r = client.post("/v1/allergeni/deduci", json={"ingredienti": ["vongole"], "procedimento": ["a" * 99_000]})
    assert time.process_time() - t < 1.0
    assert r.status_code == 200
    assert any(v["ingrediente"] == "procedimento" for v in r.get_json()["informazione_insufficiente"])


def test_871_a2_rotta_ricetta_100k_sotto_un_secondo(client, monkeypatch):
    finto = _DB(_Riga(ingredienti='["vongole"]', procedimento=json.dumps([{"testo": "appan" * 20_000}])))
    monkeypatch.setattr(db, "carica_grafo", lambda: finto)
    t = time.process_time()
    b = client.get("/v1/ricetta/r1/allergeni").get_json()
    assert time.process_time() - t < 1.0
    assert b["allergeni"] == [14]
    assert any(v["ingrediente"] == "procedimento" for v in b["informazione_insufficiente"])


def test_871_a2_menu_voce_100k_sotto_un_secondo():
    from routes import menu_builder as mb
    voce = {"nome": "Acqua pazza", "ingredienti": ["vongole", "aglio"], "procedimento": ["a" * _N]}
    t = time.process_time()
    mb._analizza_voci_allergeni([voce], "it")
    assert time.process_time() - t < 1.0
    assert "procedimento troppo lungo" in voce.get("allergeni_warning", "")
    assert not any(voce["dieta"].values())


# A3 (media): la negazione si ferma a «o», «e», «ma», «poi» (prosegue solo con «né»); «non serve» non nega.
@pytest.mark.parametrize("frase", ["Servi senza ghiaccio o latte caldo.", "Sono solo alcolici, niente succhi o panna."])
def test_871_a3_negazione_si_ferma_a_o(frase):
    assert 7 in _poss(["patate", "sale"], procedimento=[frase])


@pytest.mark.parametrize("frase", ["Servi senza ghiaccio e latte a parte.",
                                   "Servi senza zucchero ma panna montata a parte.",
                                   "Cuoci senza coperchio poi burro e salvia."])
def test_871_a3_negazione_si_ferma_a_e_ma_poi(frase):
    # cade con la mutazione M2 («e/ma/poi» che proseguono la negazione)
    assert 7 in _poss(["patate", "sale"], procedimento=[frase])


@pytest.mark.parametrize("frase", ["Non serve il latte.", "Non serve altro burro."])
def test_871_a3_non_serve_non_e_una_negazione(frase):
    # cade con la mutazione M4 («non serve» tra le negazioni)
    assert 7 in _poss(["patate", "sale"], procedimento=[frase])


# A4 (media): una voce in lista che è una variante SENZA l'allergene non sopprime l'allergene del procedimento.
@pytest.mark.parametrize("ingredienti,frase,aid", [
    (["farina di riso", "acqua"], "Aggiungi la farina 00.", 1),
    (["latte di cocco", "riso"], "Aggiungi il latte intero.", 7),
    (["latte di cocco"], "Unisci il latte vaccino caldo.", 7),
    (["burro di cacao", "zucchero"], "Ungi lo stampo con il burro.", 7),
    (["burro di cacao"], "Sciogli il burro a bagnomaria.", 7),
    (["farina di ceci", "acqua"], "Mescola la farina con l'acqua.", 1),
])
def test_871_a4_variante_senza_allergene_in_lista_non_sopprime(ingredienti, frase, aid):
    assert aid not in _certi(ingredienti) and aid not in _poss(ingredienti)
    assert aid in _poss(ingredienti, procedimento=[frase])


# A5 (bassa): «Oporto» = Porto
@pytest.mark.parametrize("nome", ["Oporto", "vino di Oporto", "Oporto tonic"])
def test_871_a5_oporto_solfiti_certi(nome):
    assert 12 in _certi([nome]), nome


# A6 (bassa): formati nuovi di farina naturalmente senza glutine dichiarata: niente Glutine certo, da verificare
@pytest.mark.parametrize("nome", ["fusilli di riso", "fusilli di mais", "udon di riso", "farfalle di riso",
                                  "trofie di farina di ceci", "orecchiette di grano saraceno"])
def test_871_a6_formato_di_farina_senza_glutine(nome):
    assert 1 not in _certi([nome]) and _da_verificare(nome), nome


@pytest.mark.parametrize("nome", ["fusilli senza glutine", "noodles di soia", "fusilli di riso e frumento",
                                  "fusilli di farro"])
def test_871_a6_confine_resta_prudente(nome):
    # «senza glutine» come «pasta/spaghetti senza glutine» su master; soia: può avere frumento; frumento e farro
    assert 1 in _certi([nome]), nome


@pytest.mark.parametrize("nome", ["torta Madeira", "madeira cake", "Madeira cakes", "fetta di torta di madeira"])
def test_871_a6_torta_madeira_non_e_il_vino(nome):
    assert 12 not in _certi([nome]), nome


# ── verifica interna #871, secondo giro ─────────────────────────────────────────────────────────────
# N1 (ALTA): classe «una sostituzione o un allergene certo rende riconosciuta tutta la voce». Una voce è
# riconosciuta solo se OGNI parola significativa è spiegata (_parole_non_riconosciute). Test su TUTTI i membri:
# ogni sostituzione dei falsi amici e ogni radice che dà un allergene, accanto a una parola ignota
# (tests/dati/nomi_classe_n1.py). Il confronto con master per gli stessi nomi è nel test congelato.
import os  # noqa: E402
import sys  # noqa: E402

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "dati"))
import nomi_classe_n1 as _n1  # noqa: E402

_N1_SOSTITUZIONI = _n1.voci_sostituzioni(al)
_N1_RADICI = _n1.voci_radici(al)
_REGIMI = ("vegano", "vegetariano", "senza_glutine", "senza_lattosio")


def _mai_si(nome):
    for piatto in ("", "Piatto"):
        st = analizza_dieta([nome], nome_piatto=piatto)["stato"]
        assert all(st[k] != "si" for k in _REGIMI), (nome, piatto, st)
    assert analizza_allergeni([nome])["informazione_insufficiente"], nome


def test_n1_ogni_sostituzione_e_ogni_radice_ha_un_esempio():
    # il generatore copre tutti i membri: nessuna regola senza esempio, e gli esempi fanno scattare la regola
    assert len(_N1_SOSTITUZIONI) == len({p for p, _r in al._RE_FALSE_FRIEND} | set(al._FALSE_FRIEND))
    assert all(_N1_SOSTITUZIONI.values()) and all(_N1_RADICI.values())
    for pat, esempi in _N1_SOSTITUZIONI.items():
        for e in esempi:
            assert pat in al._FALSE_FRIEND or __import__("re").search(pat, " " + e + " "), (pat, e)


@pytest.mark.parametrize("regola", sorted(_N1_SOSTITUZIONI))
def test_n1_sostituzione_accanto_a_parola_ignota_mai_si(regola):
    for v in _N1_SOSTITUZIONI[regola]:
        for modello in _n1.MODELLI:
            _mai_si(modello.format(v=v))


@pytest.mark.parametrize("regola", sorted(_N1_RADICI))
def test_n1_radice_accanto_a_parola_ignota_mai_si(regola):
    for v in _N1_RADICI[regola]:
        for modello in _n1.MODELLI:
            _mai_si(modello.format(v=v))


def _sostituzione(regola):
    return dict(al._RE_FALSE_FRIEND).get(regola, al._FALSE_FRIEND.get(regola, ""))


@pytest.mark.parametrize("regola", sorted(r for r in _N1_SOSTITUZIONI if _sostituzione(r).strip()))
def test_n1_la_parola_scritta_dalla_sostituzione_non_copre_una_parola_uguale_dell_utente(regola):
    # «erba acetosa» → «erba erba acidula»: la sostituzione copre la SUA «erba», non quella scritta dall'utente
    # (le parole che il motore spiega anche da sole, come «formaggio», non contano)
    for w in [w for w in _sostituzione(regola).split() if al._parole_non_riconosciute(w) == [w]]:
        for v in _N1_SOSTITUZIONI[regola]:
            assert w in al._parole_non_riconosciute(f"{w} {v}"), (regola, w, v)


def test_n1_il_tracciamento_non_cambia_il_testo_normalizzato():
    # _normalizza_con_parole(traccia=True) segue le parole scritte dalle sostituzioni senza cambiare il testo
    for n in _n1.nomi_classe(al)[::3] + ["erba acetosa", "farina di semi di carrube", "uova di gamberi e paneer"]:
        assert al._normalizza_con_parole(n, traccia=True)[:3] == al._normalizza_con_parole(n)[:3], n


def test_n1_nomi_della_classe_nel_riferimento_congelato():
    # così il test congelato li confronta con master 0c3626d (mai meno prudenti): una regola nuova fa fallire
    # questo test finché il corpus non viene rigenerato
    rif = json.load(open(os.path.join(os.path.dirname(__file__), "dati", "riferimento_master_0c3626d.json"),
                         encoding="utf-8"))
    mancanti = [n for n in _n1.nomi_classe(al) if n not in rif]
    assert not mancanti, mancanti[:20]


# i casi della verifica interna (N1 e la nota su master), e i loro vicini
@pytest.mark.parametrize("nome", [
    "naan all'acetosa", "pita con acetosa", "wrap con acetosa", "chapati con acetosella", "gnudi all'acetosa",
    "beurre blanc all'acetosa", "acetosa naan", "orata con naan", "barolo naan", "scorfano zorbaflex",
    "limone e naan", "pomodoro con naan", "naan al pomodoro", "olio e naan", "paneer fritto con naan",
    "farina di riso e naan", "latte di cocco con naan", "noce moscata e naan", "fusilli di riso e naan",
    "erba acetosa naan",
])
def test_n1_casi_della_verifica_mai_si(nome):
    _mai_si(nome)


@pytest.mark.parametrize("nome,fuori", [
    ("naan al paneer", ["naan"]), ("paneer e zrqxv", ["zrqxv"]), ("orata con naan", ["naan"]),
    ("barolo naan", ["naan"]), ("salmone e salsiccia", ["salsiccia"]), ("sale per la salsa", []),
    ("olio per friggere, naan", ["naan"]), ("olio extravergine di oliva", []), ("latte intero", []),
    ("parmigiano reggiano grattugiato", []), ("farina di semi di carrube", []), ("burro di karité", []),
    ("acetosa", []), ("paneer", []), ("pomodori pelati a cubetti", []), ("zucchero semolato", []),
    ("erba acetosa", ["erba"]), ("acetosa e acetosella", []),
    # una sostituzione successiva PRIMA della parola scritta ne sposta la posizione (cade con la mutazione N1i)
    ("uova di lompo con acetosa", []), ("noce di cocco e acetosa", []), ("noce di cocco e acetosa zrqxv", ["zrqxv"]),
])
def test_n1_parole_non_riconosciute(nome, fuori):
    assert al._parole_non_riconosciute(nome) == fuori, nome


@pytest.mark.parametrize("nome", ["latte intero", "olio extravergine di oliva", "farina di riso", "acetosa",
                                  "paneer e spinaci", "burro fuso", "uova fresche", "pomodori pelati"])
def test_n1_voci_con_parole_note_restano_riconosciute(nome):
    # la regola non rende da verificare le voci fatte solo di parole note e di qualificatori
    assert not _da_verificare(nome), nome


def test_n1_qualificatori_non_sono_ingredienti():
    # nessuna parola dell'elenco chiuso dà un allergene, è un ingrediente noto o una radice di carne, pesce,
    # latticini o uova delle diete: un qualificatore non può nascondere un ingrediente
    for p in al._PAROLE_NON_INGREDIENTE:
        t = al._normalizza(p)[0]
        assert not al._certi(t) and not al._possibili(t), p
        assert not (" " + p).startswith(tuple(" " + r for r in al._NOTI_SENZA_ALLERGENI)), p
        assert not p.startswith(al._NON_VEGANO), p


def test_n1_un_qualificatore_da_solo_non_rende_riconosciuto():
    for nome in ("fresco", "grattugiato", "cascade", "scozzese", "per friggere", "extravergine"):
        assert _da_verificare(nome), nome


# A2 (media, SEC), secondo giro: le parentesi e TUTTE le regex del modulo, lineari su 100.000 caratteri.
import random as _random  # noqa: E402
import re as _re  # noqa: E402

import regex_allergeni as _rx  # noqa: E402

_VECCHIA_PARENTESI = _re.compile(r"\(([^)]*)\)")       # quella di master, quadratica


def test_871b_a2_parentesi_stesso_risultato_della_regex_di_prima():
    caso = _random.Random(871)
    for _ in range(5000):
        t = "".join(caso.choice("(()a ,x)e") for _ in range(caso.randint(0, 25)))
        assert al._gruppi_parentesi(t) == _VECCHIA_PARENTESI.findall(t), t
        assert al._sostituisci_parentesi(t, lambda g, tutto: "<" + g + ">") == \
            _VECCHIA_PARENTESI.sub(lambda m: "<" + m.group(1) + ">", t), t


_TUTTE_LE_REGEX = _rx.raccogli(
    al, voci=sorted(json.load(open(os.path.join(os.path.dirname(__file__), "dati", "riferimento_master_0c3626d.json"),
                                   encoding="utf-8")))[::7],
    procedimenti=["Servi con pane tostato e burro (o margarina).", "Aggiungi la farina 00; senza uova né panna.",
                  "Non usare il burro freddo, ma morbido.", "Frulla fino a una pasta liscia; spennella con olio."])


def test_871b_a2_raccolta_automatica_trova_le_regex_note():
    # controllo della raccolta: le regex dei difetti A2 ci sono (prima e seconda volta), e sono centinaia
    assert len(_TUTTE_LE_REGEX) > 250
    for p in (al._RE_VOCI_PARENTESI.pattern, al._RE_ELENCO_APERTO.pattern, al._RE_INIZIO_NEGAZIONE.pattern,
              r"\b\w*appann\w*", al._RE_USO_VOCE.pattern):
        assert p in _TUTTE_LE_REGEX, p


@pytest.mark.parametrize("pat", _TUTTE_LE_REGEX)
def test_871b_a2_ogni_regex_del_modulo_lineare_su_100k(pat):
    rx = _re.compile(pat)
    try:
        esempi = _n1.esempi_regex(pat)[:2]
    except Exception:                       # pragma: no cover (costrutto che il generatore non sa fare)
        esempi = []
    for nome, testo in _rx.ostili(esempi).items():
        t = time.process_time()
        for _m in rx.finditer(testo):
            pass
        assert time.process_time() - t < 1.0, (pat[:80], nome)


@pytest.mark.parametrize("nome,testo", [
    ("parentesi aperte", "(" * 99_000),                              # master: 92 s
    ("parentesi e spazio", "( a" * 33_000),
    ("misto con spazi", "pesce misto (" + " " * 99_000 + ")"),       # master: 100 s (split delle voci)
    ("misto con voci", "frutti di mare (" + "gamberi e " * 9_900 + ")"),
    ("e in testa", "e " * 50_000),                                    # list.pop(0) quadratico, da master
    ("annidate", "(" * 50_000 + ")" * 50_000),
    ("sostituzioni ripetute", "latte di cocco paneer " * 4_500),      # tratti delle sostituzioni da spostare
])
def test_871b_a2_ingrediente_ostile_100k(client, nome, testo):
    t = time.process_time()
    r = client.post("/v1/allergeni/deduci", json={"ingredienti": [testo]})
    assert r.status_code == 200
    analizza_dieta([testo])
    assert time.process_time() - t < 2.0, nome      # misurato: al più 0,8 s; margine per macchine più lente


def test_871b_a2_procedimento_con_parentesi_ostili():
    for p in ("(" * 20_000, "pesce misto (" + "gamberi e " * 1_990 + ")", "(a, " * 5_000 + ")"):
        t = time.process_time()
        analizza_allergeni(["acqua"], procedimento=[p])
        assert time.process_time() - t < 1.0, p[:30]


def test_871b_a2_elenco_lunghissimo_non_chiude_il_misto():
    # oltre _MAX_VOCI_PARENTESI voci l'elenco non è una composizione dichiarata: i possibili del misto restano
    assert not ({2, 14} & set(_poss(["pesce misto (merluzzo, gallinella)"])))
    lungo = "pesce misto (" + ", ".join(["merluzzo"] * (al._MAX_VOCI_PARENTESI + 1)) + ")"
    assert {2, 14} <= set(_poss([lungo]))


# N2 (media): una negazione davanti a un nome con un qualificatore, o a una parola che non è l'ingrediente, non
# toglie l'allergene: nel dubbio resta possibile.
@pytest.mark.parametrize("frase,aid", [
    ("Non usare il burro freddo, ma morbido.", 7), ("Non aggiungere il latte tutto in una volta.", 7),
    ("Non unire la farina tutta insieme.", 1), ("Non mettere le uova fredde di frigo.", 3),
    ("Mescola fino a una crema senza grumi di farina.", 1), ("Lavora senza pezzi di burro visibili.", 7),
    ("Senza dimenticarti del burro.", 7), ("Senza scordarti della panna.", 7),
    ("non serve la panna montata, basta quella liquida.", 7), ("Servi senza panna montata.", 7),
    ("Non aggiungere il latte in una volta sola.", 7), ("Senza uova sode.", 3), ("Senza l'aggiunta di burro.", 7),
    ("Non usare il latte scaldato in precedenza.", 7),
])
def test_871b_n2_negazione_di_una_variante_lascia_l_allergene(frase, aid):
    assert aid in _poss(["patate", "sale"], procedimento=[frase]), frase


@pytest.mark.parametrize("frase,aid", [
    ("Servi senza burro.", 7), ("Senza burro né latte.", 7), ("Al posto del burro usa olio extravergine.", 7),
    ("Senza farina di frumento, solo con amido di mais.", 1), ("Senza uova.", 3), ("Senza burro, ma con olio.", 7),
])
def test_871b_n2_negazione_dell_ingrediente_intero_resta(frase, aid):
    assert aid not in _poss(["patate", "sale"], procedimento=[frase]), frase


# verifica interna #871, giro 3 (N2bis): queste due frasi prima toglievano l'allergene (il test le fissava come
# negazioni): «senza X» seguito da altro e «non aggiungere … finché» ora lo lasciano possibile
@pytest.mark.parametrize("frase,aid", [("Senza burro cuoci le patate.", 7), ("Non aggiungere uova finché bolle.", 3)])
def test_871c_n2bis_le_frasi_che_il_test_fissava_ora_tengono_l_allergene(frase, aid):
    assert aid in _poss(["patate", "sale"], procedimento=[frase]), frase


# N3 (bassa): «senza» + verbo non nega (anche con il pronome attaccato); cade con la mutazione V5
@pytest.mark.parametrize("frase,aid", [
    ("Friggi senza infarinare il pesce.", 1), ("Senza dimenticarti del burro.", 7),
    ("Mescola senza aggiungere del latte.", 7),
])
def test_871b_n3_a3_senza_verbo_non_e_negazione(frase, aid):
    assert aid in _poss(["patate", "sale"], procedimento=[frase]), frase


def test_871b_a2_quantita_in_testa_lineare():
    # prima un ciclo di list.pop(0): quadratico nel numero di parole di quantità in testa (da master)
    t = time.process_time()
    assert al._n_da_saltare(["e"] * 1_000_000 + ["burro"]) == 1_000_000
    assert time.process_time() - t < 1.0


# ── #871, CI 27/12: tetto per singolo nome di ingrediente ─────────────────────────────────────────────
def test_871c_ingrediente_oltre_2000_caratteri_va_in_insufficiente():
    from routes.allergeni import analizza_allergeni, _MAX_CARATTERI_INGREDIENTE
    lungo = "farina di frumento " + "x" * 2100
    r = analizza_allergeni([lungo])
    assert 1 in r["allergeni"], "un allergene scritto all'inizio resta certo"
    assert any("2000" in v["motivo"] for v in r["informazione_insufficiente"]), "il taglio va dichiarato"
    assert _MAX_CARATTERI_INGREDIENTE == 2000


@pytest.mark.parametrize("lang,parola", [("it", "troppo lungo"), ("en", "too long"), ("es", "demasiado largo")])
def test_871c_motivo_tradotto(lang, parola):
    from routes.allergeni import analizza_allergeni
    r = analizza_allergeni(["a" * 2001], lang=lang)
    assert any(parola in v["motivo"] for v in r["informazione_insufficiente"])


def test_871c_dieta_non_determinabile_con_ingrediente_troncato():
    from routes.allergeni import analizza_dieta
    r = analizza_dieta(["zucchine " + "e " * 1100])
    assert all(v != "si" for v in r["stato"].values()), "una voce letta a metà non può dare bollini «sì»"


def test_871c_composizione_da_etichetta_letta_intera():
    from routes.allergeni import analizza_allergeni
    comp = "biscotti (" + ", ".join(["farina di riso", "zucchero di canna", "olio di girasole"] * 12) + ", latte in polvere)"
    assert 500 < len(comp) < 2000
    r = analizza_allergeni([comp])
    assert 7 in r["allergeni"], "il latte in fondo a una composizione lunga ma legittima resta certo"


@pytest.mark.parametrize("testo", ["(" * 99_000, "( a" * 33_000, "e " * 50_000, "(" * 50_000 + ")" * 49_000])
def test_871c_ingrediente_ostile_resta_veloce_anche_su_macchina_lenta(testo):
    """Con il tetto il costo non dipende più dalla lunghezza dell'input (CI 27/12: 2-4 s senza tetto)."""
    import time
    from routes.allergeni import analizza_allergeni, analizza_dieta
    t = time.process_time()
    analizza_allergeni([testo]); analizza_dieta([testo])
    assert time.process_time() - t < 0.5


def test_871c_nome_piatto_troppo_lungo_dichiarato():
    """Verifica del tetto: un nome di piatto oltre il limite non può perdere allergeni in silenzio."""
    from routes.allergeni import analizza_allergeni, analizza_dieta
    nome = "x" * 2100 + " latte e gamberi"
    r = analizza_allergeni(["riso"], nome_piatto=nome)
    assert any("2000" in v["motivo"] for v in r["informazione_insufficiente"])
    d = analizza_dieta(["riso"], nome_piatto=nome)
    assert all(v != "si" for v in d["stato"].values())


@pytest.mark.parametrize("testa,allergene,aid", [(" " * 100, "latte", 7), ("\t" * 100, "gamberi", 2)])
def test_871c_spazi_in_testa_non_nascondono_il_taglio(client, testa, allergene, aid):
    """Verifica tetto #871: misura e taglio sulla stessa stringa. Senza gli spazi in testa il nome sta sotto il
    tetto e va letto INTERO: l'allergene in fondo resta certo, come su 8c6c1a3."""
    from routes.allergeni import analizza_allergeni
    nome = testa + "x" * 1950 + " " + allergene
    assert aid in analizza_allergeni(["riso"], nome_piatto=nome)["allergeni"]
    risp = client.post("/v1/allergeni/deduci", json={"ingredienti": ["riso"], "nome_piatto": nome}).get_json()
    assert aid in risp["allergeni"], risp


def test_871c_ingrediente_troncato_una_sola_riga():
    from routes.allergeni import analizza_allergeni
    r = analizza_allergeni(["zucchine " + "e " * 1100])
    assert len(r["informazione_insufficiente"]) == 1


def test_871c_nomi_normali_invariati():
    from routes.allergeni import _nomi_ingredienti
    assert _nomi_ingredienti(["farina 00", {"nome": " burro "}, ""]) == ["farina 00", "burro"]
