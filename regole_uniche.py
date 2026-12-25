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
temperatura → tempo), CAL05 (vino), CAL06 (idratazione), CAL07 (diluizione), CAL08 (caffè);
poi (PR calcolatori-cal09-18): CAL09 (valori impossibili e insoliti), CAL10 (limiti dichiarati, mai
correzioni silenziose), CAL11 (sour), CAL12 (napoletana), CAL13 (sciroppi), CAL14 (glucosio),
CAL15 (food cost), CAL16 (teglie), CAL17 (lievito dello scalatore), Brix → grado potenziale (OIV).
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
# G. VALORI IMPOSSIBILI E INSOLITI (CAL09)
# ════════════════════════════════════════════════════════════════════════════════
# Due classi, mai mescolate:
#  - IMPOSSIBILE (per definizione, nessuna fonte necessaria): una percentuale di composizione
#    (gradazione, Brix, acidità, TDS, calo) sta tra 0 e 100; pesi, volumi e misure sono positivi;
#    un calo del 100% non lascia niente. → nessun conto, messaggio.
#  - INSOLITO (STIMA DI MESTIERE, nessuna fonte con pagina): il conto si fa, con un avviso
#    «ricontrolla», e la soglia è dichiarata come stima. Non blocca mai.
# Campi «positivi» (> 0) e «non negativi» (≥ 0) per calcolatore.
POSITIVI = {
    "idratazione_pane": ["farina_g"],
    "estrazione_caffe": ["dose_g", "bevanda_g"],
    "pareggia_acidita": ["vol_ml"],
    "conversione_teglie": ["base1_cm", "alt1_cm", "base2_cm", "alt2_cm", "diametro1_cm", "diametro2_cm"],
    "resa_calo_peso": ["peso_crudo_g", "prezzo_vendita", "porzioni"],
    "scalatore_impasto": ["peso_totale_g"],
    "food_cost_piatto": ["prezzo_vendita", "porzioni"],
    "bilanciamento_sour": [],
}
NON_NEGATIVI = {
    "idratazione_pane": ["acqua_g"],
    "estrazione_caffe": [],
    "bilanciamento_sour": ["spirit_vol", "agrume_vol", "sciroppo_vol", "dil_perc"],
    "resa_calo_peso": ["costo_kg"],
    "diluizione": ["dil_perc"],
}
# Percentuali di composizione: per definizione tra 0 e 100.
PERCENTUALI = {
    "estrazione_caffe": ["tds_perc"],
    "bilanciamento_sour": ["spirit_abv", "agrume_acid_perc", "sciroppo_brix"],
    "pareggia_acidita": ["acido_cur_perc", "acido_tgt_perc"],
    "brix_to_abv": ["brix"],
    "resa_calo_peso": ["calo_perc"],
    "food_cost_piatto": ["iva_perc"],
}
# INSOLITO: (campo, sotto, sopra) — STIMA DI MESTIERE, senza fonte con pagina.
INSOLITI = {
    "idratazione_pane": [("idratazione_perc", 40.0, 110.0)],
    "estrazione_caffe": [("ey_perc", None, 30.0)],
    "bilanciamento_sour": [("agrume_acid_perc", None, 10.0)],
    "pareggia_acidita": [("acido_tgt_perc", None, 10.0)],
    "resa_calo_peso": [("calo_perc", None, 90.0)],
}
TESTI_CONTROLLI = {
    "non_numero": {"it": "«{campo}» non è un numero.", "en": "«{campo}» is not a number.",
                   "es": "«{campo}» no es un número."},
    "non_finito": {"it": "«{campo}» deve essere un numero finito (niente NaN o infinito).",
                   "en": "«{campo}» must be a finite number (no NaN or infinity).",
                   "es": "«{campo}» debe ser un número finito (nada de NaN ni infinito)."},
    "positivo": {"it": "«{campo}» deve essere maggiore di zero.", "en": "«{campo}» must be greater than zero.",
                 "es": "«{campo}» debe ser mayor que cero."},
    "non_negativo": {"it": "«{campo}» non può essere negativo.", "en": "«{campo}» can't be negative.",
                     "es": "«{campo}» no puede ser negativo."},
    "percentuale": {"it": "«{campo}» è una percentuale: per definizione sta tra 0 e 100.",
                    "en": "«{campo}» is a percentage: by definition it is between 0 and 100.",
                    "es": "«{campo}» es un porcentaje: por definición está entre 0 y 100."},
    "calo_100": {"it": "Con un calo del 100% non resta niente da pesare: il calo deve stare sotto il 100%.",
                 "en": "With a 100% loss nothing is left to weigh: the loss must be below 100%.",
                 "es": "Con una merma del 100% no queda nada que pesar: la merma debe estar por debajo del 100%."},
    "scarto_100": {"it": "Con uno scarto del 100% non resta niente da usare: lo scarto deve stare sotto il 100%.",
                   "en": "With 100% waste nothing is left to use: waste must be below 100%.",
                   "es": "Con un desperdicio del 100% no queda nada que usar: el desperdicio debe estar por debajo del 100%."},
    "unita_prezzo": {"it": "Unità del prezzo non valida: usa €/kg, €/l o €/pezzo.",
                     "en": "Price unit not valid: use €/kg, €/l or €/piece.",
                     "es": "Unidad del precio no válida: usa €/kg, €/l o €/pieza."},
    "resa_oltre_100": {"it": "La resa esce oltre il 100%: vorrebbe dire estrarre più caffè di quello messo. Ricontrolla dose, bevanda e TDS.",
                       "en": "The yield comes out above 100%: that would mean extracting more coffee than you put in. Check dose, beverage and TDS.",
                       "es": "El rendimiento sale por encima del 100%: significaría extraer más café del que pusiste. Revisa dosis, bebida y TDS."},
    "insolito_sopra": {"it": "{campo} {valore}: oltre {soglia} è insolito, ricontrolla i dati. (Soglia di mestiere, senza fonte con pagina.)",
                       "en": "{campo} {valore}: above {soglia} is unusual, check your figures. (Craft threshold, no page-cited source.)",
                       "es": "{campo} {valore}: por encima de {soglia} es inusual, revisa los datos. (Umbral de oficio, sin fuente con página.)"},
    "insolito_sotto": {"it": "{campo} {valore}: sotto {soglia} è insolito, ricontrolla i dati. (Soglia di mestiere, senza fonte con pagina.)",
                       "en": "{campo} {valore}: below {soglia} is unusual, check your figures. (Craft threshold, no page-cited source.)",
                       "es": "{campo} {valore}: por debajo de {soglia} es inusual, revisa los datos. (Umbral de oficio, sin fuente con página.)"},
}
NOMI_CAMPI = {
    "farina_g": {"it": "Farina", "en": "Flour", "es": "Harina"},
    "acqua_g": {"it": "Acqua", "en": "Water", "es": "Agua"},
    "dose_g": {"it": "Dose", "en": "Dose", "es": "Dosis"},
    "bevanda_g": {"it": "Bevanda", "en": "Beverage", "es": "Bebida"},
    "tds_perc": {"it": "TDS", "en": "TDS", "es": "TDS"},
    "spirit_vol": {"it": "Distillato", "en": "Spirit", "es": "Destilado"},
    "spirit_abv": {"it": "Gradazione distillato", "en": "Spirit strength", "es": "Graduación del destilado"},
    "agrume_vol": {"it": "Agrume", "en": "Citrus", "es": "Cítrico"},
    "agrume_acid_perc": {"it": "Acidità agrume", "en": "Citrus acidity", "es": "Acidez del cítrico"},
    "sciroppo_vol": {"it": "Sciroppo", "en": "Syrup", "es": "Jarabe"},
    "sciroppo_brix": {"it": "Brix sciroppo", "en": "Syrup Brix", "es": "Brix del jarabe"},
    "vol_ml": {"it": "Volume", "en": "Volume", "es": "Volumen"},
    "acido_cur_perc": {"it": "Acidità attuale", "en": "Current acidity", "es": "Acidez actual"},
    "acido_tgt_perc": {"it": "Acidità voluta", "en": "Target acidity", "es": "Acidez deseada"},
    "base1_cm": {"it": "Teglia attuale: lato o diametro", "en": "Current pan: side or diameter", "es": "Molde actual: lado o diámetro"},
    "alt1_cm": {"it": "Teglia attuale: altro lato", "en": "Current pan: other side", "es": "Molde actual: otro lado"},
    "base2_cm": {"it": "Teglia nuova: lato o diametro", "en": "New pan: side or diameter", "es": "Molde nuevo: lado o diámetro"},
    "alt2_cm": {"it": "Teglia nuova: altro lato", "en": "New pan: other side", "es": "Molde nuevo: otro lado"},
    "diametro1_cm": {"it": "Diametro teglia attuale", "en": "Current pan diameter", "es": "Diámetro del molde actual"},
    "diametro2_cm": {"it": "Diametro teglia nuova", "en": "New pan diameter", "es": "Diámetro del molde nuevo"},
    "peso_crudo_g": {"it": "Peso crudo", "en": "Raw weight", "es": "Peso crudo"},
    "costo_kg": {"it": "Costo", "en": "Cost", "es": "Costo"},
    "calo_perc": {"it": "Calo", "en": "Loss", "es": "Merma"},
    "brix": {"it": "Brix", "en": "Brix", "es": "Brix"},
    "peso_totale_g": {"it": "Peso totale", "en": "Total weight", "es": "Peso total"},
    "idratazione_perc": {"it": "Idratazione", "en": "Hydration", "es": "Hidratación"},
    "prezzo_vendita": {"it": "Prezzo di vendita", "en": "Selling price", "es": "Precio de venta"},
    "porzioni": {"it": "Porzioni", "en": "Portions", "es": "Porciones"},
    "grammi": {"it": "Grammi", "en": "Grams", "es": "Gramos"},
    "prezzo_kg": {"it": "Prezzo al kg", "en": "Price per kg", "es": "Precio por kg"},
    "quantita": {"it": "Quantità usata", "en": "Amount used", "es": "Cantidad usada"},
    "prezzo": {"it": "Prezzo d'acquisto", "en": "Purchase price", "es": "Precio de compra"},
    "scarto_perc": {"it": "Scarto", "en": "Waste", "es": "Desperdicio"},
    "iva_perc": {"it": "IVA", "en": "VAT", "es": "IVA"},
    "dil_perc": {"it": "Diluizione", "en": "Dilution", "es": "Dilución"},
    "abv_perc": {"it": "Gradazione", "en": "Strength", "es": "Graduación"},
    "ey_perc": {"it": "Resa di estrazione", "en": "Extraction yield", "es": "Rendimiento de extracción"},
}


