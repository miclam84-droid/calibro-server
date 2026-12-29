"""/v1/menu/<id>/salva ricalcola gli allergeni LATO SERVER (decisione del revisore 19/12).

Difetto: il builder a form (static/menu-nuovo.js) crea il menu con /crea solo la prima volta;
dai salvataggi successivi usa /salva con voci SENZA campi allergeni, e /salva le scriveva così
com'erano: dal secondo salvataggio il menu perdeva tutti gli allergeni.

«Il server deve essere responsabile della coerenza dei dati salvati.» Quindi /salva:
1. prende gli ingredienti effettivi della voce (quelli che arrivano adesso);
2. ricalcola con la STESSA funzione di /crea (certi / possibili / informazione insufficiente);
3. distingue dedotti («dedotti»), dichiarati a mano («ristoratore») e non analizzati (nessuna fonte);
4. non conserva risultati precedenti se gli ingredienti sono cambiati (ricalcola sempre i dedotti;
   un dichiarato a mano si riporta solo se il piatto è identico, verificato con l'impronta).

Nessun DB vero, nessuna rete, nessuna AI.
"""
import re

import pytest

import routes.allergeni as al
import routes.menu_builder as mb
from test_allergeni_revisione_terzo_giro import _ITALIANO, _semina_menu_vecchio, menu  # noqa: F401
from test_g1_menu_proprietario import DISP_A
from conferma_carta_aiuto import conferma_tutte

CAMPI_ANALISI = ("allergeni", "allergeni_nomi", "allergeni_warning", "allergeni_da_verificare",
                 "allergeni_fonte", "allergeni_impronta")
RE_IMPRONTA = re.compile(r"^sha256:[0-9a-f]{64}$")

# voci come le manda static/menu-nuovo.js (vociPayload): le profilate hanno gli ingredienti come
# oggetti {nome, quantita, unita} e il ricetta_id; le libere solo nome/prezzo/descrizione/sezione.
VOCI_BUILDER = [
    {"nome": "Crêpe alla Nutella", "prezzo": "6", "sezione": "Dolci", "ricetta_id": "r-1",
     "ingredienti": [{"nome": "farina", "quantita": "100", "unita": "g"},
                     {"nome": "latte", "quantita": "200", "unita": "ml"},
                     {"nome": "uova", "quantita": "2", "unita": ""},
                     {"nome": "nutella", "quantita": "40", "unita": "g"}]},
    {"nome": "Semifreddo", "prezzo": "7", "descrizione": "amaretti e panna"},
    {"nome": "Spaghetti alle vongole", "prezzo": "14"},
]


def _crea(cli, fdb, voci, lingua="it"):
    r = cli.post("/v1/menu/crea", json={"titolo": "Carta", "lingua": lingua, "tipo_menu": "food",
                                        "voci": voci}, headers=DISP_A)
    assert r.status_code == 200, r.get_json()
    mid = r.get_json()["id"]
    return mid, fdb.righe[mid]["voci"]


def _salva(cli, fdb, mid, voci, **extra):
    r = cli.post(f"/v1/menu/{mid}/salva", json={"titolo": "Carta", "voci": voci, **extra},
                 headers=DISP_A)
    assert r.status_code == 200, r.get_json()
    return r.get_json(), fdb.righe[mid]["voci"]


def _analisi(v):
    return {k: v.get(k) for k in CAMPI_ANALISI}


def _copia(voci):
    return [dict(v) for v in voci]


# ═════════ 1. creazione iniziale ═════════

def test_crea_segna_fonte_e_impronta(menu):
    cli, _c, fdb = menu
    _mid, voci = _crea(cli, fdb, _copia(VOCI_BUILDER))
    assert [v["allergeni_fonte"] for v in voci] == ["dedotti"] * 3
    assert all(RE_IMPRONTA.match(v["allergeni_impronta"]) for v in voci)
    assert {1, 3, 7} <= set(voci[0]["allergeni"])


