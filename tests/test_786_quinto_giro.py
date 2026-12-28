"""#786, quinto giro (28/12): con più schede nello stesso contesto le cornici si sommano.

Prima (58efdc8) una seconda scheda senza nome, o un planner.ricette che non è una lista, sostituiva
la cornice della scheda precedente e i suoi valori non riconosciuti dal lessico sparivano dal prompt
(«mantener 65 °C 10 min», «65 °C per 10 min», «tenere 63°C 30 min», «portare a 72°C 15 s»).
Su master quei valori arrivavano al modello: era una regressione (verifica interna giro 5).
"""
import pytest

from routes.chat import _testo_contesto_scheda

CASI = {
    "ricetta + ingrediente senza nome": (
        {"ricetta": {"nome": "Crema inglese", "punto_critico": "mantener 65 °C 10 min PC1"},
         "ingrediente": {"caratteristica": "dolce"}}, "PC1"),
    "fenomeno + ricetta senza nome": (
        {"fenomeno": "Pastorizzazione", "target": "65 °C per 10 min TG1",
         "ricetta": {"punto_critico": "mescolare"}}, "TG1"),
    "ricetta + planner stringa": (
        {"ricetta": {"nome": "Uova", "punto_critico": "tenere 63°C 30 min PC2"},
         "planner": {"ricette": "Menu del giorno"}}, "PC2"),
    "ingrediente + planner dizionario": (
        {"ingrediente": {"nome": "Latte crudo", "caratteristica": "portare a 72°C 15 s CA1"},
         "planner": {"ricette": {"nota": "x"}}}, "CA1"),
}


@pytest.mark.parametrize("lang", ["it", "en", "es"])
@pytest.mark.parametrize("nome", list(CASI))
def test_seconda_scheda_non_cancella_i_valori_della_prima(nome, lang):
    contesto, segno = CASI[nome]
    testo = _testo_contesto_scheda(contesto, lang)
    assert segno in testo, f"{nome} [{lang}]: il valore della prima scheda è sparito dal prompt"


@pytest.mark.parametrize("nome", list(CASI))
def test_tutte_le_cornici_presenti_in_ordine(nome):
    contesto, _ = CASI[nome]
    testo = _testo_contesto_scheda(contesto, "it")
    n_cornici = sum(testo.count(k) for k in (
        "[L'utente sta studiando la scheda", "[L'utente ha appena aperto",
        "[L'utente sta esplorando", "[L'utente ha pianificato"))
    assert n_cornici == 2, f"{nome}: attese 2 cornici, trovate {n_cornici}"


def test_una_scheda_sola_invariata():
    """Uso normale del client (una scheda alla volta): una sola cornice."""
    t = _testo_contesto_scheda({"ricetta": {"nome": "Carbonara", "punto_critico": "uova a 65 °C"}}, "it")
    assert t.count("[L'utente ha appena aperto") == 1
    assert "Carbonara" in t
