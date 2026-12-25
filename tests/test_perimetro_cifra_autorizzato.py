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

# Le 6 rotte del perimetro al 25/12 (D0 v2 §2.4). Elenco congelato: non si allarga mai.
PERIMETRO_AL_25_12 = frozenset({
    "cifra.sicurezza_stateless", "cifra.sicurezza_batch", "misc.cifra_ingrediente",
    "cifra.ricette_per_cifra", "cifra.ricetta_per_cifra", "cifra.ricetta_sicurezza",
})
# Senza decoratore fino a M3. M3 lo svuota (e la guardia lo pretende, vedi sotto).
IN_ATTESA_DI_M3 = frozenset(PERIMETRO_AL_25_12)

# Rotte di master al 25/12 sotto /v1/ricetta/ (id testuale) che NON sono del perimetro Cifra:
# servono la PWA di Matter (sessione dell'utente, non il token di Cifra) e D0 v2 §2.4 non le
# mette in nessun ambito. Metterle in IN_ATTESA_DI_M3 vorrebbe dire dare loro in M3 il decoratore
# a solo token, che romperebbe la PWA. Elenco congelato: endpoint → (regola esatta, perché).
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


def _perimetro(app=APP):
    return {r.endpoint: r.rule for r in app.url_map.iter_rules() if _RE_PERIMETRO.match(r.rule)}


def _ambiti_correnti():
    return C.AMBITI[C.VERSIONE_AMBITI_CORRENTE]


def _m3_presente():
    """True se nel codice (fuori dai test) è definita PONTE_DATA_MASSIMA, la costante di M3."""
    for p in list(RADICE.glob("*.py")) + list((RADICE / "routes").glob("*.py")):
        if re.search(r"^PONTE_DATA_MASSIMA\s*[:=]", p.read_text(errors="ignore"), re.M):
            return True
    return False


def _violazioni(app=APP, in_attesa=IN_ATTESA_DI_M3, dichiarate=DICHIARATE_FUORI_PERIMETRO):
    """(senza decoratore, ambito sbagliato, decorate ma ancora in attesa). Una rotta dichiarata
    conta solo se endpoint E regola coincidono con la dichiarazione e sta sotto /v1/ricetta/."""
    ambiti = _ambiti_correnti()
    senza, sbagliati, da_togliere = [], [], []
    for ep, regola in sorted(_perimetro(app).items()):
        if ep in dichiarate and dichiarate[ep][0] == regola and regola.startswith("/v1/ricetta/"):
            continue
        marca = getattr(app.view_functions[ep], "_richiede_collegamento", None)
        decorata = isinstance(marca, tuple) and len(marca) == 2 and marca[0] is C.MARCA
        if decorata:
            if ep not in ambiti.get(marca[1], ()):
                sbagliati.append((regola, marca[1]))
            if ep in in_attesa:
                da_togliere.append(regola)
        elif ep not in in_attesa:
            senza.append(regola)
    return senza, sbagliati, da_togliere


def test_il_perimetro_coincide_con_ambiti():
    intercettate = _perimetro()
    perimetro = set(intercettate) - set(DICHIARATE_FUORI_PERIMETRO)
    in_ambiti = {ep for eps in _ambiti_correnti().values() for ep in eps}
    assert perimetro, "nessuna rotta del perimetro trovata: il filtro è sbagliato"
    assert perimetro - in_ambiti == set(), "rotte del perimetro fuori da AMBITI: %s" % sorted(perimetro - in_ambiti)
    assert in_ambiti - perimetro == set(), "endpoint in AMBITI che non esistono: %s" % sorted(in_ambiti - perimetro)


def test_tutte_le_rotte_v1_ricetta_sono_intercettate():
    """Ogni rotta vera che comincia con /v1/ricetta/, qualunque converter, è intercettata ed è o in
    un ambito o dichiarata (con la sua regola esatta). Oggi: 2 a id intero + 6 a id testuale."""
    sotto = {r.endpoint: r.rule for r in APP.url_map.iter_rules() if r.rule.startswith("/v1/ricetta/")}
    assert set(sotto) <= set(_perimetro())
    in_ambiti = {ep for eps in _ambiti_correnti().values() for ep in eps}
    non_coperte = {ep: r for ep, r in sotto.items()
                   if ep not in in_ambiti and DICHIARATE_FUORI_PERIMETRO.get(ep, ("",))[0] != r}
    assert non_coperte == {}, "rotte /v1/ricetta/ né in un ambito né dichiarate: %s" % non_coperte
    assert any("<int:" not in r for r in sotto.values())        # ci sono anche quelle a id testuale


def test_le_dichiarate_esistono_e_non_sono_negli_ambiti():
    vere = {r.endpoint: r.rule for r in APP.url_map.iter_rules()}
    in_ambiti = {ep for v in C.AMBITI.values() for eps in v.values() for ep in eps}
    for ep, (regola, perche) in DICHIARATE_FUORI_PERIMETRO.items():
        assert regola.startswith("/v1/ricetta/"), "eccezioni ammesse solo sotto /v1/ricetta/: %s" % ep
        assert vere.get(ep) == regola, "dichiarata ma non più presente così: toglierla (%s)" % ep
        assert ep not in in_ambiti and ep not in IN_ATTESA_DI_M3, ep
        assert perche.strip(), ep


def test_ogni_endpoint_in_un_solo_ambito_e_nessun_riservato():
    for versione, tabella in C.AMBITI.items():
        assert not (set(tabella) & C.AMBITI_RISERVATI), versione
        visti = [ep for eps in tabella.values() for ep in eps]
        assert len(visti) == len(set(visti)), versione


def test_l_elenco_in_attesa_puo_solo_scendere():
    assert IN_ATTESA_DI_M3 <= PERIMETRO_AL_25_12
    assert IN_ATTESA_DI_M3 <= set(_perimetro()), "rotte in attesa che non esistono più: toglierle dall'elenco"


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
    assert {"altro", "percorso", "dati", "api.ricetta_food_cost"} <= set(_perimetro(prova))
    assert "ricettario" not in _perimetro(prova)
    senza, sbagliati, _ = _violazioni(prova, in_attesa=frozenset())
    assert sorted(senza) == ["/v1/cifra/nuova", "/v1/ricetta/<int:n>/extra", "/v1/ricetta/<path:p>",
                             "/v1/ricetta/<rid>/food-cost-nuovo", "/v1/ricetta/<slug>/altro",
                             "/v1/sicurezza/copia"]
    assert sorted(sbagliati) == [("/v1/ricetta/<uuid:u>/dati", "sicurezza:leggi"),
                                 ("/v1/sicurezza/altra", "ricette:leggi")]
