"""
regole_uniche.py — UNA sola fonte di verità per le regole dei calcolatori (criterio di lancio C3).

Ogni calcolatore, la chat, il planner e le pagine prendono da qui le regole e le costanti.
Nessun altro file deve rifare questi conti o copiare questi numeri: le pagine li leggono
da GET /v1/regole-calcolo (vedi descrizione_pubblica), il server li importa da qui.

Per ogni costante è scritto da dove viene:
  - FONTE: libro, documento o articolo con pagina/tabella, controllabile;
  - MODELLO: una formula pubblicata, usata dentro limiti dichiarati;
  - STIMA DI MESTIERE: nessuna fonte con pagina. Lo diciamo in pagina, e il banco resta il giudice.

Voci del registro chiuse qui: CAL02 (lievito con i prefermenti), CAL04 (una sola regola
temperatura → tempo), CAL05 (vino), CAL06 (idratazione), CAL07 (diluizione), CAL08 (caffè).
"""
import math

# ════════════════════════════════════════════════════════════════════════════════
# A. TEMPERATURA → TEMPO DI LIEVITAZIONE (CAL04)
# ════════════════════════════════════════════════════════════════════════════════
# MODELLO: Cardinal Temperature Model with Inflection (CTMI),
#   Rosso L., Lobry J.R., Flandrois J.P., «An unexpected correlation between cardinal temperatures
#   of microbial growth highlighted by a new model», J. Theor. Biol. 162 (1993) 447-463.
# PARAMETRI (FONTE): Saccharomyces cerevisiae, media di 10 ceppi,
#   Salvadó Z. e altri, «Temperature adaptation markedly determines evolution within the genus
#   Saccharomyces», Appl. Environ. Microbiol. 77(7) (2011) 2292-2302, tabella 3.
#   https://pmc.ncbi.nlm.nih.gov/articles/PMC3067424
#   Tmin 2,84 °C · Topt 32,27 °C · Tmax 45,39 °C.
# STATUTO (giro 2, revisore): è un MODELLO OPERATIVO DI RIFERIMENTO, non una validazione scientifica
#   della lievitazione. Descrive la velocità di CRESCITA del lievito misurata in laboratorio, non la
#   produzione di gas nell'impasto; lo usiamo perché ha parametri pubblicati e controllabili.
# LIMITI: il modello è tarato sulla velocità di crescita del lievito in laboratorio, non sul gas
#   nell'impasto. Lo usiamo solo tra 12 e 32 °C (per tutte e due le temperature). Fuori: nessun numero.
#   Con il lievito madre (lieviti e batteri diversi) il numero è solo indicativo.
CTMI_T_MIN = 2.84
CTMI_T_OPT = 32.27
CTMI_T_MAX = 45.39
VALIDO_DA_C = 12.0
VALIDO_A_C = 32.0
T_RIFERIMENTO_C = 24.0   # temperatura a cui si riferiscono i tempi-base (convenzione di Matter, non una fonte)

FONTE_CTMI = ("Modello operativo di riferimento: CTMI (Rosso e altri, J. Theor. Biol. 1993) con i parametri "
              "del lievito di birra di Salvadó e altri, Appl. Environ. Microbiol. 77 (2011), tabella 3. "
              "Descrive la crescita del lievito, non il gas nell'impasto")


def velocita_lievito(t_c):
    """Velocità relativa di crescita del lievito (CTMI, senza μopt: conta solo il rapporto)."""
    t = float(t_c)
    if t <= CTMI_T_MIN or t >= CTMI_T_MAX:
        return 0.0
    tmin, topt, tmax = CTMI_T_MIN, CTMI_T_OPT, CTMI_T_MAX
    num = (t - tmax) * (t - tmin) ** 2
    den = (topt - tmin) * ((topt - tmin) * (t - topt) - (topt - tmax) * (topt + tmin - 2 * t))
    return num / den


def in_intervallo(t_c):
    try:
        t = float(t_c)
    except (TypeError, ValueError):
        return False
    return math.isfinite(t) and VALIDO_DA_C <= t <= VALIDO_A_C


NOTA_FUORI_INTERVALLO = ("Fuori da 12–32 °C questa regola non regge: niente numero. "
                         "Guarda l'impasto (il raddoppio), non l'orologio.")
