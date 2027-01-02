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
#  - UNA SOLA USCITA (P1 del secondo giro): ogni voce si stampa solo con riferimento(), sotto.
#  - CONDIZIONI DI VALIDITÀ (revisione interna #876, P1): ogni voce adottabile porta con sé, presi
#    TESTUALMENTE dalla T0, che cosa si misura (prodotto/cuore/aria/bagno), su quale alimento vale e
#    chi è obbligato (produttore, dettaglio, somministrazione). Una voce si applica in automatico
#    (origine «libreria» sul punto) SOLO se il suo ambito comprende l'attività del locale; altrimenti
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
    # T3a (progetto T3 v2.1, §1.3): temperatura al CUORE di una cottura, con il tempo minimo facoltativo.
    # La T0 non ha numeri adottabili per la cottura (CO-01, RG-01 sono «scelta dell'OSA»): solo scelta
    # dell'OSA o «da stabilire». Attivo solo con le colonne della T3a nel DB (routes/registri_haccp.py).
    "cottura": {"registrazione": "cottura", "unita": "°C", "adottabili": (), "riferimenti": ("CO-01", "RG-01")},
}
# tipi che esistono solo con la migrazione T3a (sql/haccp_t3a_estende_t2.sql)
TIPI_T3A = ("cottura",)

# ── che cosa si misura ──────────────────────────────────────────────────────────────────
# Codici (colonna «misura» di punto e registrazione) e la domanda che la schermata fa.
MISURE = ("prodotto", "cuore", "aria", "bagno")
# misure ammesse per una scelta dell'OSA, per tipo di punto (la libreria porta la sua dalla T0)
MISURE_PER_TIPO = {"frigo": ("prodotto", "aria"), "freezer": ("prodotto", "aria"),
                   "ricevimento_merci": ("prodotto", "aria"), "banco_caldo": ("prodotto", "cuore"),
                   "abbattitore": ("cuore", "prodotto"), "friggitrice": ("bagno",), "sanificazione": (),
                   "cottura": ("cuore",)}
# testi di «che cosa si misura»: _MISURA_L e testo_misura(), più sotto (tradotti)

# ── chi è obbligato e dove si applica ───────────────────────────────────────────────────
ATTIVITA = ("produttore", "dettaglio", "somministrazione")
# tipo di attività del locale (dichiarato alla creazione, T1, non modificabile) → attività ai fini
# dell'ambito. «altro»: nessuna attività dichiarata → nessuna voce si applica da sola (scelta dell'OSA).
ATTIVITA_LOCALE = {"bar": ("somministrazione",), "ristorante": ("somministrazione",),
                   "pizzeria": ("somministrazione",), "panificio_pasticceria": ("dettaglio",),
                   "gelateria": ("dettaglio",), "gastronomia": ("dettaglio",), "altro": ()}
# nomi delle attività: _ATTIVITA_L, più sotto (tradotti)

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


# ── UNA sola uscita per un riferimento della libreria (revisione interna #876, P1 del secondo giro) ──
# Scheda del punto, scheda di configurazione, JSON delle rotte, PDF e CSV stampano una voce della T0
# SOLO con riferimento() qui sotto: valore, natura (mai «LEGGE» da sola: se la T0 dice «Matter non la
# chiama obbligo di legge» la voce non esce come obbligo), vigenza esatta della T0, alimento, che cosa
# si misura, chi è obbligato, se vale per il tipo di attività del locale, fonte. Un test
# (tests/test_haccp_t2_riferimenti.py) scorre template e codice e fallisce se un codice CF-/RM-/MC-…
# o l'etichetta «LEGGE» compaiono fuori da qui. Le parole della T0 restano in italiano tra «»; le
# spiegazioni sono tradotte (EN, ES).
LINGUE = ("it", "en", "es")
FRASE_NON_OBBLIGO = "Matter non la chiama obbligo di legge"

