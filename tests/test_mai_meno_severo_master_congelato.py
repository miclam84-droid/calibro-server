# -*- coding: utf-8 -*-
"""«Mai meno severo di master», contro gli esiti VERI di master b51ce06 (revisione interna #867, D5).

tests/dati/riferimento_master_b51ce06.json è generato UNA volta da master con
tests/dati/genera_riferimento_master.py sul corpus tests/dati/corpus_mai_meno_severo.txt (nomi del
revisore in IT/EN/ES, casi D1-D6, nomi dei test allergeni e diete). Il test non usa nessuna logica
di master ricopiata: confronta il ramo con il file congelato.

Meno severo vuol dire (verifica interna #867, giro 2: TUTTO l'esito, non solo bollini e certi):
  - un allergene di master (certo o possibile) che sul ramo sparisce del tutto;
  - un allergene CERTO su master che sul ramo è solo possibile;
  - «informazione insufficiente» («da verificare») su master e non sul ramo («sufficiente»);
  - un avviso (warning) su master che sul ramo sparisce («avviso»);
  - un regime (vegano, vegetariano, senza glutine, senza lattosio) che sul ramo è «si» e su master
    no (senza nome del piatto e con nome del piatto).
Ogni allentamento ammesso è nominato e motivato in ECCEZIONI, una riga per caso; tutto il resto fa
fallire il test."""
import json
import os
import re

import pytest

from routes.allergeni import analizza_allergeni, analizza_dieta

_DIR = os.path.join(os.path.dirname(__file__), "dati")
RIFERIMENTO = json.load(open(os.path.join(_DIR, "riferimento_master_b51ce06.json"), encoding="utf-8"))
REGIMI = ("vegano", "vegetariano", "senza_glutine", "senza_lattosio")

