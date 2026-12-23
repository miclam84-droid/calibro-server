"""
motore.py — calcoli esatti per Calibro.
Viene chiamato da app.py quando Sonnet rileva che la domanda richiede un numero calcolato.
Nessuna dipendenza esterna. Ogni funzione restituisce un dict con risultato + spiegazione.
Le regole e le costanti (lievitazione, idratazione, diluizione, caffè, vino) NON stanno qui:
vengono tutte da regole_uniche.py, l'unica fonte (criterio di lancio C3).
"""
import math

import regole_uniche as R


def diluizione(ingredienti: list, dil_perc: float) -> dict:
    """
    ingredienti: [{"nome": str, "vol_ml": float, "abv_perc": float}, ...]
    dil_perc: percentuale di diluizione (acqua di fusione / volume iniziale). I riferimenti
    orientativi per tecnica stanno in regole_uniche.DILUIZIONE_TECNICA (CAL07).
    """
    vol0 = sum(i["vol_ml"] for i in ingredienti)
    etanolo = sum(i["vol_ml"] * i["abv_perc"] / 100 for i in ingredienti)
    if vol0 <= 0:
        return {"errore": "volume totale zero"}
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
        "spiegazione": (
            f"Con {vol0:.0f}ml totali e {dil_perc}% di diluizione ({acqua:.0f}ml di acqua di fusione), "
            f"il grado scende da {abv0:.1f}% a {abv_fin:.1f}% su {vol_fin:.0f}ml nel bicchiere."
        )
    }