# ═════════ 2. secondo salvataggio (flusso del builder: /crea poi /salva) ═════════

def test_builder_secondo_salvataggio_non_perde_gli_allergeni(menu):
    """End-to-end come static/menu-nuovo.js: /crea la prima volta, poi /salva con le stesse voci
    (nessun campo allergeni). Gli allergeni devono restare quelli di /crea, voce per voce."""
    cli, _c, fdb = menu
    mid, dopo_crea = _crea(cli, fdb, _copia(VOCI_BUILDER))
    attesi = [_analisi(v) for v in dopo_crea]
    # PR onesta-utente: il ristoratore conferma; il secondo salvataggio di voci identiche
    # deve conservare anche le conferme (altrimenti la carta tornerebbe «in verifica»)
    assert conferma_tutte(cli, mid, DISP_A) == 3
    b, dopo_salva = _salva(cli, fdb, mid, _copia(VOCI_BUILDER), lingua="it")
    assert [_analisi(v) for v in dopo_salva] == attesi
    assert all(mb.conferma_valida(v) for v in dopo_salva)
    assert b["voci_non_analizzate"] == []
    assert "avviso_voci_non_analizzate" not in b
    # e la carta pubblica non segna nessuna voce come «non analizzata»
    html = cli.get(f"/carta/{mid}").get_data(as_text=True)
    assert 'class="non-analizzata"' not in html
    assert 'Crêpe alla Nutella<sup class="al">1,3,7</sup>' in html


def test_builder_terzo_salvataggio_stabile(menu):
    cli, _c, fdb = menu
    mid, dopo_crea = _crea(cli, fdb, _copia(VOCI_BUILDER))
    attesi = [_analisi(v) for v in dopo_crea]
    _salva(cli, fdb, mid, _copia(VOCI_BUILDER))
    _b, dopo = _salva(cli, fdb, mid, _copia(VOCI_BUILDER))
    assert [_analisi(v) for v in dopo] == attesi


def test_salva_senza_lingua_usa_la_lingua_del_menu(menu):
    cli, _c, fdb = menu
    voce = {"nome": "Semifreddo agli amaretti", "ingredienti": ["amaretti", "panna"]}
    mid, dopo_crea = _crea(cli, fdb, [dict(voce)], lingua="es")
    _b, dopo = _salva(cli, fdb, mid, [dict(voce)])          # il builder manda la lingua; un altro no
    assert dopo[0]["allergeni_da_verificare"] == dopo_crea[0]["allergeni_da_verificare"]
    assert not _ITALIANO.search(dopo[0]["allergeni_warning"])


def test_salva_con_altra_lingua_ricalcola_i_motivi(menu):
    cli, _c, fdb = menu
    voce = {"nome": "Semifreddo agli amaretti", "ingredienti": ["amaretti", "panna"]}
    mid, _v = _crea(cli, fdb, [dict(voce)], lingua="it")
    _b, dopo = _salva(cli, fdb, mid, [dict(voce)], lingua="en")
    for p in dopo[0]["allergeni_da_verificare"]:
        assert not _ITALIANO.search(p["motivo"]), p
    assert not _ITALIANO.search(dopo[0]["allergeni_warning"])


# ═════════ 3. modifica degli ingredienti: niente risultati vecchi ═════════

def test_modifica_ingredienti_ricalcola(menu):
    cli, _c, fdb = menu
    mid, prima = _crea(cli, fdb, [{"nome": "Crema", "ingredienti": ["latte", "uova", "farina"]}])
    assert set(prima[0]["allergeni"]) == {1, 3, 7}
    _b, dopo = _salva(cli, fdb, mid, [{"nome": "Crema", "ingredienti": ["latte", "zucchero"]}])
    assert dopo[0]["allergeni"] == [7]
    assert dopo[0]["allergeni_fonte"] == "dedotti"
    assert dopo[0]["allergeni_impronta"] != prima[0]["allergeni_impronta"]


