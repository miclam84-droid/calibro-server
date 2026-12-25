"""Q6 (approvata dal revisore 19/12): etichette e ordine degli abbinamenti nella pagina
/lab/<ingrediente>.

Prima: la lista per composti condivisi veniva per prima ed era chiamata «Verificati
(fonte Ahn)», con la scala «abbinamento solido/moderato/debole»; la lista dell'AI veniva
dopo, come «Da provare — stima AI».
Dopo: prima gli «Abbinamenti d'uso — indicati dall'AI, da provare», poi le «Affinità
aromatiche — molecole in comune» con la scala «affinità marcata/moderata/debole».
Le chiavi JSON dell'API (verificati / esplorativi) restano uguali.

La funzione renderAbbinamenti è quella VERA, estratta da templates/lab-esperimento.html
ed eseguita con node (DOM finto, nessun browser)."""
import json
import re

import pytest

import routes.misc as misc
from js_funzioni import esegui, estrai_funzione, leggi

LINGUE = ("it", "en", "es")

USO_TITOLO = {
    "it": "Abbinamenti d'uso — indicati dall'AI, da provare",
    "en": "Common pairings — suggested by AI, to try",
    "es": "Maridajes de uso — sugeridos por la IA, para probar",
}
USO_SPIEGA = {
    "it": "Accostamenti comuni in cucina, al bar e in pasticceria, raccolti dall'AI. Matter non li ha verificati: provali al banco.",
    "en": "Pairings commonly used in kitchens, bars and pastry, collected by AI. Matter hasn't verified them: try them at the bench.",
    "es": "Combinaciones habituales en cocina, bar y pastelería, recopiladas por la IA. Matter no las ha verificado: pruébalas en tu mesa de trabajo.",
}
AFF_TITOLO = {
    "it": "Affinità aromatiche — molecole in comune",
    "en": "Aroma affinities — shared molecules",
    "es": "Afinidades aromáticas — moléculas en común",
}
AFF_SPIEGA = {
    "it": "Ingredienti che hanno in comune molecole odorose caratteristiche. È una parentela d'aroma, non la prova che stiano bene insieme nel piatto: uno spunto da esplorare. Tocca per aprire il loro banco.",
    "en": "Ingredients that share characteristic aroma molecules. It's an aromatic kinship, not proof they work together on the plate: a lead to explore. Tap to open their bench.",
    "es": "Ingredientes que tienen en común moléculas aromáticas características. Es un parentesco aromático, no la prueba de que combinen en el plato: una pista para explorar. Toca para abrir su banco.",
}
SCALA = {
    "it": ("affinità marcata", "affinità moderata", "affinità debole"),
    "en": ("strong affinity", "moderate affinity", "weak affinity"),
    "es": ("afinidad marcada", "afinidad moderada", "afinidad débil"),
}
# nota finale aggiornata il 25/12 (abbinamenti-origine): «integrata con altre fonti» nascondeva
# i composti stimati dall'AI; ora le tre provenienze sono dette e l'origine sta su ogni voce
NOTA = {
    "it": "Le affinità aromatiche sono calcolate dalle molecole in comune: composti della rete di Ahn et al. (2011), del dataset Matter con la sua fonte e, per alcuni ingredienti, stimati dall'AI. L'origine dei composti è indicata su ogni voce. Misurano molecole in comune, non abbinamenti provati. Gli abbinamenti d'uso sono indicati dall'AI: confermali al banco.",
    "en": "Aroma affinities are calculated from shared molecules: compounds from the Ahn et al. (2011) network, from the Matter dataset with its source and, for some ingredients, estimated by AI. The origin of the compounds is shown on each entry. They measure shared molecules, not tested pairings. Common pairings are suggested by AI: confirm them at the bench.",
    "es": "Las afinidades aromáticas se calculan a partir de las moléculas en común: compuestos de la red de Ahn et al. (2011), del dataset Matter con su fuente y, para algunos ingredientes, estimados por la IA. El origen de los compuestos se indica en cada entrada. Miden moléculas en común, no maridajes probados. Los maridajes de uso los sugiere la IA: confírmalos en tu mesa de trabajo.",
}
PULSANTE = {
    "it": "Genera gli abbinamenti d'uso",
    "en": "Generate common pairings",
    "es": "Generar maridajes de uso",
}
# testi vecchi che non devono piu' comparire nella pagina (in nessuna lingua)
VECCHI = [
    "abbinamento solido", "abbinamento moderato", "abbinamento debole",
    "solid pairing", "moderate pairing", "weak pairing",
    "maridaje sólido", "maridaje moderado", "maridaje débil",
    "Verificati", "Verified", "Verificados", "fonte Ahn", "Ahn source", "fuente Ahn",
    "Da provare — stima AI", "To try — AI estimate", "Para probar — estimación IA",
    "Ingredienti che condividono composti aromatici — con il perché",
]