def bilanciamento_sour(spirit_vol, spirit_abv, agrume_vol, agrume_acid_perc,
                        sciroppo_vol, sciroppo_brix, dil_perc=None) -> dict:
    """Bilancia un sour e dice se è in equilibrio.
    CAL07: la diluizione predefinita è quella dello shakerato della tabella unica, non un 25% a parte."""
    if dil_perc is None:
        dil_perc = R.diluizione_tecnica("shaken")
    sub = spirit_vol + agrume_vol + sciroppo_vol
    acqua = sub * dil_perc / 100
    vf = sub + acqua
    if vf <= 0:
        return {"errore": "volume zero"}
    abv_fin = (spirit_vol * spirit_abv / 100) / vf * 100
    # densità sciroppo approssimata: 1.23 per 50 Brix, 1.31 per 65 Brix
    dens = 1.0 + (sciroppo_brix / 100) * 0.46
    zucchero = sciroppo_vol * dens * sciroppo_brix / 100
    brix_fin = zucchero / vf * 100
    acido_fin = (agrume_vol * agrume_acid_perc / 100) / vf * 100
    # zone classiche sour
    ok_abv = 14 <= abv_fin <= 19
    ok_brix = 9 <= brix_fin <= 14
    ok_acid = 0.9 <= acido_fin <= 1.4
    if ok_abv and ok_brix and ok_acid:
        verdetto = "in equilibrio — i tre assi cadono nella zona classica del sour"
    else:
        fix = []
        if not ok_abv:
            fix.append("forza " + ("bassa: più distillato" if abv_fin < 14 else "alta: più diluizione"))
        if not ok_brix:
            fix.append("dolce " + ("basso: più sciroppo" if brix_fin < 9 else "alto: meno sciroppo"))
        if not ok_acid:
            fix.append("acido " + ("basso: più agrume" if acido_fin < 0.9 else "alto: meno agrume"))
        verdetto = "fuori equilibrio — " + " · ".join(fix)
    return {
        "calcolo": "bilanciamento_sour",
        "vol_finale_ml": round(vf, 1),
        "abv_finale_perc": round(abv_fin, 1),
        "brix_finale": round(brix_fin, 1),
        "acidita_finale_perc": round(acido_fin, 2),
        "verdetto": verdetto,
        "spiegazione": (
            f"Nel bicchiere: {abv_fin:.1f}% ABV, {brix_fin:.1f} Brix, {acido_fin:.2f}% acido titolabile. "
            f"Risultato: {verdetto}."
        )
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
            return {"errore": "peso_totale/idratazione non validi"}
    if farina_g is None or acqua_g is None:
        return {"errore": "servono farina_g+acqua_g oppure peso_totale+idratazione"}
    if farina_g <= 0:
        return {"errore": "farina zero"}
    idr = acqua_g / farina_g * 100
    # CAL06: UN solo giudizio, da UNA sola scala (regole_uniche.FASCE_IDRATAZIONE), fasce chiuse a
    # sinistra: niente uguale esatto, niente prodotti d'esempio senza fonte, niente «bersaglio».
    fascia = R.fascia_idratazione(round(idr, 1))
    interp = f"Idratazione {fascia} ({idr:.1f}%)."
    return {
        "calcolo": "idratazione_pane",
        "farina_g": farina_g,
        "acqua_g": acqua_g,
        "idratazione_perc": round(idr, 1),
        "fascia": fascia,
        "interpretazione": interp,
        "nota": R.NOTA_IDRATAZIONE,
        "fonte": "Conto: acqua / farina × 100. Fasce: stima di mestiere.",
        "spiegazione": f"Idratazione {idr:.1f}% ({acqua_g:.0f}g acqua su {farina_g:.0f}g farina).",
    }


def q10_fermentazione(tempo_base_h, temp_ref_c, temp_reale_c) -> dict:
    """Stesso impasto, altra temperatura: quanto dura la lievitazione.
    CAL04: UNA sola regola per tutta l'app, regole_uniche.tempo_lievitazione (modello CTMI con i
    parametri del lievito di Salvadó 2011), valida tra 12 e 32 °C; fuori nessun numero.
    (Il nome resta q10_fermentazione per compatibilità con la chat e le pagine.)"""
    try:
        tempo_base_h = float(tempo_base_h); temp_ref_c = float(temp_ref_c); temp_reale_c = float(temp_reale_c)
    except (TypeError, ValueError):
        return {"errore": "tempo e temperature devono essere numeri"}
    # C3 giro 2: validazione PRIMA del modello: NaN e infinito non arrivano mai al CTMI
    if not all(math.isfinite(x) for x in (tempo_base_h, temp_ref_c, temp_reale_c)):
        return {"errore": "tempo e temperature devono essere numeri finiti"}
    if not tempo_base_h > 0:
        return {"errore": "il tempo base deve essere maggiore di zero"}
    r = R.tempo_lievitazione(tempo_base_h, temp_ref_c, temp_reale_c)
    out = {
        "calcolo": "q10_fermentazione",
        "tempo_base_h": tempo_base_h,
        "temp_ref_c": temp_ref_c,
        "temp_reale_c": temp_reale_c,
        "valido": r["valido"],
        "fonte": R.FONTE_CTMI,
        "nota": r["nota"],
    }
    if not r["valido"]:
        out["tempo_previsto_h"] = None
        out["spiegazione"] = r["nota"]
        return out
    t_new = r["tempo_h"]
    delta = temp_reale_c - temp_ref_c
    if delta > 0:
        direzione = f"{abs(delta):.0f}°C più caldo del riferimento — lievitazione più veloce"
    elif delta < 0:
        direzione = f"{abs(delta):.0f}°C più freddo del riferimento — lievitazione più lenta"
    else:
        direzione = "stessa temperatura di riferimento"
    out.update({
        "tempo_previsto_h": round(t_new, 1),
        "direzione": direzione,
        "spiegazione": (
            f"A {R.num_it(temp_reale_c)}°C ({direzione}), la lievitazione dura circa "
            f"{R.num_it(round(t_new, 1))} h invece di {R.num_it(tempo_base_h)} h a {R.num_it(temp_ref_c)}°C."
        ),
    })
    return out


def estrazione_caffe(dose_g, bevanda_g, tds_perc, metodo="filtro") -> dict:
    """Resa di estrazione (EY%) e UN solo giudizio con UNA sola leva.
    CAL08: soglie dallo standard SCA (Coffee Standards §5.1, p. 13): resa 18-22%; TDS 1,15-1,35%
    solo per il FILTRO. Per l'espresso lo standard non dà una soglia di forza: non la giudichiamo.
    Rapporto: sempre caffè : bevanda in tazza (scritto nell'etichetta)."""
    dose_g = float(dose_g); bevanda_g = float(bevanda_g); tds_perc = float(tds_perc)
    metodo = "espresso" if str(metodo or "").strip().lower() == "espresso" else "filtro"
    if dose_g <= 0:
        return {"errore": "dose zero"}
    ey = bevanda_g * tds_perc / dose_g
    ratio = bevanda_g / dose_g
    if ey < R.EY_MIN:
        resa = "sotto"
    elif ey <= R.EY_MAX:
        resa = "dentro"
    else:
        resa = "sopra"
    if metodo == "filtro":
        if tds_perc < R.TDS_FILTRO_MIN:
            forza = "debole"
        elif tds_perc <= R.TDS_FILTRO_MAX:
            forza = "nel box"
        else:
            forza = "forte"
        # Brewing Control Chart: la macinatura sposta la resa, il rapporto sposta la forza.
        tabella = {
            ("sotto", "debole"):  ("Sottoestratto e debole.", "Macina più fine: sale la resa e sale anche la forza."),
            ("sotto", "nel box"): ("Sottoestratto, forza nel box SCA.", "Macina più fine."),
            ("sotto", "forte"):   ("Sottoestratto ma forte.", "Macina più fine e usa più acqua per lo stesso caffè."),
            ("dentro", "debole"): ("Resa giusta, tazza debole.", "Usa più caffè per la stessa acqua."),
            ("dentro", "nel box"): ("Dentro il Golden Cup SCA: resa e forza giuste.", "Mantieni i parametri e ripeti identico."),
            ("dentro", "forte"):  ("Resa giusta, tazza forte.", "Usa più acqua per lo stesso caffè."),
            ("sopra", "debole"):  ("Sovraestratto e debole.", "Macina più grosso e usa più caffè per la stessa acqua."),
            ("sopra", "nel box"): ("Sovraestratto, forza nel box SCA.", "Macina più grosso."),
            ("sopra", "forte"):   ("Sovraestratto e forte.", "Macina più grosso e usa più acqua per lo stesso caffè."),
        }
        interp, leva = tabella[(resa, forza)]
        fonte = (f"{R.FONTE_SCA}: resa {R.num_it(R.EY_MIN)}–{R.num_it(R.EY_MAX)}%, TDS filtro "
                 f"{R.num_it(R.TDS_FILTRO_MIN)}–{R.num_it(R.TDS_FILTRO_MAX)}%.")
    else:
        tabella = {
            "sotto": ("Sottoestratto.", "Macina più fine."),
            "dentro": (f"Resa nella finestra {R.num_it(R.EY_MIN)}–{R.num_it(R.EY_MAX)}%.", "Mantieni i parametri e ripeti identico."),
            "sopra": ("Sovraestratto.", "Macina più grosso."),
        }
        interp, leva = tabella[resa]
        fonte = (f"{R.FONTE_SCA}: la finestra di resa {R.num_it(R.EY_MIN)}–{R.num_it(R.EY_MAX)}% è lo standard del filtro, "
                 "per l'espresso è un riferimento. La forza dell'espresso non ha una soglia standard: giudicala in tazza.")
    return {
        "calcolo": "estrazione_caffe",
        "metodo": metodo,
        "dose_g": dose_g,
        "bevanda_g": bevanda_g,
        "tds_perc": tds_perc,
        "ey_perc": round(ey, 1),
        "ratio": f"1:{ratio:.1f} (caffè : bevanda in tazza)",
        "interpretazione": interp,
        "leva_azione": leva,
        "fonte": fonte,
        "spiegazione": f"Resa di estrazione {ey:.1f}% con TDS {tds_perc:g}% e rapporto 1:{ratio:.1f}.",
    }


def pareggia_acidita(vol_ml, acido_cur_perc, acido_tgt_perc) -> dict:
    """Grammi di acido citrico da aggiungere per portare un succo al target."""
    if vol_ml <= 0:
        return {"errore": "volume zero"}
    if acido_tgt_perc <= acido_cur_perc:
        return {
            "calcolo": "pareggia_acidita",
            "vol_ml": vol_ml,
            "acido_attuale_perc": acido_cur_perc,
            "acido_target_perc": acido_tgt_perc,
            "acido_citrico_g": 0,
            "spiegazione": (
                f"Il succo è già a {acido_cur_perc}% di acidità titolabile, "
                f"superiore al target di {acido_tgt_perc}%. "
                f"L'acido citrico aggiunge acidità, non la rimuove: "
                f"per abbassare l'acidità devi diluire con acqua o aggiungere un tampone basico."
            )
        }
    g = (acido_tgt_perc - acido_cur_perc) / 100 * vol_ml
    return {
        "calcolo": "pareggia_acidita",
        "vol_ml": vol_ml,
        "acido_attuale_perc": acido_cur_perc,
        "acido_target_perc": acido_tgt_perc,
        "acido_citrico_g": round(g, 1),
        "spiegazione": (
            f"Per portare {vol_ml:.0f}ml di succo da {acido_cur_perc}% a {acido_tgt_perc}% "
            f"di acidità titolabile: aggiungi {g:.1f}g di acido citrico e mescola fino a sciogliere."
        )
    }


# ── DISPATCHER ────────────────────────────────────────────────────────────────
def scalatore_impasto(peso_totale_g=None, percentuali: dict = None, idratazione=None,
                      peso_totale=None) -> dict:
    """Scala un impasto col metodo del panettiere (farina=100%). Se non dai le percentuali,
    usa i DEFAULT da panettiere (idratazione 65%, sale 2%, lievito 1%) così dà SEMPRE un calcolo
    utile. Puoi anche dare solo l'idratazione e regola l'acqua."""
    # accetto peso_totale o peso_totale_g
    if peso_totale_g is None and peso_totale is not None:
        peso_totale_g = peso_totale
    if peso_totale_g is None or float(peso_totale_g) <= 0:
        return {"errore": "inserisci il peso totale dell'impasto"}
    peso_totale_g = float(peso_totale_g)
    # DEFAULT DA PANETTIERE: se non arrivano percentuali sensate, le metto io.
    if not percentuali or not isinstance(percentuali, dict):
        percentuali = {}
    percentuali = {k: float(v) for k, v in percentuali.items() if v is not None}
    # la farina è sempre 100
    percentuali["farina"] = 100.0
    # se c'è solo la farina (calcolo inutile), aggiungo acqua/sale/lievito standard
    _altri = {k: v for k, v in percentuali.items() if k != "farina"}
    if not _altri:
        _idr = float(idratazione) if idratazione is not None else 65.0
        percentuali["acqua"] = _idr       # idratazione 65% default (o quella data)
        percentuali["sale"] = 2.0          # 2% sale
        percentuali["lievito"] = 1.0       # 1% lievito
    elif idratazione is not None:
        percentuali["acqua"] = float(idratazione)
    somma_perc = sum(float(v) for v in percentuali.values())
    if somma_perc <= 0:
        return {"errore": "percentuali non valide"}
    # farina = peso_totale / (somma_percentuali/100)
    farina_g = peso_totale_g / (somma_perc / 100.0)
    grammature = {}
    for ing, perc in percentuali.items():
        grammature[ing] = round(farina_g * float(perc) / 100.0, 1)
    return {
        "calcolo": "scalatore_impasto",
        "peso_totale_g": round(peso_totale_g, 1),
        "farina_g": round(farina_g, 1),
        "grammature": grammature,
        "interpretazione": f"Per {peso_totale_g:.0f}g di impasto totale ti servono {farina_g:.0f}g di farina.",
        "leva_azione": "Pesa la farina esatta: tutto il resto è in percentuale su di essa.",
        "spiegazione": (f"Col metodo del panettiere la farina è il 100%. Somma percentuali {somma_perc:.0f}%, "
                        f"quindi farina = {peso_totale_g:.0f} / {somma_perc/100:.2f} = {farina_g:.0f}g.")
    }


def conversione_teglie(base1_cm, alt1_cm, base2_cm, alt2_cm) -> dict:
    """SPRINT 2 — Riproporziona le dosi da una teglia a un'altra (per area/superficie)."""
    area1 = base1_cm * alt1_cm
    area2 = base2_cm * alt2_cm
    if area1 <= 0:
        return {"errore": "dimensioni teglia di partenza non valide"}
    coef = area2 / area1
    return {
        "calcolo": "conversione_teglie",
        "area_partenza_cm2": round(area1, 1),
        "area_arrivo_cm2": round(area2, 1),
        "coefficiente": round(coef, 3),
        "interpretazione": (f"La teglia di arrivo ({base2_cm}×{alt2_cm}) è {coef:.2f}× quella di partenza "
                            f"({base1_cm}×{alt1_cm})."),
        "leva_azione": f"Moltiplica OGNI ingrediente della ricetta per {coef:.2f}.",
        "spiegazione": (f"Si scala per superficie: area partenza {area1:.0f}cm², area arrivo {area2:.0f}cm², "
                        f"coefficiente {coef:.2f}.")
    }


def food_cost_piatto(ingredienti: list, prezzo_vendita=None) -> dict:
    """SPRINT 2 — Food cost di un piatto. ingredienti: [{"nome","grammi","prezzo_kg"}].
    Se prezzo_kg manca per una voce, la marca come da inserire (mai trattino muto)."""
    if not ingredienti:
        return {"calcolo": "food_cost_piatto", "costo_totale": 0.0, "voci": [],
                "risultato": "0.00€",
                "interpretazione": "Elenco ingredienti vuoto.",
                "leva_azione": "Inserisci le materie prime e le grammature per calcolare l'incidenza reale sul piatto.",
                "spiegazione": "Aggiungi gli ingredienti del piatto per vedere il costo delle materie prime."}
    costo_totale = 0.0; voci = []; mancanti = 0
    for i in ingredienti:
        if not isinstance(i, dict): continue
        nome = i.get("nome", "?")
        try: grammi = float(str(i.get("grammi", 0)).replace(",", "."))
        except Exception: grammi = 0
        pk = i.get("prezzo_kg")
        try: pk = float(str(pk).replace(",", ".")) if pk not in (None, "") else None
        except Exception: pk = None
        if pk is not None and grammi > 0:
            costo = (grammi / 1000.0) * pk
            costo_totale += costo
            voci.append({"nome": nome, "grammi": grammi, "prezzo_kg": pk, "costo": round(costo, 3)})
        else:
            voci.append({"nome": nome, "grammi": grammi, "costo": None,
                         "nota": "inserisci il prezzo al kg (orientativo)"})
            mancanti += 1
    costo_totale = round(costo_totale, 2)
    out = {"calcolo": "food_cost_piatto", "costo_totale": costo_totale, "voci": voci,
           "ingredienti_senza_prezzo": mancanti,
           "spiegazione": f"Costo materie prime del piatto: €{costo_totale:.2f}."}
    if prezzo_vendita:
        try:
            pv = float(prezzo_vendita)
            if pv > 0:
                pct = round(100 * costo_totale / pv, 1)
                out["prezzo_vendita"] = pv
                out["food_cost_perc"] = pct
                out["margine_lordo"] = round(pv - costo_totale, 2)
                out["interpretazione"] = (
                    f"Food cost {pct}%: " + (
                        "ottimo, sotto il 30%." if pct <= 30 else
                        "buono, sotto il 35%." if pct <= 35 else
                        "alto, sopra il 35% — rivedi porzioni o prezzo."))
                out["leva_azione"] = (
                    "Margine sano, mantieni." if pct <= 30 else
                    "Accettabile; puoi ottimizzare le grammature." if pct <= 35 else
                    "Alza il prezzo o riduci il costo degli ingredienti principali.")
        except Exception:
            pass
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
        return {"errore": "temperatura attuale non valida"}
    if not (R.TEMP_VINO_MIN_C <= t_att <= R.TEMP_VINO_MAX_C):
        return {"errore": f"temperatura fuori scala: accetto da {R.TEMP_VINO_MIN_C:g} a {R.TEMP_VINO_MAX_C:g} °C"}
    metodo = metodo if metodo in R.VELOCITA_RAFFREDDAMENTO else "secchiello"
    delta = t_att - t_target  # se positivo va raffreddato
    tolleranza = 1.0          # convenzione di Matter: entro 1 °C dall'obiettivo è «in temperatura»
    minuti = None
    if abs(delta) <= tolleranza:
        interp = f"Il vino è già in temperatura ({t_att:.0f}°C, obiettivo {t_target}°C)."
        leva = "Servi subito."
    elif delta > 0:
        rate = R.VELOCITA_RAFFREDDAMENTO.get(metodo)
        if rate:
            minuti = round(delta / rate)
            interp = f"Da raffreddare: {t_att:.0f}°C → {t_target}°C. In {metodo}, circa {minuti} min (stima)."
            leva = f"Metti la bottiglia in {metodo} per circa {minuti} minuti, poi controlla col termometro."
        else:
            interp = f"Da raffreddare: {t_att:.0f}°C → {t_target}°C. In frigo ci vogliono ore, non minuti."
            leva = "Se hai fretta usa il secchiello con acqua e ghiaccio; altrimenti controlla col termometro."
    else:
        interp = f"Troppo freddo: {t_att:.0f}°C → {t_target}°C. Lascia salire a temperatura ambiente."
        leva = "Tira fuori la bottiglia prima del servizio e controlla col termometro: il tempo dipende dalla stanza."
    return {
        "calcolo": "temperatura_servizio_vino",
        "tipo_vino": tipo_vino, "temp_attuale_c": t_att,
        "temp_target_c": t_target, "metodo": metodo, "minuti": minuti,
        "interpretazione": interp, "leva_azione": leva,
        "fenomeno_id": "fen-ossidazione",
        "nota": R.NOTA_VINO,
        "fonte": "Minuti: stima di mestiere, senza misure pubblicate.",
        "spiegazione": f"Temperatura di servizio per {tipo_vino}: {t_target}°C.",
        # confronto attuale contro obiettivo (CAL05 b)
        "bersaglio_min": t_target - tolleranza, "bersaglio_max": t_target + tolleranza,
        "scala_min": 0, "scala_max": 30, "valore_corrente": t_att, "unita_mirino": "°C",
        "dentro_bersaglio": abs(delta) <= tolleranza,
    }


def brix_to_abv(brix, efficienza=0.59):
    """VINO — grado alcolico potenziale da zuccheri. Brix → ABV potenziale.
    efficienza: fattore di conversione (0.55-0.60 tipico; 0.59 default per vinificazione)."""
    try:
        b = float(str(brix).replace(",", "."))
    except Exception:
        return {"errore": "valore Brix non valido"}
    if b < 0 or b > 40:
        return {"errore": "Brix fuori scala (0-40)"}
    abv = round(b * efficienza, 1)
    if abv < 10:
        interp = f"Grado potenziale basso ({abv}% vol): vino leggero o mosto poco maturo."
        leva = "Se vuoi più struttura, attendi maturazione o valuta arricchimento (dove consentito)."
    elif abv <= 14:
        interp = f"Grado potenziale nella norma ({abv}% vol): equilibrio classico da tavola."
        leva = "Parametri ideali per la maggior parte dei vini fermi."
    else:
        interp = f"Grado potenziale alto ({abv}% vol): vino importante/caldo, attenzione all'equilibrio."
        leva = "Bilancia con acidità adeguata; occhio all'arresto di fermentazione."
    return {
        "calcolo": "brix_to_abv", "brix": b, "efficienza": efficienza,
        "abv_potenziale_perc": abv,
        "interpretazione": interp, "leva_azione": leva,
        "fenomeno_id": "fen-fermentazione-alcolica",
        "spiegazione": (f"Gli zuccheri ({b} Brix) si convertono in alcol: ~{efficienza} punti di ABV "
                        f"per grado Brix → {abv}% vol potenziale a fermentazione completa."),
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
        return {"errore": "parametri non validi (peso_crudo_g, costo_kg, calo_perc)"}
    if pc <= 0 or ck < 0 or not (0 <= calo < 100):
        return {"errore": "valori fuori scala"}
    peso_finito = pc * (1 - calo / 100.0)
    costo_totale = (pc / 1000.0) * ck
    costo_g_crudo = ck / 1000.0
    costo_g_finito = costo_totale / peso_finito if peso_finito > 0 else 0
    out = {
        "calcolo": "resa_calo_peso",
        "peso_crudo_g": round(pc, 1), "peso_finito_g": round(peso_finito, 1),
        "calo_perc": calo, "costo_totale": round(costo_totale, 2),
        "costo_g_crudo": round(costo_g_crudo, 4), "costo_g_finito": round(costo_g_finito, 4),
        "interpretazione": (f"Da {pc:.0f}g crudi ottieni {peso_finito:.0f}g finiti (calo {calo:.0f}%). "
                            f"Il costo reale sale da {costo_g_crudo*1000:.2f}€/kg crudo a "
                            f"{costo_g_finito*1000:.2f}€/kg finito."),
        "leva_azione": "Calcola il food cost SUL peso finito, non sul crudo, o perdi margine su ogni porzione.",
        "fenomeno_id": "fen-evaporazione",
        "spiegazione": (f"Il calo peso ({calo:.0f}%) concentra il costo: la stessa spesa si spalma su "
                        f"meno grammi venduti."),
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
                out["food_cost_giudizio"] = ("ottimo" if fc <= 30 else "buono" if fc <= 35 else "alto")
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
            r["nota"] = R.NOTA_DILUIZIONE
            r["fonte"] = R.FONTE_DILUIZIONE_PRINCIPIO + " (principio, non i numeri)"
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
        _RANGE = {
            "estrazione_caffe": ("ey_perc", R.EY_MIN, R.EY_MAX, 14, 26, "%"),
            "food_cost_piatto": ("food_cost_perc", 25, 33, 0, 60, "%"),
            "brix_to_abv":      ("abv_potenziale_perc", 10, 14, 5, 20, "% vol"),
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
                    r["dentro_bersaglio"] = (_bmin <= _valf <= _bmax)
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
                              "larghezza2": "base2_cm", "altezza2": "alt2_cm"},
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


def esegui(nome: str, parametri: dict) -> dict:
    """Punto unico di ingresso. Chiamato da app.py con nome calcolo e parametri."""
    fn = CALCOLI.get(nome)
    if not fn:
        return {"errore": f"calcolo '{nome}' non trovato. Disponibili: {list(CALCOLI)}"}
    parametri = _normalizza_parametri(nome, parametri)
    try:
        r = fn(**parametri)
        return _interpreta(nome, r)
    except TypeError as e:
        return {"errore": f"parametri errati per '{nome}': {e}"}
    except Exception as e:
        return {"errore": str(e)}
