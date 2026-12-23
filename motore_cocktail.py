# motore_cocktail.py - MOTORE OPERATIVO Cocktail Pro.
# Parte dall'obiettivo (drink, gradazione voluta), calcola diluizione + ghiaccio + tecnica.
# Diluizione per tecnica: dalla tabella UNICA regole_uniche.DILUIZIONE_TECNICA (CAL07), riferimento
# orientativo senza fonte verificata e senza attribuzione ad autori (registro 14/12).
# Output localizzato: it (default), en, es. Le etichette del frontend restano in _L; qui si traducono
# i VALORI e le note generati dal motore, che prima restavano in italiano anche a UI inglese/spagnola.

import regole_uniche as R

# diluizione per tecnica (% acqua di fusione sul volume prima del ghiaccio): dalla tabella unica
TECNICHE = {
    "stirred": {"diluizione": R.diluizione_tecnica("stirred"),
                "nome": {"it": "Miscelato", "en": "Stirred", "es": "Removido"},
                "quando": {"it": "drink alcolici puliti (Martini, Negroni, Manhattan)",
                           "en": "clean spirit-forward drinks (Martini, Negroni, Manhattan)",
                           "es": "tragos espirituosos limpios (Martini, Negroni, Manhattan)"}},
    "shaken": {"diluizione": R.diluizione_tecnica("shaken"),
               "nome": {"it": "Shakerato", "en": "Shaken", "es": "Batido"},
               "quando": {"it": "drink con agrumi/albume/sciroppi (Daiquiri, Sour)",
                          "en": "drinks with citrus/egg white/syrups (Daiquiri, Sour)",
                          "es": "tragos con cítricos/clara/jarabes (Daiquiri, Sour)"}},
    "thrown": {"diluizione": R.diluizione_tecnica("thrown"),
               "nome": {"it": "Lanciato", "en": "Thrown", "es": "Lanzado"},
               "quando": {"it": "via di mezzo, aera senza schiuma (Bloody Mary)",
                          "en": "a middle ground, aerates without foam (Bloody Mary)",
                          "es": "término medio, airea sin espuma (Bloody Mary)"}},
    "built": {"diluizione": R.diluizione_tecnica("built"),
              "nome": {"it": "Costruito nel bicchiere", "en": "Built in the glass", "es": "Construido en el vaso"},
              "quando": {"it": "highball con soda (Gin Tonic)",
                         "en": "highballs with soda (Gin & Tonic)",
                         "es": "highballs con soda (Gin Tonic)"}},
}

