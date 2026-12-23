# motore_panificazione.py - il MOTORE OPERATIVO Panificazione Pro.
# Non un calcolatore (divisione), ma un motore: parte dall'OBIETTIVO, progetta il PROCESSO.
# Lievitazione e dose di lievito: UNA sola regola per tutta l'app, da regole_uniche.py (C3, CAL02/CAL04).
# Output localizzato: it (default), en, es. Le etichette del frontend restano in _L; qui si traducono
# i VALORI e le note generati dal motore (obiettivo, metodo, timeline, note), prima solo in italiano.

import math

import regole_uniche as R


def _L(d, lang):
    """Ritorna la stringa nella lingua richiesta, fallback su italiano."""
    return d.get(lang, d["it"]) if isinstance(d, dict) else d

def _num(x):
    """80.0 -> '80', 2.8 -> '2.8' (niente .0 inutili negli output)."""
    x = round(float(x), 2)
    return str(int(x)) if x == int(x) else str(x)

# Fragmenti traducibili (template .format). Una sola fonte per lingua.
STR = {
    "obiettivo": {"it": "{n} panetti da {p}g ({W} · idratazione {idr}%)",
                  "en": "{n} dough balls at {p}g ({W} · hydration {idr}%)",
                  "es": "{n} bollos de {p}g ({W} · hidratación {idr}%)"},
    "note": {"it": "Lievito per {ta}°C ambiente e {ore}h, con la regola unica di Matter (modello CTMI, valido tra 12 e 32 °C): più caldo, meno lievito. La dose di partenza è una stima di mestiere: tarala al banco. Temperatura dell'acqua per arrivare a {tf}°C finali.",
             "en": "Yeast for {ta}°C ambient and {ore}h, using Matter's single rule (CTMI model, valid from 12 to 32 °C): warmer means less yeast. The starting amount is a craft estimate: fine-tune it at the bench. Water temperature to reach {tf}°C final.",
             "es": "Levadura para {ta}°C ambiente y {ore}h, con la regla única de Matter (modelo CTMI, válido entre 12 y 32 °C): más calor, menos levadura. La dosis de partida es una estimación de oficio: ajústala en la mesa. Temperatura del agua para llegar a {tf}°C finales."},
    # CAL04: fuori da 12-32 °C nessun numero di lievito
    "note_fuori": {"it": "Stima non disponibile a questa temperatura: a {ta}°C la regola della lievitazione non regge (vale tra 12 e 32 °C), quindi non calcolo il lievito e non ne propongo un altro. Decidilo al banco e guarda il raddoppio. Temperatura dell'acqua per arrivare a {tf}°C finali.",
                   "en": "Estimate not available at this temperature: at {ta}°C the rising rule doesn't hold (it's valid from 12 to 32 °C), so I don't work out the yeast or suggest another number. Decide it at the bench and watch the rise. Water temperature to reach {tf}°C final.",
                   "es": "Estimación no disponible a esta temperatura: a {ta}°C la regla de la fermentación no vale (vale entre 12 y 32 °C), así que no calculo la levadura ni propongo otro número. Decídela en la mesa y mira el crecimiento. Temperatura del agua para llegar a {tf}°C finales."},
    # CAL02: lievito con i prefermenti e con il lievito madre
    "lievito_madre": {"it": "Con il lievito madre non si aggiunge lievito di birra: a far lievitare è il lievito madre.",
                      "en": "With a sourdough starter no baker's yeast is added: the starter does the rising.",
                      "es": "Con masa madre no se añade levadura de panadería: la masa madre hace el trabajo."},
    "lievito_finale": {"it": "Lievito nell'impasto finale: da decidere al banco, secondo la maturazione {pre}. Matter non somma il lievito di un impasto diretto a quello del prefermento.",
                       "en": "Yeast in the final dough: decide at the bench, based on how ripe {pre} is. Matter doesn't add a direct dough's yeast on top of the preferment's.",
                       "es": "Levadura en la masa final: a decidir en la mesa, según la maduración {pre}. Matter no suma la levadura de una masa directa a la del prefermento."},
    "lievito_pre_nota": {"it": "Lievito {pre}: stessa regola unica, per {ore} h a {t}°C sulla sua farina. Stima di mestiere da tarare al banco.",
                         "en": "Yeast in {pre}: same single rule, for {ore} h at {t}°C on its flour. A craft estimate to fine-tune at the bench.",
                         "es": "Levadura {pre}: misma regla única, para {ore} h a {t}°C sobre su harina. Estimación de oficio para ajustar en la mesa."},
    # CAL10: limiti dichiarati, mai applicati in silenzio
    "err_numero": {"it": "«{campo}» non è un numero.", "en": "«{campo}» is not a number.", "es": "«{campo}» no es un número."},
    "err_limite": {"it": "«{campo}» va da {a} a {b} (limite del planner): non lo cambio da solo.",
                   "en": "«{campo}» must be between {a} and {b} (the planner's limit): I won't change it for you.",
                   "es": "«{campo}» va de {a} a {b} (límite del planner): no lo cambio por mi cuenta."},
    "err_intero": {"it": "Il numero di panetti deve essere un numero intero.", "en": "The number of dough balls must be a whole number.",
                   "es": "El número de bollos debe ser un número entero."},
    "campo_n_panetti": {"it": "Panetti", "en": "Dough balls", "es": "Bollos"},
    "campo_peso_panetto": {"it": "Peso del panetto", "en": "Dough ball weight", "es": "Peso del bollo"},
    "campo_temp_ambiente": {"it": "Temperatura ambiente", "en": "Room temperature", "es": "Temperatura ambiente"},
    "campo_temp_farina": {"it": "Temperatura della farina", "en": "Flour temperature", "es": "Temperatura de la harina"},
    "campo_ore_lievitazione": {"it": "Ore di lievitazione", "en": "Rising hours", "es": "Horas de fermentación"},
    "campo_idratazione": {"it": "Idratazione", "en": "Hydration", "es": "Hidratación"},
    # CAL12: da dove vengono i parametri del tipo e la temperatura dell'acqua
    "fonte_stg": {"it": "Idratazione, sale, W e temperatura: valori di riferimento presi dal disciplinare STG (Reg. UE 97/2010): 1 l d'acqua su 1,8 kg di farina W 220-380, sale 50-55 g, impasto a 25 °C. Sono riferimenti per questi parametri, non una certificazione di conformità della pizza.",
                  "en": "Hydration, salt, W and temperature: reference values taken from the TSG specification (EU Reg. 97/2010): 1 l of water per 1.8 kg of W 220-380 flour, 50-55 g salt, dough at 25 °C. They are references for these parameters, not a certification that the pizza complies.",
                  "es": "Hidratación, sal, W y temperatura: valores de referencia tomados del pliego ETG (Reg. UE 97/2010): 1 l de agua por 1,8 kg de harina W 220-380, sal 50-55 g, masa a 25 °C. Son referencias para estos parámetros, no una certificación de conformidad de la pizza."},
    "fonte_esempio": {"it": "Idratazione, sale e W di questo tipo: valori d'esempio, senza fonte con pagina.",
                      "en": "Hydration, salt and W for this type: example values, with no page-cited source.",
                      "es": "Hidratación, sal y W de este tipo: valores de ejemplo, sin fuente con página."},
    "acqua_regola": {"it": R.NOTA_TEMP_ACQUA,
                     "en": "Water temperature: a craft rule (factor 3, or 4 with the preferment), mixer friction estimated at 6 °C. A guide: check the dough with a thermometer at the end of mixing.",
                     "es": "Temperatura del agua: regla de oficio (factor 3, o 4 con el prefermento), fricción de la amasadora estimada en 6 °C. Orientativa: mide la masa con el termómetro al final del amasado."},
    # CAL12 giro 2: lievito della napoletana
    "lievito_stg": {"it": "Lievito: {g} g di lievito di birra per litro d'acqua. È il valore del disciplinare STG (Reg. UE 97/2010, art. 3) per il lievito, con 2 h + 4-6 h a 25 °C: riguarda solo questo parametro e non certifica che la pizza sia conforme al disciplinare. Sulla farina è circa {a}-{b}%: è una conversione derivata, non un valore del disciplinare (la farina si aggiunge «fino al punto di pasta» e il testo non dice se i 1800 g comprendono il 10% iniziale).",
                    "en": "Yeast: {g} g of baker's yeast per litre of water. This is the TSG specification's value for yeast (EU Reg. 97/2010, art. 3), with 2 h + 4-6 h at 25 °C: it concerns only this parameter and does not certify that the pizza complies with the specification. On the flour it's about {a}-{b}%: a derived conversion, not a value from the specification (flour is added «until the right consistency» and the text doesn't say whether the 1800 g include the first 10%).",
                    "es": "Levadura: {g} g de levadura de cerveza por litro de agua. Es el valor del pliego ETG (Reg. UE 97/2010, art. 3) para la levadura, con 2 h + 4-6 h a 25 °C: se refiere solo a este parámetro y no certifica que la pizza sea conforme al pliego. Sobre la harina es aproximadamente {a}-{b}%: una conversión derivada, no un valor del pliego (la harina se añade «hasta el punto de masa» y el texto no dice si los 1800 g incluyen el 10% inicial)."},
    "lievito_stima_non_stg": {"it": "Il disciplinare STG prevede 3 g di lievito per litro d'acqua con 2 h + 4-6 h a 25 °C: con i tuoi tempi o la tua temperatura il lievito qui sopra è una stima di mestiere della regola unica, non il valore del disciplinare.",
                              "en": "The TSG specification sets 3 g of yeast per litre of water with 2 h + 4-6 h at 25 °C: with your times or temperature the yeast above is a craft estimate from the single rule, not the specification's value.",
                              "es": "El pliego ETG prevé 3 g de levadura por litro de agua con 2 h + 4-6 h a 25 °C: con tus tiempos o tu temperatura la levadura de arriba es una estimación de oficio de la regla única, no el valor del pliego."},
    "note_fuori_pre": {"it": "A {t}°C la regola della lievitazione non regge (vale tra 12 e 32 °C): il lievito del prefermento è da decidere al banco.",
                       "en": "At {t}°C the rising rule doesn't hold (it's valid from 12 to 32 °C): decide the preferment's yeast at the bench.",
                       "es": "A {t}°C la regla de la fermentación no vale (vale entre 12 y 32 °C): la levadura del prefermento se decide en la mesa."},
    "acqua_nota": {"it": "Temperatura dell'acqua per arrivare a {tf}°C finali.",
                   "en": "Water temperature to reach {tf}°C final.",
                   "es": "Temperatura del agua para llegar a {tf}°C finales."},
    # timeline — fasi (etichette brevi) e note
    "f_sforna": {"it": "SFORNA", "en": "OUT OF OVEN", "es": "SACA DEL HORNO"},
    "f_inforna": {"it": "INFORNA", "en": "INTO OVEN", "es": "AL HORNO"},
    "f_staglio": {"it": "STAGLIO", "en": "DIVIDE & SHAPE", "es": "DIVIDE Y BOLEA"},
    "f_impasto": {"it": "IMPASTO FINALE", "en": "FINAL DOUGH", "es": "MASA FINAL"},
    "f_biga": {"it": "START BIGA", "en": "START BIGA", "es": "INICIA BIGA"},
    "f_poolish": {"it": "START POOLISH", "en": "START POOLISH", "es": "INICIA POOLISH"},
    "n_pronto": {"it": "Il prodotto è pronto", "en": "The product is ready", "es": "El producto está listo"},
    "n_staglio": {"it": "Forma i panetti, poi appretto {h}",
                  "en": "Shape the dough balls, then final proof {h}",
                  "es": "Forma los bollos, luego fermentación final {h}"},
    "n_impasto": {"it": "Impasta, poi puntata {h}",
                  "en": "Mix, then bulk ferment {h}",
                  "es": "Amasa, luego fermentación en masa {h}"},
    # PR planner (CAL03): la ripartizione puntata/appretto è un valore predefinito, non una regola
    "ripartizione": {"it": "Ripartizione predefinita delle {tot} di lievitazione: puntata {pu}, appretto {ap}. È un'impostazione di partenza, non una regola: adattala al tuo impasto.",
                     "en": "Default split of the {tot} of fermentation: bulk {pu}, final proof {ap}. It's a starting setting, not a rule: adapt it to your dough.",
                     "es": "Reparto predeterminado de las {tot} de fermentación: en masa {pu}, final {ap}. Es un ajuste de partida, no una regla: adáptalo a tu masa."},
    # PR planner (CAL03): una tabella non può cominciare nel passato
    "spostata": {"it": "Per sfornare {quando} alle {ora} avresti dovuto cominciare {inizio}, che è già passato: la tabella è calcolata per sfornare {giorno} alle {ora}.",
                 "en": "To bake out {quando} at {ora} you should have started {inizio}, which has already passed: the timeline is worked out for baking out {giorno} at {ora}.",
                 "es": "Para hornear {quando} a las {ora} tendrías que haber empezado {inizio}, que ya pasó: la hoja de ruta está calculada para hornear {giorno} a las {ora}."},
    "domani": {"it": "domani", "en": "tomorrow", "es": "mañana"},
    "oggi": {"it": "oggi", "en": "today", "es": "hoy"},
    "alle_oggi": {"it": "alle {h}", "en": "at {h}", "es": "a las {h}"},
    "alle_ieri": {"it": "ieri alle {h}", "en": "yesterday at {h}", "es": "ayer a las {h}"},
    "alle_data": {"it": "il {d} alle {h}", "en": "on {d} at {h}", "es": "el {d} a las {h}"},
    "il_giorno": {"it": "il {d}", "en": "on {d}", "es": "el {d}"},
    # fase FRIGO (retard a freddo) — per gli impasti lunghi
    "f_frigo": {"it": "IN FRIGO", "en": "INTO FRIDGE", "es": "A LA NEVERA"},
    "n_frigo": {"it": "Metti la massa in frigo a {tf}°C per {h}h (maturazione a freddo). Copri bene.",
                "en": "Put the dough in the fridge at {tf}°C for {h}h (cold maturation). Cover well.",
                "es": "Mete la masa en la nevera a {tf}°C durante {h}h (maduración en frío). Cúbrela bien."},
    "n_impasto_frigo": {"it": "Impasta, puntata {h}h a temperatura ambiente, poi in frigo",
                        "en": "Mix, {h}h bulk at room temperature, then into the fridge",
                        "es": "Amasa, {h}h de masa a temperatura ambiente, luego a la nevera"},
    "n_staglio_frigo": {"it": "Tira fuori dal frigo e forma i panetti, poi appretto {h}h a temperatura ambiente",
                        "en": "Take out of the fridge and shape, then final proof {h}h at room temperature",
                        "es": "Saca de la nevera y forma los bollos, luego fermentación final {h}h a temperatura ambiente"},
    "note_frigo": {"it": "Maturazione in frigo: {pu}h a {ta}°C, poi {fr}h in frigo a {tf}°C, poi {ap}h a {ta}°C. In frigo la lievitazione rallenta circa {riduz} volte (stima di mestiere, senza fonte con pagina), quindi il lievito è più alto che se tutte le ore fossero a temperatura ambiente. Temperatura dell'acqua per arrivare a {tfin}°C finali.",
                   "en": "Cold maturation: {pu}h at {ta}°C, then {fr}h in the fridge at {tf}°C, then {ap}h at {ta}°C. In the fridge rising slows about {riduz} times (a craft estimate, with no page-cited source), so the yeast is higher than if all the hours were at room temperature. Water temperature to reach {tfin}°C final.",
                   "es": "Maduración en frío: {pu}h a {ta}°C, luego {fr}h en la nevera a {tf}°C, luego {ap}h a {ta}°C. En la nevera la fermentación se ralentiza unas {riduz} veces (estimación de oficio, sin fuente con página), por eso la levadura es más alta que si todas las horas fueran a temperatura ambiente. Temperatura del agua para llegar a {tfin}°C finales."},
    "n_biga": {"it": "Impasta la biga (16-18h a 18°C)",
               "en": "Mix the biga (16-18h at 18°C)",
               "es": "Amasa la biga (16-18h a 18°C)"},
    "n_poolish": {"it": "Prepara il poolish (12-16h a 20°C)",
                  "en": "Prepare the poolish (12-16h at 20°C)",
                  "es": "Prepara el poolish (12-16h a 20°C)"},
}