NOTA_ORIENTAMENTO = "È un orientamento: l'impasto resta il giudice (guarda il raddoppio)."
NOTA_DATI = "Servono ore maggiori di zero e temperature numeriche: niente numero."


def fattore_tempo(t_base_c, t_nuova_c):
    """Per quanto moltiplicare un tempo di lievitazione noto a t_base per averlo a t_nuova.
    Ritorna {"fattore": float|None, "valido": bool, "nota": str}."""
    if not (in_intervallo(t_base_c) and in_intervallo(t_nuova_c)):
        return {"fattore": None, "valido": False, "nota": NOTA_FUORI_INTERVALLO}
    f = velocita_lievito(t_base_c) / velocita_lievito(t_nuova_c)
    return {"fattore": f, "valido": True, "nota": NOTA_ORIENTAMENTO}


def tempo_lievitazione(tempo_base_h, t_base_c, t_nuova_c):
    """LA regola: stesso impasto, altra temperatura → altro tempo. Usata da calcolatore, chat,
    meteo, sbalzo e planner. Ritorna {"tempo_h": float|None (non arrotondato), "valido", "nota"}."""
    r = fattore_tempo(t_base_c, t_nuova_c)
    if not r["valido"]:
        return {"tempo_h": None, "valido": False, "nota": r["nota"]}
    try:
        tb = float(tempo_base_h)
    except (TypeError, ValueError):
        tb = float("nan")
    if not (math.isfinite(tb) and tb > 0):
        return {"tempo_h": None, "valido": False, "nota": NOTA_DATI}
    return {"tempo_h": tb * r["fattore"], "valido": True, "nota": r["nota"]}


# ── Frigo (maturazione a freddo) ──────────────────────────────────────────────
# STIMA DI MESTIERE, nessuna fonte con pagina. A 4 °C il CTMI è fuori dal suo intervallo
# (darebbe circa 800 h per 4 h a 24 °C): non lo usiamo. Contiamo un'ora di frigo come
# FRIGO_FRAZIONE ore a 24 °C, cioè "il freddo rallenta circa 10 volte". È il valore che il planner
# usava già nei fatti (circa 1/9); ora è dichiarato come stima e non più attribuito a un autore.
TEMP_FRIGO_C = 4.0
FRIGO_FRAZIONE = 0.1
NOTA_FRIGO = ("Stima di mestiere, senza fonte con pagina: un'ora di frigo a 4 °C conta come circa "
              "6 minuti a 24 °C (il freddo rallenta circa 10 volte). Verifica con il raddoppio.")


def ore_equivalenti_24(fasi):
    """Somma delle fasi in "ore a 24 °C". fasi = [(ore, temp_c | "frigo"), ...].
    Ritorna {"ore": float|None, "valido": bool, "nota": str}."""
    tot = 0.0
    note = []
    for ore, temp in fasi:
        try:
            ore = float(ore)
        except (TypeError, ValueError):
            return {"ore": None, "valido": False, "nota": NOTA_DATI}
        if not (math.isfinite(ore) and ore >= 0):
            return {"ore": None, "valido": False, "nota": NOTA_DATI}
        if temp == "frigo":
            tot += float(ore) * FRIGO_FRAZIONE
            if NOTA_FRIGO not in note:
                note.append(NOTA_FRIGO)
            continue
        if not in_intervallo(temp):
            return {"ore": None, "valido": False, "nota": NOTA_FUORI_INTERVALLO}
        tot += float(ore) * velocita_lievito(temp) / velocita_lievito(T_RIFERIMENTO_C)
    return {"ore": tot, "valido": True, "nota": " ".join(note)}


# ════════════════════════════════════════════════════════════════════════════════
# B. DOSE DI LIEVITO (CAL02, e la stessa regola di A)
# ════════════════════════════════════════════════════════════════════════════════
# STIMA DI MESTIERE, nessuna fonte con pagina: 0,3% di lievito fresco sulla farina per circa
# 8 h a 24 °C. Da qui, con la regola A, la dose per altre ore e temperature:
#   dose = 0,3% × 8 h / (ore equivalenti a 24 °C).
# (Più lievito, più veloce: dose × velocità × tempo = costante. È un'ipotesi di proporzionalità,
#  dichiarata, non una legge.) La stessa regola vale per il lievito dei prefermenti.
LIEVITO_BASE_PCT = 0.3
LIEVITO_BASE_ORE = 8.0
NOTA_LIEVITO = ("Dose di partenza: stima di mestiere (0,3% di lievito fresco per circa 8 h a 24 °C, "
                "nessuna fonte con pagina), adattata a ore e temperatura con la regola unica. Tarala al banco.")