def _tr(d, lang):
    return d.get(lang, d["it"]) if isinstance(d, dict) else d


def nome_campo(campo, lang="it"):
    return _tr(NOMI_CAMPI.get(campo, {"it": campo}), lang)


_CAMPI_TESTO = {"nome", "tipo_vino", "metodo", "forma1", "forma2", "tecnica", "calcolo", "tipo", "unita_prezzo"}


def controlla_ingressi(calcolo, parametri, lang="it"):
    """CAL09: None se gli ingressi sono possibili, altrimenti il messaggio (nella lingua chiesta).
    Controlla solo ciò che è impossibile per definizione; l'insolito è avviso_insoliti."""
    p = parametri if isinstance(parametri, dict) else {}

    # giro 2 (revisore): NaN e infinito in QUALUNQUE parametro, anche annidato (ingredienti della
    # diluizione e del food cost, percentuali dello scalatore) o opzionale (prezzo, porzioni, dil_perc).
    def _non_finito(v, nome):
        if isinstance(v, dict):
            for k, x in v.items():
                r = _non_finito(x, k)
                if r:
                    return r
            return None
        if isinstance(v, (list, tuple)):
            for x in v:
                r = _non_finito(x, nome)
                if r:
                    return r
            return None
        if isinstance(v, bool) or v is None:
            return None
        if isinstance(v, (int, float)):
            x = float(v)
        elif isinstance(v, str):
            if nome in _CAMPI_TESTO:     # «Nan» (il pane) è un nome, non un NaN
                return None
            try:
                x = float(v.strip().replace(",", "."))
            except ValueError:
                return None          # testo vero (nome, forma, metodo): non è un numero
        else:
            return None
        return None if math.isfinite(x) else nome

    campo_nf = _non_finito(p, "")
    if campo_nf is not None:
        return _tr(TESTI_CONTROLLI["non_finito"], lang).format(campo=nome_campo(campo_nf, lang) if campo_nf else "?")

    def _num(campo):
        v = p.get(campo)
        if v is None or v == "":
            return None, None
        try:
            x = float(str(v).replace(",", "."))
        except (TypeError, ValueError):
            return None, _tr(TESTI_CONTROLLI["non_numero"], lang).format(campo=nome_campo(campo, lang))
        if not math.isfinite(x):
            return None, _tr(TESTI_CONTROLLI["non_numero"], lang).format(campo=nome_campo(campo, lang))
        return x, None

    for campo in POSITIVI.get(calcolo, []):
        x, err = _num(campo)
        if err:
            return err
        if x is not None and x <= 0:
            return _tr(TESTI_CONTROLLI["positivo"], lang).format(campo=nome_campo(campo, lang))
    for campo in NON_NEGATIVI.get(calcolo, []):
        x, err = _num(campo)
        if err:
            return err
        if x is not None and x < 0:
            return _tr(TESTI_CONTROLLI["non_negativo"], lang).format(campo=nome_campo(campo, lang))
    for campo in PERCENTUALI.get(calcolo, []):
        x, err = _num(campo)
        if err:
            return err
        if x is not None and not (0 <= x <= 100):
            return _tr(TESTI_CONTROLLI["percentuale"], lang).format(campo=nome_campo(campo, lang))
    if calcolo == "resa_calo_peso":
        x, _ = _num("calo_perc")
        if x is not None and x >= 100:
            return _tr(TESTI_CONTROLLI["calo_100"], lang)
    if calcolo == "food_cost_piatto":
        for i in (p.get("ingredienti") or []):
            if not isinstance(i, dict):
                continue
            for campo in ("grammi", "prezzo_kg", "quantita", "prezzo", "scarto_perc"):
                v = i.get(campo)
                if v in (None, ""):
                    continue
                try:
                    x = float(str(v).replace(",", "."))
                except (TypeError, ValueError):
                    return _tr(TESTI_CONTROLLI["non_numero"], lang).format(campo=nome_campo(campo, lang))
                if x < 0:
                    return _tr(TESTI_CONTROLLI["non_negativo"], lang).format(campo=nome_campo(campo, lang))
                if campo == "scarto_perc" and x >= 100:
                    return _tr(TESTI_CONTROLLI["scarto_100"], lang)
            u = i.get("unita_prezzo")
            if u not in (None, "") and str(u).strip().lower() not in UNITA_PREZZO:
                return _tr(TESTI_CONTROLLI["unita_prezzo"], lang)
    if calcolo == "scalatore_impasto" and isinstance(p.get("percentuali"), dict):
        for k, v in p["percentuali"].items():
            try:
                x = float(str(v).replace(",", "."))
            except (TypeError, ValueError):
                return _tr(TESTI_CONTROLLI["non_numero"], lang).format(campo=k)
            if x < 0:
                return _tr(TESTI_CONTROLLI["non_negativo"], lang).format(campo=k)
    if calcolo == "diluizione":
        for i in (p.get("ingredienti") or []):
            if not isinstance(i, dict):
                continue
            for campo, chiave in (("vol_ml", "non_negativo"), ("abv_perc", "percentuale")):
                try:
                    x = float(str(i.get(campo, 0)).replace(",", "."))
                except (TypeError, ValueError):
                    return _tr(TESTI_CONTROLLI["non_numero"], lang).format(campo=campo)
                if (chiave == "non_negativo" and x < 0) or (chiave == "percentuale" and not 0 <= x <= 100):
                    nome = {"vol_ml": {"it": "Volume", "en": "Volume", "es": "Volumen"},
                            "abv_perc": {"it": "Gradazione", "en": "Strength", "es": "Graduación"}}[campo]
                    return _tr(TESTI_CONTROLLI[chiave], lang).format(campo=_tr(nome, lang))
        try:
            d = float(str(p.get("dil_perc", 0)).replace(",", "."))
        except (TypeError, ValueError):
            d = 0.0
        if d < 0:
            return _tr(TESTI_CONTROLLI["non_negativo"], lang).format(campo="dil_perc")
    return None


