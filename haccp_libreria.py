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
#  - CONDIZIONI DI VALIDITÀ (revisione interna #876, P1): ogni voce adottabile porta con sé, presi
#    TESTUALMENTE dalla T0, che cosa si misura (prodotto/cuore/aria/bagno), su quale alimento vale e
#    chi è obbligato (produttore, dettaglio, somministrazione). Una voce si applica in automatico
#    («LEGGE · vigenza …» sul punto) SOLO se il suo ambito comprende l'attività del locale; altrimenti
#    è un «riferimento non applicabile al tuo tipo di attività»: l'OSA può adottarla solo come scelta
#    propria, con la motivazione (origine «riferimento_osa»). Il caricamento confronta ogni campo con
#    il file T0 e si rifiuta se non coincide (e un test fa lo stesso).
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
# scelte dell'OSA) restano di riferimento. «adottabili» = voci con numero e fonte che POSSONO fare da
# soglia; se si applicano al locale da sole lo decide l'ambito (CONTESTO, sotto), non questo elenco:
# CF-06 e CF-09 sono obblighi del produttore/fornitore e nel locale restano riferimenti.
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

# ── che cosa si misura ──────────────────────────────────────────────────────────────────
# Codici (colonna «misura» di punto e registrazione) e la domanda che la schermata fa.
MISURE = ("prodotto", "cuore", "aria", "bagno")
# misure ammesse per una scelta dell'OSA, per tipo di punto (la libreria porta la sua dalla T0)
MISURE_PER_TIPO = {"frigo": ("prodotto", "aria"), "freezer": ("prodotto", "aria"),
                   "ricevimento_merci": ("prodotto", "aria"), "banco_caldo": ("prodotto", "cuore"),
                   "abbattitore": ("cuore", "prodotto"), "friggitrice": ("bagno",), "sanificazione": ()}
TESTO_MISURA = {"prodotto": "temperatura del prodotto, con la sonda nel prodotto (non il display dell'apparecchio)",
                "cuore": "temperatura al cuore del prodotto, con la sonda",
                "aria": "temperatura dell'aria dell'apparecchio (termometro o display)",
                "bagno": "composti polari del bagno d'olio"}

# ── chi è obbligato e dove si applica ───────────────────────────────────────────────────
ATTIVITA = ("produttore", "dettaglio", "somministrazione")
# tipo di attività del locale (dichiarato alla creazione, T1, non modificabile) → attività ai fini
# dell'ambito. «altro»: nessuna attività dichiarata → nessuna voce si applica da sola (scelta dell'OSA).
ATTIVITA_LOCALE = {"bar": ("somministrazione",), "ristorante": ("somministrazione",),
                   "pizzeria": ("somministrazione",), "panificio_pasticceria": ("dettaglio",),
                   "gelateria": ("dettaglio",), "gastronomia": ("dettaglio",), "altro": ()}
ATTIVITA_IT = {"produttore": "produttore o fornitore", "dettaglio": "commercio al dettaglio",
               "somministrazione": "somministrazione"}

# Condizioni di validità delle voci adottabili. Ogni testo «_t0» è COPIATO dalla T0 (campo indicato):
# carica() e tests/test_haccp_t2_correzioni.py li confrontano con il file. «obbligati» è la lettura
# del testo citato in «obbligato_t0», scritta a mano e dichiarata:
#  - CF-03: «per tutta la conservazione (vendita e somministrazione)» → dettaglio e somministrazione;
#  - CF-04: la T0 NON dice chi è obbligato → nessuna attività: si adotta solo come scelta dell'OSA
#    (domanda aperta per l'autore della T0; non si estende per analogia da CF-03);
#  - CF-05: «sempre» → ogni fase, anche nel locale;
#  - CF-06: Reg. 853 «non si applica al commercio al dettaglio» (che nel diritto UE comprende la
#    somministrazione): «obbligo certo per il fornitore; nel locale vale come riferimento del piano»;
#  - CF-09: «Obbligo del produttore … Nel locale si rispetta l'etichetta (CF-02)».
CONTESTO = {
    "CF-03": {"misura": "prodotto",
              "misura_t0": "prodotto (la norma dice «conservati a temperatura non superiore a»)",
              "alimento_t0": "alimenti deperibili con copertura o farciti con panna e crema a base di uova e "
                             "latte (crema pasticcera), yogurt, bibite a base di latte non sterilizzato, "
                             "gastronomia con gelatina",
              "obbligati": ("dettaglio", "somministrazione"),
              "obbligato_campo": "tempo", "obbligato_t0": "per tutta la conservazione (vendita e somministrazione)"},
    "CF-04": {"misura": "prodotto", "misura_t0": "prodotto",
              "alimento_t0": "alimenti deperibili cotti da consumarsi freddi; paste alimentari fresche con ripieno",
              "obbligati": (), "obbligato_campo": None, "obbligato_t0": None},
    "CF-05": {"misura": "prodotto", "misura_t0": "prodotto, in tutti i punti",
              "alimento_t0": "alimenti surgelati (D.Lgs 110/1992 art. 2); i gelati non sono «surgelati» (art. 1 c. 2)",
              "obbligati": ("produttore", "dettaglio", "somministrazione"),
              "obbligato_campo": "tempo", "obbligato_t0": "sempre"},
    "CF-06": {"misura": "prodotto", "misura_t0": "prodotto, in ogni parte della massa",
              "alimento_t0": "prodotti della pesca congelati",
              "obbligati": ("produttore",),
              "obbligato_campo": "note",
              "obbligato_t0": "obbligo certo per il fornitore; nel locale vale come riferimento del piano"},
    "CF-09": {"misura": "prodotto", "misura_t0": "prodotto",
              "alimento_t0": "ovoprodotti non stabilizzati per la conservazione a temperatura ambiente",
              "obbligati": ("produttore",),
              "obbligato_campo": "significato",
              "obbligato_t0": "Obbligo del produttore: raffreddare a ≤ 4 °C e indicare in etichetta la temperatura "
                              "di conservazione. Nel locale si rispetta l'etichetta (CF-02)."},
}


