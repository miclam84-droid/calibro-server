# -*- coding: utf-8 -*-
"""Verifica interna (secondo tempo) della PR #867, 27/12: difetti nuovi N1-N5. Niente DB.
N1 P0 formato di pasta + «ripien*/farcit*» = pasta ripiena: composizione ignota (vegano,
   vegetariano, senza lattosio mai «sì»).
N2 P1 formato di pasta + parole non riconosciute («alla Nerano», «al forno», «alla sorrentina»…):
   i bollini dieta non si affermano; il Glutine certo resta.
N3 P2 «SpaghettiCozze» (parole attaccate) non perde i Molluschi: per gli allergeni il falso
   positivo è accettabile, il falso negativo no.
N4 P2 la parola «glutine» esplicita dà sempre Glutine («wasabi in pasta con glutine»).
N5 P2 «crumbs» da solo: composizione ignota (briciole di pane o di torta)."""
import pytest

from routes.allergeni import analizza_allergeni, analizza_dieta


def _certi(nome):
    return set(analizza_allergeni([nome])["allergeni"])


def _stato(nome):
    return analizza_dieta([nome])["stato"]


# ── N1: formato di pasta + ripieno ────────────────────────────────────────────────────────
@pytest.mark.parametrize("nome", [
    "paccheri ripieni", "paccheri ripieni al forno", "paccheri ripieni in bianco",
    "paccheri ripieni alla sorrentina", "linguine ripiene al forno", "mezzi paccheri ripieni al forno",
    "rigatoni ripieni", "lasagne ripiene", "pasta ripiena", "pasta farcita", "penne farcite",
    "spaghetti ripieni", "caramelle di pasta ripiena",
])
def test_formato_di_pasta_ripieno_composizione_ignota(nome):
    st = _stato(nome)
    for k in ("vegano", "vegetariano", "senza_lattosio"):
        assert st[k] != "si", (nome, k, st)
    assert 1 in _certi(nome), nome


# ── N2: formato di pasta + preparazione non riconosciuta ──────────────────────────────────
@pytest.mark.parametrize("nome", [
    "paccheri alla Nerano", "paccheri allo scarpariello", "paccheri alla sorrentina", "paccheri al forno",
    "paccheri gratinati", "spaghetti alla Nerano", "spaghetti allo scarpariello", "rigatoni alla sorrentina",
    "pasta al forno", "pasta alla norma", "gnocchi alla sorrentina", "penne all'arrabbiata",
    "spaghetti alla chitarra",
])
def test_formato_con_preparazione_ignota_bollini_non_affermati(nome):
    st = _stato(nome)
    for k in ("vegano", "vegetariano", "senza_lattosio"):
        assert st[k] != "si", (nome, k, st)
    assert 1 in _certi(nome), nome


@pytest.mark.parametrize("nome", ["spaghetti", "linguine", "paccheri", "penne", "rigatoni", "pasta",
                                  "spaghetti al pomodoro", "spaghetti aglio e olio",
                                  "spaghetti aglio, olio e peperoncino", "pasta e fagioli", "pasta e ceci",
                                  "penne al pomodoro", "pasta di semola", "spaghetti integrali",
                                  "linguine trafilate al bronzo"])   # descrive l'impasto, non un condimento
def test_formato_con_ingredienti_riconosciuti_resta_vegano(nome):
    st = _stato(nome)
    assert st["vegano"] == "si" and st["vegetariano"] == "si", (nome, st)


@pytest.mark.parametrize("nome", ["spaghetti alla carbonara", "spaghetti alle vongole",
                                  "linguine al nero di seppia", "pasta all'amatriciana",
                                  "spaghetti alla puttanesca"])
def test_formato_con_preparazione_animale_mai_vegetariano(nome):
    assert _stato(nome)["vegetariano"] != "si", nome


# ── N3: parole attaccate ──────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("nome", ["SpaghettiCozze", "spaghetticozze", "Spaghetti alle Cozze", "impepata di cozze",
                                  "pepata di cozze", "cozze"])
def test_cozze_attaccate_restano_molluschi(nome):
    assert 14 in _certi(nome), nome
    assert _stato(nome)["vegetariano"] == "no", nome


@pytest.mark.parametrize("nome", ["whisky scozzese", "salmone scozzese", "Glen scozzese", "WhiskyScozzese"])
def test_scozzese_resta_senza_molluschi(nome):
    assert 14 not in _certi(nome), nome


