# -*- coding: utf-8 -*-
# ============================================================
# haccp_libreria.py — HACCP T2: la libreria dei limiti T0 vista dai punti di controllo.
#
# Fonte unica: data/haccp/t0_libreria_limiti_v1.json, copia ESATTA (md5 controllato) di
# docs/haccp/T0-LIBRERIA-LIMITI-v1.json (tappa T0, 28/12/2026, «bozza per il revisore»). Il codice
# non scrive limiti: li legge da lì, con etichetta, vigenza e fonte.
#
# Regole (direzione HACCP v2, V1/V2; CODICE-REGOLE HACCP-3, HACCP-8):
#  - una voce è ADOTTABILE come soglia di un punto solo se ha un numero (non un testo), un operatore
#    «≤» o «≥» (bordi compresi), un'etichetta diversa da «SCELTA DELL'OSA», una vigenza dichiarata
#    e almeno una fonte con atto e punto. Altrimenti la libreria si rifiuta di caricarla
#    (LibreriaNonValida → le rotte rispondono 503): A4, nessun limite senza fonte;
#  - per ogni tipo di punto c'è un elenco CHIUSO di voci adottabili (scelto a mano qui sotto, non
#    dedotto dal nome) e di voci di riferimento (mostrate per spiegare, mai applicate in automatico).
#    Quando un tipo non ha voci adottabili (banco caldo, abbattitore, friggitrice, merci) la soglia
#    è «da stabilire dall'OSA, con convalida»: l'OSA la dichiara esplicitamente, con la motivazione;
#  - la voce adottata la sceglie un titolare o un responsabile HACCP (rotte), e il punto conserva
#    il testo della fonte com'era in quel momento (copia, non riferimento).
# ============================================================
import hashlib
import json
import os

PERCORSO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "haccp", "t0_libreria_limiti_v1.json")
MD5_ATTESO = "6f1e80a73452a1f7fa5044dc6897eb92"
VERSIONE = "T0 v1 (28/12/2026)"
DA_STABILIRE = "da stabilire dall'OSA, con convalida"

ETICHETTE_ADOTTABILI = ("LEGGE", "LINEA GUIDA UFFICIALE", "BUONA PRATICA")
VIGENZE = ("verificata", "da_confermare", "non_applicabile")

# Tipi di punto → che cosa si registra, unità, voci adottabili e di riferimento (elenco chiuso).
# frigo: CF-03/CF-04/CF-09 sono temperature massime del PRODOTTO; la nota di CF-01 dice che la
# soglia di un frigo è una voce del piano che l'OSA «può adottare» da CF-03/CF-04 (o dall'etichetta,
# CF-02, che non ha un numero e resta di riferimento). freezer: CF-05/CF-06. Le altre voci (MC-01 è
# un intervallo letterale ambiguo, AB-02 vale solo dopo la convalida AB-03, OF-01 e RM-07 sono
# scelte dell'OSA) restano di riferimento.
TIPI_PUNTO = {
    "frigo": {"registrazione": "temperatura", "unita": "°C",
              "adottabili": ("CF-03", "CF-04", "CF-09"), "riferimenti": ("CF-01", "CF-02")},
    "freezer": {"registrazione": "temperatura", "unita": "°C",
                "adottabili": ("CF-05", "CF-06"), "riferimenti": ("CF-11",)},
    "banco_caldo": {"registrazione": "temperatura", "unita": "°C",
                    "adottabili": (), "riferimenti": ("MC-01", "MC-02")},
    "abbattitore": {"registrazione": "abbattimento", "unita": "°C",
                    "adottabili": (), "riferimenti": ("AB-01", "AB-02", "AB-03")},
    "friggitrice": {"registrazione": "olio", "unita": "%",
                    "adottabili": (), "riferimenti": ("OF-01",)},
    "ricevimento_merci": {"registrazione": "merce", "unita": "°C",
                          "adottabili": (), "riferimenti": ("RM-07", "RM-01", "RM-02", "RM-03", "RM-04",
                                                            "RM-05", "RM-06")},
    "sanificazione": {"registrazione": "sanificazione", "unita": None, "adottabili": (), "riferimenti": ()},
}


class LibreriaNonValida(RuntimeError):
    """La libreria non c'è, non è quella attesa (md5) o una voce adottabile non ha numero o fonte."""


_CACHE = {}


