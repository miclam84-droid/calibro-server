"""GUARDIA PERMANENTE del perimetro Cifra (D0 v2 §5, CA1). Resta nella suite per sempre.

Scorre app.url_map dell'applicazione VERA e INTERCETTA ogni rotta che comincia con
  /v1/cifra/, /v1/sicurezza oppure /v1/ricetta/ (QUALUNQUE converter: <int:…>, <slug>, <path:…>…)
poi stabilisce, con gli ambiti, se è autorizzata (revisore 25/12 sera: prima del perimetro
facevano parte solo le /v1/ricetta/<int:…>, e una rotta nuova /v1/ricetta/<slug>/… sfuggiva):
1. ogni rotta intercettata sta in AMBITI (versione corrente), oppure è una delle rotte della PWA
   DICHIARATE fuori dal perimetro Cifra (elenco congelato al 25/12, solo sotto /v1/ricetta/);
   ogni endpoint di AMBITI esiste: una rotta nuova non può nascere fuori dagli ambiti;
2. ogni rotta intercettata e non dichiarata ha il decoratore unico richiede_collegamento, con un
   ambito che nella versione corrente apre proprio quell'endpoint.

Unità di controllo: la COPPIA (endpoint, regola), mai l'endpoint da solo (revisore 25/12 notte).
Flask ammette più regole URL sullo stesso endpoint (in master ce ne sono già, es. pwa.scopri):
un dizionario endpoint→regola ne teneva una sola e le altre sparivano dal controllo. Ogni
eccezione (DICHIARATE_FUORI_PERIMETRO, IN_ATTESA_DI_M3, REGOLE_NEGLI_AMBITI) vale solo per la
coppia esatta: una seconda regola sullo stesso endpoint non eredita nulla e va dichiarata a sé.

Forma scelta per non rompere master oggi (M1: il decoratore esiste ma le rotte arrivano in M3):
  - IN_ATTESA_DI_M3 elenca le 6 rotte di oggi, le sole che possono ancora stare senza decoratore;
  - l'elenco può solo scendere: una rotta che non è tra le 6 del 25/12 deve avere il decoratore
    dalla nascita; una rotta dell'elenco che riceve il decoratore va tolta (controllo stretto);
  - M3 introduce PONTE_DATA_MASSIMA (D0 v2 §3): da quel momento l'elenco DEVE essere vuoto,
    quindi la guardia fallisce se in M3 anche una sola rotta resta senza decoratore.
"""
import pathlib
import re

import collegamento as C
from app import app as APP

RADICE = pathlib.Path(__file__).resolve().parent.parent

# Le 6 rotte del perimetro al 25/12 (D0 v2 §2.4), come coppie (endpoint, regola esatta).
# Elenco congelato: non si allarga mai.
PERIMETRO_AL_25_12 = frozenset({
    ("cifra.sicurezza_stateless", "/v1/sicurezza"),
    ("cifra.sicurezza_batch", "/v1/sicurezza/batch"),
    ("misc.cifra_ingrediente", "/v1/cifra/ingrediente/<nodo_id>"),
    ("cifra.ricette_per_cifra", "/v1/cifra/ricette"),
    ("cifra.ricetta_per_cifra", "/v1/ricetta/<int:exp_id>"),
    ("cifra.ricetta_sicurezza", "/v1/ricetta/<int:exp_id>/sicurezza"),
})
# Senza decoratore fino a M3. M3 (PONTE_DATA_MASSIMA in ponte_cifra.py) lo ha svuotato: tutte
# le 6 rotte hanno il decoratore, e test_da_m3_nessuna_rotta_senza_decoratore lo pretende.
IN_ATTESA_DI_M3 = frozenset()
# Coppie autorizzate dagli ambiti: l'endpoint sta in AMBITI e questa è la sua regola. Una regola
# nuova su un endpoint già in un ambito va aggiunta qui (riga visibile nel diff al revisore).
REGOLE_NEGLI_AMBITI = frozenset(PERIMETRO_AL_25_12)