def test_modifica_ingredienti_con_vecchi_campi_rimandati_dal_client(menu):
    """Un client che rimanda la voce letta (allergeni, fonte «dedotti», impronta vecchia) ma con
    ingredienti nuovi: i vecchi campi non contano, il server ricalcola dagli ingredienti di ora."""
    cli, _c, fdb = menu
    mid, prima = _crea(cli, fdb, [{"nome": "Crema", "ingredienti": ["latte", "uova", "farina"]}])
    eco = dict(prima[0], ingredienti=["latte", "zucchero"])
    _b, dopo = _salva(cli, fdb, mid, [eco])
    assert dopo[0]["allergeni"] == [7]
    assert dopo[0]["allergeni_nomi"] == ["Latte"]
    assert dopo[0]["allergeni_impronta"] == mb._impronta_voce({"nome": "Crema",
                                                              "ingredienti": ["latte", "zucchero"]})


def test_modifica_descrizione_ricalcola(menu):
    cli, _c, fdb = menu
    mid, prima = _crea(cli, fdb, [{"nome": "Semifreddo", "descrizione": "panna e zucchero"}])
    assert 8 not in prima[0]["allergeni"]
    _b, dopo = _salva(cli, fdb, mid, [{"nome": "Semifreddo", "descrizione": "panna e pistacchi"}])
    assert 8 in dopo[0]["allergeni"]


def test_rimossi_possibili_se_l_ingrediente_ambiguo_sparisce(menu):
    cli, _c, fdb = menu
    mid, prima = _crea(cli, fdb, [{"nome": "Semifreddo", "ingredienti": ["amaretti", "panna"]}])
    assert prima[0].get("allergeni_da_verificare")
    eco = dict(prima[0], ingredienti=["panna", "zucchero"])
    _b, dopo = _salva(cli, fdb, mid, [eco])
    assert "allergeni_da_verificare" not in dopo[0]


# ═════════ 4. ingredienti insufficienti / assenti ═════════

def test_voce_senza_nessun_dato_non_analizzata_mai_senza_allergeni(menu):
    """Voce senza nome, descrizione né ingredienti: niente da analizzare. Va «non analizzata»
    (nessuna fonte), mai «dedotti» con zero allergeni, sia a /crea sia a /salva."""
    cli, _c, fdb = menu
    vuota = {"prezzo": "3"}
    mid, voci = _crea(cli, fdb, [dict(vuota), {"nome": "Crema", "ingredienti": ["latte"]}])
    assert "allergeni_fonte" not in voci[0] and not voci[0].get("allergeni")
    b, dopo = _salva(cli, fdb, mid, [dict(vuota), {"nome": "Crema", "ingredienti": ["latte"]}])
    assert "allergeni_fonte" not in dopo[0] and not dopo[0].get("allergeni")
    assert dopo[1]["allergeni_fonte"] == "dedotti"
    assert b["voci_non_analizzate"] == [""]


def test_ingredienti_insufficienti_dichiarati_come_a_crea(menu):
    """Prodotto composto / ingrediente sconosciuto: l'«informazione insufficiente» della funzione
    di #797 resta nel warning della voce anche dopo /salva (identica a /crea)."""
    cli, _c, fdb = menu
    voce = {"nome": "Torta", "ingredienti": ["preparato per torta", "zorbolina"]}
    mid, prima = _crea(cli, fdb, [dict(voce)])
    assert "Informazione insufficiente" in prima[0]["allergeni_warning"]
    _b, dopo = _salva(cli, fdb, mid, [dict(voce)])
    assert _analisi(dopo[0]) == _analisi(prima[0])


def test_voce_col_solo_nome_trattata_come_a_crea(menu):
    cli, _c, fdb = menu
    voce = {"nome": "Spaghetti alle vongole", "prezzo": "14"}
    mid, prima = _crea(cli, fdb, [dict(voce)])
    _b, dopo = _salva(cli, fdb, mid, [dict(voce)])
    assert _analisi(dopo[0]) == _analisi(prima[0])
    assert dopo[0]["allergeni_fonte"] == "dedotti"