_NATURA = {
    "obbligo_di_legge": {"it": "obbligo di legge", "en": "legal requirement", "es": "obligación legal"},
    "legge_non_obbligo": {"it": "norma citata come legge, che Matter non chiama obbligo di legge",
                          "en": "provision cited as law, which Matter does not call a legal requirement",
                          "es": "norma citada como ley, que Matter no llama obligación legal"},
    "norma_di_legge": {"it": "norma di legge", "en": "legal provision", "es": "disposición legal"},
    "linea_guida_ufficiale": {"it": "linea guida ufficiale (non è una legge)", "en": "official guideline (not a law)",
                              "es": "guía oficial (no es una ley)"},
    "buona_pratica": {"it": "buona pratica (non è una legge)", "en": "good practice (not a law)",
                      "es": "buena práctica (no es una ley)"},
    "scelta_osa": {"it": "scelta dell'OSA, da convalidare (nessun valore dalla libreria)",
                   "en": "operator's choice, to be validated (no value from the library)",
                   "es": "elección del operador, por validar (ningún valor de la biblioteca)"},
}
_VIGENZA = {
    "verificata": {"it": "vigenza verificata", "en": "in force: verified", "es": "vigencia verificada"},
    "da_confermare": {"it": "vigenza da confermare", "en": "in force: to be confirmed",
                      "es": "vigencia por confirmar"},
    "non_applicabile": {"it": "vigenza non applicabile", "en": "in force: not applicable",
                        "es": "vigencia no aplicable"},
}
_ETICHETTE = {"valore": {"it": "valore", "en": "value", "es": "valor"},
              "alimento": {"it": "vale per", "en": "applies to", "es": "se aplica a"},
              "misura": {"it": "si misura", "en": "measured on", "es": "se mide"},
              "obbligato": {"it": "obbligato", "en": "who is bound", "es": "obligado"},
              "fonte": {"it": "fonte", "en": "source", "es": "fuente"},
              "senza_numero": {"it": "nessun valore numerico nella norma", "en": "no numeric value in the provision",
                               "es": "ningún valor numérico en la norma"},
              "nessuna_fonte": {"it": "nessuna fonte", "en": "no source", "es": "ninguna fuente"},
              "non_indicato": {"it": "non indicato nella libreria T0", "en": "not stated in the T0 library",
                               "es": "no indicado en la biblioteca T0"},
              "osa_fissa": {"it": "nessuno: il valore lo fissa l'OSA nel piano, con convalida",
                            "en": "nobody: the operator sets the value in the plan, with validation",
                            "es": "nadie: el operador fija el valor en el plan, con validación"},
              "non_dichiarato": {"it": "non dichiarato", "en": "not declared", "es": "no declarado"},
              "si_applica": {"it": "si applica da sola al tuo tipo di attività (%s)",
                             "en": "applies on its own to your type of business (%s)",
                             "es": "se aplica sola a tu tipo de actividad (%s)"},
              "non_si_applica": {"it": "non si applica da sola al tuo tipo di attività (%s): solo come scelta "
                                       "dell'OSA, con la motivazione",
                                 "en": "does not apply on its own to your type of business (%s): only as the "
                                       "operator's choice, with the reason",
                                 "es": "no se aplica sola a tu tipo de actividad (%s): solo como elección del "
                                       "operador, con el motivo"},
              "riferimento": {"it": "riferimento: mai applicato da solo come soglia",
                              "en": "reference: never applied on its own as a threshold",
                              "es": "referencia: nunca se aplica sola como umbral"}}
_ATTIVITA_L = {"produttore": {"it": "produttore o fornitore", "en": "producer or supplier", "es": "productor o proveedor"},
               "dettaglio": {"it": "commercio al dettaglio", "en": "retail", "es": "comercio minorista"},
               "somministrazione": {"it": "somministrazione", "en": "food service", "es": "restauración"}}
_MISURA_L = {"prodotto": {"it": "temperatura del prodotto, con la sonda nel prodotto (non il display dell'apparecchio)",
                          "en": "product temperature, with the probe in the product (not the appliance display)",
                          "es": "temperatura del producto, con la sonda en el producto (no la pantalla del aparato)"},
             "cuore": {"it": "temperatura al cuore del prodotto, con la sonda",
                       "en": "core temperature of the product, with the probe",
                       "es": "temperatura en el centro del producto, con la sonda"},
             "aria": {"it": "temperatura dell'aria dell'apparecchio (termometro o display)",
                      "en": "air temperature of the appliance (thermometer or display)",
                      "es": "temperatura del aire del aparato (termómetro o pantalla)"},
             "bagno": {"it": "composti polari del bagno d'olio", "en": "polar compounds of the oil bath",
                       "es": "compuestos polares del baño de aceite"}}