def avvisi_insoliti(calcolo, risultato, parametri, lang="it"):
    """CAL09: avvisi «insolito, ricontrolla» (soglie di mestiere dichiarate). Il conto resta."""
    out = []
    sorgente = dict(parametri or {})
    sorgente.update({k: v for k, v in (risultato or {}).items() if isinstance(v, (int, float))})
    for campo, sotto, sopra in INSOLITI.get(calcolo, []):
        v = sorgente.get(campo)
        try:
            v = float(v)
        except (TypeError, ValueError):
            continue
        if sopra is not None and v > sopra:
            out.append(_tr(TESTI_CONTROLLI["insolito_sopra"], lang).format(
                campo=nome_campo(campo, lang), valore=f"{v:g}%", soglia=f"{sopra:g}%"))
        elif sotto is not None and v < sotto:
            out.append(_tr(TESTI_CONTROLLI["insolito_sotto"], lang).format(
                campo=nome_campo(campo, lang), valore=f"{v:g}%", soglia=f"{sotto:g}%"))
    return out


# ════════════════════════════════════════════════════════════════════════════════
# H. LIMITI DEGLI STRUMENTI (CAL10): dichiarati, mai applicati in silenzio
# ════════════════════════════════════════════════════════════════════════════════
# Non sono scienza: sono i confini entro cui gli strumenti dell'app lavorano (scelta di prodotto).
# Fuori: il motore NON cambia il valore, risponde con un messaggio che dice il limite.
LIMITI_PLANNER = {
    "n_panetti": (1, 200), "peso_panetto": (20, 2000), "temp_ambiente": (5, 40),
    "temp_farina": (0, 40), "ore_lievitazione": (1, 120), "idratazione": (40, 100),
}
LIMITI_COCKTAIL = {"volume_finale_ml": (10, 2000)}