def test_analisi_fallita_voce_non_analizzata_non_vecchi_campi(menu, monkeypatch):
    """Se l'analisi si rompe, la voce resta «non analizzata»: non tiene la fonte «dedotti» né gli
    allergeni rimandati dal client (dati vecchi spacciati per analizzati)."""
    cli, _c, fdb = menu
    mid, prima = _crea(cli, fdb, [{"nome": "Crema", "ingredienti": ["latte", "uova"]}])

    def rotta(*a, **k):
        raise RuntimeError("analisi rotta")
    monkeypatch.setattr(al, "analizza_allergeni", rotta)
    b, dopo = _salva(cli, fdb, mid, [dict(prima[0], ingredienti=["latte"])])
    assert "allergeni_fonte" not in dopo[0]
    assert not dopo[0].get("allergeni") and "allergeni_da_verificare" not in dopo[0]
    assert b["voci_non_analizzate"] == ["Crema"]


# ═════════ 5. allergeni dichiarati a mano dal ristoratore ═════════

MANUALE = {"nome": "Torta della casa", "prezzo": "5", "ingredienti": ["torrone", "farina"],
           "allergeni": [1, 3]}


def test_salva_allergeni_inviati_senza_fonte_sono_dichiarati_a_mano(menu):
    """Come a /crea: allergeni scritti nella richiesta = dichiarazione del ristoratore, non si
    ricalcolano."""
    cli, _c, fdb = menu
    mid, _v = _crea(cli, fdb, [{"nome": "Crema", "ingredienti": ["latte"]}])
    _b, dopo = _salva(cli, fdb, mid, [dict(MANUALE)])
    assert dopo[0]["allergeni"] == [1, 3]
    assert dopo[0]["allergeni_fonte"] == "ristoratore"
    assert "allergeni_da_verificare" not in dopo[0]
    assert RE_IMPRONTA.match(dopo[0]["allergeni_impronta"])


def test_salva_senza_allergeni_conserva_il_manuale_se_il_piatto_e_identico(menu):
    """Il builder (o un client) risalva senza campi allergeni: la dichiarazione a mano NON viene
    sovrascritta dal ricalcolo, se nome, descrizione e ingredienti sono gli stessi (impronta)."""
    cli, _c, fdb = menu
    mid, prima = _crea(cli, fdb, [dict(MANUALE)])
    senza = {k: v for k, v in MANUALE.items() if k != "allergeni"}
    senza["prezzo"] = "6"                                  # cambia solo il prezzo
    b, dopo = _salva(cli, fdb, mid, [senza])
    assert dopo[0]["allergeni"] == [1, 3]
    assert dopo[0]["allergeni_fonte"] == "ristoratore"
    assert dopo[0]["allergeni_impronta"] == prima[0]["allergeni_impronta"]
    assert b["voci_manuali_da_riconfermare"] == []


def test_salva_manuale_con_ingredienti_cambiati_ricalcola_e_lo_dice(menu):
    """Ingredienti cambiati: la vecchia dichiarazione non corrisponde più al piatto. Non la si
    conserva: si ricalcola dagli ingredienti nuovi e si avvisa il ristoratore di riconfermare."""
    cli, _c, fdb = menu
    mid, _v = _crea(cli, fdb, [dict(MANUALE)])
    cambiata = {"nome": "Torta della casa", "prezzo": "5", "ingredienti": ["latte", "zucchero"]}
    b, dopo = _salva(cli, fdb, mid, [cambiata])
    assert dopo[0]["allergeni_fonte"] == "dedotti"
    assert 7 in dopo[0]["allergeni"] and 3 not in dopo[0]["allergeni"]   # latte sì, uova no
    assert b["voci_manuali_da_riconfermare"] == ["Torta della casa"]
    assert "Torta della casa" in b["avviso_voci_manuali_da_riconfermare"]