# chi è obbligato per le voci di RIFERIMENTO (non adottabili), dove la T0 lo dice: (campo, citazione
# testuale controllata al caricamento, sintesi tradotta). Dove la T0 non lo dice: «non indicato».
_RIF_TRASPORTO = "L'Allegato C riguarda il TRASPORTO: al ricevimento è il criterio con cui l'OSA accetta o respinge (RM-07)."
_SINTESI = {"trasporto": {"it": "chi trasporta la merce; per il locale è il criterio per accettare o respingere al "
                                "ricevimento",
                          "en": "whoever transports the goods; for the business it is the criterion to accept or "
                                "reject on receipt",
                          "es": "quien transporta la mercancía; para el local es el criterio para aceptar o rechazar "
                                "en la recepción"},
            "mense": {"it": "ristorazione scolastica in Campania, non i pubblici esercizi",
                      "en": "school catering in Campania, not public food businesses",
                      "es": "comedores escolares en Campania, no los establecimientos públicos"}}
OBBLIGATO_RIF = {
    "RM-01": ("note", _RIF_TRASPORTO, "trasporto"), "RM-02": ("note", _RIF_TRASPORTO, "trasporto"),
    "RM-03": ("note", _RIF_TRASPORTO, "trasporto"), "RM-04": ("note", _RIF_TRASPORTO, "trasporto"),
    "RM-05": ("note", _RIF_TRASPORTO, "trasporto"), "RM-06": ("note", _RIF_TRASPORTO, "trasporto"),
    "MC-02": ("differenze_regionali", "Ambito: ristorazione scolastica in Campania.", "mense"),
    "AB-02": ("differenze_regionali", "Atto della Campania valido per la ristorazione scolastica: non è una regola "
                                      "per i pubblici esercizi.", "mense"),
}


def _l(d, lang):
    return d.get(lang) or d["it"]


def _lingua(lang):
    return lang if lang in LINGUE else "it"


def natura(voce):
    """Come la voce si presenta (mai l'etichetta «LEGGE» da sola). Una LEGGE di cui la T0 dice «Matter
    non la chiama obbligo di legge» (o con natura_limite «scelta_operativa» nel contratto) non è un
    obbligo; «obbligo di legge» solo con natura_limite «obbligo_legge»."""
    et = voce.get("etichetta")
    nat = (voce.get("mappatura_contratto_cifra") or {}).get("natura_limite")
    if et == "LEGGE":
        if FRASE_NON_OBBLIGO in str(voce.get("note") or "") or nat == "scelta_operativa":
            return "legge_non_obbligo"
        return "obbligo_di_legge" if nat == "obbligo_legge" else "norma_di_legge"
    return {"LINEA GUIDA UFFICIALE": "linea_guida_ufficiale", "BUONA PRATICA": "buona_pratica",
            "SCELTA DELL'OSA": "scelta_osa"}.get(et, "scelta_osa")


def _valore_t0(v, lang):
    if _numero(v.get("valore")):
        return "%s %s %s" % (v.get("operatore") or "", ("%g" % v["valore"]), v.get("unita") or "")
    if v.get("valore") is None:
        return _l(_ETICHETTE["senza_numero"], lang)
    return "«%s»%s" % (v["valore"], (" " + v["unita"]) if v.get("unita") else "")


def _obbligato(voce, lang):
    vid = voce.get("id")
    ctx = CONTESTO.get(vid)
    if ctx is not None:
        if not ctx["obbligati"]:
            return _l(_ETICHETTE["non_indicato"], lang)
        chi = ", ".join(_l(_ATTIVITA_L[a], lang) for a in ctx["obbligati"])
        return "%s (T0, %s: «%s»)" % (chi, ctx["obbligato_campo"], ctx["obbligato_t0"])
    if vid in OBBLIGATO_RIF:
        campo, citazione, sintesi = OBBLIGATO_RIF[vid]
        return "%s (T0, %s: «%s»)" % (_l(_SINTESI[sintesi], lang), campo, citazione)
    if voce.get("etichetta") == "SCELTA DELL'OSA":
        return _l(_ETICHETTE["osa_fissa"], lang)
    return _l(_ETICHETTE["non_indicato"], lang)


