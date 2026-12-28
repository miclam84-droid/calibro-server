"""28/12 (dopo #871): nel menu, con ingredienti o descrizione, il nome della voce va all'analisi allergeni
SOLO come nome del piatto, non anche come ingrediente. Prima di questa correzione «Patate al forno» con
patate, olio e rosmarino diventava «non analizzata» (la parola «al forno» non è un ingrediente noto) e
perdeva lista e bollini; una voce con nome di fantasia ma ingredienti noti ha i suoi allergeni."""
import pytest

from test_g1_menu_proprietario import DISP_A, FakeDB, _crea_app


@pytest.fixture
def cli_db(monkeypatch):
    fdb = FakeDB()
    return _crea_app(monkeypatch, fdb), fdb


def _voci(cli_db, voci):
    cli, fdb = cli_db
    r = cli.post("/v1/menu/crea", json={"titolo": "Carta", "lingua": "it", "voci": voci}, headers=DISP_A)
    assert r.status_code == 200, r.get_json()
    return {v["nome"]: v for v in fdb.righe[r.get_json()["id"]]["voci"]}


@pytest.mark.parametrize("nome", ["Patate al forno", "Verdure alla griglia", "Zucchine alla Nerano",
                                  "Patate della casa", "Contorno dello chef"])
def test_nome_con_parole_ignote_e_ingredienti_noti_e_analizzata(cli_db, nome):
    v = _voci(cli_db, [{"nome": nome, "ingredienti": ["patate", "olio", "rosmarino"]}])[nome]
    assert v["allergeni_stato"] == "analizzata"
    assert v["allergeni"] == []


def test_il_nome_da_ancora_i_suoi_allergeni(cli_db):
    v = _voci(cli_db, [{"nome": "Pizza della casa", "ingredienti": ["pomodoro", "basilico"]}])["Pizza della casa"]
    assert 1 in v["allergeni"], "pizza → glutine anche se la farina non è tra gli ingredienti"


def test_solo_nome_invariato(cli_db):
    v = _voci(cli_db, [{"nome": "Piatto del giorno"}])["Piatto del giorno"]
    assert v["allergeni_stato"] == "non_analizzata"


def test_ingrediente_ignoto_resta_non_analizzata(cli_db):
    v = _voci(cli_db, [{"nome": "Insalata", "ingredienti": ["lattuga", "salsa segreta xyz"]}])["Insalata"]
    assert v["allergeni_stato"] == "non_analizzata", "un ingrediente vero sconosciuto resta da verificare"