def dose_lievito_pct(fasi):
    """Lievito fresco % sulla farina per le fasi date (vedi ore_equivalenti_24).
    Ritorna {"pct": float|None, "valido": bool, "nota": str}."""
    eq = ore_equivalenti_24(fasi)
    if not eq["valido"] or not eq["ore"]:
        return {"pct": None, "valido": False, "nota": eq["nota"] or NOTA_FUORI_INTERVALLO}
    pct = LIEVITO_BASE_PCT * LIEVITO_BASE_ORE / eq["ore"]
    return {"pct": max(0.01, round(pct, 3)), "valido": True, "nota": eq["nota"]}


# ════════════════════════════════════════════════════════════════════════════════
# C. DILUIZIONE DEI COCKTAIL PER TECNICA (CAL07)
# ════════════════════════════════════════════════════════════════════════════════
# ORIENTATIVO, senza fonte verificata (decisione del registro del 14/12: CAL04 e CAL07 restano
# orientativi, senza attribuzione ad autori, finché non c'è la verifica sui libri).
# Definizione: acqua di fusione / volume del drink prima del ghiaccio, in %.
# FONTE per il principio (non per i numeri): D. Arnold, «Cocktail Science in General: Part 2 of 2»,
#   Cooking Issues, 8/9/2010 — «non esiste una diluizione ideale unica»: dipende dalla gradazione
#   di partenza e dalla tecnica. https://cookingissues.com/2010/09/08/cocktail-science-in-generalpart-2-of-2/
# Per questo nessun calcolatore giudica più una diluizione «corretta» o «troppo alta».
DILUIZIONE_TECNICA = {"stirred": 22, "shaken": 38, "thrown": 30, "built": 15}
NOTA_DILUIZIONE = ("Diluizione per tecnica: riferimento orientativo, senza fonte verificata. "
                   "Non esiste una diluizione ideale unica: dipende dalla gradazione di partenza e dalla tecnica.")
FONTE_DILUIZIONE_PRINCIPIO = "D. Arnold, «Cocktail Science in General: Part 2 of 2», Cooking Issues, 2010"


def diluizione_tecnica(tecnica):
    """% di diluizione orientativa per tecnica ('stirred','shaken','thrown','built')."""
    return DILUIZIONE_TECNICA.get(tecnica, DILUIZIONE_TECNICA["stirred"])


# ════════════════════════════════════════════════════════════════════════════════
# D. IDRATAZIONE: UNA SOLA SCALA, UN SOLO GIUDIZIO (CAL06)
# ════════════════════════════════════════════════════════════════════════════════
# STIMA DI MESTIERE, nessuna fonte con pagina. Fasce chiuse a sinistra [da, a): nessun confronto
# con l'uguale esatto. Nessun «bersaglio»: l'idratazione giusta dipende dal prodotto e dalla farina.
FASCE_IDRATAZIONE = [
    (None, 60.0, "bassa"),
    (60.0, 70.0, "media"),
    (70.0, 80.0, "alta"),
    (80.0, None, "molto alta"),
]
NOTA_IDRATAZIONE = ("Fasce di mestiere (sotto 60% · 60–70% · 70–80% · da 80%), senza fonte con pagina. "
                    "Non c'è un valore giusto per tutti: dipende dal prodotto e dalla farina.")


def fascia_idratazione(idr_perc):
    v = float(idr_perc)
    for da, a, nome in FASCE_IDRATAZIONE:
        if (da is None or v >= da) and (a is None or v < a):
            return nome
    return FASCE_IDRATAZIONE[-1][2]


