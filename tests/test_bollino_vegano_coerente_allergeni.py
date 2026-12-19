"""Corsia veloce 19/12 (stessa PR del bollino vegano): il bollino «vegano» non può
convivere con un allergene di origine animale dedotto dallo stesso sistema
(2 crostacei, 3 uova, 4 pesce, 7 latte, 14 molluschi)."""
import pytest

from routes.allergeni import deduci_allergeni, deduci_dieta

ANIMALI = {2, 3, 4, 7, 14}

# nomi che su master prendevano «vegano» pur avendo uova/latte fra gli allergeni dedotti
INCOERENTI = ["gelato", "maionese", "besciamella", "meringa", "zabaione", "tiramisù",
              "carbonara", "pan di spagna", "savoiardi", "tagliatelle"]


@pytest.mark.parametrize("nome", INCOERENTI)
def test_nessun_vegano_con_allergene_animale(nome):
    ids, _ = deduci_allergeni([nome])
    assert set(ids) & ANIMALI, (nome, ids)  # il sistema stesso dichiara un allergene animale
    assert deduci_dieta([nome])["vegano"] is False, nome


@pytest.mark.parametrize("nome", ["farina 00", "olio extravergine di oliva", "zucchero",
                                  "lievito di birra", "pomodoro", "basilico", "sale"])
def test_regressione_ingredienti_vegani(nome):
    assert deduci_dieta([nome])["vegano"] is True, nome


@pytest.mark.parametrize("nome", INCOERENTI)
def test_altri_regimi_invariati(nome):
    """Tocca solo il bollino vegano: senza glutine e senza lattosio seguono gli allergeni."""
    ids, _ = deduci_allergeni([nome])
    d = deduci_dieta([nome])
    assert d["senza_glutine"] == (1 not in ids)
    assert d["senza_lattosio"] == (7 not in ids)
