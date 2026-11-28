# motore_panificazione.py - il MOTORE OPERATIVO Panificazione Pro.
# Non un calcolatore (divisione), ma un motore: parte dall'OBIETTIVO, progetta il PROCESSO.
# Formule dal grounding verificato (Hamelman, Modernist Bread). Il differenziatore vs MasterBiga.
# Output localizzato: it (default), en, es. Le etichette del frontend restano in _L; qui si traducono
# i VALORI e le note generati dal motore (obiettivo, metodo, timeline, note), prima solo in italiano.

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
    "note": {"it": "Lievito calcolato per {ta}°C ambiente / {ore}h (Hamelman: ×3 ogni 9°C). A temperatura più alta serve meno lievito. Temperatura acqua per centrare {tf}°C finali.",
             "en": "Yeast worked out for {ta}°C ambient / {ore}h (Hamelman: ×3 every 9°C). Warmer means less yeast. Water temperature to hit {tf}°C final.",
             "es": "Levadura calculada para {ta}°C ambiente / {ore}h (Hamelman: ×3 cada 9°C). Con más calor, menos levadura. Temperatura del agua para alcanzar {tf}°C finales."},
    # timeline — fasi (etichette brevi) e note
    "f_sforna": {"it": "SFORNA", "en": "OUT OF OVEN", "es": "SACA DEL HORNO"},
    "f_inforna": {"it": "INFORNA", "en": "INTO OVEN", "es": "AL HORNO"},
    "f_staglio": {"it": "STAGLIO", "en": "DIVIDE & SHAPE", "es": "DIVIDE Y BOLEA"},
    "f_impasto": {"it": "IMPASTO FINALE", "en": "FINAL DOUGH", "es": "MASA FINAL"},
    "f_biga": {"it": "START BIGA", "en": "START BIGA", "es": "INICIA BIGA"},
    "f_poolish": {"it": "START POOLISH", "en": "START POOLISH", "es": "INICIA POOLISH"},
    "n_pronto": {"it": "Il prodotto è pronto", "en": "The product is ready", "es": "El producto está listo"},
    "n_staglio": {"it": "Forma i panetti, poi appretto {h}h",
                  "en": "Shape the dough balls, then final proof {h}h",
                  "es": "Forma los bollos, luego fermentación final {h}h"},
    "n_impasto": {"it": "Impasta, poi puntata {h}h",
                  "en": "Mix, then bulk ferment {h}h",
                  "es": "Amasa, luego fermentación en masa {h}h"},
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
    "note_frigo": {"it": "Maturazione in frigo: {pu}h a {ta}°C, poi {fr}h in frigo a {tf}°C, poi {ap}h a {ta}°C. Il freddo rallenta la fermentazione ~{riduz}× (a {tf}°C), quindi il lievito è PIÙ alto che a sola temperatura ambiente, non più basso. Temperatura acqua per centrare {tfin}°C finali.",
                   "en": "Cold maturation: {pu}h at {ta}°C, then {fr}h in the fridge at {tf}°C, then {ap}h at {ta}°C. Cold slows fermentation ~{riduz}× (at {tf}°C), so yeast is HIGHER than at room temperature only, not lower. Water temperature to hit {tfin}°C final.",
                   "es": "Maduración en frío: {pu}h a {ta}°C, luego {fr}h en la nevera a {tf}°C, luego {ap}h a {ta}°C. El frío ralentiza la fermentación ~{riduz}× (a {tf}°C), por eso la levadura es MÁS alta que solo a temperatura ambiente, no más baja. Temperatura del agua para alcanzar {tfin}°C finales."},
    "n_biga": {"it": "Impasta la biga (16-18h a 18°C)",
               "en": "Mix the biga (16-18h at 18°C)",
               "es": "Amasa la biga (16-18h a 18°C)"},
    "n_poolish": {"it": "Prepara il poolish (12-16h a 20°C)",
                  "en": "Prepare the poolish (12-16h at 20°C)",
                  "es": "Prepara el poolish (12-16h a 20°C)"},
}