# ════════════════════════════════════════════════════════════════════════════════
# E. CAFFÈ (CAL08)
# ════════════════════════════════════════════════════════════════════════════════
# FONTE: Specialty Coffee Association, «Coffee Standards», §5.1 Golden Cup Standard, p. 13:
#   forza 11,5–13,5 g/L, cioè TDS 1,15–1,35% sul Brewing Control Chart, da una resa di estrazione
#   del 18–22%. https://sca.coffee/s/Coffee-Standards-1.pdf
# Il box TDS vale per il caffè FILTRO. Per l'espresso lo standard non dà una soglia di forza:
# non giudichiamo la forza dell'espresso, solo la resa.
# Rapporto: sempre «caffè : bevanda in tazza» nel calcolatore di estrazione (scritto in etichetta).
EY_MIN, EY_MAX = 18.0, 22.0
TDS_FILTRO_MIN, TDS_FILTRO_MAX = 1.15, 1.35
FONTE_SCA = "SCA, «Coffee Standards», §5.1 Golden Cup Standard, p. 13"


# ════════════════════════════════════════════════════════════════════════════════
# F. VINO, TEMPERATURA DI SERVIZIO (CAL05)
# ════════════════════════════════════════════════════════════════════════════════
# Temperature accettate: −5…40 °C (fuori: errore con messaggio, niente conto).
# Velocità di raffreddamento: STIMA DI MESTIERE, nessuna misura pubblicata. Il raffreddamento
# reale non è lineare (rallenta avvicinandosi alla temperatura del mezzo): i minuti sono un ordine
# di grandezza. In frigo nessun minuto: è un ordine di ore. Per scaldare nessun minuto: dipende
# dalla stanza. Il termometro resta il giudice.
TEMP_VINO_MIN_C, TEMP_VINO_MAX_C = -5.0, 40.0
VELOCITA_RAFFREDDAMENTO = {"secchiello": 1.0, "abbattitore": 2.0, "frigo": None}   # °C/min, stima
NOTA_VINO = ("Minuti: stima di mestiere, senza misure pubblicate (il raffreddamento rallenta verso la fine). "
             "Controlla col termometro.")


# ════════════════════════════════════════════════════════════════════════════════
# Descrizione per le pagine (servita da GET /v1/regole-calcolo): numeri presi dalle costanti
# qui sopra, mai riscritti a mano nell'HTML.
# ════════════════════════════════════════════════════════════════════════════════
def num_it(x):
    """12.0 -> '12', 2.84 -> '2,84' (virgola italiana)."""
    s = (f"{x:.2f}").rstrip("0").rstrip(".")
    return s.replace(".", ",")