# ════════════════════════════════════════════════════════════════════════════════
# I. SCIROPPI DI ZUCCHERO: DENSITÀ DAL BRIX (CAL11, CAL13)
# ════════════════════════════════════════════════════════════════════════════════
# FONTE: USDA, Agricultural Marketing Service, «Appendix XV – Sucrose Conversion Table» (AIM Inspection
#   Series, effective May 2025), colonna «Apparent Specific Gravity @ 20/20 °C» (rispetto all'acqua a
#   20 °C). Righe usate: 0 °Bx p. 1 … 50,0 °Bx 1,23202 (p. 14), 65,0 °Bx 1,31905 e 66,7 °Bx 1,32945 (p. 18).
#   https://www.ams.usda.gov/sites/default/files/media/SucroseConversionTableXV.pdf
# Densità in g/ml = peso specifico × 0,99820 (densità dell'acqua a 20 °C).
# LIMITI: vale per soluzioni di saccarosio in acqua a 20 °C; miele, sciroppi di glucosio o con altri
#   ingredienti non sono saccarosio puro (il numero diventa un'approssimazione).
FONTE_SACCAROSIO = ("USDA AMS, «Appendix XV – Sucrose Conversion Table» (2025), peso specifico apparente a 20/20 °C")
PESO_SPECIFICO_SACCAROSIO = [   # (°Bx, peso specifico 20/20 °C)
    (0.0, 1.00000), (5.0, 1.01968), (10.0, 1.04003), (15.0, 1.06111), (20.0, 1.08297),
    (25.0, 1.10564), (30.0, 1.12913), (35.0, 1.15350), (40.0, 1.17874), (45.0, 1.20491),
    (50.0, 1.23202), (55.0, 1.26007), (60.0, 1.28908), (65.0, 1.31905), (70.0, 1.34997),
    (75.0, 1.38187), (80.0, 1.41471),
]
DENSITA_ACQUA_20C = 0.99820


def _interpola(tabella, x):
    for (x0, y0), (x1, y1) in zip(tabella, tabella[1:]):
        if x0 <= x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return None


def densita_sciroppo(brix):
    """g/ml di una soluzione di saccarosio a 20 °C (0-80 °Bx), dalla tabella USDA; None fuori."""
    try:
        b = float(brix)
    except (TypeError, ValueError):
        return None
    ps = _interpola(PESO_SPECIFICO_SACCAROSIO, b)
    return None if ps is None else ps * DENSITA_ACQUA_20C