def _durata(ore):
    """2.0 -> '2 h', 1.4333 -> '1 h 26 min', 0.5 -> '30 min' (niente troncamento a ore intere)."""
    m = int(round(float(ore) * 60))
    h, mm = divmod(m, 60)
    if h and mm:
        return f"{h} h {mm} min"
    return f"{h} h" if h else f"{mm} min"


def _quando(t, rif, lang):
    """'alle 11:58' / 'ieri alle 19:58' / 'il 12/12 alle 19:58' rispetto al giorno di riferimento."""
    giorni = (rif.date() - t.date()).days
    chiave = "alle_oggi" if giorni == 0 else "alle_ieri" if giorni == 1 else "alle_data"
    return _L(STR[chiave], lang).format(h=t.strftime("%H:%M"), d=t.strftime("%d/%m"))


def _cottura_minuti(tp):
    """PR planner (CAL01): minuti di forno dalla cottura DICHIARATA dal prodotto (unica fonte),
    non dal riconoscimento per parola. '485°C, 60-90s' -> 2; '250°C, 15-20min' -> 18;
    '230°C, 40-50min' -> 45; '220°C, 20-25min' -> 23 (centro dell'intervallo, arrotondato per eccesso)."""
    import re, math
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*(?:-\s*(\d+(?:[.,]\d+)?))?\s*(s|sec|min)\b", str(tp.get("cottura", "")))
    if not m:
        return 45
    a = float(m.group(1).replace(",", ".")); b = float((m.group(2) or m.group(1)).replace(",", "."))
    centro = (a + b) / 2
    minuti = centro / 60 if m.group(3).startswith("s") else centro
    return max(1, math.ceil(minuti))


