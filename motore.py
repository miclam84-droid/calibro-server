"""
motore.py — calcoli esatti per Calibro.
Viene chiamato da app.py quando Sonnet rileva che la domanda richiede un numero calcolato.
Nessuna dipendenza esterna. Ogni funzione restituisce un dict con risultato + spiegazione.
Le regole e le costanti (lievitazione, idratazione, diluizione, caffè, vino, sour, Brix, food cost,
teglie, valori impossibili) NON stanno qui: vengono tutte da regole_uniche.py, l'unica fonte (C3).

Lingua (PR calcolatori-cal09-18): i testi del risultato escono nella lingua chiesta (it/en/es) da una
tabella fissa (TESTI), senza AI. esegui(nome, parametri, lang) oppure `with con_lingua(lang):`.
Il risultato porta "lingua": chi lo serve sa che è già nella lingua giusta.
"""
import contextlib
import contextvars
import inspect
import math
from decimal import Decimal, ROUND_HALF_UP

import regole_uniche as R

_LINGUA = contextvars.ContextVar("matter_lingua_calcoli", default="it")
LINGUE = ("it", "en", "es")


@contextlib.contextmanager
def con_lingua(lang):
    tok = _LINGUA.set(lang if lang in LINGUE else "it")
    try:
        yield
    finally:
        _LINGUA.reset(tok)


def _lang():
    return _LINGUA.get()


def _n(x, dec=1):
    """Numero per il testo: come prima in italiano (punto), uguale nelle altre lingue."""
    return f"{x:.{dec}f}"