def _ambito(voce, tipo_attivita, lang):
    vid = voce.get("id")
    if vid not in CONTESTO:
        return _l(_ETICHETTE["riferimento"], lang), None
    att = attivita_del_locale(tipo_attivita)
    att_t = ", ".join(_l(_ATTIVITA_L[a], lang) for a in att) if att else _l(_ETICHETTE["non_dichiarato"], lang)
    ok = applicabile(vid, tipo_attivita)
    return _l(_ETICHETTE["si_applica" if ok else "non_si_applica"], lang) % att_t, ok


def riferimento(voce, tipo_attivita=None, lang="it", percorso=None):
    """L'UNICA uscita di una voce della libreria (pagina, JSON, PDF, CSV). `voce`: id o voce.
    {"id", "natura", "vigenza", "applicabile", "fonte", "contesto", "testo"}: «fonte» = natura · vigenza ·
    fonte, «contesto» = valore · alimento · misura · obbligato · ambito (le due parti che il punto
    conserva nel DB, in italiano), «testo» = id, titolo e tutte le parti. Le parole della T0 restano
    in italiano tra «»; il resto è nella lingua chiesta."""
    lang = _lingua(lang)
    if isinstance(voce, str):
        voci = carica(percorso)
        if voce not in voci:       # solo con SQL diretto (il DB non conosce la libreria): niente condizioni inventate
            t = {"it": "«%s»: voce assente dalla libreria %s, nessuna condizione disponibile",
                 "en": "«%s»: entry missing from the library %s, no conditions available",
                 "es": "«%s»: entrada ausente de la biblioteca %s, ninguna condición disponible"}[lang] % (voce, VERSIONE)
            return {"id": voce, "natura": None, "vigenza": None, "applicabile": False, "lingua": lang,
                    "fonte": t, "contesto": t, "testo": t}
        voce = voci[voce]
    E = _ETICHETTE
    nat = natura(voce)
    fonti = "; ".join("«%s, %s»" % (f["atto"].strip(), f["punto"].strip()) for f in voce.get("fonti") or [])
    ctx = CONTESTO.get(voce.get("id"))
    sa = voce.get("si_applica_a") or {}
    misura = "«%s»" % (sa.get("temperatura_misurata_su") or "—")
    if ctx is not None:
        misura += " — " + _l(_MISURA_L[ctx["misura"]], lang)
    ambito, ok = _ambito(voce, tipo_attivita, lang)
    fonte = " · ".join([_l(_NATURA[nat], lang), _l(_VIGENZA.get(voce.get("vigenza"), {"it": "vigenza non indicata",
                                                                                       "en": "in force: not stated",
                                                                                       "es": "vigencia no indicada"}),
                                                    lang),
                        "%s: %s" % (_l(E["fonte"], lang), fonti or _l(E["nessuna_fonte"], lang))])
    contesto = " · ".join(["%s: %s" % (_l(E["valore"], lang), _valore_t0(voce, lang).strip()),
                           "%s: «%s»" % (_l(E["alimento"], lang), sa.get("prodotto") or "—"),
                           "%s: %s" % (_l(E["misura"], lang), misura),
                           "%s: %s" % (_l(E["obbligato"], lang), _obbligato(voce, lang)),
                           ambito])
    testo = "%s «%s»: %s · %s" % (voce.get("id"), voce.get("titolo"), contesto, fonte)
    return {"id": voce.get("id"), "natura": nat, "vigenza": voce.get("vigenza"), "applicabile": ok,
            "lingua": lang, "fonte": fonte, "contesto": contesto, "testo": testo}


def fonte_testo(voce, tipo_attivita=None):
    """Parte «fonte» (natura · vigenza · fonte) in italiano, come il punto la conserva nel DB."""
    return riferimento(voce, tipo_attivita, "it")["fonte"]


def contesto_testo(voce, tipo_attivita=None):
    """Parte «contesto» (valore, alimento, misura, obbligato, ambito) in italiano, come nel DB."""
    return riferimento(voce, tipo_attivita, "it")["contesto"]


def testo_misura(misura, lang="it"):
    """Spiegazione di che cosa si misura (codice del punto), nella lingua chiesta."""
    return _l(_MISURA_L[misura], _lingua(lang)) if misura in _MISURA_L else None