# (nome esatto o regex intera sul nome in minuscolo, allentamenti ammessi, motivo)
# allentamenti: un regime che può diventare «si»; «-N» = l'allergene N può sparire (o da certo diventare
# possibile); «sufficiente» = da «da verificare» a informazione sufficiente; «avviso» = l'avviso sparisce.
ECCEZIONI = [
    # radici corte trovate dentro un'altra parola (registro del revisore 27/12, punto 5)
    (r"(insalata di )?avocado( hass)?|hoja de aguacate.*", {"vegano", "vegetariano"},
     "«oca» dentro avocado: frutto (Persea americana), nulla di animale"),
    (r"(amido di |farina di |maltodestrina (di )?)?tapioca.*", {"vegano", "vegetariano"},
     "«oca» dentro tapioca: amido di manioca"),
    (r"cipollott[oi]( fresc[oi]| in agrodolce)?", {"vegano", "vegetariano"}, "«pollo» dentro cipollotto: ortaggio"),
    (r"(sciroppo di |succo di |grani di |melassa di )?melagran[ae]\w*( succo)?", {"vegano"},
     "«grana» dentro melagrana: frutto"),
    (r"caff[eè] papua nuova guinea|cipolla nuova|olio nuovo", {"vegano"},
     "«uova» dentro «nuova/nuovo»"),
    (r"(?!.*(?<!s)cozz).*scozzes[ei].*", {"-14"},
     "«cozz» dentro «scozzese/i»: niente Molluschi finti; MAI per i nomi con le cozze vere (giro 3, P2-a)"),
    (r"(cheddar|formaggio) scozzese", {"vegetariano"},
     "formaggio: vegetariano come «cheddar»/«formaggio» su master (prima tolto solo dal falso Molluschi)"),
    (r"(whisky ?)?scozzese( single malt| di malto)?|whisky scozzese.*|glen scozzese", {"vegano", "vegetariano"},
     "whisky scozzese: distillato, vegano; prima non vegano solo per il falso Molluschi"),
    (r"caciocavallo( al tartufo| podolico( stagionato)?| silano( dop)?| impiccato)?|(crema|fonduta) di caciocavallo",
     {"vegetariano"},
     "«oca» dentro caciocavallo: formaggio, vegetariano come pecorino e grana (solo vegetariano)"),
    (r"(preparato per )?crema pastic(c)?(i)?era( con grumi| in polvere| pronta| all'arancia| e amarene| senza uova|"
     r" al cioccolato| vegana)?", {"vegetariano"},
     "«astic» dentro pasticcera: uova e latte, vegetariana; il vegano resta no (solo vegetariano)"),
    (r"crema pastic(c)?iera( in polvere)?|crema pasticera", {"sufficiente"},
     "grafie «pasticciera/pasticera»: ora come «crema pasticcera» (Uova e Latte certi, Glutine possibile)"),
    (r"farina 00 per pasticceria|pepe nero \(in pasticceria\)", {"vegano", "vegetariano"},
     "«astic» dentro pasticceria"),
    (r"advocaat", {"vegetariano"}, "«oca» dentro advocaat: liquore all'uovo, vegetariano"),
    (r"(farina|lievito|semola) (per|da) focaccia", {"vegano", "vegetariano"},
     "«oca» dentro focaccia: farina, semola e lievito per focaccia non sono la focaccia"),
    # parole inglesi/spagnole e «glutine» (D4, anomalie su master): prima ignote («da verificare»)
    (r"(white )?bread|bread ?crumbs", {"vegano", "vegetariano", "senza_lattosio", "sufficiente", "avviso"},
     "«bread/breadcrumbs» riconosciuti come «pane» e «pangrattato» (Glutine certo), stessi bollini di «pane»"),
    (r"eggs?( yolk)?|huevos?|yolks?|yemas?( de huevo)?|claras? de huevo",
     {"vegetariano", "senza_glutine", "senza_lattosio", "sufficiente", "avviso"},
     "egg/huevo/yolk/yema/clara de huevo riconosciuti come «uova» (Uova certe), stessi bollini di «uova»"),
    (r"gluten|glutine", {"vegano", "vegetariano", "senza_lattosio", "sufficiente", "avviso"},
     "«glutine» da solo = glutine di frumento (Glutine certo), vegano come «seitan»"),
    # farine senza glutine (punto 1): E410, E412, altre farine di semi non di cereali
    (r"(addensante:? \(?)?(pane di )?(farina )?(di )?(semi di )?(carrub[ae]|carruba)( \(lbg\)| \(e410\))?\)?",
     {"senza_glutine", "-1"}, "carruba/E410: endosperma di Ceratonia siliqua, non un cereale"),
    (r"(addensante \()?farina di (semi di )?guar\)?", {"senza_glutine", "-1"},
     "guar/E412: legume (Cyamopsis tetragonoloba)"),
    (r"farina di semi di (canapa|lupin[oi]|grano saraceno)|semola di semi di riso", {"senza_glutine", "-1"},
     "«semi di» tra farina e una farina senza glutine già in elenco"),
    (r"amido di semi di mais", {"senza_glutine", "-1", "vegano", "vegetariano", "senza_lattosio", "sufficiente", "avviso"},
     "amido di mais: prima ignoto per il «semi di», ora riconosciuto come «amido di mais»"),
    (r"(crema di |tartufo (estivo )?)?scorzon(e|i|era)( estivo| di mare| di spagna)?", {"senza_glutine", "-1"},
     "«orzo» dentro scorzone/scorzonera"),
    (r"scorzonera fritta", {"-1"}, "«orzo» dentro scorzonera; resta da verificare (la frittura può avere pastella)"),
    (r"(olive( nere| taggiasche)?|datteri|prugne|ciliegie) (s|de)nocciolat[ei]", {"-8"},
     "«nocciol» dentro snocciolate"),
    (r"wasabi ?(\(| )?in pasta\)?( di rafano| tubetto| senza glutine)?", {"-1"},
     "«pasta» di «wasabi in pasta»: non è pasta di grano (resta da verificare); NON «… con glutine» (N4)"),
    # formati di pasta (punto 2): su master sempre «da verificare». Ammessi SOLO il formato da solo o con i
    # qualificatori dell'impasto; con ripieno, pezzi ignoti o altri ingredienti resta da verificare (N1, N2, N6)
    (r"(mezzi )?paccher(i|ini)|linguin[ae]|linguine (integrali|trafilate al bronzo)",
     {"vegano", "vegetariano", "senza_lattosio", "sufficiente", "avviso"},
     "linguine/paccheri: pasta di semola come gli spaghetti (DPR 187/2001 art. 6), Glutine certo"),
    (r"linguine di riso( integrale)?", {"vegano", "vegetariano", "senza_lattosio", "senza_glutine", "sufficiente", "avviso"},
     "linguine di riso: farina di riso e acqua, come «spaghetti di riso» su master"),
    # uova di pesce, molluschi, crostacei (punto 3): Allegato II punto 3 = uova di volatili
    (r"uov[ao] (di |d')(lompo|muggine|merluzzo|tonno|seppia|gamberi|granchio|aragosta|astice|cozze|"
     r"lumaca|anguilla|orata|rombo|alici|sarde|polpo|calamaro|caviale|aringa|spigola|sgombro|tellina|"
     r"dentice|capitone|triglia|surimi|frutti di mare)", {"-3"},
     "uova di pesce/molluschi/crostacei: decide la specie, non sono Uova"),
]