# ════════════════════════════════════════════════════════════════════════════════
# J. BRIX DEL MOSTO → GRADO ALCOLICO POTENZIALE
# ════════════════════════════════════════════════════════════════════════════════
# FONTE: OIV, «Compendium of International Methods of Analysis», metodo OIV-MA-AS2-02 (R2012),
#   «Evaluation of sugar by refractometry», Tabella II (pp. 4-16): per il MOSTO, dal saccarosio % (m/m)
#   a 20 °C (la lettura del rifrattometro in °Bx) ai zuccheri in g/l (espressi come zucchero invertito)
#   e all'«ABV % vol at 20 °C». Riaperta il 23/12/2026:
#   https://www.oiv.int/public/medias/2469/oiv-ma-as2-02.pdf
# Qui le righe intere da 10 a 30 °Bx; tra due righe si interpola in linea retta (le righe a 0,1 °Bx
#   della tabella coincidono entro 0,01% vol, c'è un test).
# LIMITI (scritti anche in pagina): solo mosto d'uva; lettura a 20 °C (altrimenti si corregge con la
#   Tabella I dello stesso metodo); è il grado POTENZIALE, cioè se tutto lo zucchero fermenta; fuori
#   da 10-30 °Bx nessun numero (qui non riportiamo il resto della tabella).
FONTE_OIV = ("OIV, metodo OIV-MA-AS2-02 (R2012) «Evaluation of sugar by refractometry», Tabella II (mosti), pp. 4-16")
OIV_MOSTO = [   # (°Bx a 20 °C, zuccheri g/l, grado potenziale % vol a 20 °C)
    (10.0, 82.2, 4.89), (11.0, 92.8, 5.52), (12.0, 103.5, 6.15), (13.0, 114.3, 6.79),
    (14.0, 125.2, 7.44), (15.0, 136.1, 8.09), (16.0, 147.1, 8.74), (17.0, 158.2, 9.40),
    (18.0, 169.4, 10.07), (19.0, 180.6, 10.73), (20.0, 191.9, 11.40), (21.0, 203.3, 12.08),
    (22.0, 214.7, 12.76), (23.0, 226.2, 13.44), (24.0, 237.8, 14.13), (25.0, 249.5, 14.83),
    (26.0, 261.2, 15.52), (27.0, 273.0, 16.22), (28.0, 284.9, 16.93), (29.0, 296.9, 17.64),
    (30.0, 308.9, 18.36),
]
OIV_BRIX_MIN, OIV_BRIX_MAX = 10.0, 30.0


def alcol_potenziale_oiv(brix):
    """{"valido", "zuccheri_g_l", "abv"} dalla Tabella II OIV (mosto); fuori 10-30 °Bx valido=False."""
    try:
        b = float(brix)
    except (TypeError, ValueError):
        return {"valido": False}
    if not (OIV_BRIX_MIN <= b <= OIV_BRIX_MAX):
        return {"valido": False}
    zuc = _interpola([(r[0], r[1]) for r in OIV_MOSTO], b)
    abv = _interpola([(r[0], r[2]) for r in OIV_MOSTO], b)
    return {"valido": True, "zuccheri_g_l": zuc, "abv": abv}


# ════════════════════════════════════════════════════════════════════════════════
# K. PIZZA NAPOLETANA (CAL12)
# ════════════════════════════════════════════════════════════════════════════════
# FONTE: Regolamento (UE) n. 97/2010 della Commissione, 4 febbraio 2010, «Pizza Napoletana» STG,
#   GU L 34 del 5.2.2010, disciplinare (allegato II): preparazione dell'impasto (p. L 34/10),
#   caratteristiche dell'impasto e lievitazione (p. L 34/11), cottura (p. L 34/12).
#   Riaperto il 23/12/2026 (testo ES della Gazzetta ufficiale, su boe.es):
#   https://www.boe.es/doue/2010/034/L00007-00016.pdf
#   Testo IT: GURI serie generale n. 56 del 9-3-2010, allegato, art. 3, 1): «Si versa un litro di acqua
#   nell'impastatrice, si scioglie una quantità di sale marino compresa tra i 50 e i 55 g, si aggiunge il
#   10% della farina rispetto alla quantità complessiva prevista, successivamente si stemperano 3 g di
#   lievito di birra, […] si aggiungono gradualmente 1800 g di farina W 220-380 fino al raggiungimento
#   della consistenza desiderata».
#   - 1 litro d'acqua, 50-55 g di sale marino, 3 g di lievito di birra, 1 800 g di farina W 220-380;
#   - temperatura di lievitazione dell'impasto: 25 °C (tolleranza circa 10%);
#   - lievitazione 2 h in massa + 4-6 h in panetti da 180-250 g; cottura 485 °C circa, 60-90 s.
# Da qui: idratazione 1000/1800 = 55,6%; sale 50-55/1800 = 2,8-3,1%.
# LIEVITO (giro 2, revisore): il riferimento ORIGINALE è «3 g di lievito di birra per litro d'acqua»,
#   un valore unico, non un intervallo. La percentuale sulla farina è solo una CONVERSIONE DERIVATA, e il
#   denominatore è ambiguo: la farina si aggiunge «fino al punto di pasta» e il testo non dice se i 1800 g
#   comprendono il 10% iniziale. 3/2000 = 0,15% (se 1800 g sono il 90% restante), 3/1800 = 0,17% (se sono
#   il totale): «circa 0,15-0,17% sulla farina, conversione derivata». Mai presentata come esatta.
# CONDIZIONI DEL DISCIPLINARE (per mostrare il riferimento STG nel planner): lievitazione 2 h + 4-6 h,
#   cioè 6-8 h in tutto; temperatura 25 °C con tolleranza ± 10%, cioè 22,5-27,5 °C.
NAPOLETANA_STG = {
    "acqua_g": 1000.0, "farina_g": 1800.0, "sale_g": (50.0, 55.0), "lievito_g": 3.0,
    "W": "220-380", "temp_impasto_c": 25.0, "panetti_g": (180, 250),
    "lievitazione_h": "2 + 4-6", "cottura": "485°C, 60-90s",
}
NAPOLETANA_IDRATAZIONE = round(NAPOLETANA_STG["acqua_g"] / NAPOLETANA_STG["farina_g"] * 100, 1)   # 55,6
NAPOLETANA_SALE_PCT = round(NAPOLETANA_STG["sale_g"][0] / NAPOLETANA_STG["farina_g"] * 100, 1)    # 2,8
NAPOLETANA_LIEVITO_G_PER_LITRO = NAPOLETANA_STG["lievito_g"]          # 3 g per litro d'acqua (riferimento originale)
NAPOLETANA_LIEVITO_PCT_DERIVATO = (round(NAPOLETANA_STG["lievito_g"] / 2000.0 * 100, 2),        # 0,15
                                   round(NAPOLETANA_STG["lievito_g"] / NAPOLETANA_STG["farina_g"] * 100, 2))  # 0,17
