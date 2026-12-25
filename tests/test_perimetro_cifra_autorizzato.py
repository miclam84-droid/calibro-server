"""GUARDIA PERMANENTE del perimetro Cifra (D0 v2 §5, CA1). Resta nella suite per sempre.

Scorre app.url_map dell'applicazione VERA e controlla ogni rotta del perimetro:
  /v1/cifra/*, /v1/sicurezza*, /v1/ricetta/<int:…>*
1. ogni rotta del perimetro sta in AMBITI (versione corrente), e ogni endpoint di AMBITI esiste:
   una rotta nuova non può nascere fuori dagli ambiti;
2. ogni rotta del perimetro ha il decoratore unico richiede_collegamento, con un ambito che
   nella versione corrente apre proprio quell'endpoint.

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

_RE_PERIMETRO = re.compile(r"^/v1/(cifra/|sicurezza(/|$)|ricetta/<int:[^>]+>)")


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


def _violazioni(app=APP, in_attesa=IN_ATTESA_DI_M3):
    """(senza decoratore, ambito sbagliato, decorate ma ancora in attesa)."""
    ambiti = _ambiti_correnti()
    senza, sbagliati, da_togliere = [], [], []
    for ep, regola in sorted(_perimetro(app).items()):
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
    perimetro = set(_perimetro())
    in_ambiti = {ep for eps in _ambiti_correnti().values() for ep in eps}
    assert perimetro, "nessuna rotta del perimetro trovata: il filtro è sbagliato"
    assert perimetro - in_ambiti == set(), "rotte del perimetro fuori da AMBITI: %s" % sorted(perimetro - in_ambiti)
    assert in_ambiti - perimetro == set(), "endpoint in AMBITI che non esistono: %s" % sorted(in_ambiti - perimetro)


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
    prova.add_url_rule("/v1/ricetta/<slug>/altro", "fuori", lambda slug: "x")               # slug: fuori perimetro
    copia = C.richiede_collegamento("sicurezza:leggi")(lambda: "x")
    copia._richiede_collegamento = (object(), "sicurezza:leggi")                            # marca contraffatta
    prova.add_url_rule("/v1/sicurezza/copia", "copia", copia)
    senza, sbagliati, _ = _violazioni(prova, in_attesa=frozenset())
    assert sorted(senza) == ["/v1/cifra/nuova", "/v1/ricetta/<int:n>/extra", "/v1/sicurezza/copia"]
    assert sbagliati == [("/v1/sicurezza/altra", "ricette:leggi")]
    assert "fuori" not in _perimetro(prova)