# ── Testi del risultato, nelle tre lingue (l'italiano è quello di prima, parola per parola) ──────
TESTI = {
    # diluizione
    "dil_spieg": {"it": "Con {v0}ml totali e {dil}% di diluizione ({acqua}ml di acqua di fusione), il grado scende da {a0}% a {af}% su {vf}ml nel bicchiere.",
                  "en": "With {v0}ml in total and {dil}% dilution ({acqua}ml of melt water), the strength drops from {a0}% to {af}% over {vf}ml in the glass.",
                  "es": "Con {v0}ml en total y {dil}% de dilución ({acqua}ml de agua de fusión), la graduación baja del {a0}% al {af}% en {vf}ml en el vaso."},
    "dil_nota": {"it": R.NOTA_DILUIZIONE,
                 "en": "Dilution per technique: a rough reference with no verified source. There is no single ideal dilution: it depends on the starting strength and the technique.",
                 "es": "Dilución por técnica: referencia orientativa sin fuente verificada. No existe una dilución ideal única: depende de la graduación de partida y de la técnica."},
    "dil_fonte": {"it": R.FONTE_DILUIZIONE_PRINCIPIO + " (principio, non i numeri)",
                  "en": R.FONTE_DILUIZIONE_PRINCIPIO + " (the principle, not the numbers)",
                  "es": R.FONTE_DILUIZIONE_PRINCIPIO + " (el principio, no los números)"},
    "vol_zero": {"it": "volume totale zero", "en": "total volume is zero", "es": "volumen total cero"},
    # sour (CAL11)
    "sour_spieg": {"it": "Nel bicchiere: {abv}% di alcol, {zuc} g di zucchero e {ac} g di acido ogni 100 ml, con {dil}% di diluizione.",
                   "en": "In the glass: {abv}% alcohol, {zuc} g of sugar and {ac} g of acid per 100 ml, with {dil}% dilution.",
                   "es": "En el vaso: {abv}% de alcohol, {zuc} g de azúcar y {ac} g de ácido cada 100 ml, con {dil}% de dilución."},
    "sour_nota": {"it": "Tre conti, nessun giudizio: le zone «in equilibrio» non hanno ancora una fonte verificata. L'assaggio decide. Lo zucchero è in g/100 ml (non è un grado Brix, che è una frazione in massa). La densità dello sciroppo vale per una soluzione di solo saccarosio: con miele, glucosio o altri ingredienti il numero è approssimato.",
                  "en": "Three numbers, no verdict: the «balanced» zones don't have a verified source yet. Tasting decides. Sugar is in g/100 ml (it isn't a Brix degree, which is a mass fraction). Syrup density holds for a sucrose-only solution: with honey, glucose or other ingredients the number is approximate.",
                  "es": "Tres cuentas, ningún juicio: las zonas «en equilibrio» aún no tienen una fuente verificada. Decide la cata. El azúcar está en g/100 ml (no es un grado Brix, que es una fracción en masa). La densidad del jarabe vale para una solución de solo sacarosa: con miel, glucosa u otros ingredientes el número es aproximado."},
    "sour_fonte": {"it": "Densità dello sciroppo: " + R.FONTE_SACCAROSIO + ". Diluizione: tabella orientativa per lo shakerato.",
                   "en": "Syrup density: USDA AMS, «Appendix XV – Sucrose Conversion Table» (2025), apparent specific gravity at 20/20 °C. Dilution: rough reference table for shaken drinks.",
                   "es": "Densidad del jarabe: USDA AMS, «Appendix XV – Sucrose Conversion Table» (2025), peso específico aparente a 20/20 °C. Dilución: tabla orientativa para el batido."},
    "sour_brix_fuori": {"it": "Brix dello sciroppo oltre 80: fuori dalla tabella del saccarosio, non calcolo.",
                        "en": "Syrup Brix above 80: outside the sucrose table, no calculation.",
                        "es": "Brix del jarabe por encima de 80: fuera de la tabla de sacarosa, no calculo."},
    # idratazione (CAL06)
    "idr_interp": {"it": "Idratazione {fascia} ({idr}%).", "en": "{Fascia} hydration ({idr}%).", "es": "Hidratación {fascia} ({idr}%)."},
    "idr_spieg": {"it": "Idratazione {idr}% ({acqua}g acqua su {farina}g farina).",
                  "en": "Hydration {idr}% ({acqua}g water on {farina}g flour).",
                  "es": "Hidratación {idr}% ({acqua}g de agua sobre {farina}g de harina)."},
    "idr_nota": {"it": R.NOTA_IDRATAZIONE,
                 "en": "Craft bands (below 60% · 60–70% · 70–80% · from 80%), with no page-cited source. There's no right value for everyone: it depends on the product and the flour.",
                 "es": "Franjas de oficio (bajo 60% · 60–70% · 70–80% · desde 80%), sin fuente con página. No hay un valor correcto para todos: depende del producto y de la harina."},
    "idr_fonte": {"it": "Conto: acqua / farina × 100. Fasce: stima di mestiere.",
                  "en": "Maths: water / flour × 100. Bands: craft estimate.",
                  "es": "Cuenta: agua / harina × 100. Franjas: estimación de oficio."},
    "idr_errore_dati": {"it": "servono farina_g+acqua_g oppure peso_totale+idratazione",
                        "en": "flour and water (or total weight and hydration) are needed",
                        "es": "hacen falta harina y agua (o peso total e hidratación)"},
    "idr_errore_pt": {"it": "peso_totale/idratazione non validi", "en": "total weight/hydration not valid",
                      "es": "peso total/hidratación no válidos"},
    "farina_zero": {"it": "farina zero", "en": "flour is zero", "es": "harina cero"},
    # lievitazione (CAL04)
    "q10_caldo": {"it": "{d}°C più caldo del riferimento — lievitazione più veloce",
                  "en": "{d}°C warmer than the reference — faster rising",
                  "es": "{d}°C más cálido que la referencia — fermentación más rápida"},
    "q10_freddo": {"it": "{d}°C più freddo del riferimento — lievitazione più lenta",
                   "en": "{d}°C colder than the reference — slower rising",
                   "es": "{d}°C más frío que la referencia — fermentación más lenta"},
    "q10_uguale": {"it": "stessa temperatura di riferimento", "en": "same as the reference temperature",
                   "es": "misma temperatura de referencia"},
    "q10_spieg": {"it": "A {t}°C ({dir}), la lievitazione dura circa {tn} h invece di {tb} h a {tr}°C.",
                  "en": "At {t}°C ({dir}), rising takes about {tn} h instead of {tb} h at {tr}°C.",
                  "es": "A {t}°C ({dir}), la fermentación dura unas {tn} h en lugar de {tb} h a {tr}°C."},
    "q10_fuori": {"it": R.NOTA_FUORI_INTERVALLO,
                  "en": "Outside 12–32 °C this rule doesn't hold: no number. Watch the dough (the doubling), not the clock.",
                  "es": "Fuera de 12–32 °C esta regla no se sostiene: ningún número. Mira la masa (que doble), no el reloj."},
    "q10_orient": {"it": R.NOTA_ORIENTAMENTO,
                   "en": "It's a guide: the dough is still the judge (watch it double).",
                   "es": "Es una orientación: la masa sigue siendo el juez (mira que doble)."},
    "q10_fonte": {"it": R.FONTE_CTMI,
                  "en": "Operational reference model: CTMI (Rosso et al., J. Theor. Biol. 1993) with the baker's yeast parameters from Salvadó et al., Appl. Environ. Microbiol. 77 (2011), table 3. It describes yeast growth, not gas in the dough",
                  "es": "Modelo operativo de referencia: CTMI (Rosso y otros, J. Theor. Biol. 1993) con los parámetros de la levadura de Salvadó y otros, Appl. Environ. Microbiol. 77 (2011), tabla 3. Describe el crecimiento de la levadura, no el gas en la masa"},
    "tempo_zero": {"it": "il tempo base deve essere maggiore di zero", "en": "the base time must be greater than zero",
                   "es": "el tiempo base debe ser mayor que cero"},
    "tempo_numeri": {"it": "tempo e temperature devono essere numeri", "en": "time and temperatures must be numbers",
                     "es": "tiempo y temperaturas deben ser números"},
    "tempo_finiti": {"it": "tempo e temperature devono essere numeri finiti", "en": "time and temperatures must be finite numbers",
                     "es": "tiempo y temperaturas deben ser números finitos"},
    # caffè (CAL08)
    "caffe_ratio": {"it": "1:{r} (caffè : bevanda in tazza)", "en": "1:{r} (coffee : beverage in cup)",
                    "es": "1:{r} (café : bebida en taza)"},
    "caffe_spieg": {"it": "Resa di estrazione {ey}% con TDS {tds}% e rapporto 1:{r}.",
                    "en": "Extraction yield {ey}% with TDS {tds}% and ratio 1:{r}.",
                    "es": "Rendimiento de extracción {ey}% con TDS {tds}% y proporción 1:{r}."},
    "caffe_fonte_filtro": {"it": "{sca}: resa {e1}–{e2}%, TDS filtro {t1}–{t2}%.",
                           "en": "SCA, «Coffee Standards», §5.1 Golden Cup Standard, p. 13: yield {e1}–{e2}%, filter TDS {t1}–{t2}%.",
                           "es": "SCA, «Coffee Standards», §5.1 Golden Cup Standard, p. 13: rendimiento {e1}–{e2}%, TDS filtro {t1}–{t2}%."},
    "caffe_fonte_espresso": {"it": "{sca}: la finestra di resa {e1}–{e2}% è lo standard del filtro, per l'espresso è un riferimento. La forza dell'espresso non ha una soglia standard: giudicala in tazza.",
                             "en": "SCA, «Coffee Standards», §5.1 Golden Cup Standard, p. 13: the {e1}–{e2}% yield window is the filter standard; for espresso it's a reference. Espresso strength has no standard threshold: judge it in the cup.",
                             "es": "SCA, «Coffee Standards», §5.1 Golden Cup Standard, p. 13: la ventana de rendimiento {e1}–{e2}% es el estándar del filtro; para el espresso es una referencia. La intensidad del espresso no tiene umbral estándar: júzgala en taza."},
    "dose_zero": {"it": "dose zero", "en": "dose is zero", "es": "dosis cero"},
    # acidità
    "acid_gia": {"it": "Il succo è già a {cur}% di acidità titolabile, superiore al target di {tgt}%. L'acido citrico aggiunge acidità, non la rimuove: per abbassare l'acidità devi diluire con acqua o aggiungere un tampone basico.",
                 "en": "The juice is already at {cur}% titratable acidity, above the {tgt}% target. Citric acid adds acidity, it doesn't remove it: to lower acidity dilute with water or add a basic buffer.",
                 "es": "El zumo ya está al {cur}% de acidez titulable, por encima del objetivo del {tgt}%. El ácido cítrico añade acidez, no la quita: para bajarla diluye con agua o añade un tampón básico."},
    "acid_spieg": {"it": "Per portare {vol}ml di succo da {cur}% a {tgt}% di acidità titolabile: aggiungi {g}g di acido citrico e mescola fino a sciogliere.",
                   "en": "To bring {vol}ml of juice from {cur}% to {tgt}% titratable acidity: add {g}g of citric acid and stir until dissolved.",
                   "es": "Para llevar {vol}ml de zumo del {cur}% al {tgt}% de acidez titulable: añade {g}g de ácido cítrico y remueve hasta disolver."},
    # scalatore (CAL17)
    "scal_peso": {"it": "inserisci il peso totale dell'impasto", "en": "enter the total dough weight",
                  "es": "introduce el peso total de la masa"},
    "scal_perc": {"it": "percentuali non valide", "en": "percentages not valid", "es": "porcentajes no válidos"},
    "scal_interp": {"it": "Per {pt}g di impasto totale ti servono {f}g di farina.",
                    "en": "For {pt}g of total dough you need {f}g of flour.",
                    "es": "Para {pt}g de masa total necesitas {f}g de harina."},
    "scal_leva": {"it": "Pesa la farina esatta: tutto il resto è in percentuale su di essa.",
                  "en": "Weigh the flour exactly: everything else is a percentage of it.",
                  "es": "Pesa la harina exacta: todo lo demás es un porcentaje sobre ella."},
    "scal_spieg": {"it": "Col metodo del panettiere la farina è il 100%. Somma percentuali {s}%, quindi farina = {pt} / {s100} = {f}g.",
                   "en": "With baker's percentages flour is 100%. Percentages add up to {s}%, so flour = {pt} / {s100} = {f}g.",
                   "es": "Con el porcentaje del panadero la harina es el 100%. Los porcentajes suman {s}%, así que harina = {pt} / {s100} = {f}g."},
    "scal_nota": {"it": "Valori d'esempio, riferimenti operativi e non regole universali: acqua {a}% e sale {s}% sono stime di mestiere. Lievito FRESCO {l}%: dose di partenza, stima di mestiere (circa {o} h a {t} °C, nessuna fonte con pagina), la stessa della regola unica. Tarala al banco. Con il lievito secco la dose è diversa.",
                  "en": "Example values, operational references and not universal rules: water {a}% and salt {s}% are craft estimates. FRESH yeast {l}%: a starting dose, craft estimate (about {o} h at {t} °C, no page-cited source), the same as the single rule. Fine-tune it at the bench. With dry yeast the dose is different.",
                  "es": "Valores de ejemplo, referencias operativas y no reglas universales: agua {a}% y sal {s}% son estimaciones de oficio. Levadura FRESCA {l}%: dosis de partida, estimación de oficio (unas {o} h a {t} °C, sin fuente con página), la misma de la regla única. Ajústala en la mesa. Con levadura seca la dosis es otra."},
    # teglie (CAL16)
    "teg_interp": {"it": "La teglia nuova ({d2}) è {c}× quella attuale ({d1}).",
                   "en": "The new pan ({d2}) is {c}× the current one ({d1}).",
                   "es": "El molde nuevo ({d2}) es {c}× el actual ({d1})."},
    "teg_leva": {"it": "Moltiplica OGNI ingrediente della ricetta per {c}.",
                 "en": "Multiply EVERY ingredient in the recipe by {c}.",
                 "es": "Multiplica CADA ingrediente de la receta por {c}."},
    "teg_spieg": {"it": "Si scala per superficie: area attuale {a1}cm², area nuova {a2}cm², coefficiente {c}.",
                  "en": "Scale by surface area: current area {a1}cm², new area {a2}cm², factor {c}.",
                  "es": "Se escala por superficie: área actual {a1}cm², área nueva {a2}cm², coeficiente {c}."},
    "teg_nota": {"it": "Vale a parità di spessore dell'impasto: se vuoi uno strato più alto o più basso, il coefficiente cambia.",
                 "en": "It holds for the same dough thickness: if you want a thicker or thinner layer, the factor changes.",
                 "es": "Vale con el mismo grosor de masa: si quieres una capa más alta o más baja, el coeficiente cambia."},
    "teg_fonte": {"it": "Geometria: rettangolo = lato × lato; tonda = π × (diametro / 2)².",
                  "en": "Geometry: rectangle = side × side; round = π × (diameter / 2)².",
                  "es": "Geometría: rectángulo = lado × lado; redondo = π × (diámetro / 2)²."},
    "teg_tonda": {"it": "tonda Ø{d}", "en": "round Ø{d}", "es": "redondo Ø{d}"},
    "teg_dati": {"it": "dimensioni della teglia non valide", "en": "pan dimensions not valid",
                 "es": "medidas del molde no válidas"},
    # food cost (CAL15)
    "fc_vuoto_interp": {"it": "Elenco ingredienti vuoto.", "en": "Ingredient list is empty.", "es": "Lista de ingredientes vacía."},
    "fc_vuoto_leva": {"it": "Inserisci le materie prime e le grammature per calcolare l'incidenza reale sul piatto.",
                      "en": "Enter the raw materials and their weights to calculate the real cost share of the dish.",
                      "es": "Introduce las materias primas y los gramos para calcular la incidencia real en el plato."},
    "fc_vuoto_spieg": {"it": "Aggiungi gli ingredienti del piatto per vedere il costo delle materie prime.",
                       "en": "Add the dish's ingredients to see the raw material cost.",
                       "es": "Añade los ingredientes del plato para ver el costo de las materias primas."},
    "fc_senza_prezzo": {"it": "prezzo mancante: non è nel totale", "en": "price missing: not in the total",
                        "es": "falta el precio: no está en el total"},
    "fc_senza_quantita": {"it": "quantità mancante: non è nel totale", "en": "amount missing: not in the total",
                          "es": "falta la cantidad: no está en el total"},
    "fc_spieg_porz": {"it": "Diviso per {p} porzioni: €{c} a porzione.", "en": "Divided by {p} portions: €{c} per portion.",
                      "es": "Dividido entre {p} porciones: €{c} por porción."},
    "fc_parziale": {"it": "Totale PARZIALE: righe senza prezzo o quantità, non contate: {n} su {m}.",
                    "en": "PARTIAL total: lines without a price or amount, not counted: {n} of {m}.",
                    "es": "Total PARCIAL: líneas sin precio o cantidad, no contadas: {n} de {m}."},
    "fc_parziale_interp": {"it": "Food cost almeno {p}%: righe mancanti {n}, il numero vero è più alto.",
                           "en": "Food cost at least {p}%: missing lines {n}, the real figure is higher.",
                           "es": "Food cost de al menos {p}%: líneas que faltan {n}, la cifra real es más alta."},
    "fc_parziale_leva": {"it": "Completa prezzi e quantità che mancano: solo allora il food cost è quello vero.",
                         "en": "Fill in the missing prices and amounts: only then is the food cost the real one.",
                         "es": "Completa los precios y cantidades que faltan: solo entonces el food cost es el real."},
    # revisore 25/12: il 10% non è un'aliquota universale — dichiarata come tipica della
    # somministrazione, dipende dall'operazione, da verificare col consulente, sempre modificabile.
    "fc_fonte_iva": {"it": "IVA {i}% scorporata dal prezzo di vendita. Aliquota proposta {p}% ({f}): è quella tipica della somministrazione, non universale; l'aliquota dipende dal tipo di operazione. Verificala con il tuo consulente e cambiala se il tuo caso è diverso.",
                     "en": "VAT {i}% taken out of the selling price. Suggested Italian rate {p}% ({f}): the typical one for serving food and drink, not universal; the rate depends on the kind of transaction. Check it with your accountant and change it if your case differs.",
                     "es": "IVA {i}% descontado del precio de venta. Tipo italiano propuesto {p}% ({f}): el típico del servicio de comidas y bebidas, no universal; el tipo depende de la operación. Verifícalo con tu asesor y cámbialo si tu caso es distinto."},
    "fc_spieg": {"it": "Costo materie prime del piatto: €{c}.", "en": "Raw material cost of the dish: €{c}.",
                 "es": "Costo de materias primas del plato: €{c}."},
    "fc_basso": {"it": "Food cost {p}%: sotto il {s1}%.", "en": "Food cost {p}%: below {s1}%.",
                 "es": "Food cost {p}%: por debajo del {s1}%."},
    "fc_medio": {"it": "Food cost {p}%: tra {s1} e {s2}%.", "en": "Food cost {p}%: between {s1} and {s2}%.",
                 "es": "Food cost {p}%: entre {s1} y {s2}%."},
    "fc_alto": {"it": "Food cost {p}%: alto, dal {s2}% in su — rivedi porzioni o prezzo.",
                "en": "Food cost {p}%: high, {s2}% or more — review portions or price.",
                "es": "Food cost {p}%: alto, desde el {s2}% — revisa porciones o precio."},
    "fc_leva_basso": {"it": "Margine sano, mantieni.", "en": "Healthy margin, keep it.", "es": "Margen sano, mantenlo."},
    "fc_leva_medio": {"it": "Accettabile; puoi ottimizzare le grammature.", "en": "Acceptable; you can fine-tune the weights.",
                      "es": "Aceptable; puedes optimizar los gramos."},
    "fc_leva_alto": {"it": "Alza il prezzo o riduci il costo degli ingredienti principali.",
                     "en": "Raise the price or cut the cost of the main ingredients.",
                     "es": "Sube el precio o reduce el costo de los ingredientes principales."},
    "fc_nota": {"it": R.NOTA_FOOD_COST,
                "en": "Food cost thresholds (30% and 35%): an operational reference, a craft estimate with no page-cited source, not a universal threshold; they change with the kind of venue. The maths (cost / price × 100) is exact.",
                "es": "Umbrales del food cost (30% y 35%): referencia operativa, estimación de oficio sin fuente con página, no un umbral universal; cambian según el tipo de local. La cuenta (costo / precio × 100) es exacta."},
    "fc_basso_g": {"it": "basso", "en": "low", "es": "bajo"},
    "fc_medio_g": {"it": "medio", "en": "medium", "es": "medio"},
    "fc_alto_g": {"it": "alto", "en": "high", "es": "alto"},
    # vino (CAL05)
    "vino_temp_nv": {"it": "temperatura attuale non valida", "en": "current temperature not valid",
                     "es": "temperatura actual no válida"},
    "vino_fuori": {"it": "temperatura fuori scala: accetto da {a} a {b} °C", "en": "temperature out of range: I accept {a} to {b} °C",
                   "es": "temperatura fuera de escala: acepto de {a} a {b} °C"},
    "vino_ok": {"it": "Il vino è già in temperatura ({t}°C, obiettivo {o}°C).", "en": "The wine is already at temperature ({t}°C, target {o}°C).",
                "es": "El vino ya está a temperatura ({t}°C, objetivo {o}°C)."},
    "vino_ok_leva": {"it": "Servi subito.", "en": "Serve now.", "es": "Sirve ya."},
    "vino_raff": {"it": "Da raffreddare: {t}°C → {o}°C. In {m}, circa {min} min (stima).",
                  "en": "To chill: {t}°C → {o}°C. In the {m}, about {min} min (estimate).",
                  "es": "Para enfriar: {t}°C → {o}°C. En {m}, unos {min} min (estimación)."},
    "vino_raff_leva": {"it": "Metti la bottiglia in {m} per circa {min} minuti, poi controlla col termometro.",
                       "en": "Put the bottle in the {m} for about {min} minutes, then check with a thermometer.",
                       "es": "Pon la botella en {m} unos {min} minutos y luego compruébalo con el termómetro."},
    "vino_frigo": {"it": "Da raffreddare: {t}°C → {o}°C. In frigo ci vogliono ore, non minuti.",
                   "en": "To chill: {t}°C → {o}°C. In the fridge it takes hours, not minutes.",
                   "es": "Para enfriar: {t}°C → {o}°C. En la nevera hacen falta horas, no minutos."},
    "vino_frigo_leva": {"it": "Se hai fretta usa il secchiello con acqua e ghiaccio; altrimenti controlla col termometro.",
                        "en": "If you're in a hurry use an ice bucket with water and ice; otherwise check with a thermometer.",
                        "es": "Si tienes prisa usa la cubitera con agua y hielo; si no, compruébalo con el termómetro."},
    "vino_caldo": {"it": "Troppo freddo: {t}°C → {o}°C. Lascia salire a temperatura ambiente.",
                   "en": "Too cold: {t}°C → {o}°C. Let it warm up at room temperature.",
                   "es": "Demasiado frío: {t}°C → {o}°C. Deja que suba a temperatura ambiente."},
    "vino_caldo_leva": {"it": "Tira fuori la bottiglia prima del servizio e controlla col termometro: il tempo dipende dalla stanza.",
                        "en": "Take the bottle out before service and check with a thermometer: the time depends on the room.",
                        "es": "Saca la botella antes del servicio y compruébalo con el termómetro: el tiempo depende de la sala."},
    "vino_nota": {"it": R.NOTA_VINO,
                  "en": "Minutes: a craft estimate, with no published measurements (cooling slows down towards the end). Check with a thermometer.",
                  "es": "Minutos: estimación de oficio, sin mediciones publicadas (el enfriamiento se ralentiza hacia el final). Compruébalo con el termómetro."},
    "vino_fonte": {"it": "Minuti: stima di mestiere, senza misure pubblicate.", "en": "Minutes: craft estimate, no published measurements.",
                   "es": "Minutos: estimación de oficio, sin mediciones publicadas."},
    "vino_spieg": {"it": "Temperatura di servizio per {tipo}: {o}°C.", "en": "Serving temperature for {tipo}: {o}°C.",
                   "es": "Temperatura de servicio para {tipo}: {o}°C."},
    # Brix → grado potenziale (OIV)
    "brix_nv": {"it": "valore Brix non valido", "en": "Brix value not valid", "es": "valor Brix no válido"},
    "brix_fuori": {"it": "La tabella OIV va da {a} a {b} °Bx: fuori da qui non do un numero.",
                   "en": "The OIV table runs from {a} to {b} °Bx: outside it I give no number.",
                   "es": "La tabla OIV va de {a} a {b} °Bx: fuera de ahí no doy un número."},
    "brix_spieg": {"it": "Mosto a {b} °Bx (lettura a 20 °C): circa {z} g/l di zuccheri, grado potenziale {abv}% vol se tutto lo zucchero fermenta.",
                   "en": "Must at {b} °Bx (reading at 20 °C): about {z} g/l of sugars, potential strength {abv}% ABV if all the sugar ferments.",
                   "es": "Mosto a {b} °Bx (lectura a 20 °C): unos {z} g/l de azúcares, grado potencial {abv}% vol si fermenta todo el azúcar."},
    "brix_nota": {"it": "Vale solo per il mosto d'uva, non per succhi di altra frutta né per sciroppi. Lettura del rifrattometro a 20 °C: a un'altra temperatura va corretta (Tabella I dello stesso metodo OIV, qui non applicata). È il grado potenziale: quanto alcol se tutti gli zuccheri fermentassero, non quello che otterrai. Nessun giudizio «basso/alto»: dipende dal vino che vuoi fare.",
                  "en": "Valid only for grape must, not for other fruit juices or syrups. Refractometer reading at 20 °C: at another temperature it must be corrected (Table I of the same OIV method, not applied here). It's the potential strength: how much alcohol if all the sugars fermented, not what you'll get. No «low/high» verdict: it depends on the wine you want to make.",
                  "es": "Vale solo para mosto de uva, no para zumos de otra fruta ni jarabes. Lectura del refractómetro a 20 °C: a otra temperatura hay que corregirla (Tabla I del mismo método OIV, aquí no aplicada). Es el grado potencial: cuánto alcohol si fermentaran todos los azúcares, no el que obtendrás. Ningún juicio «bajo/alto»: depende del vino que quieras hacer."},
    "brix_fonte": {"it": R.FONTE_OIV + "; tra due righe si interpola.",
                   "en": "OIV, method OIV-MA-AS2-02 (R2012) «Evaluation of sugar by refractometry», Table II (musts), pp. 4-16; interpolated between rows.",
                   "es": "OIV, método OIV-MA-AS2-02 (R2012) «Evaluation of sugar by refractometry», Tabla II (mostos), pp. 4-16; se interpola entre filas."},
    # resa e calo
    "calo_param": {"it": "parametri non validi (peso_crudo_g, costo_kg, calo_perc)", "en": "parameters not valid (raw weight, cost, loss)",
                   "es": "parámetros no válidos (peso crudo, costo, merma)"},
    "calo_fuori": {"it": "valori fuori scala", "en": "values out of range", "es": "valores fuera de escala"},
    "calo_interp": {"it": "Da {pc}g crudi ottieni {pf}g finiti (calo {calo}%). Il costo reale sale da {c1}€/kg crudo a {c2}€/kg finito.",
                    "en": "From {pc}g raw you get {pf}g finished ({calo}% loss). The real cost rises from {c1}€/kg raw to {c2}€/kg finished.",
                    "es": "De {pc}g crudos obtienes {pf}g terminados (merma {calo}%). El costo real sube de {c1}€/kg crudo a {c2}€/kg terminado."},
    "calo_leva": {"it": "Calcola il food cost SUL peso finito, non sul crudo, o perdi margine su ogni porzione.",
                  "en": "Work out food cost ON the finished weight, not the raw one, or you lose margin on every portion.",
                  "es": "Calcula el food cost SOBRE el peso terminado, no sobre el crudo, o pierdes margen en cada porción."},
    "calo_spieg": {"it": "Il calo peso ({calo}%) concentra il costo: la stessa spesa si spalma su meno grammi venduti.",
                   "en": "Weight loss ({calo}%) concentrates the cost: the same spend is spread over fewer grams sold.",
                   "es": "La merma ({calo}%) concentra el costo: el mismo gasto se reparte en menos gramos vendidos."},
    # generici
    "non_trovato": {"it": "calcolo '{n}' non trovato. Disponibili: {l}", "en": "calculation '{n}' not found. Available: {l}",
                    "es": "cálculo '{n}' no encontrado. Disponibles: {l}"},
    "param_errati": {"it": "parametri errati per '{n}': {e}", "en": "wrong parameters for '{n}': {e}",
                     "es": "parámetros erróneos para '{n}': {e}"},
    "param_attesi": {"it": "parametri attesi: {p}", "en": "expected parameters: {p}",
                     "es": "parámetros esperados: {p}"},
}