@pytest.mark.parametrize("lingua,frase", [("it", "dichiarati a mano"), ("en", "entered by hand"),
                                          ("es", "introducidos a mano")])
def test_avviso_manuali_da_riconfermare_nelle_tre_lingue(menu, lingua, frase):
    cli, _c, fdb = menu
    mid, _v = _crea(cli, fdb, [dict(MANUALE)], lingua=lingua)
    b, _d = _salva(cli, fdb, mid, [{"nome": "Torta della casa", "ingredienti": ["latte"]}],
                   lingua=lingua)
    assert frase in b["avviso_voci_manuali_da_riconfermare"]


def test_salva_manuale_ritirato_con_lista_vuota(menu):
    """«allergeni»: [] scritto esplicitamente = nessuna dichiarazione: si ricalcola."""
    cli, _c, fdb = menu
    mid, _v = _crea(cli, fdb, [dict(MANUALE)])
    _b, dopo = _salva(cli, fdb, mid, [dict(MANUALE, allergeni=[])])
    assert dopo[0]["allergeni_fonte"] == "dedotti"


def test_eco_di_un_menu_vecchio_non_diventa_dichiarazione_a_mano(menu):
    """Una voce salvata dalla versione precedente (allergeni dedotti, nessuna fonte) rimandata così
    com'è non è una dichiarazione del ristoratore: si ricalcola, non si etichetta «a mano»."""
    cli, _c, fdb = menu
    mid = _semina_menu_vecchio(fdb)
    vecchia = dict(fdb.righe[mid]["voci"][0])
    _b, dopo = _salva(cli, fdb, mid, [vecchia])
    assert dopo[0]["allergeni_fonte"] == "dedotti"


def test_client_che_finge_fonte_dedotti_non_salva_allergeni_inventati(menu):
    cli, _c, fdb = menu
    mid, _v = _crea(cli, fdb, [{"nome": "Crema", "ingredienti": ["latte"]}])
    finta = {"nome": "Crema", "ingredienti": ["latte"], "allergeni": [],
             "allergeni_fonte": "dedotti", "allergeni_impronta": "sha256:" + "0" * 64}
    _b, dopo = _salva(cli, fdb, mid, [finta])
    assert dopo[0]["allergeni"] == [7]
    assert dopo[0]["allergeni_impronta"] != "sha256:" + "0" * 64


# ═════════ 6. impronta degli ingredienti ═════════

def test_impronta_non_dipende_da_ordine_maiuscole_spazi_e_grammature():
    a = {"nome": "Crema", "ingredienti": [{"nome": "Latte", "quantita": "200"}, "uova "]}
    b = {"nome": " crema", "ingredienti": ["uova", {"nome": "latte  ", "quantita": "50", "unita": "g"}]}
    assert mb._impronta_voce(a) == mb._impronta_voce(b)
    assert RE_IMPRONTA.match(mb._impronta_voce(a))


@pytest.mark.parametrize("modifica", [{"nome": "Crema pasticcera"}, {"descrizione": "con pistacchi"},
                                      {"ingredienti": ["latte", "uova", "farina"]}])
def test_impronta_cambia_con_nome_descrizione_ingredienti(modifica):
    base = {"nome": "Crema", "ingredienti": ["latte", "uova"]}
    assert mb._impronta_voce(base) != mb._impronta_voce(dict(base, **modifica))


# ═════════ 7. il testo del builder dopo il salvataggio ═════════

def test_builder_non_dice_piu_di_ricreare_il_menu():
    import pathlib
    js = (pathlib.Path(__file__).resolve().parent.parent / "static" / "menu-nuovo.js").read_text()
    i = js.index("function salvaMenu()")
    corpo = js[i:js.index("\n  }\n", i)]
    for vecchia in ("ricrea il menu", "create the menu again", "vuelve a crear el menú"):
        assert vecchia not in corpo