def test_uova_alla_scozzese_restano_uova_e_glutine():
    assert {1, 3} <= _certi("uova alla scozzese") and 14 not in _certi("uova alla scozzese")


# ── N4: la parola «glutine» ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize("nome", ["wasabi in pasta con glutine", "contiene glutine", "glutine di frumento",
                                  "salsa con glutine", "gluten", "tracce di glutine"])
def test_parola_glutine_da_glutine(nome):
    assert 1 in _certi(nome), nome


@pytest.mark.parametrize("nome", ["riso senza glutine", "salsa di pomodoro senza glutine", "eggs gluten-free",
                                  "huevos sin gluten", "gluten free", "mais privo di glutine"])
def test_glutine_negato_non_aggiunge_glutine(nome):
    assert 1 not in _certi(nome), nome


# ── N5: crumbs ────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("nome", ["crumbs", "cake crumbs", "crumbs of feta", "cookie crumbs"])
def test_crumbs_composizione_ignota(nome):
    st = _stato(nome)
    assert st["vegano"] != "si" and st["vegetariano"] != "si" and st["senza_lattosio"] != "si", (nome, st)


@pytest.mark.parametrize("nome", ["bread crumbs", "breadcrumbs"])
def test_bread_crumbs_come_pangrattato(nome):
    assert 1 in _certi(nome) and _stato(nome)["vegano"] == "si", nome


# ── Verifica interna, giro 2 (b44bcea): N6-N8 ─────────────────────────────────────────────
def _insuff(nome):
    return bool(analizza_allergeni([nome])["informazione_insufficiente"])


def _presenti(nome):
    r = analizza_allergeni([nome])
    return set(r["allergeni"]) | {p["id"] for p in r["possibili"]}


@pytest.mark.parametrize("nome", ["paccheri ripieni", "paccheri ripieni al forno", "paccheri ripieni in bianco",
                                  "paccheri ripieni alla sorrentina", "linguine ripiene al forno",
                                  "mezzi paccheri ripieni al forno", "conchiglioni ripieni", "pasta ripiena",
                                  "rigatoni ripieni", "penne farcite"])
def test_n6_formato_ripieno_uova_latte_possibili_e_da_verificare(nome):
    assert {3, 7} <= _presenti(nome), nome
    assert _insuff(nome), nome


@pytest.mark.parametrize("nome", ["tortellini", "cappelletti", "ravioli", "agnolotti", "tortelli di zucca",
                                  "culurgiones", "tortellini senza glutine", "crumbs"])
def test_n6_pasta_ripiena_e_crumbs_restano_da_verificare(nome):
    assert _insuff(nome), nome


@pytest.mark.parametrize("nome", ["paccheri alla genovese", "paccheri alla Nerano", "paccheri alla sorrentina",
                                  "paccheri gratinati", "paccheri al forno", "linguine alla Nerano",
                                  "spaghetti alla Nerano", "pasta al forno", "linguine al limone",
                                  "paccheri e patate", "paccheri al pomodoro", "linguine allo scoglio",
                                  "paccheri di Gragnano"])
def test_n6_formato_con_altre_parole_resta_da_verificare(nome):
    # niente esito più «sicuro» di master: le parti non riconosciute restano da verificare
    assert _insuff(nome), nome
    assert 1 in _certi(nome), nome


@pytest.mark.parametrize("nome", ["linguine", "paccheri", "mezzi paccheri", "paccherini", "linguine integrali",
                                  "linguine trafilate al bronzo", "spaghetti", "spaghetti al pomodoro",
                                  "spaghetti aglio e olio"])
def test_n6_formato_da_solo_o_con_ingredienti_noti_resta_sufficiente(nome):
    assert not _insuff(nome), nome


@pytest.mark.parametrize("nome", ["uovo alla scozzese", "uovo scozzese", "uova scozzesi", "uova sode alla scozzese",
                                  "uovo sodo alla scozzese", "Scotch Egg", "scotch eggs", "uova alla scozzese"])
def test_n7_varianti_uova_alla_scozzese(nome):
    assert {1, 3} <= _certi(nome) and 14 not in _certi(nome), nome
    st = _stato(nome)
    assert st["vegetariano"] == "no" and st["vegano"] == "no", (nome, st)