def _adesso(adesso=None):
    """PR planner (CAL03): ora di riferimento = ora locale dell'utente mandata dalla pagina
    ('YYYY-MM-DDTHH:MM'); se manca, ora di Roma (mai l'ora UTC del server)."""
    from datetime import datetime
    if adesso:
        try:
            return datetime.strptime(str(adesso)[:16], "%Y-%m-%dT%H:%M")
        except Exception:
            pass
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Europe/Rome")).replace(tzinfo=None)
    except Exception:
        return datetime.now()


APPRETTO_DEFAULT_H = 5.0   # valore predefinito (non una regola): ridotto in proporzione sotto le 7 h
PUNTATA_DEFAULT_MIN_H = 2.0


def _lievito_per_temperatura(temp_c, ore):
    """Lievito fresco % sulla farina per `ore` a `temp_c` (regola unica, CAL04). None fuori 12-32 °C."""
    return R.dose_lievito_pct([(ore, temp_c)])["pct"]

TEMP_FRIGO = R.TEMP_FRIGO_C   # °C del frigo per il retard a freddo
SOGLIA_FRIGO = 10.0     # oltre queste ore, un impasto DIRETTO non regge a temperatura ambiente: va in frigo

# CAL02: tempo e temperatura dei prefermenti (gli stessi scritti nella tabella di marcia, n_biga/n_poolish);
# il loro lievito si calcola con la stessa regola unica, non con una percentuale a parte.
PREFERMENTO_ORE_T = {"biga": (17.0, 18.0), "poolish": (14.0, 20.0)}