FASCE_IDR_L = {"bassa": {"it": "bassa", "en": "low", "es": "baja"},
               "media": {"it": "media", "en": "medium", "es": "media"},
               "alta": {"it": "alta", "en": "high", "es": "alta"},
               "molto alta": {"it": "molto alta", "en": "very high", "es": "muy alta"}}
METODO_VINO_L = {"secchiello": {"it": "secchiello", "en": "ice bucket", "es": "cubitera"},
                 "frigo": {"it": "frigo", "en": "fridge", "es": "nevera"},
                 "abbattitore": {"it": "abbattitore", "en": "blast chiller", "es": "abatidor"}}
TIPO_VINO_L = {"rosso_strutturato": {"it": "rosso_strutturato", "en": "structured red", "es": "tinto estructurado"},
               "rosso_giovane": {"it": "rosso_giovane", "en": "young red", "es": "tinto joven"},
               "bianco": {"it": "bianco", "en": "white", "es": "blanco"},
               "rosato": {"it": "rosato", "en": "rosé", "es": "rosado"},
               "bollicina": {"it": "bollicina", "en": "sparkling", "es": "espumoso"},
               "dolce": {"it": "dolce", "en": "sweet", "es": "dulce"},
               "champagne": {"it": "champagne", "en": "champagne", "es": "champagne"}}


