"""«Mai meno severo di master», contro gli esiti VERI di master 0c3626d (PR allergeni-procedimento).

tests/dati/riferimento_master_0c3626d.json è generato UNA volta da master 0c3626d (dopo #867 e #868) con
tests/dati/genera_riferimento_master.py sul corpus tests/dati/corpus_mai_meno_severo.txt (nomi del
revisore in IT/EN/ES, casi D1-D6, nomi dei test allergeni e diete, e dalla PR allergeni-procedimento
tutti i 1641 nomi di ingredienti delle 1027 ricette di produzione più i casi nuovi; dalla revisione interna
#871 i 25 nomi dei difetti A1, A5, A6: paneer accanto a un pane, Oporto, formati di riso o mais, Madeira,
aggiunti in fondo al corpus e rigenerati con lo stesso script da 0c3626d, voci vecchie identiche; dalla verifica
interna #871 (N1) i 2292 nomi della classe «sostituzione o allergene accanto a una parola ignota», generati da
tests/dati/nomi_classe_n1.py, aggiunti in fondo allo stesso modo: 6276 nomi; dal terzo giro della verifica interna #871 altri 2479 nomi in fondo
— il corpus esteso del verificatore, i nomi nuovi della classe N1, i nomi dei test del giro 3, i qualificatori tolti
accanto a quattro verdure e le radici note con desinenze non flessive —, rigenerati da 0c3626d con le voci vecchie
identiche: 8755 nomi). Il riferimento
precedente (master b51ce06, #867) è sostituito: le eccezioni della #867 sono già dentro master. Il test
non usa nessuna logica di master ricopiata: confronta il ramo con il file congelato.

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
RIFERIMENTO = json.load(open(os.path.join(_DIR, "riferimento_master_0c3626d.json"), encoding="utf-8"))
REGIMI = ("vegano", "vegetariano", "senza_glutine", "senza_lattosio")

# (nome esatto o regex intera sul nome in minuscolo, allentamenti ammessi, motivo)
# allentamenti: un regime che può diventare «si»; «-N» = l'allergene N può sparire (o da certo diventare
# possibile); «sufficiente» = da «da verificare» a informazione sufficiente; «avviso» = l'avviso sparisce.
ECCEZIONI = [
    # PR allergeni-procedimento. Tutte le righe: un nome che su master era «da verificare» (non
    # riconosciuto) e ora dà un allergene CERTO con fonte; i bollini diventano quelli dell'ingrediente
    # equivalente già noto («vino», «pasta», «pesce», «latte»).
    # vini per vitigno/denominazione e vini aromatizzati: come «vino» e «vermouth» (Solfiti certi, Reg. UE
    # 1169/2011 All. II n. 12; Reg. UE 251/2014)
    (r"aglianico|amarone|barbaresco|barbera|barolo|brunello di montalcino|cabernet sauvignon|chardonnay|chianti|"
     r"dubonnet|falanghina|lillet (blanc|rosé)|madeira|merlot|nebbiolo|nerello mascalese|nero d'avola"
     r"( o nerello mascalese)?|pinot (grigio|nero)|riesling|sangiovese|sauvignon blanc|vermentino|"
     r"mosto di uva bianca fermentato \(base chardonnay o simile\)",
     {"avviso", "sufficiente", "vegano", "vegetariano", "senza_glutine", "senza_lattosio"}, "vino per vitigno o denominazione, o vino aromatizzato: Solfiti certi come «vino»"),
    # nome legale dei solfiti: All. II n. 12 «anidride solforosa e solfiti»; E220-E228 (Reg. CE 1333/2008)
    (r"anidride solforosa|so2( \(anidride solforosa\))?|e-?22[0-8]|(meta)?bisolfito( di (potassio|sodio))?"
     r"( \(fonte so₂\))?|metabisolfito|solfito di sodio",
     {"avviso", "sufficiente", "vegano", "vegetariano", "senza_glutine", "senza_lattosio"}, "nome legale dei solfiti: Solfiti certi"),
    # formati di pasta di semola o farina di grano (DPR 187/2001 artt. 6 e 9), come linguine e paccheri;
    # udon = noodles di frumento; baguette = pane di frumento. Senza glutine resta «no»
    (r"orecchiette|trofie|trofiette|fusilli( integrali)?|farfalle|ditalini|ziti|pasta ziti|cavatelli|pici|"
     r"fregola|udon|baguette",
     {"avviso", "sufficiente", "vegano", "vegetariano", "senza_lattosio"},
     "formato di pasta o pane di grano: Glutine certo, stessi bollini di «linguine» e «pane»"),
    # pesci (Scorpaena, Chelidonichthys lucerna) e salse di pesce fermentato: Pesce certo
    (r"(filetti di )?(scorfano|gallinella)( rosso| di mare)?|fish sauce|nam pla|nuoc mam",
     {"avviso", "sufficiente", "senza_glutine", "senza_lattosio"}, "pesce: Pesce certo, bollini come «orata»"),
    # latticello: prodotto del latte
    (r"buttermilk|latticello", {"avviso", "sufficiente", "senza_glutine", "vegetariano"},
     "latticello: Latte certo, bollini come «latte»"),
    # misto di mare con elenco chiuso di specie ora tutte riconosciute (ALL-6): decidono le voci
    (r"pesce misto \(merluzzo, gallinella\)", {"-2", "-14", "avviso"},
     "elenco chiuso di specie (ALL-6): merluzzo e gallinella sono pesci, niente Crostacei/Molluschi del misto"),
    # falsi positivi corretti
    # revisione interna #871 (A1): solo «paneer» da solo o con un resto RICONOSCIUTO. «palak paneer», «paneer
    # fritto», «naan al paneer», «paneer tikka con naan»… (parola ignota accanto) tengono il Glutine certo di
    # master e non hanno eccezione
    (r"paneer( e (spinaci|gamberi))?", {"-1", "senza_glutine"},
     "«paneer» è formaggio (Latte certo), non pane: niente Glutine se il resto della voce è riconosciuto"),
    (r"(olio (di semi )?di )?supporto|trasporto", {"-12"}, "«porto» dentro «supporto/trasporto»: niente Solfiti"),
    (r"rhum di martinica( da melassa \(non agricolo\))?", {"-12"},
     "«martini» dentro «Martinica»: rum, distillato; resta da verificare («rhum» non è tra i noti)"),
    (r"rum agricolo della martinica", {"-12", "avviso"},
     "«martini» dentro «Martinica»: rum, distillato senza allergeni come «rum»"),
    # verifica interna #871, terzo giro. Su master queste voci erano «da verificare» (parola non riconosciuta);
    # ora ogni parola ha un significato certo e i bollini sono quelli dell'ingrediente equivalente
    # N2bis: «butter» è il burro in inglese (come «eggs», «huevos»): Latte certo, bollini come «burro»;
    # «bread and butter» come «pane e burro» (Glutine e Latte certi)
    (r"(unsalted )?butter|bread and butter", {"avviso", "sufficiente", "vegetariano", "senza_glutine"},
     "«butter» = burro: Latte certo, bollini come «burro»"),
    # prezzo di N1: «stecca di …» è la forma della cannella (come «bastoncini»), da sola resta da verificare
    (r"stecca di cannella", {"avviso", "sufficiente", "vegano", "vegetariano", "senza_glutine", "senza_lattosio"},
     "«stecca di cannella» = cannella in stecca: bollini come «cannella»"),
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


# revisione interna #871 (A7): al posto delle due asserzioni positive tolte dalla #867 (le eccezioni «scozzese» e
# «caciocavallo» non ci sono più), controlli positivi e negativi sulle eccezioni di oggi: ognuna copre il nome
# per cui è scritta e NON copre i casi pericolosi vicini.
@pytest.mark.parametrize("nome,allentamento", [
    ("paneer", "-1"), ("paneer e spinaci", "senza_glutine"), ("olio di supporto", "-12"),
    ("rhum di martinica", "-12"), ("fusilli", "sufficiente"), ("barolo", "sufficiente"), ("latticello", "avviso"),
    ("butter", "vegetariano"), ("bread and butter", "sufficiente"), ("stecca di cannella", "vegano"),
])
def test_eccezione_copre_il_suo_nome(nome, allentamento):
    assert allentamento in _ammessi(nome), nome


@pytest.mark.parametrize("nome,allentamento", [
    ("naan al paneer", "-1"), ("paneer tikka con naan", "-1"), ("palak paneer", "-1"), ("pane e paneer", "-1"),
    ("paneer paratha", "senza_glutine"), ("porto", "-12"), ("vino di porto", "-12"), ("oporto", "-12"),
    ("martini dry", "-12"), ("fusilli di riso", "sufficiente"), ("fusilli senza glutine", "senza_glutine"),
    ("torta madeira", "-12"), ("pesce misto", "-2"),
    ("peanut butter", "sufficiente"), ("butter naan", "sufficiente"), ("stecca", "sufficiente"),
    ("stecca di cioccolato", "vegano"), ("butterscotch", "sufficiente"),
])
def test_eccezione_non_copre_i_casi_vicini(nome, allentamento):
    assert allentamento not in _ammessi(nome), nome