NAPOLETANA_CONDIZIONI = {"ore": (6.0, 8.0), "temp_c": (22.5, 27.5)}


def napoletana_in_condizioni_stg(ore, temp_c):
    """True se ore e temperatura stanno dentro le condizioni del disciplinare (6-8 h, 25 °C ± 10%)."""
    (o1, o2), (t1, t2) = NAPOLETANA_CONDIZIONI["ore"], NAPOLETANA_CONDIZIONI["temp_c"]
    try:
        return o1 <= float(ore) <= o2 and t1 <= float(temp_c) <= t2
    except (TypeError, ValueError):
        return False
FONTE_STG = "Reg. (UE) n. 97/2010, «Pizza Napoletana» STG, disciplinare (GU L 34 del 5.2.2010, pp. 10-12)"

# Temperatura dell'acqua per centrare la temperatura dell'impasto.
# STIMA DI MESTIERE, orientativa: «regola del fattore» dei panificatori (temperatura voluta × numero di
# fattori − somma delle temperature note − attrito). Fattore 3 (farina, ambiente, attrito) nel diretto;
# fattore 4 con un prefermento, la cui temperatura entra nel conto. Non verificata su un manuale con la
# pagina; attrito dell'impastatrice 6 °C: stima (dipende dalla macchina e dal tempo d'impasto).
ATTRITO_IMPASTO_C = 6.0
NOTA_TEMP_ACQUA = ("Temperatura dell'acqua: regola di mestiere (fattore 3, o 4 con il prefermento), attrito "
                   "dell'impastatrice stimato 6 °C. Orientativa: controlla col termometro l'impasto a fine impastamento.")


def temp_acqua(temp_finale_voluta, temp_farina, temp_ambiente, temp_prefermento=None, attrito=ATTRITO_IMPASTO_C):
    """Temperatura dell'acqua (°C) con la regola del fattore (stima di mestiere, vedi sopra)."""
    if temp_prefermento is None:
        return round(temp_finale_voluta * 3 - temp_farina - temp_ambiente - attrito, 1)
    return round(temp_finale_voluta * 4 - temp_farina - temp_ambiente - temp_prefermento - attrito, 1)


# ════════════════════════════════════════════════════════════════════════════════
# L. SCIROPPO DI GLUCOSIO NEL GELATO (CAL14)
# ════════════════════════════════════════════════════════════════════════════════
# MODELLO: l'abbassamento del punto di congelamento è una proprietà colligativa (in soluzione diluita
#   dipende dal numero di moli). Il PAC (saccarosio = 100) di uno zucchero è quindi 100 × 342,3 / M.
#   Per uno sciroppo di glucosio, dalla definizione di DE (potere riducente in % del destrosio, una
#   estremità riducente per molecola): M ≈ 180,16 × 100 / DE, quindi PAC ≈ 1,90 × DE.
#   Controllo: destrosio (DE 100) → 190 e zucchero invertito (M 180) → 190, come nella tabella.
# LIMITI: approssimazione da soluzione diluita, sulla sostanza secca. Il POD (dolcezza) non si ricava
#   così: resta una STIMA DI MESTIERE non verificata.
# APPROSSIMAZIONE INDICATIVA (integrazione finale del revisore): il DE misura il POTERE RIDUCENTE, non la
#   massa molecolare media. «M ≈ 180,16 × 100 / DE» vale solo se ogni molecola ha una estremità riducente e
#   nient'altro riduce; due sciroppi con lo stesso DE possono avere composizioni zuccherine diverse e PAC
#   diversi. Il PAC dal solo DE NON è quindi dimostrato: servirebbe la composizione zuccherina (scheda del
#   produttore). Lo stesso vale per il miele trattato come zucchero invertito (composizione variabile).
NOTA_PAC_APPROSSIMATO = ("PAC indicativo, non dimostrato: il DE misura il potere riducente, non la massa molecolare "
                         "media, quindi dal solo DE il PAC è un'approssimazione; per un valore affidabile serve la "
                         "composizione zuccherina dello sciroppo (scheda del produttore).")
NOTA_PAC_MIELE = ("PAC indicativo: il miele è trattato come zucchero invertito sul secco, ma la sua composizione "
                  "(fruttosio, glucosio, altri zuccheri, acqua) varia da miele a miele.")
M_SACCAROSIO, M_DESTROSIO = 342.30, 180.16


def pac_glucosio(de):
    """PAC INDICATIVO di uno sciroppo di glucosio dal solo DE (approssimazione, vedi NOTA_PAC_APPROSSIMATO)."""
    return round(100 * M_SACCAROSIO * float(de) / (M_DESTROSIO * 100), 1)


# ════════════════════════════════════════════════════════════════════════════════
# M. FOOD COST (CAL15): una scala sola
# ════════════════════════════════════════════════════════════════════════════════
# RIFERIMENTO OPERATIVO (stima di mestiere), non una soglia universale; nessuna fonte con pagina:
# soglie 30% e 35% (dipendono dal tipo di locale).
# La stessa scala dà il giudizio e la finestra del «Dove sei» (sotto 35%): niente più 25-33 accanto a 30/35.
FOOD_COST_SOGLIA_BASSA = 30.0
FOOD_COST_SOGLIA_ALTA = 35.0
NOTA_FOOD_COST = ("Soglie del food cost (30% e 35%): riferimento operativo, stima di mestiere senza fonte con "
                  "pagina, non una soglia universale; cambiano col tipo di locale. Il conto (costo / prezzo × 100) è esatto.")