def _t(chiave, **kw):
    d = TESTI[chiave]
    s = d.get(_lang(), d["it"])
    return s.format(**kw) if kw else s


def _l(d, chiave):
    v = d.get(chiave)
    return v.get(_lang(), v["it"]) if v else chiave


def diluizione(ingredienti: list, dil_perc: float) -> dict:
    """
    ingredienti: [{"nome": str, "vol_ml": float, "abv_perc": float}, ...]
    dil_perc: percentuale di diluizione (acqua di fusione / volume iniziale). I riferimenti
    orientativi per tecnica stanno in regole_uniche.DILUIZIONE_TECNICA (CAL07).
    """
    vol0 = sum(float(i["vol_ml"]) for i in ingredienti)
    etanolo = sum(float(i["vol_ml"]) * float(i["abv_perc"]) / 100 for i in ingredienti)
    if vol0 <= 0:
        return {"errore": _t("vol_zero")}
    acqua = vol0 * dil_perc / 100
    vol_fin = vol0 + acqua
    abv0 = etanolo / vol0 * 100
    abv_fin = etanolo / vol_fin * 100
    return {
        "calcolo": "diluizione",
        "vol_iniziale_ml": round(vol0, 1),
        "abv_iniziale_perc": round(abv0, 1),
        "diluizione_perc": dil_perc,
        "acqua_fusione_ml": round(acqua, 1),
        "vol_finale_ml": round(vol_fin, 1),
        "abv_finale_perc": round(abv_fin, 1),
        "spiegazione": _t("dil_spieg", v0=_n(vol0, 0), dil=dil_perc, acqua=_n(acqua, 0), a0=_n(abv0),
                          af=_n(abv_fin), vf=_n(vol_fin, 0)),
    }


def bilanciamento_sour(spirit_vol, spirit_abv, agrume_vol, agrume_acid_perc,
                        sciroppo_vol, sciroppo_brix, dil_perc=None) -> dict:
    """I tre numeri del sour nel bicchiere: gradazione, zucchero (g/100 ml), acido (g/100 ml).
    CAL07: diluizione predefinita = shakerato della tabella unica.
    CAL11: «Brix finale» era g/100 ml, non un grado Brix → ora si chiama zucchero_g_100ml. Nessun
    verdetto «in equilibrio»: le zone (14-19 / 9-14 / 0,9-1,4) non avevano fonte. Densità dello
    sciroppo dalla tabella USDA del saccarosio (prima: formula approssimata senza fonte)."""
    spirit_vol, spirit_abv = float(spirit_vol), float(spirit_abv)
    agrume_vol, agrume_acid_perc = float(agrume_vol), float(agrume_acid_perc)
    sciroppo_vol, sciroppo_brix = float(sciroppo_vol), float(sciroppo_brix)
    if dil_perc is None:
        dil_perc = R.diluizione_tecnica("shaken")
    sub = spirit_vol + agrume_vol + sciroppo_vol
    acqua = sub * dil_perc / 100
    vf = sub + acqua
    if vf <= 0:
        return {"errore": _t("vol_zero")}
    dens = R.densita_sciroppo(sciroppo_brix)
    if dens is None:
        return {"errore": _t("sour_brix_fuori")}
    abv_fin = (spirit_vol * spirit_abv / 100) / vf * 100
    zucchero = sciroppo_vol * dens * sciroppo_brix / 100
    zuc_100 = zucchero / vf * 100
    acido_fin = (agrume_vol * agrume_acid_perc / 100) / vf * 100
    return {
        "calcolo": "bilanciamento_sour",
        "vol_finale_ml": round(vf, 1),
        "diluizione_perc": dil_perc,
        "abv_finale_perc": round(abv_fin, 1),
        "zucchero_g_100ml": round(zuc_100, 1),
        "acidita_finale_perc": round(acido_fin, 2),
        "spiegazione": _t("sour_spieg", abv=_n(abv_fin), zuc=_n(zuc_100), ac=_n(acido_fin, 2), dil=dil_perc),
        "nota": _t("sour_nota"),
        "fonte": _t("sour_fonte"),
    }


def idratazione_pane(farina_g=None, acqua_g=None, peso_totale=None, idratazione=None) -> dict:
    """Baker's % — idratazione impasto. Due modi:
    (a) dati farina_g + acqua_g -> calcola la % di idratazione;
    (b) dati peso_totale + idratazione (%) -> calcola farina e acqua (calcolo inverso).
    Così funziona con entrambi i formati che il frontend può mandare."""
    # modo (b): peso totale + % idratazione -> ricavo farina e acqua
    if (farina_g is None or acqua_g is None) and peso_totale is not None and idratazione is not None:
        try:
            _pt = float(peso_totale); _idr = float(idratazione)
            # peso_totale = farina + acqua = farina * (1 + idr/100)  -> farina = pt / (1 + idr/100)
            farina_g = _pt / (1 + _idr / 100.0)
            acqua_g = _pt - farina_g
            farina_g = round(farina_g, 1); acqua_g = round(acqua_g, 1)
        except Exception:
            return {"errore": _t("idr_errore_pt")}
    if farina_g is None or acqua_g is None:
        return {"errore": _t("idr_errore_dati")}
    farina_g = float(farina_g); acqua_g = float(acqua_g)
    if farina_g <= 0:
        return {"errore": _t("farina_zero")}
    idr = acqua_g / farina_g * 100
    # CAL06: UN solo giudizio, da UNA sola scala (regole_uniche.FASCE_IDRATAZIONE), fasce chiuse a
    # sinistra: niente uguale esatto, niente prodotti d'esempio senza fonte, niente «bersaglio».
    fascia = R.fascia_idratazione(round(idr, 1))
    fascia_l = _l(FASCE_IDR_L, fascia)
    interp = _t("idr_interp", fascia=fascia_l, Fascia=fascia_l[:1].upper() + fascia_l[1:], idr=_n(idr))
    return {
        "calcolo": "idratazione_pane",
        "farina_g": farina_g,
        "acqua_g": acqua_g,
        "idratazione_perc": round(idr, 1),
        "fascia": fascia_l,
        "interpretazione": interp,
        "nota": _t("idr_nota"),
        "fonte": _t("idr_fonte"),
        "spiegazione": _t("idr_spieg", idr=_n(idr), acqua=_n(acqua_g, 0), farina=_n(farina_g, 0)),
    }