# Rotte di master al 25/12 sotto /v1/ricetta/ (id testuale) che NON sono del perimetro Cifra:
# servono la PWA di Matter (sessione dell'utente, non il token di Cifra) e D0 v2 §2.4 non le
# mette in nessun ambito. Metterle in IN_ATTESA_DI_M3 vorrebbe dire dare loro in M3 il decoratore
# a solo token, che romperebbe la PWA. Elenco congelato: endpoint → (regola esatta, perché).
# L'eccezione vale SOLO per la coppia (endpoint, regola esatta): un'altra regola dello stesso
# endpoint non è coperta (e non può esserlo: una dichiarazione per endpoint, lato sicuro).
# Può solo scendere; ogni NUOVA rotta sotto /v1/ricetta/ deve stare in un ambito e avere il
# decoratore, oppure comparire qui con il suo perché (riga visibile nel diff al revisore).
# Sotto /v1/cifra/ e /v1/sicurezza nessuna eccezione è ammessa.
DICHIARATE_FUORI_PERIMETRO = {
    "api.ricetta_sicurezza": ("/v1/ricetta/<ricetta_id>/sicurezza",
                              "vecchia rotta per nome (riscritta dalla #794): risponde sempre "
                              "«non valutabile», non legge il database né dati dell'utente"),
    "allergeni.allergeni_ricetta": ("/v1/ricetta/<rid>/allergeni", "PWA: allergeni della ricetta"),
    "ricettario.ricetta_completa": ("/v1/ricetta/<rid>/completa", "PWA: scheda completa (matter-ricette.js)"),
    "api.ricetta_food_cost": ("/v1/ricetta/<rid>/food-cost", "PWA: food cost (index2.html)"),
    "immagini_ricette.immagine_ricetta": ("/v1/ricetta/<rid>/immagine", "PWA: immagine (matter.js)"),
    "api.ricetta_twist": ("/v1/ricetta/<rid>/twist", "PWA: variante della ricetta (POST)"),
}

# Intercetta TUTTO ciò che comincia con /v1/cifra, /v1/sicurezza, /v1/ricetta (qualunque converter).
_RE_PERIMETRO = re.compile(r"^/v1/(cifra|sicurezza|ricetta)(/|$)")


def _coppie(app):
    """TUTTE le coppie (endpoint, regola) dell'app: più regole sullo stesso endpoint restano tutte."""
    return {(r.endpoint, r.rule) for r in app.url_map.iter_rules()}


def _perimetro(app=APP):
    """Insieme delle coppie (endpoint, regola) intercettate."""
    return {(ep, regola) for ep, regola in _coppie(app) if _RE_PERIMETRO.match(regola)}


def _coppie_dichiarate(dichiarate=DICHIARATE_FUORI_PERIMETRO):
    """Le coppie esatte dichiarate fuori perimetro, solo sotto /v1/ricetta/."""
    return {(ep, regola) for ep, (regola, _) in dichiarate.items() if regola.startswith("/v1/ricetta/")}


def _non_coperte(app=APP, autorizzate=REGOLE_NEGLI_AMBITI, dichiarate=DICHIARATE_FUORI_PERIMETRO):
    """Coppie intercettate né autorizzate dagli ambiti né dichiarate (confronto sulla coppia esatta)."""
    return sorted(_perimetro(app) - set(autorizzate) - _coppie_dichiarate(dichiarate))


def _dichiarate_assenti(app=APP, dichiarate=DICHIARATE_FUORI_PERIMETRO):
    """Coppie dichiarate che nell'app non esistono più così (endpoint E regola)."""
    vere = _coppie(app)
    return sorted((ep, regola) for ep, (regola, _) in dichiarate.items() if (ep, regola) not in vere)


def _ambiti_correnti():
    return C.AMBITI[C.VERSIONE_AMBITI_CORRENTE]


def _m3_presente():
    """True se nel codice (fuori dai test) è definita PONTE_DATA_MASSIMA, la costante di M3."""
    for p in list(RADICE.glob("*.py")) + list((RADICE / "routes").glob("*.py")):
        if re.search(r"^PONTE_DATA_MASSIMA\s*[:=]", p.read_text(errors="ignore"), re.M):
            return True
    return False


def _violazioni(app=APP, in_attesa=IN_ATTESA_DI_M3, dichiarate=DICHIARATE_FUORI_PERIMETRO):
    """(senza decoratore, ambito sbagliato, decorate ma ancora in attesa), coppia per coppia.
    Una rotta è dichiarata, o in attesa, solo se la coppia (endpoint, regola) coincide."""
    ambiti = _ambiti_correnti()
    esenti = _coppie_dichiarate(dichiarate)
    senza, sbagliati, da_togliere = [], [], []
    for ep, regola in sorted(_perimetro(app)):
        if (ep, regola) in esenti:
            continue
        marca = getattr(app.view_functions[ep], "_richiede_collegamento", None)
        decorata = isinstance(marca, tuple) and len(marca) == 2 and marca[0] is C.MARCA
        if decorata:
            if ep not in ambiti.get(marca[1], ()):
                sbagliati.append((regola, marca[1]))
            if (ep, regola) in in_attesa:
                da_togliere.append(regola)
        elif (ep, regola) not in in_attesa:
            senza.append(regola)
    return senza, sbagliati, da_togliere