def _lievito_per_temperatura(temp_c, ore, base_pct=0.3):
    """Lievito fresco % sulla farina, calcolato sulla temperatura (Hamelman: fermentazione x3 ogni 9°C).
    Base: 0.3% per ~8h a 24°C. Aggiusta per temperatura e tempo reali."""
    delta = temp_c - 24.0
    fattore_temp = 3.0 ** (delta / 9.0)  # >1 se più caldo (serve meno lievito → divido)
    fattore_tempo = 8.0 / max(ore, 1)
    lievito = base_pct / fattore_temp * fattore_tempo
    return max(0.01, round(lievito, 3))

TEMP_FRIGO = 4.0        # °C del frigo per il retard a freddo
SOGLIA_FRIGO = 10.0     # oltre queste ore, un impasto DIRETTO non regge a temperatura ambiente: va in frigo

def _piano_fermentazione(temp_ambiente, ore, metodo):
    """Decide se la fermentazione sta tutta a temperatura ambiente o va in frigo (retard).
    Un impasto diretto lungo (>SOGLIA) non si fa a 22-24°C: stramatura. Va messo in frigo.
    Ritorna (piano, ore_effettive_ambiente). piano=None -> tutto ambiente (modello attuale);
    altrimenti dict con le fasi. ore_effettive = ore ambiente-equivalenti per calcolare il lievito:
    il freddo conta poco (fattore Hamelman a 4°C), quindi il lievito NON va spinto a zero."""
    if metodo != "diretto" or ore <= SOGLIA_FRIGO:
        return None, ore
    puntata = 2.0       # avvio fermentazione a temperatura ambiente
    appretto = 2.0      # risveglio e lievitazione finale fuori dal frigo
    frigo = max(1.0, ore - puntata - appretto)
    fattore_frigo = 3.0 ** ((TEMP_FRIGO - temp_ambiente) / 9.0)   # <1: a 4°C la fermentazione è molto lenta
    ore_eff = puntata + appretto + frigo * fattore_frigo
    return ({"puntata": puntata, "frigo": frigo, "appretto": appretto,
             "fattore_frigo": fattore_frigo, "ore_eff": round(ore_eff, 1)}, ore_eff)

def _temp_acqua(temp_finale_voluta, temp_farina, temp_ambiente, calore_impasto=6):
    """Temperatura dell'acqua per centrare la temperatura finale impasto.
    Regola classica: TempAcqua = (TempFinale × 3) - TempFarina - TempAmbiente - CaloreImpastamento."""
    ta = (temp_finale_voluta * 3) - temp_farina - temp_ambiente - calore_impasto
    return round(ta, 1)

# parametri per tipo di prodotto (dal grounding) — W e cottura sono numerici/neutri
TIPI = {
    "pizza_napoletana": {"idratazione": 62, "sale": 2.8, "olio": 0, "W": "260-320", "temp_finale": 24, "cottura": "485°C, 60-90s"},
    "pizza_teglia":     {"idratazione": 78, "sale": 2.5, "olio": 3, "W": "320-380", "temp_finale": 24, "cottura": "250°C, 15-20min"},
    "pane":             {"idratazione": 68, "sale": 2.2, "olio": 0, "W": "260-320", "temp_finale": 24, "cottura": "230°C, 40-50min"},
    "focaccia":         {"idratazione": 80, "sale": 2.2, "olio": 5, "W": "300-340", "temp_finale": 24, "cottura": "220°C, 20-25min"},
}

# metodi prefermento (dal grounding). nome e pre_tempo localizzati.
METODI = {
    "diretto": {"nome": {"it": "Impasto diretto", "en": "Direct dough", "es": "Masa directa"}, "pre_pct": 0},
    "biga":    {"nome": {"it": "Biga", "en": "Biga", "es": "Biga"}, "pre_pct": 50, "pre_idr": 45, "pre_lievito": 1,
                "pre_tempo": {"it": "16-18h a 18°C", "en": "16-18h at 18°C", "es": "16-18h a 18°C"}},
    "poolish": {"nome": {"it": "Poolish", "en": "Poolish", "es": "Poolish"}, "pre_pct": 30, "pre_idr": 100, "pre_lievito": 0.8,
                "pre_tempo": {"it": "12-16h a 20°C", "en": "12-16h at 20°C", "es": "12-16h a 20°C"}},
    "madre":   {"nome": {"it": "Lievito madre", "en": "Sourdough starter", "es": "Masa madre"}, "pre_pct": 25, "pre_idr": 50, "pre_lievito": 0,
                "pre_tempo": {"it": "8-24h secondo maturazione", "en": "8-24h depending on ripeness", "es": "8-24h según maduración"}},
}

