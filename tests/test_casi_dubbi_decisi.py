# -*- coding: utf-8 -*-
"""Gli 88 casi dubbi delle categorie di cucina, decisi da Michele il 23-12 (PR famiglie-cucina).

Regola:
1. famiglie e generi botanici, razze di api, essenze da profumeria: nessuna categoria,
   nascosti dalla vista per categorie ma NON cancellati (serviranno a una vista botanica);
2. uso di cucina chiaro: la categoria dove lo usa un cuoco (una riga in ECCEZIONI_NOME);
3. davvero ambigui: restano in «Altro», non si indovina;
4. reparto incerto: il reparto più usato in cucina.

Prima (commit 2e33118): tutti e 88 in «Altro» o in un reparto sbagliato (zenzero e
peperoncino in Ortaggi, Enset e Brovadâr in Condimenti), le api e le famiglie botaniche
visibili in «Altro». Niente DB, niente rete."""
import pytest

import categorie_cucina as cc
from categorie_cucina import ALTRO, CATEGORIE, categoria_cucina, categoria_cucina_info
from routes import pagina_famiglia as pf

# (nome del nodo, etichetta originale di data.categoria, decisione): slug | "nascosto" | "altro"
CASI = [
    ('buchu', 'plant', 'erbe_spezie'),
    ('petitgrain', 'plant derivative', 'nascosto'),
    ('spike', 'plant', 'altro'),
    ('wort', 'plant', 'altro'),
    ('agarwood', 'plant', 'nascosto'),
    ('ribes', 'plant', 'frutta'),
    ('saxifragaceae', 'plant', 'nascosto'),
    ('bachang', 'plant', 'frutta'),
    ('birch', 'plant', 'altro'),
    ('cinnamomum', 'plant', 'nascosto'),
    ('umbelliferae', 'plant', 'nascosto'),
    ('michelia', 'plant', 'nascosto'),
    ('calamus', 'plant', 'erbe_spezie'),
    ('rutaceae', 'plant', 'nascosto'),
    ('benzoin', 'plant derivative', 'nascosto'),
    ('boldo', 'plant', 'erbe_spezie'),
    ('farnesol', 'plant derivative', 'nascosto'),
    ('storax', 'plant derivative', 'nascosto'),
    ('copaiba', 'plant derivative', 'nascosto'),
    ('beech', 'plant', 'altro'),
    ('acacia', 'plant', 'altro'),
    ('rapeseed', 'plant', 'grassi_oli'),
    ('yeast', 'plant', 'cereali'),
    ('root', 'plant', 'altro'),
    ('gelatin', 'animal product', 'altro'),
    ('solanaceae', 'plant', 'nascosto'),
    ('labdanum', 'plant derivative', 'nascosto'),
    ('brassica', 'plant', 'nascosto'),
    ('prunus', 'plant', 'nascosto'),
    ('vitis', 'plant', 'nascosto'),
    ('jonquil', 'plant', 'nascosto'),
    ('graminaceae', 'plant', 'nascosto'),
    ('zingiberaceae', 'plant', 'nascosto'),
    ('cabreuva', 'plant derivative', 'nascosto'),
    ('palmarosa', 'plant derivative', 'nascosto'),
    ('orris', 'plant derivative', 'erbe_spezie'),
    ('larix', 'plant', 'nascosto'),
    ('wallflower', 'plant', 'nascosto'),
    ('neroli', 'plant derivative', 'erbe_spezie'),
    ('lauraceae', 'plant', 'nascosto'),
    ('hinoki', 'plant', 'nascosto'),
    ('plant', 'plant', 'altro'),
    ('cajeput', 'plant derivative', 'nascosto'),
    ('vetiver', 'plant derivative', 'nascosto'),
    ('tuber', 'plant', 'altro'),
    ('chenopodium', 'plant', 'nascosto'),
    ('geraniaceae', 'plant', 'nascosto'),
    ('capsicum', 'plant', 'ortaggi'),
    ('horseradish', 'plant derivative', 'erbe_spezie'),
    ('palm', 'plant', 'altro'),
    ('imperatoria', 'plant', 'erbe_spezie'),
    ('rotundifolia', 'plant', 'altro'),
    ('sandalwood', 'plant', 'nascosto'),
    ('labiatae', 'plant', 'nascosto'),
    ('rosaceae', 'plant', 'nascosto'),
    ('callitris', 'plant', 'nascosto'),
    ('animal', 'animal product', 'altro'),
    ('kumazasa', 'plant', 'erbe_spezie'),
    ('orthodon', 'plant', 'nascosto'),
    ('ambrette', 'plant derivative', 'nascosto'),
    ('betel', 'plant', 'altro'),
    ('starch', 'plant derivative', 'cereali'),
    ('cupressaceae', 'plant', 'nascosto'),
    ('caprifoliaceae', 'plant', 'nascosto'),
    ('sassafras', 'plant derivative', 'erbe_spezie'),
    ('rhizopus', 'plant', 'nascosto'),
    ('verbenaceae', 'plant', 'nascosto'),
    ('cypress', 'plant', 'nascosto'),
    ('wood', 'plant', 'altro'),
    ('camphor', 'plant derivative', 'altro'),
    ('pinaceae', 'plant', 'nascosto'),
    ('leaf', 'plant', 'altro'),
    ('artemisia', 'plant', 'nascosto'),
    ('compositae', 'plant', 'nascosto'),
    ('cascarilla', 'plant', 'erbe_spezie'),
    ('Acido citrico', 'acido', 'condimenti'),
    ('Liquirizia di Calabria', 'radice', 'erbe_spezie'),
    ('Angelica', 'vegetale selvatico', 'erbe_spezie'),
    ('Enset', 'fermentato', 'cereali'),
    ('Swiss Black Bee', 'miele (ape)', 'nascosto'),
    ('Belgian Black Bee', 'miele (ape)', 'nascosto'),
    ('Saxon Village Preserves', 'conserva', 'zuccheri'),
    ('Macedonian Honeybee', 'miele (ape)', 'nascosto'),
    ('Acqua di fiori di arancio amaro', 'conserva', 'erbe_spezie'),
    ('Brovadâr di Moggio Udinese', 'conserva', 'ortaggi'),
    ('Pestìth', 'conserva', 'ortaggi'),
    ('peperoncino', 'ortaggio', 'erbe_spezie'),
    ('zenzero', 'ortaggio', 'erbe_spezie'),
]