# ═════════ 8. voce col solo nome: tre stati (revisore 19/12 notte) ═════════
# «Una voce con il solo nome, senza ingredienti o informazioni sufficienti, deve risultare "non
# analizzata" se il nome non permette una deduzione attendibile.» Tre stati in `allergeni_stato`:
# analizzata / dedotta_dal_nome / non_analizzata (+ «dichiarata» per quelli scritti a mano).
# «Deve segnalare l'incertezza, non riempirla.»

SOLO_NOME_VAGO = {"nome": "Insalata della casa", "prezzo": "8"}
SOLO_NOME_CHIARO = {"nome": "Pizza margherita", "prezzo": "7"}
DIETA_NESSUNA = {"vegano": False, "vegetariano": False, "senza_glutine": False,
                 "senza_lattosio": False}


@pytest.mark.parametrize("via", ["crea", "salva"])
def test_solo_nome_non_deducibile_e_non_analizzata(menu, via):
    """«Insalata della casa»: il nome non dice nulla di attendibile. Non deve risultare con zero
    allergeni né sembrare priva di allergeni: «non analizzata», nessuna fonte, nessuna lista."""
    cli, _c, fdb = menu
    if via == "crea":
        r = cli.post("/v1/menu/crea", json={"titolo": "Carta", "lingua": "it",
                                            "voci": [dict(SOLO_NOME_VAGO)]}, headers=DISP_A)
        b, mid = r.get_json(), r.get_json()["id"]
        v = fdb.righe[mid]["voci"][0]
    else:
        mid, _v = _crea(cli, fdb, [{"nome": "Crema", "ingredienti": ["latte"]}])
        b, voci = _salva(cli, fdb, mid, [dict(SOLO_NOME_VAGO)])
        v = voci[0]
    assert v["allergeni_stato"] == "non_analizzata"
    assert "allergeni_fonte" not in v
    assert "allergeni" not in v                       # niente lista vuota = «zero allergeni»
    assert b["voci_non_analizzate"] == ["Insalata della casa"]
    assert b.get("voci_dedotte_dal_nome") == []
    # sulla carta la voce è segnata come le altre non analizzate di #797
    html = cli.get(f"/carta/{mid}").get_data(as_text=True)
    assert html.count('class="non-analizzata"') == 1


def test_solo_nome_non_analizzata_nessun_bollino_dieta(menu):
    """Dal solo nome non si afferma nessuna assenza: niente «vegano», «senza glutine», ecc."""
    cli, _c, fdb = menu
    _mid, voci = _crea(cli, fdb, [dict(SOLO_NOME_VAGO)])
    assert voci[0]["dieta"] == DIETA_NESSUNA


@pytest.mark.parametrize("via", ["crea", "salva"])
def test_solo_nome_deducibile_e_dedotta_dal_nome(menu, via):
    """«Pizza margherita»: il nome consente una deduzione circoscritta (glutine, latte), non una
    certificazione. Stato «dedotta_dal_nome», distinto da «analizzata» nelle risposte."""
    cli, _c, fdb = menu
    if via == "crea":
        r = cli.post("/v1/menu/crea", json={"titolo": "Carta", "lingua": "it",
                                            "voci": [dict(SOLO_NOME_CHIARO)]}, headers=DISP_A)
        b, mid = r.get_json(), r.get_json()["id"]
        v = fdb.righe[mid]["voci"][0]
    else:
        mid, _v = _crea(cli, fdb, [{"nome": "Crema", "ingredienti": ["latte"]}])
        b, voci = _salva(cli, fdb, mid, [dict(SOLO_NOME_CHIARO)])
        v = voci[0]
    assert v["allergeni_stato"] == "dedotta_dal_nome"
    assert v["allergeni_fonte"] == "dedotti"
    assert set(v["allergeni"]) == {1, 7}
    assert "solo il nome del piatto" in v["allergeni_warning"]
    assert b["voci_non_analizzate"] == []
    assert b["voci_dedotte_dal_nome"] == ["Pizza margherita"]
    assert "Pizza margherita" in b["avviso_voci_dedotte_dal_nome"]
    # dal nome si deduce cosa C'È, non cosa manca: nessun bollino dieta
    assert v["dieta"] == DIETA_NESSUNA