def test_il_perimetro_coincide_con_ambiti():
    perimetro = _perimetro() - _coppie_dichiarate()
    in_ambiti = {ep for eps in _ambiti_correnti().values() for ep in eps}
    assert perimetro, "nessuna rotta del perimetro trovata: il filtro è sbagliato"
    assert perimetro - REGOLE_NEGLI_AMBITI == set(), \
        "rotte del perimetro fuori da AMBITI: %s" % sorted(perimetro - REGOLE_NEGLI_AMBITI)
    assert REGOLE_NEGLI_AMBITI - perimetro == set(), \
        "coppie autorizzate che non esistono: %s" % sorted(REGOLE_NEGLI_AMBITI - perimetro)
    endpoint_autorizzati = {ep for ep, _ in REGOLE_NEGLI_AMBITI}
    assert endpoint_autorizzati - in_ambiti == set(), \
        "coppie autorizzate il cui endpoint non è in AMBITI: %s" % sorted(endpoint_autorizzati - in_ambiti)
    assert in_ambiti - endpoint_autorizzati == set(), \
        "endpoint in AMBITI che non esistono: %s" % sorted(in_ambiti - endpoint_autorizzati)


def test_tutte_le_rotte_v1_ricetta_sono_intercettate():
    """Ogni rotta vera che comincia con /v1/ricetta/, qualunque converter, è intercettata ed è o una
    coppia autorizzata dagli ambiti o una coppia dichiarata. Oggi: 2 a id intero + 6 a id testuale."""
    sotto = {(ep, r) for ep, r in _coppie(APP) if r.startswith("/v1/ricetta/")}
    assert sotto <= _perimetro()
    non_coperte = [c for c in _non_coperte() if c in sotto]
    assert non_coperte == [], "rotte /v1/ricetta/ né in un ambito né dichiarate: %s" % non_coperte
    assert any("<int:" not in r for _, r in sotto)              # ci sono anche quelle a id testuale


def test_le_dichiarate_esistono_e_non_sono_negli_ambiti():
    in_ambiti = {ep for v in C.AMBITI.values() for eps in v.values() for ep in eps}
    in_attesa = {ep for ep, _ in IN_ATTESA_DI_M3}
    assert _dichiarate_assenti() == [], "dichiarate ma non più presenti così: toglierle (%s)" % _dichiarate_assenti()
    for ep, (regola, perche) in DICHIARATE_FUORI_PERIMETRO.items():
        assert regola.startswith("/v1/ricetta/"), "eccezioni ammesse solo sotto /v1/ricetta/: %s" % ep
        assert ep not in in_ambiti and ep not in in_attesa, ep
        assert perche.strip(), ep


def test_ogni_endpoint_in_un_solo_ambito_e_nessun_riservato():
    for versione, tabella in C.AMBITI.items():
        assert not (set(tabella) & C.AMBITI_RISERVATI), versione
        visti = [ep for eps in tabella.values() for ep in eps]
        assert len(visti) == len(set(visti)), versione


def test_l_elenco_in_attesa_puo_solo_scendere():
    assert IN_ATTESA_DI_M3 <= PERIMETRO_AL_25_12
    assert IN_ATTESA_DI_M3 <= _perimetro(), "rotte in attesa che non esistono più: toglierle dall'elenco"


def test_ogni_rotta_del_perimetro_ha_il_decoratore_unico():
    senza, sbagliati, da_togliere = _violazioni()
    assert senza == [], "rotte del perimetro senza richiede_collegamento: %s" % senza
    assert sbagliati == [], "ambito del decoratore che non apre la rotta: %s" % sbagliati
    assert da_togliere == [], "rotte già decorate: toglierle da IN_ATTESA_DI_M3: %s" % da_togliere


def test_da_m3_nessuna_rotta_senza_decoratore():
    if _m3_presente():
        assert IN_ATTESA_DI_M3 == frozenset(), "M3 presente (PONTE_DATA_MASSIMA): IN_ATTESA_DI_M3 deve essere vuoto"