def _piano_fermentazione(temp_ambiente, ore, metodo):
    """Decide se la fermentazione sta tutta a temperatura ambiente o va in frigo (retard).
    Un impasto diretto lungo (>SOGLIA) non si fa a 22-24°C: stramatura. Va messo in frigo.
    Ritorna (piano, fasi). piano=None -> tutto ambiente; fasi = [(ore, temp | "frigo")] per la dose
    di lievito (regola unica; il frigo conta con la stima di mestiere R.FRIGO_FRAZIONE)."""
    if metodo != "diretto" or ore <= SOGLIA_FRIGO:
        return None, [(ore, temp_ambiente)]
    puntata = 2.0       # avvio fermentazione a temperatura ambiente
    appretto = 2.0      # risveglio e lievitazione finale fuori dal frigo
    frigo = max(1.0, ore - puntata - appretto)
    fasi = [(puntata, temp_ambiente), (frigo, "frigo"), (appretto, temp_ambiente)]
    return ({"puntata": puntata, "frigo": frigo, "appretto": appretto,
             "fattore_frigo": R.FRIGO_FRAZIONE}, fasi)

def _temp_acqua(temp_finale_voluta, temp_farina, temp_ambiente, temp_prefermento=None):
    """Temperatura dell'acqua per centrare la temperatura finale impasto: regola unica in
    regole_uniche.temp_acqua (fattore 3; fattore 4 con il prefermento, CAL12). Stima di mestiere."""
    return R.temp_acqua(temp_finale_voluta, temp_farina, temp_ambiente, temp_prefermento)