def q10_fermentazione(tempo_base_h, temp_ref_c, temp_reale_c) -> dict:
    """Stesso impasto, altra temperatura: quanto dura la lievitazione.
    CAL04: UNA sola regola per tutta l'app, regole_uniche.tempo_lievitazione (modello CTMI con i
    parametri del lievito di Salvadó 2011), valida tra 12 e 32 °C; fuori nessun numero.
    (Il nome resta q10_fermentazione per compatibilità con la chat e le pagine.)"""
    try:
        tempo_base_h = float(tempo_base_h); temp_ref_c = float(temp_ref_c); temp_reale_c = float(temp_reale_c)
    except (TypeError, ValueError):
        return {"errore": _t("tempo_numeri")}
    # C3 giro 2 (#832): validazione PRIMA del modello: NaN e infinito non arrivano mai al CTMI
    if not all(math.isfinite(x) for x in (tempo_base_h, temp_ref_c, temp_reale_c)):
        return {"errore": _t("tempo_finiti")}
    if not tempo_base_h > 0:
        return {"errore": _t("tempo_zero")}
    r = R.tempo_lievitazione(tempo_base_h, temp_ref_c, temp_reale_c)
    out = {
        "calcolo": "q10_fermentazione",
        "tempo_base_h": tempo_base_h,
        "temp_ref_c": temp_ref_c,
        "temp_reale_c": temp_reale_c,
        "valido": r["valido"],
        "fonte": _t("q10_fonte"),
        "nota": _t("q10_orient") if r["valido"] else _t("q10_fuori"),
    }
    if not r["valido"]:
        out["tempo_previsto_h"] = None
        out["spiegazione"] = out["nota"]
        return out
    t_new = r["tempo_h"]
    delta = temp_reale_c - temp_ref_c
    if delta > 0:
        direzione = _t("q10_caldo", d=f"{abs(delta):.0f}")
    elif delta < 0:
        direzione = _t("q10_freddo", d=f"{abs(delta):.0f}")
    else:
        direzione = _t("q10_uguale")
    num = R.num_it if _lang() != "en" else (lambda x: R.num_it(x).replace(",", "."))
    out.update({
        "tempo_previsto_h": round(t_new, 1),
        "direzione": direzione,
        "spiegazione": _t("q10_spieg", t=num(temp_reale_c), dir=direzione, tn=num(round(t_new, 1)),
                          tb=num(tempo_base_h), tr=num(temp_ref_c)),
    })
    return out


_CAFFE_FILTRO = {
    ("sotto", "debole"): {"it": ("Sottoestratto e debole.", "Macina più fine: sale la resa e sale anche la forza."),
                          "en": ("Under-extracted and weak.", "Grind finer: yield goes up and so does strength."),
                          "es": ("Subextraído y débil.", "Muele más fino: sube el rendimiento y también la intensidad.")},
    ("sotto", "nel box"): {"it": ("Sottoestratto, forza nel box SCA.", "Macina più fine."),
                           "en": ("Under-extracted, strength inside the SCA box.", "Grind finer."),
                           "es": ("Subextraído, intensidad dentro del recuadro SCA.", "Muele más fino.")},
    ("sotto", "forte"): {"it": ("Sottoestratto ma forte.", "Macina più fine e usa più acqua per lo stesso caffè."),
                         "en": ("Under-extracted but strong.", "Grind finer and use more water for the same coffee."),
                         "es": ("Subextraído pero intenso.", "Muele más fino y usa más agua para el mismo café.")},
    ("dentro", "debole"): {"it": ("Resa giusta, tazza debole.", "Usa più caffè per la stessa acqua."),
                           "en": ("Right yield, weak cup.", "Use more coffee for the same water."),
                           "es": ("Rendimiento correcto, taza débil.", "Usa más café para la misma agua.")},
    ("dentro", "nel box"): {"it": ("Dentro il Golden Cup SCA: resa e forza giuste.", "Mantieni i parametri e ripeti identico."),
                            "en": ("Inside the SCA Golden Cup: right yield and strength.", "Keep the parameters and repeat exactly."),
                            "es": ("Dentro del Golden Cup SCA: rendimiento e intensidad correctos.", "Mantén los parámetros y repite igual.")},
    ("dentro", "forte"): {"it": ("Resa giusta, tazza forte.", "Usa più acqua per lo stesso caffè."),
                          "en": ("Right yield, strong cup.", "Use more water for the same coffee."),
                          "es": ("Rendimiento correcto, taza intensa.", "Usa más agua para el mismo café.")},
    ("sopra", "debole"): {"it": ("Sovraestratto e debole.", "Macina più grosso e usa più caffè per la stessa acqua."),
                          "en": ("Over-extracted and weak.", "Grind coarser and use more coffee for the same water."),
                          "es": ("Sobreextraído y débil.", "Muele más grueso y usa más café para la misma agua.")},
    ("sopra", "nel box"): {"it": ("Sovraestratto, forza nel box SCA.", "Macina più grosso."),
                           "en": ("Over-extracted, strength inside the SCA box.", "Grind coarser."),
                           "es": ("Sobreextraído, intensidad dentro del recuadro SCA.", "Muele más grueso.")},
    ("sopra", "forte"): {"it": ("Sovraestratto e forte.", "Macina più grosso e usa più acqua per lo stesso caffè."),
                         "en": ("Over-extracted and strong.", "Grind coarser and use more water for the same coffee."),
                         "es": ("Sobreextraído e intenso.", "Muele más grueso y usa más agua para el mismo café.")},
}
_CAFFE_ESPRESSO = {
    "sotto": {"it": ("Sottoestratto.", "Macina più fine."), "en": ("Under-extracted.", "Grind finer."),
              "es": ("Subextraído.", "Muele más fino.")},
    "dentro": {"it": ("Resa nella finestra {e1}–{e2}%.", "Mantieni i parametri e ripeti identico."),
               "en": ("Yield inside the {e1}–{e2}% window.", "Keep the parameters and repeat exactly."),
               "es": ("Rendimiento dentro de la ventana {e1}–{e2}%.", "Mantén los parámetros y repite igual.")},
    "sopra": {"it": ("Sovraestratto.", "Macina più grosso."), "en": ("Over-extracted.", "Grind coarser."),
              "es": ("Sobreextraído.", "Muele más grueso.")},
}


def estrazione_caffe(dose_g, bevanda_g, tds_perc, metodo="filtro") -> dict:
    """Resa di estrazione (EY%) e UN solo giudizio con UNA sola leva.
    CAL08: soglie dallo standard SCA (Coffee Standards §5.1, p. 13): resa 18-22%; TDS 1,15-1,35%
    solo per il FILTRO. Per l'espresso lo standard non dà una soglia di forza: non la giudichiamo.
    Rapporto: sempre caffè : bevanda in tazza (scritto nell'etichetta).
    CAL09: una resa oltre il 100% è impossibile (si estrarrebbe più caffè di quello messo): errore."""
    dose_g = float(dose_g); bevanda_g = float(bevanda_g); tds_perc = float(tds_perc)
    metodo = "espresso" if str(metodo or "").strip().lower() == "espresso" else "filtro"
    if dose_g <= 0:
        return {"errore": _t("dose_zero")}
    ey = bevanda_g * tds_perc / dose_g
    if ey > 100:
        return {"errore": R._tr(R.TESTI_CONTROLLI["resa_oltre_100"], _lang())}
    ratio = bevanda_g / dose_g
    if ey < R.EY_MIN:
        resa = "sotto"
    elif ey <= R.EY_MAX:
        resa = "dentro"
    else:
        resa = "sopra"
    lang = _lang()
    num = R.num_it if lang != "en" else (lambda x: R.num_it(x).replace(",", "."))
    e1, e2, t1, t2 = num(R.EY_MIN), num(R.EY_MAX), num(R.TDS_FILTRO_MIN), num(R.TDS_FILTRO_MAX)
    if metodo == "filtro":
        if tds_perc < R.TDS_FILTRO_MIN:
            forza = "debole"
        elif tds_perc <= R.TDS_FILTRO_MAX:
            forza = "nel box"
        else:
            forza = "forte"
        # Brewing Control Chart: la macinatura sposta la resa, il rapporto sposta la forza.
        interp, leva = _CAFFE_FILTRO[(resa, forza)][lang]
        fonte = _t("caffe_fonte_filtro", sca=R.FONTE_SCA, e1=e1, e2=e2, t1=t1, t2=t2)
    else:
        interp, leva = _CAFFE_ESPRESSO[resa][lang]
        interp = interp.format(e1=e1, e2=e2)
        fonte = _t("caffe_fonte_espresso", sca=R.FONTE_SCA, e1=e1, e2=e2)
    return {
        "calcolo": "estrazione_caffe",
        "metodo": metodo,
        "dose_g": dose_g,
        "bevanda_g": bevanda_g,
        "tds_perc": tds_perc,
        "ey_perc": round(ey, 1),
        "ratio": _t("caffe_ratio", r=_n(ratio)),
        "interpretazione": interp,
        "leva_azione": leva,
        "fonte": fonte,
        "spiegazione": _t("caffe_spieg", ey=_n(ey), tds=f"{tds_perc:g}", r=_n(ratio)),
    }