def test_la_guardia_se_ne_accorge():
    """Controllo della guardia stessa, su un'applicazione di prova (non tocca quella vera)."""
    import flask
    prova = flask.Flask("guardia_prova")
    prova.add_url_rule("/v1/cifra/nuova", "nuova", lambda: "x")                            # senza decoratore
    prova.add_url_rule("/v1/sicurezza/altra", "altra",
                       C.richiede_collegamento("ricette:leggi")(lambda: "x"))               # ambito che non la apre
    prova.add_url_rule("/v1/ricetta/<int:n>/extra", "extra", lambda n: "x")
    prova.add_url_rule("/v1/ricetta/<slug>/altro", "altro", lambda slug: "x")              # slug: intercettata
    prova.add_url_rule("/v1/ricetta/<path:p>", "percorso", lambda p: "x")                  # path: intercettata
    prova.add_url_rule("/v1/ricetta/<uuid:u>/dati", "dati",
                       C.richiede_collegamento("sicurezza:leggi")(lambda u: "x"))           # decorata, ambito che non la apre
    copia = C.richiede_collegamento("sicurezza:leggi")(lambda: "x")
    copia._richiede_collegamento = (object(), "sicurezza:leggi")                            # marca contraffatta
    prova.add_url_rule("/v1/sicurezza/copia", "copia", copia)
    # endpoint con lo stesso nome di una dichiarata ma regola diversa: la dichiarazione non la copre
    prova.add_url_rule("/v1/ricetta/<rid>/food-cost-nuovo", "api.ricetta_food_cost", lambda rid: "x")
    prova.add_url_rule("/v1/ricettario/x", "ricettario", lambda: "x")                      # non è /v1/ricetta/
    intercettati = {ep for ep, _ in _perimetro(prova)}
    assert {"altro", "percorso", "dati", "api.ricetta_food_cost"} <= intercettati
    assert "ricettario" not in intercettati
    senza, sbagliati, _ = _violazioni(prova, in_attesa=frozenset())
    assert sorted(senza) == ["/v1/cifra/nuova", "/v1/ricetta/<int:n>/extra", "/v1/ricetta/<path:p>",
                             "/v1/ricetta/<rid>/food-cost-nuovo", "/v1/ricetta/<slug>/altro",
                             "/v1/sicurezza/copia"]
    assert sorted(sbagliati) == [("/v1/ricetta/<uuid:u>/dati", "sicurezza:leggi"),
                                 ("/v1/sicurezza/altra", "ricette:leggi")]


def test_stesso_endpoint_su_due_regole_l_eccezione_vale_solo_per_la_coppia():
    """Revisore 25/12 notte: lo STESSO endpoint registrato su due regole /v1/ricetta/, una
    dichiarata fuori perimetro e una no. La seconda va rilevata, la prima resta esclusa.
    Provato nei due ordini di registrazione: un dizionario endpoint→regola ne perdeva una."""
    import flask
    vecchia, nuova = "/v1/ricetta/<rid>/vecchia", "/v1/ricetta/<rid>/nuova"
    dichiarate = {"prova.doppia": (vecchia, "PWA: rotta di prova dichiarata")}
    for ordine in ((nuova, vecchia), (vecchia, nuova)):
        prova = flask.Flask("guardia_doppia")
        vista = lambda rid: "x"                                     # stessa vista: Flask lo ammette
        for regola in ordine:
            prova.add_url_rule(regola, "prova.doppia", vista)
        senza, sbagliati, _ = _violazioni(prova, in_attesa=frozenset(), dichiarate=dichiarate)
        assert senza == [nuova], "ordine %s: la regola non dichiarata va rilevata, trovato %s" % (ordine, senza)
        assert sbagliati == []
        assert {("prova.doppia", vecchia), ("prova.doppia", nuova)} <= set(_perimetro(prova))
        # copertura (test_tutte_le_rotte_v1_ricetta_sono_intercettate): solo la non dichiarata manca
        assert _non_coperte(prova, autorizzate=frozenset(), dichiarate=dichiarate) == [("prova.doppia", nuova)]
        # esistenza delle dichiarate (test_le_dichiarate_esistono_…): la coppia esiste, in entrambi gli ordini
        assert _dichiarate_assenti(prova, dichiarate) == []
        # IN_ATTESA_DI_M3 e ambiti valgono solo per la coppia esatta, come le dichiarate
        senza, _, _ = _violazioni(prova, in_attesa=frozenset({("prova.doppia", vecchia)}), dichiarate={})
        assert senza == [nuova], "ordine %s: in attesa vale solo per la sua regola, trovato %s" % (ordine, senza)
        assert _non_coperte(prova, autorizzate=frozenset({("prova.doppia", vecchia)}),
                            dichiarate={}) == [("prova.doppia", nuova)]
    # una dichiarazione la cui regola non esiste più è rilevata anche se l'endpoint esiste con altre regole
    assert _dichiarate_assenti(prova, {"prova.doppia": ("/v1/ricetta/<rid>/sparita", "x")}) == [
        ("prova.doppia", "/v1/ricetta/<rid>/sparita")]