@pytest.mark.parametrize("nome", ["glutine 0%", "0% glutine", "glutine 0 %"])
def test_n8_glutine_zero_per_cento_non_e_una_negazione_nota(nome):
    assert 1 in _certi(nome), nome
    st = _stato(nome)
    assert "si" not in (st["vegano"], st["vegetariano"], st["senza_lattosio"]), (nome, st)
    assert _insuff(nome), nome


# ── Verifica interna, giro 3 (2d434ab) ────────────────────────────────────────────────────
@pytest.mark.parametrize("nome", ["biscotti scozzesi", "torta scozzese", "torta scozzese di frutta",
                                  "shortbread scozzese", "porridge scozzese"])
def test_p1a_dolci_scozzesi_non_vegani_ne_vegetariani(nome):
    st = _stato(nome)
    assert st["vegano"] != "si" and st["vegetariano"] != "si", (nome, st)
    assert _insuff(nome), nome


@pytest.mark.parametrize("nome", ["uova di quaglia alla scozzese", "uova di quaglia scozzesi",
                                  "uovo di quaglia alla scozzese", "uova sode di quaglia alla scozzese",
                                  "scotch quail eggs", "scotch quail egg", "Scotch Quail Eggs"])
def test_p1b_uova_di_quaglia_alla_scozzese(nome):
    assert {1, 3} <= _certi(nome) and 14 not in _certi(nome), nome
    st = _stato(nome)
    assert st["vegetariano"] == "no" and st["senza_glutine"] == "no", (nome, st)


@pytest.mark.parametrize("nome", ["cozze scozzesi", "cozze alla scozzese", "cozze scozzese",
                                  "cozze di Scozia", "spaghetti alle cozze scozzesi"])
def test_p2a_cozze_scozzesi_restano_molluschi(nome):
    # cade con la mutazione «togli i Molluschi a ogni nome con scozzes»
    assert 14 in _certi(nome), nome
    assert _stato(nome)["vegetariano"] == "no", nome


def test_p2a_eccezione_scozzese_non_copre_le_cozze():
    import os, sys
    sys.path.insert(0, os.path.dirname(__file__))
    import test_mai_meno_severo_master_congelato as T
    for nome in ("cozze scozzesi", "cozze alla scozzese", "cozze scozzese"):
        assert "-14" not in T._ammessi(nome), nome
    # PR allergeni-procedimento: riferimento rigenerato da master 0c3626d, che contiene già la #867;
    # l'eccezione «scozzese» non serve più (il confronto è con master, dove il falso Molluschi è già tolto).
    # Revisione interna #871 (A7): al posto dell'asserzione sull'eccezione, lo stesso fatto sul motore
    for nome in ("whisky scozzese", "manzo scozzese"):
        assert 14 not in _certi(nome), nome


@pytest.mark.parametrize("nome", ["glutine di mais", "glutine di riso"])
def test_p2b_glutine_di_mais_o_riso_resta_prudente(nome):
    # limite dichiarato: il «glutine» di mais/riso non è nell'Allegato II, ma la parola «glutine» dà
    # Glutine certo (falso positivo prudente) e il resto resta da verificare
    assert 1 in _certi(nome) and _insuff(nome), nome


# ── giro 4 ────────────────────────────────────────────────────────────────────────────────
def test_uova_strapazzate_alla_scozzese_prudente_e_uova_di_salmone_restano_pesce():
    assert {1, 3} <= _certi("uova strapazzate alla scozzese")
    assert _stato("uova strapazzate alla scozzese")["vegetariano"] == "no"
    assert 4 in _certi("uova di salmone scozzese") and 3 not in _certi("uova di salmone scozzese")


# ── giro 5: eccezioni elencate una per una ────────────────────────────────────────────────
def test_eccezione_caciocavallo_non_copre_la_salsiccia():
    import os, sys
    sys.path.insert(0, os.path.dirname(__file__))
    import test_mai_meno_severo_master_congelato as T
    for nome in ("caciocavallo e salsiccia", "caciocavallo con speck", "crema pasticcera e prosciutto"):
        assert "vegetariano" not in T._ammessi(nome), nome
    assert _stato("caciocavallo e salsiccia")["vegetariano"] != "si"
    # PR allergeni-procedimento: l'eccezione «caciocavallo» non serve più (riferimento da master 0c3626d).
    # Revisione interna #871 (A7): al posto dell'asserzione sull'eccezione, lo stesso fatto sul motore
    assert _stato("caciocavallo podolico")["vegetariano"] == "si"