# parametri per tipo di prodotto — W e cottura sono numerici/neutri.
# CAL12: la napoletana viene dal disciplinare STG (regole_uniche.NAPOLETANA_STG, Reg. UE 97/2010):
# idratazione 55,6% (1 l d'acqua su 1,8 kg di farina), sale 2,8%, W 220-380, impasto a 25 °C.
# Prima: 62%, W 260-320, 24 °C, senza fonte. Gli altri tipi restano valori d'esempio, senza fonte.
TIPI = {
    "pizza_napoletana": {"idratazione": R.NAPOLETANA_IDRATAZIONE, "sale": R.NAPOLETANA_SALE_PCT, "olio": 0,
                         "W": R.NAPOLETANA_STG["W"], "temp_finale": R.NAPOLETANA_STG["temp_impasto_c"],
                         "cottura": R.NAPOLETANA_STG["cottura"], "fonte": R.FONTE_STG},
    "pizza_teglia":     {"idratazione": 78, "sale": 2.5, "olio": 3, "W": "320-380", "temp_finale": 24, "cottura": "250°C, 15-20min"},
    "pane":             {"idratazione": 68, "sale": 2.2, "olio": 0, "W": "260-320", "temp_finale": 24, "cottura": "230°C, 40-50min"},
    "focaccia":         {"idratazione": 80, "sale": 2.2, "olio": 5, "W": "300-340", "temp_finale": 24, "cottura": "220°C, 20-25min"},
}

# metodi prefermento (dal grounding). nome e pre_tempo localizzati.
METODI = {
    "diretto": {"nome": {"it": "Impasto diretto", "en": "Direct dough", "es": "Masa directa"}, "pre_pct": 0},
    "biga":    {"nome": {"it": "Biga", "en": "Biga", "es": "Biga"}, "pre_pct": 50, "pre_idr": 45,
                "del": {"it": "della biga", "en": "the biga", "es": "de la biga"},
                "pre_tempo": {"it": "16-18h a 18°C", "en": "16-18h at 18°C", "es": "16-18h a 18°C"}},
    "poolish": {"nome": {"it": "Poolish", "en": "Poolish", "es": "Poolish"}, "pre_pct": 30, "pre_idr": 100,
                "del": {"it": "del poolish", "en": "the poolish", "es": "del poolish"},
                "pre_tempo": {"it": "12-16h a 20°C", "en": "12-16h at 20°C", "es": "12-16h a 20°C"}},
    "madre":   {"nome": {"it": "Lievito madre", "en": "Sourdough starter", "es": "Masa madre"}, "pre_pct": 25, "pre_idr": 50,
                "pre_tempo": {"it": "8-24h secondo maturazione", "en": "8-24h depending on ripeness", "es": "8-24h según maduración"}},
}

def _timeline_inversa(ora_sfornata, metodo, ore_lievitazione, tp, lang="it", piano_frigo=None, base=None):
    """Genera la timeline oraria INVERTITA: dall'ora di sfornata a ritroso.
    'Il capolavoro' - vale l'abbonamento. Restituisce lista di tappe con orario.
    Con piano_frigo attivo, inserisce la fase FRIGO (retard a freddo).
    base = data e ora di sfornata gia' decise da progetta() (PR planner, CAL03)."""
    from datetime import timedelta
    tappe = []
    t = base
    tappe.append((t, _L(STR["f_sforna"], lang), _L(STR["n_pronto"], lang)))
    cottura_min = _cottura_minuti(tp)
    t = t - timedelta(minutes=cottura_min)
    tappe.append((t, _L(STR["f_inforna"], lang), tp.get("cottura", "")))
    if piano_frigo:
        # appretto fuori dal frigo -> FRIGO -> puntata breve a ambiente -> impasto
        ap = piano_frigo["appretto"]; fr = piano_frigo["frigo"]; pu = piano_frigo["puntata"]
        t = t - timedelta(hours=ap)
        tappe.append((t, _L(STR["f_staglio"], lang), _L(STR["n_staglio_frigo"], lang).format(h=_num(ap))))
        t = t - timedelta(hours=fr)
        tappe.append((t, _L(STR["f_frigo"], lang), _L(STR["n_frigo"], lang).format(tf=_num(TEMP_FRIGO), h=_num(fr))))
        t = t - timedelta(hours=pu)
        tappe.append((t, _L(STR["f_impasto"], lang), _L(STR["n_impasto_frigo"], lang).format(h=_num(pu))))
        tappe.reverse()
        return [{"ora": tp2[0].strftime("%d/%m %H:%M"), "fase": tp2[1], "nota": tp2[2]} for tp2 in tappe]
    appretto_h, puntata_h = _ripartizione(metodo, ore_lievitazione)
    t = t - timedelta(hours=appretto_h)
    tappe.append((t, _L(STR["f_staglio"], lang), _L(STR["n_staglio"], lang).format(h=_durata(appretto_h))))
    t = t - timedelta(hours=puntata_h)
    tappe.append((t, _L(STR["f_impasto"], lang), _L(STR["n_impasto"], lang).format(h=_durata(puntata_h))))
    if metodo == "biga":
        t = t - timedelta(hours=17)
        tappe.append((t, _L(STR["f_biga"], lang), _L(STR["n_biga"], lang)))
    elif metodo == "poolish":
        t = t - timedelta(hours=14)
        tappe.append((t, _L(STR["f_poolish"], lang), _L(STR["n_poolish"], lang)))
    tappe.reverse()
    return [{"ora": tp2[0].strftime("%d/%m %H:%M"), "fase": tp2[1], "nota": tp2[2]} for tp2 in tappe]