class LibreriaNonValida(RuntimeError):
    """La libreria non c'è, non è quella attesa (md5) o una voce adottabile non ha numero o fonte."""


_CACHE = {}


def _numero(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def attivita_del_locale(tipo_attivita):
    """Attività del locale ai fini dell'ambito (tupla, vuota se non dichiarata)."""
    return ATTIVITA_LOCALE.get(tipo_attivita, ())


def applicabile(voce_id, tipo_attivita):
    """True se la voce si applica DA SOLA al locale: il suo ambito comprende TUTTE le attività del
    locale (e il locale ne ha dichiarata almeno una). Voce senza contesto → False."""
    att = attivita_del_locale(tipo_attivita)
    ctx = CONTESTO.get(voce_id)
    return bool(att) and ctx is not None and set(att) <= set(ctx["obbligati"])


def _vigenza(voce):
    return {"verificata": "vigenza verificata", "da_confermare": "vigenza da confermare",
            "non_applicabile": "vigenza non applicabile"}.get(voce.get("vigenza"), "vigenza non indicata")


def _obbligati_testo(ctx):
    if not ctx or not ctx["obbligati"]:
        return "non indicato nella libreria"
    return ", ".join(ATTIVITA_IT[a] for a in ctx["obbligati"])


def fonte_testo(voce, tipo_attivita=None):
    """Etichetta, vigenza e fonte, MAI senza l'ambito (≤ 600).
    Si applica al locale: «LEGGE · vigenza … · si applica a: somministrazione · DPR …»;
    non si applica: «riferimento non applicabile al tuo tipo di attività (LEGGE per: produttore o
    fornitore) · vigenza … · Reg. …» — mai «LEGGE · vigenza verificata» da solo (P1 #876)."""
    fonti = "; ".join("%s, %s" % (f["atto"].strip(), f["punto"].strip()) for f in voce.get("fonti") or [])
    ctx = CONTESTO.get(voce.get("id"))
    if applicabile(voce.get("id"), tipo_attivita):
        att = ", ".join(ATTIVITA_IT[a] for a in attivita_del_locale(tipo_attivita))
        testo = "%s · %s · si applica a: %s · %s" % (voce.get("etichetta"), _vigenza(voce), att,
                                                    fonti or "nessuna fonte")
    else:
        testo = "riferimento non applicabile al tuo tipo di attività (%s per: %s) · %s · %s" % (
            voce.get("etichetta"), _obbligati_testo(ctx), _vigenza(voce), fonti or "nessuna fonte")
    return testo if len(testo) <= 600 else testo[:597] + "..."


def contesto_testo(voce, tipo_attivita=None):
    """Condizioni di validità, con le parole della T0 (≤ 1200): che cosa si misura, su quale alimento,
    chi è obbligato, e se vale per il tipo di attività del locale."""
    ctx = CONTESTO.get(voce.get("id"))
    if ctx is None:
        return None
    att = attivita_del_locale(tipo_attivita)
    pezzi = ["Si misura: %s (T0: «%s»)" % (TESTO_MISURA[ctx["misura"]], ctx["misura_t0"]),
             "Vale per: %s" % ctx["alimento_t0"]]
    if ctx["obbligato_t0"]:
        pezzi.append("Obbligato: %s (T0, %s: «%s»)" % (_obbligati_testo(ctx), ctx["obbligato_campo"],
                                                       ctx["obbligato_t0"]))
    else:
        pezzi.append("Obbligato: non indicato nella libreria T0")
    pezzi.append("Tuo tipo di attività: %s — %s" % (
        ", ".join(ATTIVITA_IT[a] for a in att) if att else "non dichiarato",
        "si applica" if applicabile(voce.get("id"), tipo_attivita)
        else "non si applica da sola: solo come scelta dell'OSA, con la motivazione"))
    testo = ". ".join(pezzi) + "."
    return testo if len(testo) <= 1200 else testo[:1197] + "..."


def controlla_contesto(voce):
    """Solleva LibreriaNonValida se le condizioni di validità in codice non sono quelle della T0."""
    vid = voce.get("id")
    ctx = CONTESTO.get(vid)
    if ctx is None:
        raise LibreriaNonValida("%s: senza condizioni di validità (misura, alimento, obbligato)" % vid)
    sa = voce.get("si_applica_a") or {}
    if ctx["misura_t0"] != sa.get("temperatura_misurata_su") or ctx["alimento_t0"] != sa.get("prodotto"):
        raise LibreriaNonValida("%s: misura o alimento diversi dalla T0" % vid)
    if ctx["misura"] not in MISURE or not ctx["misura_t0"].startswith(ctx["misura"]):
        raise LibreriaNonValida("%s: misura non coerente con la T0" % vid)
    if not set(ctx["obbligati"]) <= set(ATTIVITA):
        raise LibreriaNonValida("%s: attività sconosciuta" % vid)
    if (ctx["obbligato_t0"] is None) != (not ctx["obbligati"]) or (
            ctx["obbligato_t0"] is not None and ctx["obbligato_t0"] not in str(voce.get(ctx["obbligato_campo"]) or "")):
        raise LibreriaNonValida("%s: obbligato non trovato nel testo della T0" % vid)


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
            controlla_contesto(voci[vid])
    _CACHE[percorso] = voci
    return voci


def soglia_da_voce(tipo, voce_id, percorso=None, tipo_attivita=None):
    """Soglia che viene da `voce_id` per un punto di tipo `tipo` in un locale di `tipo_attivita`:
    {"min", "max", "fonte", "contesto", "misura", "applicabile"}; None se la voce non è adottabile
    per quel tipo. «applicabile» False = riferimento: le rotte lo accettano solo come scelta dell'OSA."""
    conf = TIPI_PUNTO.get(tipo)
    if not conf or voce_id not in conf["adottabili"]:
        return None
    v = carica(percorso)[voce_id]
    valore = round(float(v["valore"]), 1)
    smin, smax = (None, valore) if v["operatore"] == "≤" else (valore, None)
    return {"min": smin, "max": smax, "fonte": fonte_testo(v, tipo_attivita),
            "contesto": contesto_testo(v, tipo_attivita), "misura": CONTESTO[voce_id]["misura"],
            "applicabile": applicabile(voce_id, tipo_attivita)}


def _testo_valore(v):
    if _numero(v.get("valore")):
        return "%s %s %s" % (v.get("operatore") or "", v["valore"], v.get("unita") or "")
    return "%s%s" % (v.get("valore") or DA_STABILIRE, (" " + v["unita"]) if v.get("unita") else "")


def scheda(voce, tipo_attivita=None):
    """Ciò che la pagina mostra di una voce (testo della libreria, mai riscritto), con le sue
    condizioni di validità: che cosa si misura, su quale alimento, chi è obbligato, se vale qui."""
    sa = voce.get("si_applica_a") or {}
    ctx = CONTESTO.get(voce["id"])
    return {"id": voce["id"], "titolo": voce.get("titolo"), "valore": _testo_valore(voce).strip(),
            "etichetta": voce.get("etichetta"), "vigenza": voce.get("vigenza"),
            "significato": voce.get("significato"), "fonte": fonte_testo(voce, tipo_attivita),
            "misura": ctx["misura"] if ctx else None, "misura_t0": sa.get("temperatura_misurata_su"),
            "alimento": sa.get("prodotto"),
            "obbligati": list(ctx["obbligati"]) if ctx else None,
            "obbligato_t0": ctx["obbligato_t0"] if ctx else None,
            "applicabile": applicabile(voce["id"], tipo_attivita),
            "contesto": contesto_testo(voce, tipo_attivita)}


def opzioni(percorso=None, tipo_attivita=None):
    """Per ogni tipo di punto: voci adottabili (con la soglia che ne viene e se si applicano al
    locale da sole) e voci di riferimento."""
    voci = carica(percorso)
    out = {}
    for tipo, conf in TIPI_PUNTO.items():
        adott = []
        for vid in conf["adottabili"]:
            s = soglia_da_voce(tipo, vid, percorso, tipo_attivita)
            adott.append(dict(scheda(voci[vid], tipo_attivita), soglia_min=s["min"], soglia_max=s["max"]))
        out[tipo] = {"registrazione": conf["registrazione"], "unita": conf["unita"], "adottabili": adott,
                     "misure": list(MISURE_PER_TIPO[tipo]),
                     "riferimenti": [scheda(voci[vid], tipo_attivita) for vid in conf["riferimenti"]]}
    return {"versione": VERSIONE, "da_stabilire": DA_STABILIRE, "tipo_attivita": tipo_attivita,
            "attivita": list(attivita_del_locale(tipo_attivita)), "testo_misura": TESTO_MISURA, "tipi": out}