# Fragmenti traducibili (template .format). Una sola fonte per lingua, niente numeri a memoria.
STR = {
    "obiettivo": {"it": "{V}ml a {g}% vol · tecnica {tec}",
                  "en": "{V}ml at {g}% ABV · {tec} technique",
                  "es": "{V}ml al {g}% vol · técnica {tec}"},
    "parte_alcolica": {"it": "~{x}ml (distillati/liquori a {G}%)",
                       "en": "~{x}ml (spirits/liqueurs at {G}%)",
                       "es": "~{x}ml (destilados/licores al {G}%)"},
    "altri_ingredienti": {"it": "~{x}ml (succhi, sciroppi, modificanti a bassa gradazione)",
                          "en": "~{x}ml (juices, syrups, low-proof modifiers)",
                          "es": "~{x}ml (zumos, jarabes, modificadores de baja graduación)"},
    "acqua": {"it": "~{x}ml (dal ghiaccio, NON aggiunta)",
              "en": "~{x}ml (from the ice, NOT added)",
              "es": "~{x}ml (del hielo, NO añadida)"},
    "volume_finale": {"it": "{V}ml", "en": "{V}ml", "es": "{V}ml"},
    "err_numero": {"it": "Volume e gradazioni devono essere numeri.", "en": "Volume and strengths must be numbers.",
                   "es": "Volumen y graduaciones deben ser números."},
    "err_volume": {"it": "Il volume finale va da {a} a {b} ml (limite dello strumento): non lo cambio da solo.",
                   "en": "The final volume must be between {a} and {b} ml (the tool's limit): I won't change it for you.",
                   "es": "El volumen final va de {a} a {b} ml (límite de la herramienta): no lo cambio por mi cuenta."},
    "err_grad": {"it": "{campo}: una gradazione sta tra 0 e 100% vol.", "en": "{campo}: a strength is between 0 and 100% ABV.",
                 "es": "{campo}: una graduación está entre 0 y 100% vol."},
    "err_grad_ingr": {"it": "La gradazione dei distillati deve essere maggiore di 0 e al massimo 100% vol.",
                      "en": "The spirits' strength must be above 0 and at most 100% ABV.",
                      "es": "La graduación de los destilados debe ser mayor que 0 y como máximo 100% vol."},
    "campo_grad_voluta": {"it": "Gradazione voluta", "en": "Target strength", "es": "Graduación deseada"},
    "grad_vol": {"it": "{g}% vol", "en": "{g}% ABV", "es": "{g}% vol"},
    "grad_pre": {"it": "~{g}% vol", "en": "~{g}% ABV", "es": "~{g}% vol"},
    "grad_nota": {"it": "Costruisci il mix non diluito a ~{pre}% vol: la diluizione ({dil}%) lo porta al {g}% finale. L'alcol puro non cambia con la diluizione (si aggiunge solo acqua).",
                  "en": "Build the undiluted mix at ~{pre}% ABV: dilution ({dil}%) brings it to the final {g}%. Pure alcohol doesn't change with dilution (only water is added).",
                  "es": "Construye la mezcla sin diluir a ~{pre}% vol: la dilución ({dil}%) la lleva al {g}% final. El alcohol puro no cambia con la dilución (solo se añade agua)."},
    "ghiaccio": {"it": "Cubi grandi e freddi (-18°C) per stirred: diluiscono meno e più lento. Ghiaccio piccolo/umido = diluizione incontrollata.",
                 "en": "Large, cold cubes (-18°C) for stirred: they dilute less and more slowly. Small/wet ice = uncontrolled dilution.",
                 "es": "Cubos grandes y fríos (-18°C) para stirred: diluyen menos y más lento. Hielo pequeño/húmedo = dilución incontrolada."},
    "note": {"it": "Diluizione {dil}%: riferimento orientativo per questa tecnica, senza fonte verificata. Non esiste una diluizione ideale unica: dipende dalla gradazione di partenza e dalla tecnica. Assaggia e misura.",
             "en": "Dilution {dil}%: a rough reference for this technique, with no verified source. There is no single ideal dilution: it depends on the starting strength and the technique. Taste and measure.",
             "es": "Dilución {dil}%: referencia orientativa para esta técnica, sin fuente verificada. No existe una dilución ideal única: depende de la graduación de partida y de la técnica. Prueba y mide."},
    "punto_critico": {"it": "La gradazione finale dipende dalla diluizione. Stesso drink, tecnica diversa = drink diverso.",
                      "en": "The final strength depends on dilution. Same drink, different technique = different drink.",
                      "es": "La graduación final depende de la dilución. Mismo trago, técnica distinta = trago distinto."},
    "avviso": {"it": "A {g}% vol il drink sarebbe quasi tutto distillato e la diluizione del {dil}% non basta a scendere: con distillati al {G}% e tecnica {tec} la gradazione pratica massima è ~{gmax}% vol. Alza la gradazione dei distillati o abbassa quella voluta.",
               "en": "At {g}% ABV the drink would be almost all spirit and {dil}% dilution isn't enough to bring it down: with spirits at {G}% and a {tec} technique the practical maximum is ~{gmax}% ABV. Raise the spirit strength or lower the target.",
               "es": "Al {g}% vol el trago sería casi todo destilado y la dilución del {dil}% no basta para bajar: con destilados al {G}% y técnica {tec} la graduación práctica máxima es ~{gmax}% vol. Sube la graduación de los destilados o baja la deseada."},
}

def _L(d, lang):
    """Ritorna la stringa nella lingua richiesta, fallback su italiano."""
    return d.get(lang, d["it"]) if isinstance(d, dict) else d

def _num(x):
    """22.0 -> '22', 22.5 -> '22.5' (niente .0 inutili negli output)."""
    x = round(float(x), 1)
    return str(int(x)) if x == int(x) else str(x)