def _ammessi(nome):
    n = nome.lower().strip()
    out = set()
    for rx, allentamenti, _motivo in ECCEZIONI:
        if re.fullmatch(rx, n):
            out |= allentamenti
    return out


def _allentamenti(nome, prima):
    r = analizza_allergeni([nome])
    certi, poss = set(r["allergeni"]), {p["id"] for p in r["possibili"]}
    trovati = set()
    for a in set(prima["certi"]) | set(prima["possibili"]):
        if a not in certi | poss:
            trovati.add(f"-{a}")
    for a in prima["certi"]:
        if a in poss and a not in certi:
            trovati.add(f"-{a}")
    if prima["insufficiente"] and not r["informazione_insufficiente"]:
        trovati.add("sufficiente")
    if prima["avviso"] and not r["warning"]:
        trovati.add("avviso")
    for chiave, nome_piatto in (("dieta", ""), ("dieta_con_nome", "Piatto")):
        stato = analizza_dieta([nome], nome_piatto=nome_piatto)["stato"]
        for k in REGIMI:
            if stato[k] == "si" and prima[chiave][k] != "si":
                trovati.add(k)
    return trovati


def test_corpus_ampio_e_casi_della_revisione_presenti():
    assert len(RIFERIMENTO) > 1000
    for nome in ("tortellini in brodo", "tortellini ai funghi", "cappelletti in brodo", "uova alla scozzese",
                 "Scotch egg", "impasto per focaccia", "japanese breadcrumbs", "japanese curry",
                 "uova intere di categoria A", "pasta al huevo", "crema pasticciera", "gnocchi"):
        assert nome in RIFERIMENTO, nome


@pytest.mark.parametrize("nome", sorted(RIFERIMENTO))
def test_mai_meno_severo_di_master_congelato(nome):
    di_troppo = _allentamenti(nome, RIFERIMENTO[nome]) - _ammessi(nome)
    assert not di_troppo, (nome, sorted(di_troppo), RIFERIMENTO[nome])


def test_ogni_eccezione_serve():
    # nessuna eccezione morta: ognuna copre almeno un nome del corpus che si allenta davvero
    usate = set()
    for nome, prima in RIFERIMENTO.items():
        if _allentamenti(nome, prima):
            n = nome.lower().strip()
            usate |= {rx for rx, _a, _m in ECCEZIONI if re.fullmatch(rx, n)}
    assert {rx for rx, _a, _m in ECCEZIONI} == usate, {rx for rx, _a, _m in ECCEZIONI} - usate