@pytest.mark.parametrize("lingua,frase", [("it", "dal solo nome"), ("en", "from the name only"),
                                          ("es", "solo del nombre")])
def test_avviso_dedotte_dal_nome_nelle_tre_lingue(menu, lingua, frase):
    cli, _c, fdb = menu
    r = cli.post("/v1/menu/crea", json={"titolo": "Carta", "lingua": lingua,
                                        "voci": [dict(SOLO_NOME_CHIARO)]}, headers=DISP_A)
    assert frase in r.get_json()["avviso_voci_dedotte_dal_nome"]


def test_get_distingue_dedotte_dal_nome_e_non_analizzate(menu):
    cli, _c, fdb = menu
    mid, _v = _crea(cli, fdb, [dict(SOLO_NOME_VAGO), dict(SOLO_NOME_CHIARO),
                               {"nome": "Crema", "ingredienti": ["latte"]}])
    g = cli.get(f"/v1/menu/{mid}", headers=DISP_A).get_json()
    assert g["voci_non_analizzate"] == ["Insalata della casa"]
    assert g["voci_dedotte_dal_nome"] == ["Pizza margherita"]
    # menu appena creato: non è «creato prima dell'aggiornamento del 19/12»
    assert "avviso_allergeni" not in g


def test_con_ingredienti_stato_analizzata(menu):
    cli, _c, fdb = menu
    _mid, voci = _crea(cli, fdb, [{"nome": "Crema", "ingredienti": ["latte", "uova"]},
                                  {"nome": "Semifreddo", "descrizione": "amaretti e panna"}])
    assert [v["allergeni_stato"] for v in voci] == ["analizzata", "analizzata"]


def test_zero_allergeni_con_informazione_insufficiente_non_analizzata(menu):
    """«Anche zero possibili non deve essere interpretato così quando i dati sono insufficienti»:
    zero certi, zero possibili e un ingrediente non riconosciuto = «non analizzata»."""
    cli, _c, fdb = menu
    _mid, voci = _crea(cli, fdb, [{"nome": "Cocktail della casa",
                                  "ingredienti": ["sciroppo segreto"]}])
    assert voci[0]["allergeni_stato"] == "non_analizzata"
    assert "allergeni_fonte" not in voci[0] and "allergeni" not in voci[0]
    assert "Informazione insufficiente" in voci[0]["allergeni_warning"]


def test_zero_allergeni_con_dati_sufficienti_resta_analizzata(menu):
    cli, _c, fdb = menu
    _mid, voci = _crea(cli, fdb, [{"nome": "Insalata di pomodori",
                                   "ingredienti": ["pomodoro", "basilico", "olio"]}])
    assert voci[0]["allergeni_stato"] == "analizzata"
    assert voci[0]["allergeni"] == [] and voci[0]["allergeni_fonte"] == "dedotti"


def test_client_non_puo_fingere_lo_stato(menu):
    cli, _c, fdb = menu
    mid, _v = _crea(cli, fdb, [{"nome": "Crema", "ingredienti": ["latte"]}])
    finta = dict(SOLO_NOME_VAGO, allergeni_stato="analizzata", allergeni_fonte="dedotti")
    _b, dopo = _salva(cli, fdb, mid, [finta])
    assert dopo[0]["allergeni_stato"] == "non_analizzata"
    assert "allergeni_fonte" not in dopo[0]


def test_dichiarati_a_mano_stato_dichiarata(menu):
    cli, _c, fdb = menu
    _mid, voci = _crea(cli, fdb, [dict(MANUALE)])
    assert voci[0]["allergeni_stato"] == "dichiarata"