def test_sono_ottantotto_senza_doppioni():
    assert len(CASI) == 88
    assert len({cc._norm(n) for n, _, _ in CASI}) == 88


@pytest.mark.parametrize("nome,etichetta,decisione", CASI)
def test_decisione_voce_per_voce(nome, etichetta, decisione):
    nodo = (nome, {"categoria": etichetta})
    if decisione == "nascosto":
        assert cc.e_nascosto_dalle_categorie(nodo), nome
        assert categoria_cucina(nodo) == ALTRO
        assert categoria_cucina_info(nodo) is None          # la scheda non mostra una categoria
    else:
        assert decisione in CATEGORIE, decisione
        assert not cc.e_nascosto_dalle_categorie(nodo), nome
        assert categoria_cucina(nodo) == decisione, nome


def test_conteggi_per_decisione():
    conta = {}
    for _, _, d in CASI:
        conta[d] = conta.get(d, 0) + 1
    assert conta["nascosto"] == 46 and conta[ALTRO] == 16
    assert sum(v for k, v in conta.items() if k not in ("nascosto", ALTRO)) == 26


def test_insiemi_espliciti_e_separati():
    assert len(cc.FAMIGLIE_E_GENERI_BOTANICI) == 26
    assert len(cc.RAZZE_DI_API) == 3 and len(cc.ESSENZE_NON_DI_CUCINA) == 17
    assert not (cc.FAMIGLIE_E_GENERI_BOTANICI & cc.RAZZE_DI_API)
    assert not (cc.FAMIGLIE_E_GENERI_BOTANICI & cc.ESSENZE_NON_DI_CUCINA)
    assert not (cc.RAZZE_DI_API & cc.ESSENZE_NON_DI_CUCINA)
    assert cc.NASCOSTI_DALLE_CATEGORIE == (cc.FAMIGLIE_E_GENERI_BOTANICI | cc.RAZZE_DI_API
                                           | cc.ESSENZE_NON_DI_CUCINA)
    assert not (cc.NASCOSTI_DALLE_CATEGORIE & set(cc.ECCEZIONI_NOME))
    for nome in ("solanaceae", "rosaceae", "labiatae", "brassica"):
        assert nome in cc.FAMIGLIE_E_GENERI_BOTANICI


def test_ogni_voce_decisa_ha_la_sua_riga_in_eccezioni_nome():
    for nome, _, d in CASI:
        if d not in ("nascosto", ALTRO):
            assert cc.ECCEZIONI_NOME.get(cc._norm(nome)) == d, nome


def test_pagina_famiglie_nasconde_ma_il_resto_resta():
    nodi = [(n, {"categoria": e}) for n, e, _ in CASI] + [("pomodoro", {"categoria": "ortaggio"})]
    righe = pf._righe_ingredienti(nodi)
    nascosti = {n.lower() for n, _, d in CASI if d == "nascosto"}
    assert not (nascosti & set(righe))
    assert len(righe) == 88 - 46 + 1
    altro = [v["nome"] for v in pf._ingredienti_di_categoria(nodi, ALTRO)]
    assert "solanaceae" not in altro and "Swiss Black Bee" not in altro and "vetiver" not in altro
    assert "spike" in altro and "tuber" in altro                      # ambigui: restano in Altro
    spezie = [v["nome"] for v in pf._ingredienti_di_categoria(nodi, "erbe_spezie")]
    assert "zenzero" in spezie and "peperoncino" in spezie and "horseradish" in spezie
    conteggi = {c["slug"]: c["conteggio"] for c in pf._aggrega_categorie(nodi)}
    assert conteggi[ALTRO] == 16 and conteggi["erbe_spezie"] == 15


def test_varianti_del_nome_non_sono_toccate():
    # le eccezioni valgono solo sul nome esatto: «Peperoncino di Senise» segue l'etichetta
    assert categoria_cucina(("Peperoncino di Senise", {"categoria": "ortaggio"})) == "ortaggi"
    assert categoria_cucina(("Miele di acacia", {"categoria": "miele"})) == "zuccheri"
    assert not cc.e_nascosto_dalle_categorie(("Prunus spinosa (prugnolo)", {}))
    # artemisia, hinoki e cypress: nascosto solo il nome esatto, non le specie o i derivati
    for nome in ("artemisia dracunculus", "Assenzio (Artemisia absinthium)", "artemisia_vulgaris",
                 "hinoki oil", "hinoki_leaf_oil", "cypress oil", "cipresso"):
        assert not cc.e_nascosto_dalle_categorie((nome, {})), nome
    assert categoria_cucina(("artemisia dracunculus", {"categoria": "herb"})) == "erbe_spezie"
    for nome in ("artemisia", "Artemisia", " ARTEMISIA ", "hinoki", "Cypress"):
        assert cc.e_nascosto_dalle_categorie((nome, {})), nome
