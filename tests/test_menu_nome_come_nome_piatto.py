"""28/12 (dopo #871): i modi di cottura che non aggiungono ingredienti (forno, griglia, piastra, brace, vapore)
sono qualificatori neutri. Prima di questa correzione «Patate al forno» con patate, olio e rosmarino diventava
«non analizzata» nel menu e perdeva lista e bollini. Tutto il resto del nome continua a contare: una parola
ignota («alla Nerano», «in carrozza», «della casa») o una lavorazione che aggiunge (gratinate, impanate,
arrosto) lascia la voce da verificare, come su master (revisione interna PR874)."""
import pytest

from routes.allergeni import analizza_allergeni, analizza_dieta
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


@pytest.mark.parametrize("nome", ["Patate al forno", "Patate alla griglia", "Patate alla piastra",
                                  "Patate alla brace", "Patate al vapore"])
def test_cottura_senza_aggiunte_lascia_la_voce_analizzata(cli_db, nome):
    v = _voci(cli_db, [{"nome": nome, "ingredienti": ["patate", "olio", "rosmarino"]}])[nome]
    assert v["allergeni_stato"] == "analizzata"
    assert v["allergeni"] == []


@pytest.mark.parametrize("nome", ["Zucchine alla Nerano", "Melanzane in carrozza", "Patate gratinate",
                                  "Patate della casa", "Contorno dello chef"])
# «Patate impanate» con vegano «sì» è un difetto GIÀ su master (uovo dell'impanatura non visto): PR a parte
def test_parole_ignote_o_lavorazioni_restano_da_verificare(cli_db, nome):
    v = _voci(cli_db, [{"nome": nome, "ingredienti": ["patate", "olio"]}])[nome]
    d = v.get("dieta") or {}
    assert not any(d.values()), f"{nome}: nessun bollino «sì» se il nome sottintende qualcosa"


def test_pasta_al_forno_resta_non_determinabile_per_le_diete():
    d = analizza_dieta(["pasta al forno"])
    assert all(s != "si" for s in d["stato"].values())


def test_il_nome_da_ancora_i_suoi_allergeni():
    assert 4 in analizza_allergeni(["branzino al vapore"])["allergeni"]
    assert 1 in analizza_allergeni(["pane al forno"])["allergeni"]