def _timeline_inversa(ora_sfornata, metodo, ore_lievitazione, tp, lang="it", piano_frigo=None):
    """Genera la timeline oraria INVERTITA: dall'ora di sfornata a ritroso.
    'Il capolavoro' - vale l'abbonamento. Restituisce lista di tappe con orario.
    Con piano_frigo attivo, inserisce la fase FRIGO (retard a freddo)."""
    from datetime import datetime, timedelta
    try:
        h, m = map(int, ora_sfornata.split(":"))
        base = datetime.now().replace(hour=h, minute=m, second=0, microsecond=0)
    except Exception:
        base = datetime.now().replace(hour=20, minute=0, second=0, microsecond=0)
    tappe = []
    t = base
    tappe.append((t, _L(STR["f_sforna"], lang), _L(STR["n_pronto"], lang)))
    cottura_min = 2 if "pizza" in str(tp) else 45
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
    appretto_h = 5
    t = t - timedelta(hours=appretto_h)
    tappe.append((t, _L(STR["f_staglio"], lang), _L(STR["n_staglio"], lang).format(h=appretto_h)))
    puntata_h = max(2, ore_lievitazione - appretto_h - (18 if metodo == "biga" else 0))
    t = t - timedelta(hours=puntata_h)
    tappe.append((t, _L(STR["f_impasto"], lang), _L(STR["n_impasto"], lang).format(h=int(puntata_h))))
    if metodo == "biga":
        t = t - timedelta(hours=17)
        tappe.append((t, _L(STR["f_biga"], lang), _L(STR["n_biga"], lang)))
    elif metodo == "poolish":
        t = t - timedelta(hours=14)
        tappe.append((t, _L(STR["f_poolish"], lang), _L(STR["n_poolish"], lang)))
    tappe.reverse()
    return [{"ora": tp2[0].strftime("%d/%m %H:%M"), "fase": tp2[1], "nota": tp2[2]} for tp2 in tappe]