# FOOD COST DI UN PIATTO (PR food-cost-piatto): le formule sono conti, non stime.
#  costo riga      = quantità usata ÷ (1 − scarto%/100) × prezzo d'acquisto per unità
#                    (€/kg → grammi ÷ 1000; €/l → ml ÷ 1000; €/pezzo → pezzi)
#  costo a porzione = somma delle righe con prezzo ÷ porzioni
#  prezzo netto    = prezzo di vendita ÷ (1 + IVA%/100) se dichiarato IVA inclusa; uguale se IVA esclusa
#  food cost %     = costo a porzione ÷ prezzo netto × 100 ; margine = prezzo netto − costo a porzione
# Convenzione dichiarata: costo e prezzo si confrontano entrambi SENZA IVA.
# IVA proposta (modificabile): 10%, somministrazione di alimenti e bevande.
IVA_SOMMINISTRAZIONE_PERC = 10.0
FONTE_IVA_SOMMINISTRAZIONE = "DPR 633/1972, Tabella A, parte III, n. 121 (somministrazione di alimenti e bevande)"
UNITA_PREZZO = ("kg", "l", "pz")   # €/kg, €/l, €/pezzo


def fascia_food_cost(pct):
    v = float(pct)
    if v < FOOD_COST_SOGLIA_BASSA:
        return "basso"
    if v < FOOD_COST_SOGLIA_ALTA:
        return "medio"
    return "alto"


