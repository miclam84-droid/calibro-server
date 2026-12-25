"""Fast lane 19/12: errore evidente nella deduzione degli allergeni (Reg. UE 1169/2011).
In produzione /v1/ricetta/ric-gen-carbonara/allergeni restituiva [1, 7] senza le Uova,
perché l'ingrediente è scritto «tuorli» (plurale) e la mappa conosceva solo «tuorlo».
Stessa svista per «albumi» e «savoiardi». Un allergene omesso è il caso peggiore."""
from routes.allergeni import deduci_allergeni


def _ids(*ing):
    return deduci_allergeni(list(ing))[0]


def test_tuorli_plurale_dichiara_uova():
    assert 3 in _ids("tuorli")


def test_albumi_plurale_dichiara_uova():
    assert 3 in _ids("albumi")


def test_carbonara_reale_dichiara_uova():
    # ingredienti esatti della ricetta ric-gen-carbonara in produzione
    ids = _ids("spaghetti", "guanciale", "tuorli", "pecorino romano", "pepe nero", "sale")
    assert {1, 3, 7} <= set(ids)


def test_savoiardi_dichiarano_uova_e_glutine():
    assert {1, 3} <= set(_ids("savoiardi"))


def test_pan_di_spagna_dichiara_glutine():
    assert 1 in _ids("pan di spagna")


def test_singolari_invariati():
    assert 3 in _ids("tuorlo") and 3 in _ids("albume") and {1, 3} <= set(_ids("savoiardo"))