def pareggia_acidita(vol_ml, acido_cur_perc, acido_tgt_perc) -> dict:
    """Grammi di acido citrico da aggiungere per portare un succo al target."""
    vol_ml = float(vol_ml); acido_cur_perc = float(acido_cur_perc); acido_tgt_perc = float(acido_tgt_perc)
    if vol_ml <= 0:
        return {"errore": _t("vol_zero")}
    if acido_tgt_perc <= acido_cur_perc:
        return {
            "calcolo": "pareggia_acidita",
            "vol_ml": vol_ml,
            "acido_attuale_perc": acido_cur_perc,
            "acido_target_perc": acido_tgt_perc,
            "acido_citrico_g": 0,
            "spiegazione": _t("acid_gia", cur=f"{acido_cur_perc:g}", tgt=f"{acido_tgt_perc:g}"),
        }
    g = (acido_tgt_perc - acido_cur_perc) / 100 * vol_ml
    return {
        "calcolo": "pareggia_acidita",
        "vol_ml": vol_ml,
        "acido_attuale_perc": acido_cur_perc,
        "acido_target_perc": acido_tgt_perc,
        "acido_citrico_g": round(g, 1),
        "spiegazione": _t("acid_spieg", vol=_n(vol_ml, 0), cur=f"{acido_cur_perc:g}", tgt=f"{acido_tgt_perc:g}",
                          g=_n(g)),
    }


def scalatore_impasto(peso_totale_g=None, percentuali: dict = None, idratazione=None,
                      peso_totale=None) -> dict:
    """Scala un impasto col metodo del panettiere (farina=100%). Se non dai le percentuali, usa
    valori d'esempio dichiarati (CAL17): acqua e sale di mestiere, lievito FRESCO dalla regola unica
    (regole_uniche.LIEVITO_BASE_PCT per circa 8 h a 24 °C), non più «1%» senza dire quale lievito."""
    # accetto peso_totale o peso_totale_g
    if peso_totale_g is None and peso_totale is not None:
        peso_totale_g = peso_totale
    if peso_totale_g is None or float(peso_totale_g) <= 0:
        return {"errore": _t("scal_peso")}
    peso_totale_g = float(peso_totale_g)
    if not percentuali or not isinstance(percentuali, dict):
        percentuali = {}
    percentuali = {k: float(v) for k, v in percentuali.items() if v is not None}
    # la farina è sempre 100
    percentuali["farina"] = 100.0
    nota = None
    _altri = {k: v for k, v in percentuali.items() if k != "farina"}
    if not _altri:
        _idr = float(idratazione) if idratazione is not None else R.SCALATORE_ACQUA_PCT
        percentuali["acqua"] = _idr
        percentuali["sale"] = R.SCALATORE_SALE_PCT
        percentuali["lievito_fresco"] = R.LIEVITO_BASE_PCT
        nota = _t("scal_nota", a=f"{_idr:g}", s=f"{R.SCALATORE_SALE_PCT:g}", l=f"{R.LIEVITO_BASE_PCT:g}",
                  o=f"{R.LIEVITO_BASE_ORE:g}", t=f"{R.T_RIFERIMENTO_C:g}")
    elif idratazione is not None:
        percentuali["acqua"] = float(idratazione)
    somma_perc = sum(float(v) for v in percentuali.values())
    if somma_perc <= 0 or any(v < 0 for v in percentuali.values()):
        return {"errore": _t("scal_perc")}
    farina_g = peso_totale_g / (somma_perc / 100.0)
    grammature = {}
    for ing, perc in percentuali.items():
        grammature[ing] = round(farina_g * float(perc) / 100.0, 1)
    out = {
        "calcolo": "scalatore_impasto",
        "peso_totale_g": round(peso_totale_g, 1),
        "farina_g": round(farina_g, 1),
        "grammature": grammature,
        "interpretazione": _t("scal_interp", pt=_n(peso_totale_g, 0), f=_n(farina_g, 0)),
        "leva_azione": _t("scal_leva"),
        "spiegazione": _t("scal_spieg", s=_n(somma_perc, 0), pt=_n(peso_totale_g, 0), s100=_n(somma_perc / 100, 2),
                          f=_n(farina_g, 0)),
    }
    if nota:
        out["nota"] = nota
    return out


def _area_teglia(forma, lato_o_diametro, altro_lato, diametro):
    """cm² per una teglia rettangolare (lato × lato) o tonda (π r²). None se mancano misure."""
    if str(forma or "").strip().lower() in ("tonda", "rotonda", "round", "redondo"):
        d = diametro if diametro is not None else lato_o_diametro
        if d is None:
            return None, None
        d = float(d)
        return math.pi * (d / 2) ** 2, _t("teg_tonda", d=f"{d:g}")
    if lato_o_diametro is None or altro_lato is None:
        return None, None
    a, b = float(lato_o_diametro), float(altro_lato)
    return a * b, f"{a:g}×{b:g}"


def conversione_teglie(base1_cm=None, alt1_cm=None, base2_cm=None, alt2_cm=None,
                       forma1="rettangolare", forma2="rettangolare", diametro1_cm=None, diametro2_cm=None) -> dict:
    """Riproporziona le dosi da una teglia a un'altra, per superficie.
    CAL16: anche teglie tonde (π r²), e dichiarato che vale a parità di spessore dell'impasto."""
    area1, d1 = _area_teglia(forma1, base1_cm, alt1_cm, diametro1_cm)
    area2, d2 = _area_teglia(forma2, base2_cm, alt2_cm, diametro2_cm)
    if not area1 or not area2 or area1 <= 0 or area2 <= 0:
        return {"errore": _t("teg_dati")}
    coef = area2 / area1
    return {
        "calcolo": "conversione_teglie",
        "area_partenza_cm2": round(area1, 1),
        "area_arrivo_cm2": round(area2, 1),
        "coefficiente": round(coef, 3),
        "interpretazione": _t("teg_interp", d1=d1, d2=d2, c=_n(coef, 2)),
        "leva_azione": _t("teg_leva", c=_n(coef, 2)),
        "spiegazione": _t("teg_spieg", a1=_n(area1, 0), a2=_n(area2, 0), c=_n(coef, 2)),
        "nota": _t("teg_nota"),
        "fonte": _t("teg_fonte"),
    }


def _giudizio_food_cost(pct):
    """CAL15: UNA scala (regole_uniche), stessa per il giudizio e per la finestra del «Dove sei»."""
    f = R.fascia_food_cost(pct)
    s1, s2 = f"{R.FOOD_COST_SOGLIA_BASSA:g}", f"{R.FOOD_COST_SOGLIA_ALTA:g}"
    return f, _t("fc_" + f, p=f"{pct:g}", s1=s1, s2=s2), _t("fc_leva_" + f)


def _arr(x, dec=2):
    """Arrotondamento commerciale (metà in su) sul numero come si legge: 2,675 → 2,68.
    round() di Python lavora sul binario (2.675 → 2.67) e un conto fatto a mano non tornerebbe.
    Prima si toglie il rumore dei float a 9 decimali (2,3 ÷ 8 × 100 = 28,749999999999996 → 28,75),
    poi si arrotonda metà in su (28,75 → 28,8): come a mano."""
    q = Decimal(1).scaleb(-dec)
    pulito = Decimal(repr(float(x))).quantize(Decimal("1e-9"), rounding=ROUND_HALF_UP)
    return float(pulito.quantize(q, rounding=ROUND_HALF_UP))


def _num_o_none(v):
    if v in (None, ""):
        return None
    try:
        x = float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _bool_o_none(v):
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        return v
    t = str(v).strip().lower()
    if t in ("1", "true", "si", "sì", "yes", "inclusa", "incl"):
        return True
    if t in ("0", "false", "no", "esclusa", "escl"):
        return False
    return None