def descrizione_pubblica():
    """Le regole in chiaro, it/en/es, per il piè di pagina dei calcolatori."""
    da, a = num_it(VALIDO_DA_C), num_it(VALIDO_A_C)
    d1, d2, d3, d4 = (num_it(DILUIZIONE_TECNICA[k]) for k in ("stirred", "shaken", "thrown", "built"))
    return {
        "lievitazione": {
            "it": f"Lievitazione e temperatura: modello operativo di riferimento, CTMI (Rosso 1993) con i parametri del lievito di birra di Salvadó e altri (Appl. Environ. Microbiol. 2011, tab. 3). Descrive la velocità di crescita del lievito, non il gas nell'impasto: è un orientamento, non una misura della tua lievitazione. Vale tra {da} e {a} °C; fuori, nessun numero. È la stessa regola in tutta l'app.",
            "en": f"Rising and temperature: an operational reference model, CTMI (Rosso 1993) with the baker's yeast parameters from Salvadó et al. (Appl. Environ. Microbiol. 2011, table 3). It describes yeast growth rate, not gas in the dough: a guide, not a measurement of your rise. Valid from {da} to {a} °C; outside it, no number. It's the same rule across the app.",
            "es": f"Fermentación y temperatura: modelo operativo de referencia, CTMI (Rosso 1993) con los parámetros de la levadura de Salvadó y otros (Appl. Environ. Microbiol. 2011, tabla 3). Describe la velocidad de crecimiento de la levadura, no el gas en la masa: es una orientación, no una medida de tu fermentación. Vale entre {da} y {a} °C; fuera, ningún número. Es la misma regla en toda la app.",
        },
        "lievito": {
            "it": f"Dose di lievito: stima di mestiere ({num_it(LIEVITO_BASE_PCT)}% per circa {num_it(LIEVITO_BASE_ORE)} h a {num_it(T_RIFERIMENTO_C)} °C), senza fonte con pagina, adattata con la stessa regola.",
            "en": f"Yeast amount: a craft estimate ({num_it(LIEVITO_BASE_PCT).replace(',', '.')}% for about {num_it(LIEVITO_BASE_ORE)} h at {num_it(T_RIFERIMENTO_C)} °C), with no page-cited source, adjusted with the same rule.",
            "es": f"Dosis de levadura: estimación de oficio ({num_it(LIEVITO_BASE_PCT)}% para unas {num_it(LIEVITO_BASE_ORE)} h a {num_it(T_RIFERIMENTO_C)} °C), sin fuente con página, ajustada con la misma regla.",
        },
        "idratazione": {
            "it": "Idratazione: il conto è acqua/farina. Le fasce (bassa, media, alta, molto alta) sono di mestiere, senza fonte con pagina.",
            "en": "Hydration: the maths is water/flour. The bands (low, medium, high, very high) are craft bands, with no page-cited source.",
            "es": "Hidratación: la cuenta es agua/harina. Las franjas (baja, media, alta, muy alta) son de oficio, sin fuente con página.",
        },
        "caffe": {
            "it": f"Estrazione del caffè: resa {num_it(EY_MIN)}–{num_it(EY_MAX)}% e, per il filtro, TDS {num_it(TDS_FILTRO_MIN)}–{num_it(TDS_FILTRO_MAX)}% ({FONTE_SCA}). Per l'espresso lo standard non dà una soglia di forza.",
            "en": f"Coffee extraction: yield {num_it(EY_MIN)}–{num_it(EY_MAX)}% and, for filter, TDS {num_it(TDS_FILTRO_MIN).replace(',', '.')}–{num_it(TDS_FILTRO_MAX).replace(',', '.')}% (SCA, Coffee Standards, §5.1 Golden Cup Standard, p. 13). For espresso the standard gives no strength threshold.",
            "es": f"Extracción del café: rendimiento {num_it(EY_MIN)}–{num_it(EY_MAX)}% y, para filtro, TDS {num_it(TDS_FILTRO_MIN)}–{num_it(TDS_FILTRO_MAX)}% (SCA, Coffee Standards, §5.1 Golden Cup Standard, p. 13). Para el espresso el estándar no da un umbral de intensidad.",
        },
        "diluizione": {
            "it": f"Diluizione dei cocktail: mescolato {d1}%, shakerato {d2}%, lanciato {d3}%, costruito {d4}%. Riferimenti orientativi, senza fonte verificata: non esiste una diluizione ideale unica.",
            "en": f"Cocktail dilution: stirred {d1}%, shaken {d2}%, thrown {d3}%, built {d4}%. Rough references with no verified source: there is no single ideal dilution.",
            "es": f"Dilución de cócteles: removido {d1}%, batido {d2}%, lanzado {d3}%, construido {d4}%. Referencias orientativas sin fuente verificada: no existe una dilución ideal única.",
        },
        "vino": {
            "it": "Vino: i minuti sono una stima di mestiere, senza misure pubblicate; in frigo è un ordine di ore. Controlla col termometro.",
            "en": "Wine: the minutes are a craft estimate, with no published measurements; in the fridge it takes hours. Check with a thermometer.",
            "es": "Vino: los minutos son una estimación de oficio, sin mediciones publicadas; en la nevera es cuestión de horas. Compruébalo con el termómetro.",
        },
        "costanti": {
            "lievitazione_valida_da_c": VALIDO_DA_C, "lievitazione_valida_a_c": VALIDO_A_C,
            "ctmi": {"t_min": CTMI_T_MIN, "t_opt": CTMI_T_OPT, "t_max": CTMI_T_MAX},
            "t_riferimento_c": T_RIFERIMENTO_C, "frigo_frazione": FRIGO_FRAZIONE,
            "lievito_base_pct": LIEVITO_BASE_PCT, "lievito_base_ore": LIEVITO_BASE_ORE,
            "diluizione_tecnica": dict(DILUIZIONE_TECNICA),
            "ey": [EY_MIN, EY_MAX], "tds_filtro": [TDS_FILTRO_MIN, TDS_FILTRO_MAX],
        },
    }