def _ripartizione(metodo, ore_lievitazione):
    """(appretto_h, puntata_h) a temperatura ambiente.
    Impasto diretto (PR planner, CAL03): la somma e' ESATTAMENTE la durata chiesta. Appretto 5 h e
    puntata minima 2 h sono valori predefiniti: sotto le 7 h si riducono in proporzione (5:2), non si
    impongono allungando il processo. Biga/poolish: logica invariata (regole di processo, fuori da questa PR)."""
    ore = float(ore_lievitazione)
    if metodo == "diretto" or metodo not in ("biga", "poolish"):
        soglia = APPRETTO_DEFAULT_H + PUNTATA_DEFAULT_MIN_H
        appretto = APPRETTO_DEFAULT_H if ore >= soglia else ore * APPRETTO_DEFAULT_H / soglia
        return appretto, ore - appretto
    appretto = APPRETTO_DEFAULT_H
    return appretto, max(2, ore - appretto - (18 if metodo == "biga" else 0))


def _inizio(base, metodo, ore_lievitazione, tp, piano_frigo):
    """Ora della prima tappa per una sfornata a 'base' (stessa logica della timeline)."""
    from datetime import timedelta
    t = base - timedelta(minutes=_cottura_minuti(tp))
    if piano_frigo:
        return t - timedelta(hours=piano_frigo["appretto"] + piano_frigo["frigo"] + piano_frigo["puntata"])
    ap, pu = _ripartizione(metodo, ore_lievitazione)
    t = t - timedelta(hours=ap + pu)
    if metodo == "biga":
        t = t - timedelta(hours=17)
    elif metodo == "poolish":
        t = t - timedelta(hours=14)
    return t