def _numero(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def fonte_testo(voce):
    """«LEGGE · vigenza da confermare · DPR 26.3.1980 n. 327, art. 31, settimo comma; …» (≤ 600)."""
    fonti = "; ".join("%s, %s" % (f["atto"].strip(), f["punto"].strip()) for f in voce.get("fonti") or [])
    vig = {"verificata": "vigenza verificata", "da_confermare": "vigenza da confermare",
           "non_applicabile": "vigenza non applicabile"}.get(voce.get("vigenza"), "vigenza non indicata")
    testo = "%s · %s · %s" % (voce.get("etichetta"), vig, fonti or "nessuna fonte")
    return testo if len(testo) <= 600 else testo[:597] + "..."


def controlla_adottabile(voce):
    """Solleva LibreriaNonValida se la voce non può fare da soglia (A4)."""
    vid = voce.get("id")
    if not _numero(voce.get("valore")):
        raise LibreriaNonValida("%s: senza valore numerico" % vid)
    if voce.get("operatore") not in ("≤", "≥"):
        raise LibreriaNonValida("%s: operatore non ammesso" % vid)
    if voce.get("etichetta") not in ETICHETTE_ADOTTABILI:
        raise LibreriaNonValida("%s: etichetta mancante o scelta dell'OSA" % vid)
    if voce.get("vigenza") not in VIGENZE:
        raise LibreriaNonValida("%s: vigenza mancante" % vid)
    fonti = voce.get("fonti") or []
    if not fonti or not all(isinstance(f, dict) and str(f.get("atto") or "").strip()
                            and str(f.get("punto") or "").strip() for f in fonti):
        raise LibreriaNonValida("%s: senza fonte" % vid)
    if not -60 <= float(voce["valore"]) <= 300 or round(float(voce["valore"]), 1) != float(voce["valore"]):
        raise LibreriaNonValida("%s: valore fuori scala" % vid)


def carica(percorso=None):
    """{id: voce} della libreria, controllata (md5 + voci adottabili). Una volta per processo."""
    percorso = percorso or PERCORSO
    if percorso in _CACHE:
        return _CACHE[percorso]
    try:
        with open(percorso, "rb") as f:
            grezzo = f.read()
    except OSError:
        raise LibreriaNonValida("libreria assente")
    if percorso == PERCORSO and hashlib.md5(grezzo).hexdigest() != MD5_ATTESO:
        raise LibreriaNonValida("libreria diversa da quella attesa (md5)")
    try:
        voci = {v["id"]: v for v in json.loads(grezzo.decode("utf-8"))["voci"]}
    except Exception:
        raise LibreriaNonValida("libreria illeggibile")
    for tipo, conf in TIPI_PUNTO.items():
        for vid in conf["adottabili"] + conf["riferimenti"]:
            if vid not in voci:
                raise LibreriaNonValida("%s: voce assente" % vid)
        for vid in conf["adottabili"]:
            controlla_adottabile(voci[vid])
    _CACHE[percorso] = voci
    return voci


def soglia_da_voce(tipo, voce_id, percorso=None):
    """(soglia_min, soglia_max, fonte_testo) se `voce_id` è adottabile per `tipo`, altrimenti None."""
    conf = TIPI_PUNTO.get(tipo)
    if not conf or voce_id not in conf["adottabili"]:
        return None
    v = carica(percorso)[voce_id]
    valore = round(float(v["valore"]), 1)
    if v["operatore"] == "≤":
        return None, valore, fonte_testo(v)
    return valore, None, fonte_testo(v)


def _testo_valore(v):
    if _numero(v.get("valore")):
        return "%s %s %s" % (v.get("operatore") or "", v["valore"], v.get("unita") or "")
    return "%s%s" % (v.get("valore") or DA_STABILIRE, (" " + v["unita"]) if v.get("unita") else "")


def scheda(voce):
    """Ciò che la pagina mostra di una voce (testo della libreria, mai riscritto)."""
    return {"id": voce["id"], "titolo": voce.get("titolo"), "valore": _testo_valore(voce).strip(),
            "etichetta": voce.get("etichetta"), "vigenza": voce.get("vigenza"),
            "significato": voce.get("significato"), "fonte": fonte_testo(voce)}


def opzioni(percorso=None):
    """Per ogni tipo di punto: voci adottabili (con la soglia che ne viene) e voci di riferimento."""
    voci = carica(percorso)
    out = {}
    for tipo, conf in TIPI_PUNTO.items():
        adott = []
        for vid in conf["adottabili"]:
            smin, smax, _ = soglia_da_voce(tipo, vid, percorso)
            adott.append(dict(scheda(voci[vid]), soglia_min=smin, soglia_max=smax))
        out[tipo] = {"registrazione": conf["registrazione"], "unita": conf["unita"], "adottabili": adott,
                     "riferimenti": [scheda(voci[vid]) for vid in conf["riferimenti"]]}
    return {"versione": VERSIONE, "da_stabilire": DA_STABILIRE, "tipi": out}