def food_cost_piatto(ingredienti: list, prezzo_vendita=None, porzioni=None, iva_inclusa=None,
                     iva_perc=None) -> dict:
    """Food cost di un piatto (CAL15 + PR food-cost-piatto).
    ingredienti: [{"nome", "quantita"|"grammi", "prezzo"|"prezzo_kg", "unita_prezzo" (kg|l|pz),
    "scarto_perc"}]. La forma di prima ({nome, grammi, prezzo_kg}) dà gli stessi numeri di prima.
    Formule (regole_uniche, sezione M): costo riga = quantità ÷ (1 − scarto%) × prezzo per unità;
    costo a porzione = somma ÷ porzioni; prezzo netto = prezzo ÷ (1 + IVA%) se IVA inclusa;
    food cost % = costo a porzione ÷ prezzo netto × 100; margine = prezzo netto − costo a porzione.
    Una riga senza prezzo (o senza quantità) non si inventa: resta fuori dal totale, che allora è
    PARZIALE e lo dice; il food cost % diventa un minimo («almeno»), senza giudizio a soglie."""
    if not ingredienti:
        return {"calcolo": "food_cost_piatto", "costo_totale": 0.0, "voci": [],
                "risultato": "0.00€",
                "interpretazione": _t("fc_vuoto_interp"),
                "leva_azione": _t("fc_vuoto_leva"),
                "spiegazione": _t("fc_vuoto_spieg")}
    costo_tot = 0.0; voci = []; senza_prezzo = 0; senza_quantita = 0
    for i in ingredienti:
        if not isinstance(i, dict):
            continue
        nome = i.get("nome", "?")
        unita = str(i.get("unita_prezzo") or "kg").strip().lower()
        if unita not in R.UNITA_PREZZO:
            unita = "kg"
        q = _num_o_none(i.get("quantita") if i.get("quantita") not in (None, "") else i.get("grammi"))
        pz = _num_o_none(i.get("prezzo") if i.get("prezzo") not in (None, "") else i.get("prezzo_kg"))
        sc = _num_o_none(i.get("scarto_perc")) or 0.0
        voce = {"nome": nome, "quantita": q, "unita_prezzo": unita}
        if unita == "kg":
            voce["grammi"] = q if q is not None else 0
        if pz is not None:
            voce["prezzo"] = pz
            if unita == "kg":
                voce["prezzo_kg"] = pz
        if sc:
            voce["scarto_perc"] = sc
        if pz is None:
            voce["costo"] = None; voce["mancante"] = "prezzo"; voce["nota"] = _t("fc_senza_prezzo")
            senza_prezzo += 1
        elif q is None or q <= 0:
            voce["costo"] = None; voce["mancante"] = "quantita"; voce["nota"] = _t("fc_senza_quantita")
            senza_quantita += 1
        else:
            base = q / 1000.0 if unita in ("kg", "l") else q
            lordo = base / (1 - sc / 100.0)          # quanto compri per avere la quantità usata
            costo = lordo * pz
            costo_tot += costo
            voce["costo"] = _arr(costo, 3)
            if sc:
                voce["quantita_acquistata"] = _arr(lordo * (1000.0 if unita in ("kg", "l") else 1.0), 1)
        voci.append(voce)
    p = _num_o_none(porzioni)
    p = p if (p is not None and p > 0) else 1.0
    costo_porz = costo_tot / p
    mancanti = senza_prezzo + senza_quantita
    out = {"calcolo": "food_cost_piatto", "costo_totale": _arr(costo_tot, 2), "voci": voci,
           "ingredienti_senza_prezzo": senza_prezzo, "ingredienti_senza_quantita": senza_quantita,
           "righe_contate": len(voci) - mancanti, "righe_totali": len(voci),
           "porzioni": int(p) if float(p).is_integer() else p,
           "costo_porzione": _arr(costo_porz, 2),
           "parziale": mancanti > 0,
           "spiegazione": _t("fc_spieg", c=f"{_arr(costo_tot, 2):.2f}")}
    if p != 1:
        out["spiegazione"] += " " + _t("fc_spieg_porz", p=f"{p:g}", c=f"{_arr(costo_porz, 2):.2f}")
    if mancanti:
        out["spiegazione"] += " " + _t("fc_parziale", n=mancanti, m=len(voci))
    pv = _num_o_none(prezzo_vendita)
    if pv is not None and pv > 0:
        iva_incl = _bool_o_none(iva_inclusa)
        netto = pv
        out["prezzo_vendita"] = pv
        if iva_incl is True:
            iva = _num_o_none(iva_perc)
            iva = R.IVA_SOMMINISTRAZIONE_PERC if iva is None else iva
            netto = pv / (1 + iva / 100.0)
            out["iva_inclusa"] = True; out["iva_perc"] = iva
            out["prezzo_netto"] = _arr(netto, 2)
            out["fonte"] = _t("fc_fonte_iva", i=f"{iva:g}", p=f"{R.IVA_SOMMINISTRAZIONE_PERC:g}",
                              f=R.FONTE_IVA_SOMMINISTRAZIONE)
        elif iva_incl is False:
            out["iva_inclusa"] = False
            out["prezzo_netto"] = _arr(netto, 2)
        pct = _arr(100 * costo_porz / netto, 1)
        marg = _arr(netto - costo_porz, 2)
        if mancanti:
            out["food_cost_perc_minimo"] = pct
            out["margine_massimo"] = marg
            out["interpretazione"] = _t("fc_parziale_interp", p=f"{pct:g}", n=mancanti)
            out["leva_azione"] = _t("fc_parziale_leva")
        else:
            out["food_cost_perc"] = pct
            out["margine_lordo"] = marg
            _f, out["interpretazione"], out["leva_azione"] = _giudizio_food_cost(pct)
        out["nota"] = _t("fc_nota")
    return out


def temperatura_servizio_vino(tipo_vino, temp_attuale_c, metodo="secchiello"):
    """VINO SALA — quanto manca alla temperatura di servizio.
    CAL05: (a) per scaldare nessuna velocità «del metodo» (il metodo serve a raffreddare);
    (b) il confronto è temperatura attuale contro obiettivo, non obiettivo contro se stesso;
    (c) temperature fuori da −5…40 °C rifiutate con un messaggio. Minuti: stima di mestiere
    (regole_uniche.VELOCITA_RAFFREDDAMENTO); in frigo nessun minuto, è un ordine di ore."""
    target = {
        "rosso_strutturato": 18, "rosso_giovane": 15, "bianco": 10,
        "rosato": 9, "bollicina": 7, "dolce": 8, "champagne": 7,
    }
    t_target = target.get((tipo_vino or "").lower().strip(), 12)
    try:
        t_att = float(str(temp_attuale_c).replace(",", "."))
    except Exception:
        return {"errore": _t("vino_temp_nv")}
    if not (R.TEMP_VINO_MIN_C <= t_att <= R.TEMP_VINO_MAX_C):
        return {"errore": _t("vino_fuori", a=f"{R.TEMP_VINO_MIN_C:g}", b=f"{R.TEMP_VINO_MAX_C:g}")}
    metodo = metodo if metodo in R.VELOCITA_RAFFREDDAMENTO else "secchiello"
    m_l = _l(METODO_VINO_L, metodo)
    delta = t_att - t_target  # se positivo va raffreddato
    tolleranza = 1.0          # convenzione di Matter: entro 1 °C dall'obiettivo è «in temperatura»
    minuti = None
    t_s = f"{t_att:.0f}"
    if abs(delta) <= tolleranza:
        interp = _t("vino_ok", t=t_s, o=t_target)
        leva = _t("vino_ok_leva")
    elif delta > 0:
        rate = R.VELOCITA_RAFFREDDAMENTO.get(metodo)
        if rate:
            minuti = round(delta / rate)
            interp = _t("vino_raff", t=t_s, o=t_target, m=m_l, min=minuti)
            leva = _t("vino_raff_leva", m=m_l, min=minuti)
        else:
            interp = _t("vino_frigo", t=t_s, o=t_target)
            leva = _t("vino_frigo_leva")
    else:
        interp = _t("vino_caldo", t=t_s, o=t_target)
        leva = _t("vino_caldo_leva")
    tipo_l = _l(TIPO_VINO_L, (tipo_vino or "").lower().strip()) if (tipo_vino or "").lower().strip() in TIPO_VINO_L else tipo_vino
    return {
        "calcolo": "temperatura_servizio_vino",
        "tipo_vino": tipo_vino, "temp_attuale_c": t_att,
        "temp_target_c": t_target, "metodo": metodo, "minuti": minuti,
        "interpretazione": interp, "leva_azione": leva,
        "fenomeno_id": "fen-ossidazione",
        "nota": _t("vino_nota"),
        "fonte": _t("vino_fonte"),
        "spiegazione": _t("vino_spieg", tipo=tipo_l, o=t_target),
        # confronto attuale contro obiettivo (CAL05 b)
        "bersaglio_min": t_target - tolleranza, "bersaglio_max": t_target + tolleranza,
        "scala_min": 0, "scala_max": 30, "valore_corrente": t_att, "unita_mirino": "°C",
        "dentro_bersaglio": abs(delta) <= tolleranza,
    }


def brix_to_abv(brix, efficienza=None):
    """VINO — grado alcolico potenziale del MOSTO dal Brix letto al rifrattometro.
    Prima: Brix × 0,59 («efficienza», senza fonte) e una finestra «nella norma» 10-14 senza fonte.
    Ora: Tabella II del metodo OIV-MA-AS2-02 (regole_uniche.OIV_MOSTO), 10-30 °Bx, interpolata;
    fuori nessun numero; nessun giudizio «basso/alto». Il parametro efficienza è ignorato (compatibilità)."""
    try:
        b = float(str(brix).replace(",", "."))
    except Exception:
        return {"errore": _t("brix_nv")}
    num = R.num_it if _lang() != "en" else (lambda x: R.num_it(x).replace(",", "."))
    r = R.alcol_potenziale_oiv(b)
    if not r["valido"]:
        return {"errore": _t("brix_fuori", a=num(R.OIV_BRIX_MIN), b=num(R.OIV_BRIX_MAX))}
    abv = round(r["abv"], 1)
    zuc = round(r["zuccheri_g_l"], 1)
    return {
        "calcolo": "brix_to_abv", "brix": b,
        "zuccheri_g_l": zuc,
        "abv_potenziale_perc": abv,
        "fenomeno_id": "fen-fermentazione-alcolica",
        "spiegazione": _t("brix_spieg", b=f"{b:g}", z=f"{zuc:g}", abv=f"{abv:g}"),
        "nota": _t("brix_nota"),
        "fonte": _t("brix_fonte"),
    }