def progetta(tipo, n_panetti, peso_panetto, metodo="diretto", idratazione=None,
             temp_ambiente=22, temp_farina=20, ore_lievitazione=8, ora_sfornata="20:00",
             temp_finale_voluta=None, lang="it", adesso=None):
    """IL MOTORE: dato l'obiettivo, progetta il processo completo.
    Ritorna dosi + lievito + temp acqua + timeline + parametri (localizzati)."""
    if lang not in ("it", "en", "es"):
        lang = "it"
    # CAL10: nessuna correzione silenziosa. Prima panetti, peso, temperature, ore e idratazione fuori
    # dai limiti venivano cambiati senza dirlo (300 panetti -> 200, 6,5 panetti -> 6). Ora un valore
    # fuori dai limiti dello strumento (regole_uniche.LIMITI_PLANNER, scelta di prodotto) -> messaggio.
    valori = {"n_panetti": n_panetti, "peso_panetto": peso_panetto, "temp_ambiente": temp_ambiente,
              "temp_farina": temp_farina, "ore_lievitazione": ore_lievitazione}
    if idratazione not in (None, ""):
        valori["idratazione"] = idratazione
    for campo, v in valori.items():
        try:
            x = float(str(v).replace(",", "."))
        except (TypeError, ValueError):
            return {"errore": _L(STR["err_numero"], lang).format(campo=_L(STR["campo_" + campo], lang))}
        a, b = R.LIMITI_PLANNER[campo]
        if x != x or not (a <= x <= b):
            return {"errore": _L(STR["err_limite"], lang).format(campo=_L(STR["campo_" + campo], lang),
                                                                 a=_num(a), b=_num(b))}
        if campo == "n_panetti" and x != int(x):
            return {"errore": _L(STR["err_intero"], lang)}
        valori[campo] = x
    n_panetti = int(valori["n_panetti"])
    peso_panetto = valori["peso_panetto"]
    peso_panetto = int(peso_panetto) if peso_panetto == int(peso_panetto) else peso_panetto
    temp_ambiente = valori["temp_ambiente"]
    temp_farina = valori["temp_farina"]
    ore_lievitazione = valori["ore_lievitazione"]
    tp = TIPI.get(tipo, TIPI["pizza_napoletana"])
    idr = valori.get("idratazione") or tp["idratazione"]
    idr = float(idr)
    met = METODI.get(metodo, METODI["diretto"])

    # 1. FARINA TOTALE (a ritroso dal peso finale)
    peso_totale = n_panetti * peso_panetto
    denom = 1 + idr/100 + tp["sale"]/100 + tp["olio"]/100
    farina_tot = round(peso_totale / denom)
    acqua_tot = round(farina_tot * idr/100)
    sale = round(farina_tot * tp["sale"]/100, 1)
    olio = round(farina_tot * tp["olio"]/100, 1) if tp["olio"] else 0

    # 2. LIEVITO con la regola unica (regole_uniche, CAL04). Se l'impasto va in frigo (retard), il frigo
    #    conta con la stima di mestiere dichiarata: il lievito NON crolla. Fuori 12-32 °C: nessun numero.
    piano_frigo, fasi = _piano_fermentazione(temp_ambiente, ore_lievitazione, metodo)
    _dose = R.dose_lievito_pct(fasi)
    lievito_pct = _dose["pct"]
    lievito_nota = None
    if metodo == "madre":
        # CAL02 (1): con il lievito madre il lievito di birra è zero, per definizione del metodo.
        lievito_pct = 0.0
        lievito_nota = _L(STR["lievito_madre"], lang)
    elif metodo in ("biga", "poolish"):
        # CAL02 (2): niente lievito del diretto sommato a quello del prefermento.
        lievito_pct = None
        lievito_nota = _L(STR["lievito_finale"], lang).format(pre=_L(met["del"], lang))
    lievito_g = round(farina_tot * lievito_pct/100, 2) if lievito_pct is not None else None
    # CAL12, giro 2 (revisore): napoletana nelle condizioni del disciplinare (diretto, 6-8 h, 25 °C ± 10%)
    # -> il riferimento ORIGINALE della STG, «3 g di lievito per litro d'acqua», non la stima della regola
    # unica; la percentuale sulla farina non si mostra come esatta (conversione derivata, 0,15-0,17%).
    # Fuori da quelle condizioni: la stima della regola unica, dichiarata stima, con la nota sul disciplinare.
    lievito_riferimento = None
    nota_stg = None
    if tipo == "pizza_napoletana" and metodo == "diretto":
        if R.napoletana_in_condizioni_stg(ore_lievitazione, temp_ambiente):
            lievito_g = round(acqua_tot / 1000.0 * R.NAPOLETANA_LIEVITO_G_PER_LITRO, 2)
            lievito_pct = None
            lievito_riferimento = "disciplinare_stg"
            a, b = R.NAPOLETANA_LIEVITO_PCT_DERIVATO
            lievito_nota = _L(STR["lievito_stg"], lang).format(g=_num(R.NAPOLETANA_LIEVITO_G_PER_LITRO),
                                                              a=_num(a), b=_num(b))
        elif _dose["valido"]:
            lievito_riferimento = "stima_regola_unica"
            nota_stg = _L(STR["lievito_stima_non_stg"], lang)

    # 3. TEMPERATURA ACQUA
    _temp_fin = temp_finale_voluta if temp_finale_voluta else tp["temp_finale"]
    # CAL12: con biga o poolish la temperatura del prefermento entra nel conto (fattore 4)
    _t_pre = PREFERMENTO_ORE_T[metodo][1] if metodo in PREFERMENTO_ORE_T else None
    temp_acqua = _temp_acqua(_temp_fin, temp_farina, temp_ambiente, _t_pre)

    # 4. PREFERMENTO (se biga/poolish/madre)
    prefermento = None
    if met["pre_pct"] > 0:
        farina_pre = round(farina_tot * met["pre_pct"]/100)
        acqua_pre = round(farina_pre * met["pre_idr"]/100)
        lievito_pre = 0
        lievito_pre_pct = 0.0
        nota_pre = None
        if metodo in PREFERMENTO_ORE_T:
            ore_pre, t_pre = PREFERMENTO_ORE_T[metodo]
            lievito_pre_pct = R.dose_lievito_pct([(ore_pre, t_pre)])["pct"]
            if lievito_pre_pct is None:
                # giro 2 (revisore): se la regola non dà numero (fuori 12-32 °C) niente conto con None,
                # ma «da decidere al banco», come per l'impasto finale.
                lievito_pre = None
                nota_pre = _L(STR["note_fuori_pre"], lang).format(t=_num(t_pre))
            else:
                lievito_pre = round(farina_pre * lievito_pre_pct/100, 2)
                nota_pre = _L(STR["lievito_pre_nota"], lang).format(pre=_L(met["del"], lang),
                                                                    ore=_num(ore_pre), t=_num(t_pre))
        prefermento = {
            "tipo": _L(met["nome"], lang), "farina": farina_pre, "acqua": acqua_pre,
            "lievito": lievito_pre, "lievito_pct": lievito_pre_pct, "lievito_nota": nota_pre,
            "tempo": _L(met.get("pre_tempo", ""), lang),
            "farina_impasto_finale": farina_tot - farina_pre,
            "acqua_impasto_finale": acqua_tot - acqua_pre,
        }

    # 5. DATA DI SFORNATA (PR planner, CAL03): ora locale dell'utente, mai una tabella nel passato
    from datetime import timedelta
    ora_rif = _adesso(adesso)
    try:
        hh, mm = map(int, str(ora_sfornata).split(":")[:2])
        if not (0 <= hh <= 23 and 0 <= mm <= 59):
            raise ValueError
    except Exception:
        hh, mm = 20, 0
    # la sfornata chiesta e' la PROSSIMA volta che arriva quell'ora (verifica mezzanotte, revisore 14/12):
    # alle 23:50 "00:30" vuol dire stanotte; alle 23:30 "10:00" vuol dire domattina.
    base = ora_rif.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if base < ora_rif:
        base = base + timedelta(days=1)
    prossima = base
    inizio_prossima = _inizio(prossima, metodo, ore_lievitazione, tp, piano_frigo)
    giorni = 0
    while _inizio(base, metodo, ore_lievitazione, tp, piano_frigo) < ora_rif:
        base = base + timedelta(days=1); giorni += 1
    def _giorno(t):
        d = (t.date() - ora_rif.date()).days
        return _L(STR["oggi"], lang) if d == 0 else _L(STR["domani"], lang) if d == 1 else _L(STR["il_giorno"], lang).format(d=t.strftime("%d/%m"))
    avviso_orario = None
    if giorni:   # solo se la prossima sfornata non e' raggiungibile
        avviso_orario = _L(STR["spostata"], lang).format(ora=f"{hh:02d}:{mm:02d}", quando=_giorno(prossima),
                                                         inizio=_quando(inizio_prossima, ora_rif, lang), giorno=_giorno(base))
    ripartizione = None
    if not piano_frigo and metodo not in ("biga", "poolish"):
        ap, pu = _ripartizione(metodo, ore_lievitazione)
        ripartizione = _L(STR["ripartizione"], lang).format(tot=_durata(ore_lievitazione), pu=_durata(pu), ap=_durata(ap))

    return {
        "sfornata": base.strftime("%d/%m %H:%M"),
        "avviso_orario": avviso_orario,
        "ripartizione": ripartizione,
        "obiettivo": _L(STR["obiettivo"], lang).format(n=n_panetti, p=peso_panetto, W=tp.get("W", ""), idr=_num(idr)),
        "dosi": {"farina": farina_tot, "acqua": acqua_tot, "sale": sale, "olio": olio or None,
                 "lievito_fresco": lievito_g, "lievito_pct": lievito_pct, "lievito_nota": lievito_nota},
        "temperatura_acqua": temp_acqua,
        "temperatura_acqua_nota": _L(STR["acqua_regola"], lang),
        "fonte_parametri": _L(STR["fonte_stg"], lang) if tp.get("fonte") else _L(STR["fonte_esempio"], lang),
        "temp_finale_impasto": _temp_fin,
        "prefermento": prefermento,
        "cottura": tp["cottura"],
        "timeline": _timeline_inversa(ora_sfornata, metodo, ore_lievitazione, tp, lang, piano_frigo, base=base),
        "note": (lievito_nota + " " + _L(STR["acqua_nota"], lang).format(tf=_num(_temp_fin))
                 if lievito_nota else
                 _L(STR["note_fuori"], lang).format(ta=_num(temp_ambiente), tf=_num(_temp_fin))
                 if not _dose["valido"] else
                 _L(STR["note_frigo"], lang).format(
                     pu=_num(piano_frigo["puntata"]), fr=_num(piano_frigo["frigo"]),
                     ap=_num(piano_frigo["appretto"]), ta=_num(temp_ambiente), tf=_num(TEMP_FRIGO),
                     riduz=_num(round(1 / R.FRIGO_FRAZIONE)), tfin=_num(_temp_fin))
                 if piano_frigo else
                 _L(STR["note"], lang).format(ta=_num(temp_ambiente), ore=_num(ore_lievitazione), tf=_num(_temp_fin)))
                + ((" " + nota_stg) if nota_stg else ""),
        "lievito_riferimento": lievito_riferimento,
        "lievito_valido": bool(_dose["valido"]) or lievito_riferimento == "disciplinare_stg",
        "frigo": bool(piano_frigo),
        "diagnosi_disponibile": True,
    }


