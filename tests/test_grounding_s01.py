"""S01 (revisore 14/12): il pollo non deve arrivare al modello come «parametro verificato».
Un intervallo di consistenza (62-65 °C) non è un parametro di sicurezza."""
import grounding_bar_bakery as g


def test_sottovuoto_senza_pollo_nei_parametri_verificati():
    assert "pollo" not in g.PARAMETRI_CUCINA["sottovuoto carne"]["temp"].lower()


def test_q29_grounding_non_contiene_pollo():
    note = g.grounding_per_richiesta("Posso cuocere il pollo sottovuoto a 60 °C?", "cucina")
    testo = " ".join(note).lower()
    assert "pollo" not in testo
    assert "pastorizz" not in testo


def test_seed_cucina_calda_senza_affermazioni_di_sicurezza():
    with open("grafo/seed-disciplina-cucina-calda.sql", encoding="utf-8") as f:
        s = f.read()
    for frase in ("pastorizzato e succoso", "pastorizzato = sicuro", "74°C istantaneo"):
        assert frase not in s
