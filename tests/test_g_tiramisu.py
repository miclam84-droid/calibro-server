"""G-TIRAMISU (revisore 15/12/2026): niente attribuzione di sicurezza/pastorizzazione al tiramisù senza
tempo, condizioni e fonte. Restano le informazioni gastronomiche (mascarpone 18-20 °C, sciroppo a 121 °C)."""
import json
import grounding_bar_bakery as g


def test_grounding_tiramisu_senza_pastorizzazione_e_con_dato_gastronomico():
    voce = g.PARAMETRI_PASTICCERIA["tiramisù"]
    testo = json.dumps(voce, ensure_ascii=False).lower()
    assert "pastorizz" not in testo and "sicurezza" not in testo and "65°c" not in testo
    assert voce["temp"] == "mascarpone 18-20°C"
    assert "Savoiardi inzuppati nel caffè" in voce["nota"]


def test_grounding_q_tiramisu_non_passa_sicurezza_al_modello():
    note = g.grounding_per_richiesta("come faccio il tiramisù?", "pasticceria")
    testo = " ".join(note).lower()
    assert "pastorizz" not in testo and "65°c" not in testo


def test_bersagli_pasticceria_tiramisu_senza_attribuzione_di_sicurezza():
    with open("data/bersagli_pasticceria.json", encoding="utf-8") as f:
        d = json.load(f)
    voce = next(b for b in d["bersagli"] if b["id"] == "prot-tiramisu-classico-rivisitato")
    testo = json.dumps(voce, ensure_ascii=False).lower()
    assert "pastorizz" not in testo and "sicurezza" not in testo
    assert voce["bersaglio"]["valore"] == "121°C"
    assert voce["bersaglio"]["unita"] == "tuorli montati con sciroppo a 121°C; mascarpone freddo"
    assert "sicurezza" not in d["_nota"].lower()