VER = [
    {"ingrediente": "orata", "robustezza": "marcato", "perche": "condividono il composto X"},
    {"ingrediente": "tè", "robustezza": "moderato", "perche": "condividono il composto Y"},
    {"ingrediente": "patata", "robustezza": "debole", "perche": "condividono il composto Z"},
]
ESP = [{"ingrediente": "basilico", "forza": "forte"}, {"ingrediente": "aglio", "forza": "media"}]


def _render(dati, lingua="it"):
    """Esegue la vera renderAbbinamenti e restituisce l'HTML prodotto nello slot."""
    t = leggi("templates/lab-esperimento.html")
    f = estrai_funzione(t, "function renderAbbinamenti(").replace("_L(", "_LQ6(")
    # aiuti per il "perche" leggibile (rifiniture da telefono 22/12)
    aiuti = "\n".join(estrai_funzione(t, "function %s(" % n) for n in
                      ("_molGrezza", "_molLeggibili", "_molInComune", "_percheLeggibile",
                       "_etichettaOrigine", "_origineComposti")).replace("_L(", "_LQ6(")
    codice = ("function el(id){ return document.getElementById(id); }\n"
              + estrai_funzione(t, "function esc(") + "\n" + aiuti + "\n"
              + "function _LQ6(o){ return o[" + json.dumps(lingua) + "]; }\n"
              + "function generaEsplorativi(){}\n" + f)
    corpo = ("const slot = document.getElementById('abbinamenti-slot');\n"
             "renderAbbinamenti('pomodoro', " + json.dumps(dati) + ", slot);\n"
             "esito({html: slot.innerHTML});")
    return esegui(codice, corpo, {"status": 200, "corpo": {}})["html"]


def _testo(html):
    """HTML -> testo leggibile (entita' di esc() riconvertite)."""
    return re.sub(r"<[^>]+>", " ", html).replace("&amp;", "&")


@pytest.mark.parametrize("lingua", LINGUE)
def test_prima_gli_abbinamenti_d_uso_poi_le_affinita(lingua):
    h = _testo(_render({"verificati": VER, "esplorativi": ESP}, lingua))
    for atteso in (USO_TITOLO, USO_SPIEGA, AFF_TITOLO, AFF_SPIEGA, NOTA):
        assert atteso[lingua] in h, atteso[lingua]
    # ordine: titolo d'uso < chip d'uso < titolo affinita' < card affinita' < nota
    pos = [h.index(USO_TITOLO[lingua]), h.index("basilico"), h.index(AFF_TITOLO[lingua]),
           h.index("orata"), h.index(NOTA[lingua])]
    assert pos == sorted(pos), pos


@pytest.mark.parametrize("lingua", LINGUE)
def test_scala_affinita(lingua):
    h = _testo(_render({"verificati": VER, "esplorativi": ESP}, lingua))
    for voce in SCALA[lingua]:
        assert voce in h, voce


@pytest.mark.parametrize("lingua", LINGUE)
def test_testi_vecchi_spariti(lingua):
    h = _testo(_render({"verificati": VER, "esplorativi": [], "esplorativi_generabili": True}, lingua))
    h += _testo(_render({"verificati": VER, "esplorativi": ESP}, lingua))
    for vecchio in VECCHI:
        assert vecchio not in h, vecchio


@pytest.mark.parametrize("lingua", LINGUE)
def test_pulsante_al_posto_della_lista_d_uso(lingua):
    """Con #778 la lista d'uso puo' non essere ancora in cache: al suo posto (in prima
    posizione) il titolo d'uso e il pulsante, con testo allineato al titolo."""
    html = _render({"verificati": VER, "esplorativi": [], "esplorativi_generabili": True}, lingua)
    h = _testo(html)
    assert 'id="abbina-genera"' in html
    assert PULSANTE[lingua] in h
    pos = [h.index(USO_TITOLO[lingua]), h.index(PULSANTE[lingua]), h.index(AFF_TITOLO[lingua]), h.index("orata")]
    assert pos == sorted(pos), pos