def controlla_riferimento(voce):
    """Solleva LibreriaNonValida se una voce mostrata non ha ciò che riferimento() deve stampare, o se
    la sua natura contraddice la T0 (P1 #876, secondo giro)."""
    vid = voce.get("id")
    if voce.get("vigenza") not in VIGENZE:
        raise LibreriaNonValida("%s: vigenza mancante" % vid)
    sa = voce.get("si_applica_a") or {}
    if not str(sa.get("prodotto") or "").strip() or not str(sa.get("temperatura_misurata_su") or "").strip():
        raise LibreriaNonValida("%s: alimento o misura mancanti" % vid)
    if FRASE_NON_OBBLIGO in str(voce.get("note") or "") and \
            (voce.get("mappatura_contratto_cifra") or {}).get("natura_limite") == "obbligo_legge":
        raise LibreriaNonValida("%s: «obbligo_legge» per una voce che Matter non chiama obbligo di legge" % vid)
    if voce.get("etichetta") != "SCELTA DELL'OSA" and not voce.get("fonti"):
        raise LibreriaNonValida("%s: senza fonte" % vid)
    if vid in OBBLIGATO_RIF:
        campo, citazione, _s = OBBLIGATO_RIF[vid]
        if citazione not in str(voce.get(campo) or ""):
            raise LibreriaNonValida("%s: obbligato non trovato nel testo della T0" % vid)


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
        for vid in conf["adottabili"] + conf["riferimenti"]:
            controlla_riferimento(voci[vid])
    _CACHE[percorso] = voci
    return voci


def soglia_da_voce(tipo, voce_id, percorso=None, tipo_attivita=None):
    """Soglia che viene da `voce_id` per un punto di tipo `tipo` in un locale di `tipo_attivita`:
    {"min", "max", "fonte", "contesto", "misura", "applicabile"} («fonte» e «contesto» = le due parti
    italiane di riferimento(), che il punto conserva nel DB); None se la voce non è adottabile per quel
    tipo. «applicabile» False = riferimento: le rotte lo accettano solo come scelta dell'OSA."""
    conf = TIPI_PUNTO.get(tipo)
    if not conf or voce_id not in conf["adottabili"]:
        return None
    v = carica(percorso)[voce_id]
    valore = round(float(v["valore"]), 1)
    smin, smax = (None, valore) if v["operatore"] == "≤" else (valore, None)
    rif = riferimento(v, tipo_attivita, "it")
    return {"min": smin, "max": smax, "fonte": rif["fonte"], "contesto": rif["contesto"],
            "misura": CONTESTO[voce_id]["misura"], "applicabile": applicabile(voce_id, tipo_attivita)}


def scheda(voce, tipo_attivita=None, lang="it"):
    """Ciò che le rotte danno di una voce: id, codici (misura, attività obbligate, se vale qui) e il
    riferimento() completo. Nessun campo della T0 sciolto (etichetta, valore, titolo, fonte) fuori dal
    riferimento: chi lo mostra stampa riferimento["testo"]."""
    ctx = CONTESTO.get(voce["id"])
    return {"id": voce["id"], "misura": ctx["misura"] if ctx else None,
            "obbligati": list(ctx["obbligati"]) if ctx else None,
            "applicabile": applicabile(voce["id"], tipo_attivita) if ctx else None,
            "riferimento": riferimento(voce, tipo_attivita, lang)}


def opzioni(percorso=None, tipo_attivita=None, lang="it"):
    """Per ogni tipo di punto: voci adottabili (con la soglia che ne viene e se si applicano al
    locale da sole) e voci di riferimento, ognuna con il suo riferimento() nella lingua chiesta."""
    voci = carica(percorso)
    out = {}
    for tipo, conf in TIPI_PUNTO.items():
        adott = []
        for vid in conf["adottabili"]:
            s = soglia_da_voce(tipo, vid, percorso, tipo_attivita)
            adott.append(dict(scheda(voci[vid], tipo_attivita, lang), soglia_min=s["min"], soglia_max=s["max"]))
        out[tipo] = {"registrazione": conf["registrazione"], "unita": conf["unita"], "adottabili": adott,
                     "misure": list(MISURE_PER_TIPO[tipo]),
                     "riferimenti": [scheda(voci[vid], tipo_attivita, lang) for vid in conf["riferimenti"]]}
    return {"versione": VERSIONE, "da_stabilire": DA_STABILIRE, "tipo_attivita": tipo_attivita,
            "attivita": list(attivita_del_locale(tipo_attivita)),
            "testo_misura": {m: testo_misura(m, lang) for m in MISURE}, "tipi": out}