def test_builder_mostra_le_voci_dedotte_dal_nome():
    import pathlib
    js = (pathlib.Path(__file__).resolve().parent.parent / "static" / "menu-nuovo.js").read_text()
    i = js.index("function salvaMenu()")
    corpo = js[i:js.index("\n  }\n", i)]
    assert "voci_dedotte_dal_nome" in corpo


# ═════════ 9. dieta: la scrive il server (revisore 19/12 notte, punto 2) ═════════
# «La dieta inviata dal client che sopravvive al cambio degli ingredienti è un problema
# distinto.» Corretto: la dieta si ricalcola SEMPRE dal server, quella del client si butta.

def test_dieta_inviata_dal_client_ignorata_a_crea(menu):
    cli, _c, fdb = menu
    finta = {"nome": "Crema", "ingredienti": ["latte", "uova"],
             "dieta": {"vegano": True, "vegetariano": True, "senza_glutine": True,
                       "senza_lattosio": True}}
    _mid, voci = _crea(cli, fdb, [finta])
    assert voci[0]["dieta"]["vegano"] is False
    assert voci[0]["dieta"]["senza_lattosio"] is False


def test_dieta_si_ricalcola_quando_cambiano_gli_ingredienti(menu):
    """Il client rimanda la voce letta (con la dieta vecchia «vegano») ma aggiunge la mozzarella:
    la dieta salvata deve seguire gli ingredienti nuovi, non quella vecchia."""
    cli, _c, fdb = menu
    mid, prima = _crea(cli, fdb, [{"nome": "Bruschetta", "ingredienti": ["pomodoro", "basilico"]}])
    assert prima[0]["dieta"]["vegano"] is True
    eco = dict(prima[0], ingredienti=["pomodoro", "basilico", "mozzarella"])
    _b, dopo = _salva(cli, fdb, mid, [eco])
    assert dopo[0]["dieta"]["vegano"] is False
    assert dopo[0]["dieta"]["senza_lattosio"] is False


def test_dieta_stabile_al_secondo_salvataggio_del_builder(menu):
    cli, _c, fdb = menu
    mid, dopo_crea = _crea(cli, fdb, _copia(VOCI_BUILDER))
    _b, dopo = _salva(cli, fdb, mid, _copia(VOCI_BUILDER))
    assert [v["dieta"] for v in dopo] == [v["dieta"] for v in dopo_crea]


def test_dieta_coerente_con_allergeni_dichiarati_a_mano(menu):
    """Allergene «latte» dichiarato a mano: il bollino «senza lattosio» non può restare."""
    cli, _c, fdb = menu
    _mid, voci = _crea(cli, fdb, [{"nome": "Vellutata", "ingredienti": ["zucca", "cipolla"],
                                   "allergeni": [7]}])
    assert voci[0]["allergeni_fonte"] == "ristoratore"
    assert voci[0]["dieta"]["senza_lattosio"] is False
    assert voci[0]["dieta"]["vegano"] is False


def test_builder_ingredienti_oggetto_senza_allergeni_resta_analizzata(menu):
    """Il builder manda gli ingredienti come oggetti {nome, quantita, unita}. Se all'analisi
    arriva il testo dell'oggetto («{'nome': 'pomodoro', ...}») l'ingrediente sembra «non
    riconosciuto» e, con la regola dei tre stati, un piatto senza allergeni con ingredienti noti
    diventerebbe «non analizzato». All'analisi va il NOME dell'ingrediente."""
    cli, _c, fdb = menu
    voce = {"nome": "Pomodori al basilico",
            "ingredienti": [{"nome": "pomodoro", "quantita": "80", "unita": "g"},
                            {"nome": "basilico", "quantita": "2", "unita": "g"}]}
    mid, voci = _crea(cli, fdb, [dict(voce)])
    assert voci[0]["allergeni_stato"] == "analizzata"
    assert voci[0]["allergeni"] == [] and "allergeni_warning" not in voci[0]
    _b, dopo = _salva(cli, fdb, mid, [dict(voce)])
    assert dopo[0]["allergeni_stato"] == "analizzata"