def progetta_cocktail(volume_finale_ml=90, gradazione_voluta=22, tecnica="stirred", gradazione_ingredienti=40, lang="it"):
    """Progetta il cocktail: dato il volume e la gradazione voluta, calcola le proporzioni + diluizione."""
    if lang not in ("it", "en", "es"):
        lang = "it"
    # CAL10: nessuna correzione silenziosa. Prima il volume veniva troncato (90,5 -> 90) e limitato a
    # 10-2000 ml, la gradazione voluta tagliata a 0-96 e quella dei distillati ALZATA a 5% senza dirlo.
    # Ora: un valore fuori dai limiti (regole_uniche.LIMITI_COCKTAIL: scelta di prodotto) o impossibile
    # per definizione (una gradazione sta tra 0 e 100) -> messaggio, nessun conto.
    def _err(chiave, **kw):
        return {"errore": _L(STR[chiave], lang).format(**kw)}
    try:
        volume_finale_ml = float(volume_finale_ml)
        gradazione_voluta = float(gradazione_voluta)
        gradazione_ingredienti = float(gradazione_ingredienti)
    except (TypeError, ValueError):
        return _err("err_numero")
    vmin, vmax = R.LIMITI_COCKTAIL["volume_finale_ml"]
    if not (vmin <= volume_finale_ml <= vmax):
        return _err("err_volume", a=_num(vmin), b=_num(vmax))
    if not (0 <= gradazione_voluta <= 100):
        return _err("err_grad", campo=_L(STR["campo_grad_voluta"], lang))
    if not (0 < gradazione_ingredienti <= 100):
        return _err("err_grad_ingr")
    t = TECNICHE.get(tecnica, TECNICHE["stirred"])
    dil = t["diluizione"]
    tec_nome = _L(t["nome"], lang)
    # volume di alcol prima della diluizione (a ritroso dalla gradazione voluta)
    volume_pre_dil = round(volume_finale_ml / (1 + dil/100))
    alcol_ml = round(volume_finale_ml * gradazione_voluta/100)
    parte_alcolica = round(alcol_ml / (gradazione_ingredienti/100))
    acqua_diluizione = volume_finale_ml - volume_pre_dil
    # Il mix COSTRUITO (prima della diluizione) vale volume_pre_dil. Di questo, parte_alcolica e' il
    # volume di distillato/liquore al grado indicato; il resto e' la parte a bassa/zero gradazione
    # (succhi, sciroppi, modificanti) necessaria a far quadrare volume e gradazione. Mostrarlo rende
    # il conto chiuso: parte_alcolica + altri_ingredienti + acqua_diluizione = volume_finale.
    altri_ingredienti = volume_pre_dil - parte_alcolica
    # Gradazione massima pratica con questo distillato e questa tecnica (oltre, il target e' irraggiungibile).
    gradazione_max = round(gradazione_ingredienti / (1 + dil/100), 1)
    # Conservazione dell'alcol: la diluizione aggiunge SOLO acqua, l'alcol puro e' invariato.
    gradazione_pre_dil = round(alcol_ml / volume_pre_dil * 100, 1) if volume_pre_dil else 0.0

    g = _num(gradazione_voluta); G = _num(gradazione_ingredienti)
    proporzioni = {
        "parte_alcolica": _L(STR["parte_alcolica"], lang).format(x=parte_alcolica, G=G),
    }
    avviso = None
    if altri_ingredienti > 0:
        proporzioni["altri_ingredienti"] = _L(STR["altri_ingredienti"], lang).format(x=altri_ingredienti)
    elif altri_ingredienti < 0:
        # Target troppo alto: servirebbe piu' distillato del volume costruito. Non invento numeri, avviso.
        avviso = _L(STR["avviso"], lang).format(g=g, dil=dil, G=G, tec=tec_nome.lower(), gmax=_num(gradazione_max))
    proporzioni["acqua_da_diluizione"] = _L(STR["acqua"], lang).format(x=_num(acqua_diluizione))
    proporzioni["volume_finale"] = _L(STR["volume_finale"], lang).format(V=_num(volume_finale_ml))

    risultato = {
        "obiettivo": _L(STR["obiettivo"], lang).format(V=_num(volume_finale_ml), g=g, tec=tec_nome),
        "tecnica": {"nome": tec_nome, "diluizione": f"{dil}%", "quando": _L(t["quando"], lang)},
        "proporzioni": proporzioni,
        "gradazione": {
            "finale_voluta": _L(STR["grad_vol"], lang).format(g=g),
            "prima_della_diluizione": _L(STR["grad_pre"], lang).format(g=_num(gradazione_pre_dil)),
            "nota": _L(STR["grad_nota"], lang).format(pre=_num(gradazione_pre_dil), dil=dil, g=g),
        },
        "ghiaccio": _L(STR["ghiaccio"], lang),
        "note": _L(STR["note"], lang).format(dil=dil),
        "punto_critico": _L(STR["punto_critico"], lang),
    }
    if avviso:
        risultato["avviso"] = avviso
    return risultato