def test_solo_affinita_se_la_lista_d_uso_manca():
    """Lista d'uso vuota e non generabile (es. errore cache): solo le affinita', come prima."""
    h = _testo(_render({"verificati": VER, "esplorativi": [], "esplorativi_generabili": False}))
    assert AFF_TITOLO["it"] in h and "orata" in h
    assert USO_TITOLO["it"] not in h


def test_solo_uso_se_mancano_le_affinita():
    h = _testo(_render({"verificati": [], "esplorativi": ESP}))
    assert USO_TITOLO["it"] in h and "basilico" in h
    assert AFF_TITOLO["it"] not in h


def test_avviso_api_nuovo_testo():
    a = misc._AVVISO_ABBINA
    assert a == ("esplorativi = abbinamenti d'uso indicati dall'AI, da provare al banco. "
                 "verificati = affinità aromatiche (molecole in comune, rete Ahn et al. 2011 "
                 "integrata), non abbinamenti provati in cucina.")
    assert "scienza (Ahn)" not in a


# Testo a13 aggiornato il 25/12 (PR abbinamenti-testi-onesti): Ahn et al. 2011 mette anche
# l'Europa meridionale (italiana compresa) tra le cucine che evitano i composti in comune.
HELP_IT = ("Le affinità aromatiche sono <strong>parentele d’aroma</strong> basate su composti "
           "condivisi, non abbinamenti provati: il dato dice se un composto c’è o non c’è, senza "
           "concentrazioni né soglie di percezione, come scrivono gli autori stessi.")
HELP_EN = ("Aroma affinities are <strong>aromatic kinships</strong> based on shared compounds, "
           "not tested pairings: the data says whether a compound is present or not, without "
           "concentrations or perception thresholds, as the authors themselves note.")
HELP_ES = ("Las afinidades aromáticas son <strong>parentescos aromáticos</strong> basados en "
           "compuestos compartidos, no maridajes probados: el dato dice si un compuesto está o no "
           "está, sin concentraciones ni umbrales de percepción, como escriben los propios autores.")


def test_aiuto_nuovo_testo_in_tre_lingue():
    t = leggi("templates/help.html")
    assert t.count(HELP_IT) == 2                        # testo statico (HTML) + dizionario a13
    assert HELP_EN in t and HELP_ES in t
    for vecchio in ("ipotesi scientifiche", "scientific hypotheses", "hipótesis científicas"):
        assert vecchio not in t, vecchio


# Correzione chiesta dal revisore (19/12): la vecchia affermazione «se condividono molti
# composti aromatici, e' molto probabile che si abbinino bene» non deve restare nell'aiuto.
A12_NUOVO = {
    "it": ("La condivisione di composti aromatici descrive una somiglianza chimica tra "
           "ingredienti. Non dimostra, da sola, che il loro abbinamento sia gradevole o "
           "gastronomicamente riuscito."),
    "en": ("Sharing aroma compounds describes a chemical similarity between ingredients. "
           "It does not prove, on its own, that their pairing is pleasant or "
           "gastronomically successful."),
    "es": ("Compartir compuestos aromáticos describe una similitud química entre "
           "ingredientes. No demuestra, por sí solo, que su combinación sea agradable o "
           "gastronómicamente acertada."),
}
A12_VECCHIO = {
    "it": ("molto probabile che si abbinino", "condividono molti composti aromatici"),
    "en": ("likely to pair", "share many aroma compounds"),
    "es": ("probable que combinen", "comparten muchos compuestos aromáticos"),
}


@pytest.mark.parametrize("lingua", LINGUE)
def test_aiuto_rete_sapori_senza_vecchia_affermazione(lingua):
    t = leggi("templates/help.html")
    for vecchio in A12_VECCHIO[lingua]:
        assert vecchio not in t, vecchio


@pytest.mark.parametrize("lingua", LINGUE)
def test_aiuto_rete_sapori_nuovo_testo(lingua):
    t = leggi("templates/help.html")
    # italiano: testo statico (HTML) + dizionario a12; inglese e spagnolo: solo a12
    attese = 2 if lingua == "it" else 1
    assert t.count(A12_NUOVO[lingua]) == attese
    # nel dizionario a12 il nuovo testo sta proprio nella voce della lingua giusta
    a12 = t[t.index("  a12:{"):t.index("  q13:{")]
    voce = re.search(r"\b" + lingua + r":'((?:[^'\\]|\\.)*)'", a12).group(1)
    assert A12_NUOVO[lingua] in voce