def progetta(tipo, n_panetti, peso_panetto, metodo="diretto", idratazione=None,
             temp_ambiente=22, temp_farina=20, ore_lievitazione=8, ora_sfornata="20:00",
             temp_finale_voluta=None, lang="it"):
    """IL MOTORE: dato l'obiettivo, progetta il processo completo.
    Ritorna dosi + lievito + temp acqua + timeline + parametri (localizzati)."""
    if lang not in ("it", "en", "es"):
        lang = "it"
    n_panetti = max(1, min(int(n_panetti), 200))
    peso_panetto = max(20, min(int(peso_panetto), 2000))
    temp_ambiente = max(5, min(float(temp_ambiente), 40))
    temp_farina = max(0, min(float(temp_farina), 40))
    ore_lievitazione = max(1, min(float(ore_lievitazione), 120))
    tp = TIPI.get(tipo, TIPI["pizza_napoletana"])
    idr = idratazione or tp["idratazione"]
    idr = max(40, min(float(idr), 100))
    met = METODI.get(metodo, METODI["diretto"])

    # 1. FARINA TOTALE (a ritroso dal peso finale)
    peso_totale = n_panetti * peso_panetto
    denom = 1 + idr/100 + tp["sale"]/100 + tp["olio"]/100
    farina_tot = round(peso_totale / denom)
    acqua_tot = round(farina_tot * idr/100)
    sale = round(farina_tot * tp["sale"]/100, 1)
    olio = round(farina_tot * tp["olio"]/100, 1) if tp["olio"] else 0

    # 2. LIEVITO sulla temperatura (Hamelman). Se l'impasto va in frigo (retard), il lievito si
    #    calcola sulle ore AMBIENTE-EQUIVALENTI: il freddo conta poco, quindi il lievito NON crolla.
    piano_frigo, ore_eff = _piano_fermentazione(temp_ambiente, ore_lievitazione, metodo)
    lievito_pct = _lievito_per_temperatura(temp_ambiente, ore_eff)
    lievito_g = round(farina_tot * lievito_pct/100, 2)

    # 3. TEMPERATURA ACQUA
    _temp_fin = temp_finale_voluta if temp_finale_voluta else tp["temp_finale"]
    temp_acqua = _temp_acqua(_temp_fin, temp_farina, temp_ambiente)

    # 4. PREFERMENTO (se biga/poolish/madre)
    prefermento = None
    if met["pre_pct"] > 0:
        farina_pre = round(farina_tot * met["pre_pct"]/100)
        acqua_pre = round(farina_pre * met["pre_idr"]/100)
        lievito_pre = round(farina_pre * met.get("pre_lievito", 0)/100, 2)
        prefermento = {
            "tipo": _L(met["nome"], lang), "farina": farina_pre, "acqua": acqua_pre,
            "lievito": lievito_pre, "tempo": _L(met.get("pre_tempo", ""), lang),
            "farina_impasto_finale": farina_tot - farina_pre,
            "acqua_impasto_finale": acqua_tot - acqua_pre,
        }

    return {
        "obiettivo": _L(STR["obiettivo"], lang).format(n=n_panetti, p=peso_panetto, W=tp.get("W", ""), idr=_num(idr)),
        "dosi": {"farina": farina_tot, "acqua": acqua_tot, "sale": sale, "olio": olio or None,
                 "lievito_fresco": lievito_g, "lievito_pct": lievito_pct},
        "temperatura_acqua": temp_acqua,
        "temp_finale_impasto": _temp_fin,
        "prefermento": prefermento,
        "cottura": tp["cottura"],
        "timeline": _timeline_inversa(ora_sfornata, metodo, ore_lievitazione, tp, lang, piano_frigo),
        "note": (_L(STR["note_frigo"], lang).format(
                     pu=_num(piano_frigo["puntata"]), fr=_num(piano_frigo["frigo"]),
                     ap=_num(piano_frigo["appretto"]), ta=_num(temp_ambiente), tf=_num(TEMP_FRIGO),
                     riduz=max(2, round(1 / piano_frigo["fattore_frigo"])), tfin=tp["temp_finale"])
                 if piano_frigo else
                 _L(STR["note"], lang).format(ta=_num(temp_ambiente), ore=_num(ore_lievitazione), tf=tp["temp_finale"])),
        "frigo": bool(piano_frigo),
        "diagnosi_disponibile": True,
    }


def ricalcola_sbalzo(temp_originale, temp_nuova, ore_rimanenti):
    """La KILLER FEATURE: dato uno sbalzo di temperatura, ricalcola l'aggiustamento della timeline.
    La chat usa questa quando l'utente segnala un cambio di temperatura al banco.
    (Output in italiano: lo consuma la chat, che poi riformula nella lingua dell'utente.)"""
    delta = temp_nuova - temp_originale
    fattore_velocita = 3.0 ** (delta / 9.0)
    variazione_pct = round((fattore_velocita - 1) * 100)
    nuove_ore = round(ore_rimanenti / fattore_velocita, 1)
    diff_minuti = round((ore_rimanenti - nuove_ore) * 60)
    if delta < 0:
        azione = f"posticipa le fasi di ~{abs(diff_minuti)} minuti"
        spiega = f"Calo di {abs(delta):.0f}°C: la fermentazione ha rallentato del {abs(variazione_pct)}%."
    elif delta > 0:
        azione = f"anticipa le fasi di ~{abs(diff_minuti)} minuti"
        spiega = f"Rialzo di {delta:.0f}°C: la fermentazione ha accelerato del {variazione_pct}%."
    else:
        azione = "nessun aggiustamento necessario"
        spiega = "Temperatura invariata."
    return {
        "temp_originale": temp_originale, "temp_nuova": temp_nuova,
        "variazione_velocita_pct": variazione_pct,
        "azione": azione, "spiegazione": spiega,
        "ore_rimanenti_ricalcolate": nuove_ore,
    }