# ════════════════════════════════════════════════════════════════════════════════
# N. SCALATORE D'IMPASTO (CAL17)
# ════════════════════════════════════════════════════════════════════════════════
# Valori d'esempio quando l'utente non dà le percentuali: STIMA DI MESTIERE (acqua 65%, sale 2%) e
# lievito FRESCO dalla regola B (0,3% per circa 8 h a 24 °C), non più un «1%» senza dire quale lievito.
SCALATORE_ACQUA_PCT = 65.0
SCALATORE_SALE_PCT = 2.0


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
        "sour": {
            "it": "Sour: gradazione, zucchero (g/100 ml) e acidità nel bicchiere sono conti esatti; la densità dello sciroppo viene dalla tabella del saccarosio USDA (2025), che vale per una soluzione di solo saccarosio in acqua (con miele, glucosio o altri ingredienti è un'approssimazione). Nessun giudizio «in equilibrio»: le zone di riferimento non hanno ancora una fonte verificata.",
            "en": "Sour: strength, sugar (g/100 ml) and acidity in the glass are exact maths; syrup density comes from the USDA sucrose table (2025), valid for a solution of sucrose only in water (with honey, glucose or other ingredients it's an approximation). No «balanced» verdict: the reference zones don't have a verified source yet.",
            "es": "Sour: graduación, azúcar (g/100 ml) y acidez en el vaso son cuentas exactas; la densidad del jarabe viene de la tabla de sacarosa del USDA (2025), válida para una solución de solo sacarosa en agua (con miel, glucosa u otros ingredientes es una aproximación). Ningún juicio «en equilibrio»: las zonas de referencia aún no tienen una fuente verificada.",
        },
        "brix": {
            "it": f"Brix → grado potenziale: tabella II del metodo OIV-MA-AS2-02 (mosti, lettura a 20 °C), da {num_it(OIV_BRIX_MIN)} a {num_it(OIV_BRIX_MAX)} °Bx. Solo mosto d'uva (non succhi di altra frutta, non sciroppi); lettura a 20 °C, altrimenti va corretta per la temperatura del rifrattometro (Tabella I dello stesso metodo, qui non applicata); è il grado se tutti gli zuccheri fermentano; fuori dall'intervallo, nessun numero.",
            "en": f"Brix → potential alcohol: table II of OIV method OIV-MA-AS2-02 (musts, reading at 20 °C), from {num_it(OIV_BRIX_MIN)} to {num_it(OIV_BRIX_MAX)} °Bx. Grape must only (not other fruit juices, not syrups); reading at 20 °C, otherwise it must be corrected for the refractometer temperature (Table I of the same method, not applied here); it's the strength if all the sugars ferment; outside the range, no number.",
            "es": f"Brix → grado potencial: tabla II del método OIV-MA-AS2-02 (mostos, lectura a 20 °C), de {num_it(OIV_BRIX_MIN)} a {num_it(OIV_BRIX_MAX)} °Bx. Solo mosto de uva (no zumos de otra fruta, no jarabes); lectura a 20 °C, si no hay que corregirla por la temperatura del refractómetro (Tabla I del mismo método, aquí no aplicada); es el grado si fermentan todos los azúcares; fuera del intervalo, ningún número.",
        },
        "teglie": {
            "it": "Teglie: si scala per superficie (rettangolo: lato × lato; tonda: π × raggio²), a parità di spessore dell'impasto.",
            "en": "Pans: scale by surface area (rectangle: side × side; round: π × radius²), with the same dough thickness.",
            "es": "Moldes: se escala por superficie (rectángulo: lado × lado; redondo: π × radio²), con el mismo grosor de masa.",
        },
        "food_cost": {
            "it": f"Food cost: il conto è costo / prezzo × 100. Le soglie ({num_it(FOOD_COST_SOGLIA_BASSA)}% e {num_it(FOOD_COST_SOGLIA_ALTA)}%) sono un riferimento operativo (stima di mestiere, senza fonte con pagina), non una soglia universale. Scalatore d'impasto: acqua {num_it(SCALATORE_ACQUA_PCT)}% e sale {num_it(SCALATORE_SALE_PCT)}% sono valori d'esempio (stime di mestiere); il lievito è la stessa stima della regola unica. Food cost di un piatto: costo di una riga = quantità usata ÷ (1 − scarto%) × prezzo d'acquisto (€/kg e €/l sui grammi o ml ÷ 1000, €/pezzo sui pezzi); costo a porzione = somma ÷ porzioni; con il prezzo IVA inclusa si scorpora l'IVA (prezzo ÷ (1 + IVA%)) e il food cost si calcola sul prezzo senza IVA, come i costi. IVA proposta {num_it(IVA_SOMMINISTRAZIONE_PERC)}% ({FONTE_IVA_SOMMINISTRAZIONE}), tipica della somministrazione e non universale: l'aliquota dipende dal tipo di operazione, va verificata con il proprio consulente ed è sempre modificabile.",
            "en": f"Food cost: the maths is cost / price × 100. The thresholds ({num_it(FOOD_COST_SOGLIA_BASSA)}% and {num_it(FOOD_COST_SOGLIA_ALTA)}%) are an operational reference (a craft estimate, no page-cited source), not a universal threshold. Dough scaler: water {num_it(SCALATORE_ACQUA_PCT)}% and salt {num_it(SCALATORE_SALE_PCT)}% are example values (craft estimates); the yeast is the same estimate as the single rule. Dish food cost: cost of a line = amount used ÷ (1 − waste%) × purchase price (€/kg and €/l on grams or ml ÷ 1000, €/piece on pieces); cost per portion = sum ÷ portions; with a VAT-inclusive price the VAT is taken out (price ÷ (1 + VAT%)) and food cost is worked out on the price without VAT, like the costs. Suggested Italian VAT {num_it(IVA_SOMMINISTRAZIONE_PERC)}% ({FONTE_IVA_SOMMINISTRAZIONE}), typical for serving food and drink and not universal: the rate depends on the kind of transaction, should be checked with your accountant and is always editable.",
            "es": f"Food cost: la cuenta es costo / precio × 100. Los umbrales ({num_it(FOOD_COST_SOGLIA_BASSA)}% y {num_it(FOOD_COST_SOGLIA_ALTA)}%) son una referencia operativa (estimación de oficio, sin fuente con página), no un umbral universal. Escalador de masa: agua {num_it(SCALATORE_ACQUA_PCT)}% y sal {num_it(SCALATORE_SALE_PCT)}% son valores de ejemplo (estimaciones de oficio); la levadura es la misma estimación de la regla única. Food cost de un plato: costo de una línea = cantidad usada ÷ (1 − desperdicio%) × precio de compra (€/kg y €/l sobre gramos o ml ÷ 1000, €/pieza sobre piezas); costo por porción = suma ÷ porciones; con el precio IVA incluido se descuenta el IVA (precio ÷ (1 + IVA%)) y el food cost se calcula sobre el precio sin IVA, como los costos. IVA italiano propuesto {num_it(IVA_SOMMINISTRAZIONE_PERC)}% ({FONTE_IVA_SOMMINISTRAZIONE}), típico del servicio de comidas y bebidas y no universal: el tipo depende de la operación, hay que verificarlo con el propio asesor y siempre es modificable.",
        },
        "controlli": {
            "it": "Valori impossibili (una percentuale fuori da 0–100, un peso negativo, un calo del 100%): nessun conto, te lo diciamo. Valori insoliti: il conto si fa, con un avviso; quelle soglie sono di mestiere.",
            "en": "Impossible values (a percentage outside 0–100, a negative weight, a 100% loss): no calculation, we tell you. Unusual values: the calculation runs, with a warning; those thresholds are craft ones.",
            "es": "Valores imposibles (un porcentaje fuera de 0–100, un peso negativo, una merma del 100%): ningún cálculo, te lo decimos. Valores inusuales: el cálculo se hace, con un aviso; esos umbrales son de oficio.",
        },
        "costanti": {
            "oiv_brix": [OIV_BRIX_MIN, OIV_BRIX_MAX],
            "food_cost_soglie": [FOOD_COST_SOGLIA_BASSA, FOOD_COST_SOGLIA_ALTA],
            "iva_somministrazione_perc": IVA_SOMMINISTRAZIONE_PERC,
            "napoletana_stg": {"idratazione": NAPOLETANA_IDRATAZIONE, "sale_pct": NAPOLETANA_SALE_PCT,
                               "lievito_g_per_litro_acqua": NAPOLETANA_LIEVITO_G_PER_LITRO,
                               "lievito_pct_derivato": list(NAPOLETANA_LIEVITO_PCT_DERIVATO), "W": NAPOLETANA_STG["W"],
                               "temp_impasto_c": NAPOLETANA_STG["temp_impasto_c"]},
            "lievitazione_valida_da_c": VALIDO_DA_C, "lievitazione_valida_a_c": VALIDO_A_C,
            "ctmi": {"t_min": CTMI_T_MIN, "t_opt": CTMI_T_OPT, "t_max": CTMI_T_MAX},
            "t_riferimento_c": T_RIFERIMENTO_C, "frigo_frazione": FRIGO_FRAZIONE,
            "lievito_base_pct": LIEVITO_BASE_PCT, "lievito_base_ore": LIEVITO_BASE_ORE,
            "diluizione_tecnica": dict(DILUIZIONE_TECNICA),
            "ey": [EY_MIN, EY_MAX], "tds_filtro": [TDS_FILTRO_MIN, TDS_FILTRO_MAX],
        },
    }