def resa_calo_peso(peso_crudo_g, costo_kg, calo_perc, prezzo_vendita=None, porzioni=None):
    """OTTIMIZZAZIONE — Costo reale del prodotto COTTO/FINITO tenendo conto del calo peso.
    Un brasato che perde il 35% in cottura costa di più al grammo finito di quanto sembri.
    peso_crudo_g: grammi materia prima cruda. costo_kg: €/kg d'acquisto. calo_perc: % di calo in
    lavorazione (evaporazione/cottura/scarto). prezzo_vendita e porzioni opzionali per il food cost."""
    try:
        pc = float(str(peso_crudo_g).replace(",", "."))
        ck = float(str(costo_kg).replace(",", "."))
        calo = float(str(calo_perc).replace(",", "."))
    except Exception:
        return {"errore": _t("calo_param")}
    if pc <= 0 or ck < 0 or not (0 <= calo < 100):
        return {"errore": _t("calo_fuori")}
    peso_finito = pc * (1 - calo / 100.0)
    costo_totale = (pc / 1000.0) * ck
    costo_g_crudo = ck / 1000.0
    costo_g_finito = costo_totale / peso_finito if peso_finito > 0 else 0
    out = {
        "calcolo": "resa_calo_peso",
        "peso_crudo_g": round(pc, 1), "peso_finito_g": round(peso_finito, 1),
        "calo_perc": calo, "costo_totale": round(costo_totale, 2),
        "costo_g_crudo": round(costo_g_crudo, 4), "costo_g_finito": round(costo_g_finito, 4),
        "interpretazione": _t("calo_interp", pc=_n(pc, 0), pf=_n(peso_finito, 0), calo=f"{calo:g}",
                              c1=_n(costo_g_crudo * 1000, 2), c2=_n(costo_g_finito * 1000, 2)),
        "leva_azione": _t("calo_leva"),
        "fenomeno_id": "fen-evaporazione",
        "spiegazione": _t("calo_spieg", calo=f"{calo:g}"),
    }
    if porzioni:
        try:
            n = int(porzioni)
            if n > 0:
                out["costo_porzione"] = round(costo_totale / n, 2)
                out["grammi_porzione"] = round(peso_finito / n, 0)
        except Exception:
            pass
    if prezzo_vendita:
        try:
            pv = float(str(prezzo_vendita).replace(",", "."))
            if pv > 0 and porzioni:
                fc = round(100 * (costo_totale / int(porzioni)) / pv, 1)
                out["food_cost_perc"] = fc
                # CAL15: stessa scala del food cost del piatto
                out["food_cost_giudizio"] = _t("fc_" + R.fascia_food_cost(fc) + "_g")
                out["nota"] = _t("fc_nota")
        except Exception:
            pass
    return out


CALCOLI = {
    "diluizione": diluizione,
    "bilanciamento_sour": bilanciamento_sour,
    "idratazione_pane": idratazione_pane,
    "q10_fermentazione": q10_fermentazione,
    "estrazione_caffe": estrazione_caffe,
    "pareggia_acidita": pareggia_acidita,
    "scalatore_impasto": scalatore_impasto,
    "conversione_teglie": conversione_teglie,
    "food_cost_piatto": food_cost_piatto,
    "temperatura_servizio_vino": temperatura_servizio_vino,
    "brix_to_abv": brix_to_abv,
    "resa_calo_peso": resa_calo_peso,
}


def _interpreta(nome, r):
    """SPRINT 2 — Livello 3: aggiunge interpretazione + leva d'azione deterministica al risultato.
    Regole if/elif sui valori (niente AI). Ogni calcolo dice: sei dentro/fuori bersaglio e cosa fare."""
    if not isinstance(r, dict) or "errore" in r:
        return r
    try:
        if nome == "diluizione":
            # CAL07: nessun giudizio a soglie («corretta», «troppo diluito»): non esiste una diluizione
            # ideale unica. Solo i conti e la nota sulla tabella orientativa.
            r["nota"] = _t("dil_nota")
            r["fonte"] = _t("dil_fonte")
            r["fenomeno_id"] = "fen-diluizione"
        elif nome == "idratazione_pane":
            r["fenomeno_id"] = "fen-idratazione"
        elif nome == "estrazione_caffe":
            r["fenomeno_id"] = "fen-estrazione-caffe"
    except Exception:
        pass
    # FRONTEND #1 — campi per l'ago-Mirino: bersaglio, scala, valore corrente, unità.
    try:
        # CAL06/CAL07: niente finestra per idratazione e diluizione (non c'è un valore giusto per
        # tutti). CAL05: il vino porta la sua finestra (attuale contro obiettivo) dalla funzione.
        # CAL15: la finestra del food cost viene dalla stessa scala del giudizio (sotto la soglia alta).
        # Brix: nessuna finestra (la «norma 10-14» non aveva fonte).
        _RANGE = {
            "estrazione_caffe": ("ey_perc", R.EY_MIN, R.EY_MAX, 14, 26, "%"),
            "food_cost_piatto": ("food_cost_perc", 0, R.FOOD_COST_SOGLIA_ALTA, 0, 60, "%"),
        }
        if nome in _RANGE:
            _campo, _bmin, _bmax, _smin, _smax, _uni = _RANGE[nome]
            _val = r.get(_campo)
            if _val is not None:
                try:
                    _valf = float(_val)
                    r["bersaglio_min"] = _bmin
                    r["bersaglio_max"] = _bmax
                    r["scala_min"] = _smin
                    r["scala_max"] = _smax
                    r["valore_corrente"] = _valf
                    r["unita_mirino"] = _uni
                    r["dentro_bersaglio"] = (_bmin <= _valf < _bmax) if nome == "food_cost_piatto" else (_bmin <= _valf <= _bmax)
                except Exception:
                    pass
    except Exception:
        pass
    return r


def _normalizza_parametri(nome, parametri):
    """Mappa i nomi-alias che il frontend può mandare ai nomi VERI attesi dalle funzioni.
    Rende /calcola tollerante: frontend e backend non devono avere nomi identici."""
    if not isinstance(parametri, dict):
        return parametri
    p = dict(parametri)
    # alias comuni -> nome vero, per calcolatore
    _ALIAS = {
        "idratazione_pane": {"farina": "farina_g", "acqua": "acqua_g", "peso_farina": "farina_g",
                             "peso_acqua": "acqua_g", "flour": "farina_g", "water": "acqua_g"},
        "scalatore_impasto": {"peso_totale": "peso_totale_g", "peso": "peso_totale_g",
                              "totale": "peso_totale_g", "peso_impasto": "peso_totale_g",
                              "perc": "percentuali", "percentuale": "percentuali"},
        "conversione_teglie": {"base1": "base1_cm", "alt1": "alt1_cm", "base2": "base2_cm", "alt2": "alt2_cm",
                              "larghezza1": "base1_cm", "altezza1": "alt1_cm",
                              "larghezza2": "base2_cm", "altezza2": "alt2_cm",
                              "diametro1": "diametro1_cm", "diametro2": "diametro2_cm"},
        "food_cost_piatto": {"ingredienti_lista": "ingredienti", "voci": "ingredienti",
                            "prezzo": "prezzo_vendita", "prezzo_menu": "prezzo_vendita"},
        "diluizione": {"dil": "dil_perc", "diluizione": "dil_perc", "diluizione_perc": "dil_perc",
                      "ingr": "ingredienti"},
        "q10_fermentazione": {"tempo_base": "tempo_base_h", "temp_ref": "temp_ref_c", "temp_reale": "temp_reale_c",
                              "ore": "tempo_base_h", "temp_base": "temp_ref_c", "temp_nuova": "temp_reale_c"},
        "temperatura_servizio_vino": {"tipo": "tipo_vino", "vino": "tipo_vino", "temp": "temp_attuale_c",
                                     "temperatura": "temp_attuale_c", "temp_attuale": "temp_attuale_c"},
        "brix_to_abv": {"gradi_brix": "brix", "zucchero": "brix"},
        "resa_calo_peso": {"peso_crudo": "peso_crudo_g", "crudo": "peso_crudo_g",
                          "costo": "costo_kg", "costo_al_kg": "costo_kg", "calo": "calo_perc",
                          "calo_percentuale": "calo_perc"},
    }
    mappa = _ALIAS.get(nome, {})
    for alias, vero in mappa.items():
        if alias in p and vero not in p:
            p[vero] = p.pop(alias)
    return p


def esegui(nome: str, parametri: dict, lang=None) -> dict:
    """Punto unico di ingresso (pagina Calcolatori via /calcola, chat, adattatori).
    lang (it/en/es): lingua dei testi; se None, quella del contesto (con_lingua), di base italiano.
    CAL09: prima del conto, i valori impossibili per definizione → errore con messaggio; dopo il
    conto, i valori insoliti → "avvisi" (il conto resta)."""
    if lang is not None:
        with con_lingua(lang):
            return esegui(nome, parametri)
    lingua = _lang()
    fn = CALCOLI.get(nome)
    if not fn:
        return {"errore": _t("non_trovato", n=nome, l=list(CALCOLI)), "lingua": lingua}
    parametri = _normalizza_parametri(nome, parametri)
    if not isinstance(parametri, dict):
        return {"errore": _t("param_errati", n=nome, e=type(parametri).__name__), "lingua": lingua}
    msg = R.controlla_ingressi(nome, parametri, lingua)
    if msg:
        return {"errore": msg, "lingua": lingua}
    # PR errori-generici. Parametri che non corrispondono alla firma del calcolo: messaggio VOLUTO
    # per chi chiama (quali parametri servono), senza il testo dell'eccezione di Python.
    try:
        _firma = inspect.signature(fn)
        _firma.bind(**parametri)
    except TypeError:
        return {"errore": _t("param_errati", n=nome, e=_t("param_attesi", p=", ".join(_firma.parameters))),
                "lingua": lingua}
    try:
        r = fn(**parametri)
        r = _interpreta(nome, r)
    except Exception as e:
        # eccezione INATTESA durante il calcolo: al client il messaggio generico col codice di
        # riferimento; il dettaglio solo nel log del server (errori_interni)
        from errori_interni import testo_errore
        return {"errore": testo_errore(e, lang=lingua, contesto="calcolo " + str(nome)[:40]), "lingua": lingua}
    if isinstance(r, dict):
        if "errore" not in r:
            avvisi = R.avvisi_insoliti(nome, r, parametri, lingua)
            if avvisi:
                r["avvisi"] = avvisi
        r["lingua"] = lingua
    return r