def ricalcola_sbalzo(temp_originale, temp_nuova, ore_rimanenti):
    """Sbalzo di temperatura al banco: quante ore restano con la nuova temperatura.
    CAL04: stessa regola unica del calcolatore, della chat e del meteo (regole_uniche.tempo_lievitazione);
    fuori 12-32 °C nessun numero. (Output in italiano: la pagina ha i suoi testi tradotti.)"""
    try:
        temp_originale = float(temp_originale); temp_nuova = float(temp_nuova); ore_rimanenti = float(ore_rimanenti)
    except (TypeError, ValueError):
        return {"errore": "temperature e ore devono essere numeri", "valido": False}
    # C3 giro 2: validazione PRIMA del modello (NaN, infinito, ore non positive)
    if not all(math.isfinite(x) for x in (temp_originale, temp_nuova, ore_rimanenti)):
        return {"errore": "temperature e ore devono essere numeri finiti", "valido": False}
    if not ore_rimanenti > 0:
        return {"errore": "le ore che restano devono essere più di zero", "valido": False}
    r = R.tempo_lievitazione(ore_rimanenti, temp_originale, temp_nuova)
    base = {"temp_originale": temp_originale, "temp_nuova": temp_nuova, "valido": r["valido"],
            "nota": r["nota"], "fonte": R.FONTE_CTMI}
    if not r["valido"]:
        base.update({"variazione_velocita_pct": None, "azione": "nessun numero: guarda l'impasto",
                     "spiegazione": r["nota"], "ore_rimanenti_ricalcolate": None})
        return base
    delta = temp_nuova - temp_originale
    fattore_velocita = R.velocita_lievito(temp_nuova) / R.velocita_lievito(temp_originale)
    variazione_pct = round((fattore_velocita - 1) * 100)
    nuove_ore = round(r["tempo_h"], 1)
    diff_minuti = round((ore_rimanenti - r["tempo_h"]) * 60)
    if delta < 0:
        azione = f"posticipa le fasi di ~{abs(diff_minuti)} minuti"
        spiega = f"Calo di {abs(delta):.0f}°C: la lievitazione ha rallentato del {abs(variazione_pct)}%."
    elif delta > 0:
        azione = f"anticipa le fasi di ~{abs(diff_minuti)} minuti"
        spiega = f"Rialzo di {delta:.0f}°C: la lievitazione ha accelerato del {variazione_pct}%."
    else:
        azione = "nessun aggiustamento necessario"
        spiega = "Temperatura invariata."
    base.update({
        "variazione_velocita_pct": variazione_pct,
        "azione": azione, "spiegazione": spiega,
        "ore_rimanenti_ricalcolate": nuove_ore,
    })
    return base
