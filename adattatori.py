# ============================================================
# adattatori.py — adattatori reali della chat unificata (step 2).
#
# ISOLATO: NON cablato nei gestori chat. Ogni adattatore AVVOLGE un motore
# ESISTENTE (lo importa e lo chiama), senza riscriverlo e senza modificarlo. Il
# percorso scienza è il mirror FEDELE del flusso di routes/chat.py::chiedi_stream,
# che resta INTATTO come riferimento di regressione (vincolo del revisore).
#
# Confine (vincolo del revisore): l'adattatore riconosce e instrada verso il motore
# giusto, passandogli gli stessi parametri e preservando strumenti, streaming,
# widget, errori e metadati. Non è un motore.
#
# Firma comune (adattatori non-streaming):
#   adattatore(ctx, accumulato) -> {testo, tokens, widget?, errore?, meta?}
# Scienza (streaming):
#   flusso_scienza(ctx) -> generatore di eventi normalizzati (STESSO contratto della
#       pagina Chat): {tipo: 'status'|'token'|'widget'|'done'|'error', ...}
#   ad_scienza(ctx, accumulato) -> {'stream': <gen>, 'streaming': True}
#   raccogli(flusso) -> bufferizza lo stream in {testo, tokens, widget:[...]} per il
#       caso misto multi-intento (senza perdere gli eventi degli strumenti).
#
# ctx (ContestoIntento) — chiavi lette dagli adattatori:
#   domanda:str, lingua:str('it'|'en'|'es'), storico:[{q,r}...], device_id:str,
#   parametri:dict (per calcolo/file), grounding:dict (opz., precalcolato),
#   e ganci di iniezione per i test: _stream_fn, _web_fn, _chat_fn.
#
# NB sui costi/token: ogni motore logga già la propria spesa in ai_usage_log
# (Sonnet streaming, route_chat, web, Haiku). Gli adattatori ritornano tokens=0
# per NON doppiare il conteggio; i diritti d'uso (messaggi) li gestisce quota.py.
# ============================================================
from errori_interni import testo_errore as _testo_errore  # PR errori-generici: errori interni mai al client
import os
import json as _json


# ── assemblaggio del CONTESTO scientifico (grafo + Quaderno) ──────────────────
# Mirror fedele di routes/chat.py::chiedi_stream (righe del blocco contesto): stesse
# funzioni, stesso ordine. Usato SIA da flusso_scienza SIA da pull_scienza, così la
# porta FAB riceve lo STESSO substrato della pagina (grafo + Quaderno), non solo lo
# storico. Riusa le funzioni di routes.chat: non le riscrive.
def assembla_contesto_scienza(db, domanda, lingua="it", device_id=""):
    from retrieval import retrieval_ranked
    from ai import cerca_contesto, costruisci_prompt, estrai_entita
    import routes.chat as RC

    contesto = None
    fen_ids = []
    try:
        ranked = retrieval_ranked(db, domanda, termini_extra=estrai_entita(domanda), topk=5)
        fen_ids = [f["id"] for f in ranked.get("fenomeni", [])]
        if fen_ids:
            nome0 = db.execute("SELECT name FROM nodes WHERE id=?", (fen_ids[0],)).fetchone()
            if nome0:
                contesto = cerca_contesto(db, nome0["name"], domanda)
    except Exception:
        pass
    if not contesto:
        contesto = cerca_contesto(db, domanda)

    # GUARD anomalia cerca_contesto: None -> contesto vuoto ma VALIDO (la forma che
    # costruisci_prompt gia' regge), cosi' non solleva mai. Ma distinguiamo lo STATO del
    # grounding (condizione del revisore): un contesto vuoto NON e' un grounding riuscito.
    _had_contesto = bool(contesto and contesto.get("fenomeni"))
    if not contesto:
        contesto = {"fenomeni": []}

    prompt = costruisci_prompt(domanda, contesto, lang=lingua)

    grounding_note = []
    try:
        from grounding_bar_bakery import grounding_per_richiesta
        _gnd = grounding_per_richiesta(domanda, "")
        if _gnd:
            grounding_note = list(_gnd[:6])
            # Stesso blocco della chat (PR #786; PR chat-mai-vuote: voci di sicurezza a parte), in routes/chat.py.
            prompt = prompt + RC.blocco_grounding(grounding_note)
    except Exception:
        pass

    # Gli stessi quattro arricchimenti della pagina: ricette/abbinamenti, Quaderno
    # dell'utente, knowledge module di dominio, manifest. Isolati: se falliscono,
    # il prompt resta valido (come nel live).
    for _fn in (lambda: RC._contesto_ricette_abbinamenti(db, domanda, lingua),
                lambda: RC._contesto_memoria_utente(device_id),
                lambda: RC._contesto_knowledge_module(domanda, contesto, lingua),
                lambda: RC._contesto_manifest(domanda)):
        try:
            _ex = _fn()
            if _ex:
                prompt += _ex
        except Exception:
            pass

    # Stato del grounding: pieno (contesto reale + fenomeni dal retrieval), parziale (solo
    # uno dei segnali, o solo note verificate), assente (nessun contesto pertinente).
    if _had_contesto and fen_ids:
        stato_grounding = "pieno"
    elif _had_contesto or fen_ids or grounding_note:
        stato_grounding = "parziale"
    else:
        stato_grounding = "assente"

    return {"prompt": prompt, "fen_ids": fen_ids, "contesto": contesto,
            "grounding": grounding_note, "stato_grounding": stato_grounding}


def _messaggi_da_storico(storico, prompt):
    """Inietta i turni precedenti ({q,r} dal client) come veri turni user/assistant
    PRIMA del prompt corrente — identico alla pagina Chat."""
    messages = []
    for _h in (storico[-4:] if isinstance(storico, list) else []):
        if not isinstance(_h, dict):
            continue
        _hq = (_h.get("q") or "").strip()
        _hr = (_h.get("r") or "").strip()
        if _hq and _hr:
            messages.append({"role": "user", "content": _hq})
            messages.append({"role": "assistant", "content": _hr})
    messages.append({"role": "user", "content": prompt})
    return messages


# ── SCIENZA (streaming) — mirror del flusso di chiedi_stream ───────────────────
def flusso_scienza(ctx):
    """Generatore di eventi normalizzati, STESSO contratto della pagina Chat:
      {tipo:'status', testo}
      {tipo:'token', delta}
      {tipo:'widget', widget:'download'|'calcolatore'|'fenomeno', ...}
      {tipo:'done'} | {tipo:'error', messaggio}
    I tool_use NON vengono esposti al consumatore: li gestisce il flusso (come il
    live) ed emette il widget corrispondente. Lo stream Anthropic è iniettabile
    (ctx['_stream_fn']) per test deterministici; in produzione è GW._anthropic_stream.
    Tollera GeneratorExit (interruzione della connessione da parte dell'utente)."""
    domanda = (ctx.get("domanda") or "").strip()
    lingua = ctx.get("lingua", "it")
    device_id = (ctx.get("device_id") or "")[:80]
    storico = ctx.get("storico", [])
    pro = bool(ctx.get("pro"))  # fascia: Pro -> Sonnet, gratis -> Haiku
    # revisione #877: cosa ha già visto la pagina (testo vero, widget di risultato), per la fine del giro
    _vis = {"testo": False, "testo_primo": False, "widget": None}
    try:
        import ai_gateway as GW
        import motore as Motore
        from ai import _TOOLS
        stream_fn = ctx.get("_stream_fn") or GW._anthropic_stream
        from db import carica_grafo

        def _st(it, en, es):
            return {"it": it, "en": en, "es": es}.get(lingua, it)

        def _status_tool(nome):
            m = {
                "componi_menu": _st("Compongo la carta…", "Composing the menu…", "Componiendo la carta…"),
                "costo_voce": _st("Calcolo il food cost…", "Calculating food cost…", "Calculando el food cost…"),
                "genera_file": _st("Preparo il file…", "Preparing the file…", "Preparando el archivo…"),
                "calcola": _st("Eseguo il calcolo…", "Running the calculation…", "Ejecutando el cálculo…"),
            }
            return m.get(nome, _st("Preparo la risposta…", "Preparing the answer…", "Preparando la respuesta…"))

        yield {"tipo": "status", "testo": _st("Cerco nel grafo scientifico…", "Searching the scientific graph…", "Busco en el grafo científico…")}
        db = carica_grafo()
        asm = assembla_contesto_scienza(db, domanda, lingua, device_id)
        prompt = asm["prompt"]
        fen_ids = asm["fen_ids"]
        # Stato del grounding esposto al consumatore (il buffer / la porta lo usa per NON
        # spacciare un contesto vuoto come grounding scientifico riuscito — condizione revisore).
        yield {"tipo": "meta", "stato_grounding": asm.get("stato_grounding", "assente")}
        # PROMPT CACHING (come la pagina): separo le regole STATICHE (prefisso) nel blocco
        # system cacheato (ephemeral, -90% sul loro costo dopo la 1a chiamata) dal contesto
        # variabile. Split sul separatore fisso prodotto da costruisci_prompt.
        sistema_cache = None
        _sep_ctx = "\n\nCONTESTO DAL GRAFO:\n"
        if _sep_ctx in prompt:
            _pre, _post = prompt.split(_sep_ctx, 1)
            sistema_cache = _pre
            prompt = "CONTESTO DAL GRAFO:\n" + _post
        messages = _messaggi_da_storico(storico, prompt)
        _min = GW._MODEL_SONNET if pro else GW._MODEL_HAIKU

        yield {"tipo": "status", "testo": _st("Elaboro la risposta…", "Working on the answer…", "Elaboro la respuesta…")}
        tool_da_eseguire = None

        # PR chat-mai-vuote: stessa funzione unica della pagina (ai_gateway.giro_mai_vuoto) per il primo
        # giro e per ogni continuazione dopo uno strumento: testo trattenuto finché è vero, un secondo
        # tentativo, poi l'errore onesto (codice di riferimento; il rimborso lo fa la rotta, che vede che
        # non è arrivato testo). Un widget non è una risposta.
        # Revisione interna #877 (P2-3): la fine del giro la decide la STESSA funzione della pagina
        # (routes.chat._fine_giro_chat): con testo già mandato l'evento è «avviso» (la pagina non salva il
        # testo a metà come risposta completa), non «error»; un rifiuto dopo i primi token dà l'avviso di
        # risposta interrotta; dopo un file, un'anteprima o un food cost già mostrati, la nota del risultato.
        _testo_primo = []      # revisione #877: il testo del primo giro torna nel turno dell'assistente

        _stati = {}            # stato di giro_mai_vuoto per giro ("primo", "continuazione")
        _inizio_giri = {}      # PR chat-seguito-877: inizio del primo giro (un solo orologio per domanda)

        def _giro(apri, quale, aperture=None):
            nonlocal tool_da_eseguire
            from routes.chat import _STATO_RIPROVA, _STRUMENTO_CON_RISULTATO, _fine_giro_chat
            stato = _stati.setdefault(quale, {})
            _k = ({"aperture": aperture, "riprova_su_eccezione": True} if aperture else {})
            # PR chat-seguito-877: un solo orologio per domanda (dall'inizio del primo giro), come la pagina
            _k["tempo_massimo"] = GW.TEMPO_MASSIMO_NUOVO_TENTATIVO
            _k["inizio"] = _inizio_giri.setdefault("t", GW._orologio())
            _k["continuazione"] = quale != "primo"      # revisione interna #879 (P2-5): una riprova garantita
            try:
                for ev in GW.giro_mai_vuoto(apri, stato, **_k):
                    if ev["tipo"] == "testo":
                        if quale == "primo":
                            _testo_primo.append(ev.get("delta") or "")
                        if (ev.get("delta") or "").strip():
                            _vis["testo"] = True
                            if quale == "primo":
                                _vis["testo_primo"] = True
                        yield {"tipo": "token", "delta": ev["delta"]}
                    elif ev["tipo"] == "tool_inizio" and quale == "primo":
                        yield {"tipo": "status", "testo": _status_tool(ev.get("name"))}
                    elif ev["tipo"] == "tool_use" and quale == "primo":
                        tool_da_eseguire = ev
                    elif ev["tipo"] == "riprova":
                        yield {"tipo": "status", "testo": _STATO_RIPROVA.get(lingua, _STATO_RIPROVA["it"])}
            except Exception as _ec:
                _w = _STRUMENTO_CON_RISULTATO.get((tool_da_eseguire or {}).get("name"))
                if quale != "continuazione" or not _w or _w != _vis["widget"] or stato.get("mostrato"):
                    raise
                stato.update(vuoto=True, errore=_ec, stop_reasons=[f"errore:{type(_ec).__name__}"])
            # revisione #877, secondo giro (P2 della verifica): il passaggio all'altro modello Anthropic collaudato
            # si dichiara anche dall'orchestratore, come nella pagina (evento «meta»)
            _passi = list(stato.get("passi") or [])
            if "altro_modello" in _passi and not stato.get("vuoto"):
                _base = _min if quale == "primo" else GW.modello_del_giro(_min, _stati.get("primo"))
                yield {"tipo": "meta", ("passi_primo_giro" if quale == "primo" else "passi_continuazione"): _passi,
                       "modello_di_riserva": GW.altro_modello_collaudato(_base)}
            _nome = tool_da_eseguire.get("name") if tool_da_eseguire else None
            _fine = _fine_giro_chat(
                stato, quale, _nome, _vis["widget"], quale == "continuazione" and _vis["testo_primo"], None,
                lingua, f"orchestratore: {quale} giro senza contenuto o interrotto, modello={_min}, "
                        f"stop_reason={'/'.join(str(x) for x in stato.get('stop_reasons') or [])}"
                        + (f", strumento={_nome}" if _nome else ""))
            if _fine:
                yield _fine[1]
                return True
            return False

        def _continuazione(messages2, max_tokens):
            # stessa catena della pagina: continuazione, istruzione esplicita, altro modello Anthropic collaudato
            return (yield from _giro(None, "continuazione", aperture=GW.aperture_continuazione(
                lambda _m, _msgs: stream_fn(_m, _msgs, max_tokens=max_tokens, system=sistema_cache),
                GW.modello_del_giro(_min, _stati.get("primo")), messages2, lingua)))

        # max_tokens alto: se il modello chiama genera_file deve emettere TUTTA la
        # tabella come JSON del tool-call (altrimenti troncato, output vuoto).
        # Decisione del titolare (29/12 14:40): ordine unico anche nel primo giro (modello del piano, poi l'altro
        # modello Anthropic collaudato, per una risposta senza contenuto o per un errore di rete), come la pagina.
        if (yield from _giro(None, "primo", aperture=GW.aperture_primo_giro(
                lambda _m: stream_fn(_m, messages, max_tokens=8192, tools=_TOOLS, system=sistema_cache), _min))):
            return

        if tool_da_eseguire:
            _tname = tool_da_eseguire.get("name") or "calcola"
            _inp = tool_da_eseguire.get("input") or {}
            if _tname == "genera_file":
                import generatore_file as GF
                from routes.genera_file import salva_file_temporaneo, _slug
                tipo = (_inp.get("tipo") or "pdf").lower()
                titolo = (str(_inp.get("titolo") or "Documento"))[:120]
                contenuto = _inp.get("fogli") if tipo in ("excel", "xlsx", "xls") else _inp.get("blocchi")
                contenuto = contenuto or []
                try:
                    buf, mime, ext = GF.genera(tipo, titolo, contenuto)
                    fid = salva_file_temporaneo(f"{_slug(titolo)}.{ext}", mime, buf.getvalue())
                    _vis["widget"] = "download"
                    yield {"tipo": "widget", "widget": "download", "id": fid,
                           "nome": f"{_slug(titolo)}.{ext}", "etichetta": titolo, "formato": ext}
                    ris_tool = {"ok": True, "file": f"{titolo}.{ext}", "scaricabile": True}
                except Exception as _e:
                    ris_tool = {"ok": False, "errore": _testo_errore(_e)}
                messages2 = GW.messaggi_dopo_strumento(messages, "".join(_testo_primo), tool_da_eseguire,
                                                       ris_tool)
                if (yield from _continuazione(messages2, 500)):
                    return
            elif _tname == "componi_menu":
                # Carta come ANTEPRIMA editabile (non genera il file). Mirror della pagina.
                _voci_in = _inp.get("voci") or []
                voci = []
                for _v in _voci_in:
                    if not isinstance(_v, dict):
                        continue
                    nm = str(_v.get("nome") or "").strip()
                    if not nm:
                        continue
                    voci.append({"nome": nm,
                                 "prezzo": str(_v.get("prezzo") or "").strip(),
                                 "descrizione": str(_v.get("descrizione") or "").strip(),
                                 "sezione": str(_v.get("sezione") or "").strip()})
                _tpl = (_inp.get("template") or "essenziale").strip().lower()
                if _tpl not in ("essenziale", "osteria"):
                    _tpl = "essenziale"
                _acc = (str(_inp.get("accent") or "").strip() or "#9e4d1c")
                dati_menu = {"titolo": (str(_inp.get("titolo") or "Menu")).strip()[:120],
                             "locale": (str(_inp.get("locale") or "")).strip()[:120],
                             "template": _tpl, "accent": _acc, "voci": voci, "prezzi": "stima"}
                _vis["widget"] = "menu_anteprima"
                yield {"tipo": "widget", "widget": "menu_anteprima", "dati": dati_menu}
                ris_tool = {"ok": True, "voci_n": len(voci),
                            "nota": ("anteprima mostrata all'utente; i prezzi sono suggeriti e da "
                                     "verificare; ora l'utente corregge a parole o approva per generare")}
                messages2 = GW.messaggi_dopo_strumento(messages, "".join(_testo_primo), tool_da_eseguire,
                                                       ris_tool)
                if (yield from _continuazione(messages2, 400)):
                    return
            elif _tname == "costo_voce":
                # FOOD COST REALE (peso crudo: calo+scarto -> prezzi tuo>grafo>ISMEA). Mirror pagina.
                try:
                    from routes.api import _carica_prezzi_cache, _carica_prezzi_utente, _prezzo_kg_src
                    import motore as _MOT
                    _cache = _carica_prezzi_cache()
                    _pu = _carica_prezzi_utente()
                except Exception:
                    _cache = {}; _pu = {}; _MOT = None
                _ingr = _inp.get("ingredienti") or []
                righe = []; fc_in = []; n_tuo = 0; n_stima = 0; n_manc = 0

                def _f(x):
                    try:
                        return float(str(x).replace(",", ".")) if x not in (None, "") else 0.0
                    except Exception:
                        return 0.0
                for _i in _ingr:
                    if not isinstance(_i, dict):
                        continue
                    _nm = str(_i.get("nome") or "").strip()
                    if not _nm:
                        continue
                    _g = _f(_i.get("grammi"))
                    _calo = _f(_i.get("calo_perc"))
                    _scar = _f(_i.get("scarto_perc"))
                    _fatt = 1.0
                    if 0 <= _calo < 100:
                        _fatt *= (1 - _calo / 100.0)
                    if 0 <= _scar < 100:
                        _fatt *= (1 - _scar / 100.0)
                    _graw = (_g / _fatt) if _fatt > 0 else _g
                    try:
                        _pk, _fonte = _prezzo_kg_src(_nm, _cache, _pu)
                    except Exception:
                        _pk, _fonte = (None, None)
                    fc_in.append({"nome": _nm, "grammi": round(_graw, 1), "prezzo_kg": _pk})
                    if _pk is None:
                        n_manc += 1
                    elif _fonte == "tuo":
                        n_tuo += 1
                    else:
                        n_stima += 1
                    righe.append({"nome": _nm, "grammi_porzione": round(_g, 1),
                                  "grammi_crudo": round(_graw, 1),
                                  "calo_perc": (_calo or None), "scarto_perc": (_scar or None),
                                  "prezzo_kg": _pk, "fonte": _fonte})
                _fc = _MOT.food_cost_piatto(fc_in, _inp.get("prezzo_vendita")) if _MOT else {}
                fonte_txt = ("dal tuo listino" if (n_tuo and not n_stima) else
                             "in parte dal tuo listino, in parte stima" if (n_tuo and n_stima) else
                             "stima su prezzi di riferimento")
                dati_costo = {"nome": (_inp.get("nome") or "").strip(),
                              "ingredienti": righe,
                              "costo_totale": _fc.get("costo_totale"),
                              "food_cost_perc": _fc.get("food_cost_perc"),
                              "margine_lordo": _fc.get("margine_lordo"),
                              "prezzo_vendita": _fc.get("prezzo_vendita"),
                              "n_tuo": n_tuo, "n_stima": n_stima, "n_mancanti": n_manc,
                              "fonte": fonte_txt}
                _vis["widget"] = "costo_voce"
                yield {"tipo": "widget", "widget": "costo_voce", "dati": dati_costo}
                ris_tool = {"ok": True, "costo_totale": _fc.get("costo_totale"),
                            "food_cost_perc": _fc.get("food_cost_perc"),
                            "margine": _fc.get("margine_lordo"), "fonte": fonte_txt,
                            "mancanti": n_manc,
                            "nota": ("food cost reale su peso crudo (calo+scarto applicati); i prezzi "
                                     "mancanti sono dichiarati, mai inventati; fonte dichiarata")}
                messages2 = GW.messaggi_dopo_strumento(messages, "".join(_testo_primo), tool_da_eseguire,
                                                       ris_tool)
                if (yield from _continuazione(messages2, 500)):
                    return
            else:
                calc = _inp.get("calcolo", "")
                parm = _inp.get("parametri", {})
                risultato = Motore.esegui(calc, parm)
                yield {"tipo": "widget", "widget": "calcolatore", "calcolo": calc, "dati": risultato}
                messages2 = GW.messaggi_dopo_strumento(messages, "".join(_testo_primo), tool_da_eseguire,
                                                       risultato)
                if (yield from _continuazione(messages2, 1400)):
                    return

        if fen_ids:
            yield {"tipo": "widget", "widget": "fenomeno", "id": fen_ids[0]}
        yield {"tipo": "done"}
    except GeneratorExit:
        # L'utente ha chiuso la connessione: chiusura pulita, nessun errore propagato.
        return
    except Exception as e:
        if _vis["testo"]:
            # revisione #877 (P2-3): il testo è già sulla pagina e si interrompe: «avviso» (la pagina lo
            # mostra e non salva il testo a metà come risposta completa), non «error»
            from routes.chat import _avviso_risposta_interrotta
            _d = _avviso_risposta_interrotta(None, lingua, f"orchestratore: errore dopo i primi token: {e!r}")
            yield {"tipo": "avviso", "codice": _d["codice"], "messaggio": _d["messaggio"], "rif": _d["rif"],
                   "quota_rimborsata": _d["quota_rimborsata"]}
            return
        yield {"tipo": "error", "messaggio": _testo_errore(e)}


def ad_scienza(ctx, accumulato=None):
    """Adattatore scienza: espone lo STREAM (non un testo finale). L'orchestratore
    inoltra gli eventi nel caso a intento singolo; per il misto usa raccogli()."""
    return {"stream": flusso_scienza(ctx), "streaming": True, "tokens": 0}


def raccogli(flusso):
    """Bufferizza uno stream di eventi in un risultato unico, SENZA perdere gli
    eventi degli strumenti (widget). Usato dall'orchestratore per comporre una
    risposta mista multi-intento. L'ordine testo/ widget è preservato."""
    testo_parti = []
    widget = []
    errore = None
    stato_grounding = None
    for ev in flusso:
        t = ev.get("tipo")
        if t == "token":
            testo_parti.append(ev.get("delta", ""))
        elif t == "widget":
            widget.append({k: v for k, v in ev.items() if k != "tipo"})
        elif t == "meta":
            stato_grounding = ev.get("stato_grounding")
        elif t == "error":
            errore = ev.get("messaggio")
    out = {"testo": "".join(testo_parti), "tokens": 0, "widget": widget,
           "stato_grounding": stato_grounding}
    if errore:
        out["errore"] = errore
    return out


# ── NAVIGAZIONE — avvolge _guida_risposta ─────────────────────────────────────
def ad_navigazione(ctx, accumulato=None):
    import routes.chat as RC
    domanda = (ctx.get("domanda") or "").strip()
    lingua = ctx.get("lingua", "it")
    txt, tit = RC._guida_risposta(domanda, lingua)
    if txt:
        return {"testo": txt, "tokens": 0, "meta": {"titolo": tit, "fonte": "guida"}}
    # Nessuna guida pertinente: lo dichiara (l'orchestratore può ricadere su scienza/generale).
    return {"testo": "", "tokens": 0, "meta": {"nessuna_guida": True}}


# ── GENERALE — avvolge route_chat (modello del piano → altro modello Anthropic, mai GPT, no web) ──────
# Revisione #786 (secondo giro, 28/12): prima la domanda arrivava al modello NUDA, senza istruzioni.
# Ci finiscono le domande non di mestiere ma anche ogni domanda che il classificatore non riconosce
# (ripiego «generale» e «_default»): ora porta le istruzioni minime ai.ISTRUZIONI_GENERALE nella
# lingua della domanda (numeri, divergenze, sicurezza bloccante), come istruzioni di sistema.
def ad_generale(ctx, accumulato=None):
    import ai_gateway as GW
    from ai import ISTRUZIONI_GENERALE
    domanda = (ctx.get("domanda") or "").strip()
    sistema = ISTRUZIONI_GENERALE.get(ctx.get("lingua") or "it", ISTRUZIONI_GENERALE["it"])
    storico = ctx.get("storico", [])
    history = None
    if isinstance(storico, list) and storico:
        history = []
        for _h in storico[-3:]:
            if isinstance(_h, dict) and _h.get("q") and _h.get("r"):
                history.append({"role": "user", "content": _h["q"]})
                history.append({"role": "assistant", "content": _h["r"]})
    chat_fn = ctx.get("_chat_fn") or GW.route_chat
    # Decisione del titolare (29/12 14:40): ordine unico della chat, solo Anthropic — modello del piano (Pro →
    # Sonnet, altrimenti Haiku), poi l'altro modello collaudato (dentro route_chat), mai GPT.
    _piano = (ctx.get("identita") or {}).get("piano")
    _k = {"modello": GW._MODEL_SONNET if _piano == "pro" else GW._MODEL_HAIKU} if chat_fn is GW.route_chat else {}
    try:
        out = chat_fn(domanda, history=history, sistema=sistema, **_k)
        if not out:
            return {"testo": "", "tokens": 0, "errore": "risposta_vuota"}
        return {"testo": out, "tokens": 0}
    except Exception as e:
        return {"testo": "", "tokens": 0, "errore": _testo_errore(e)}


# ── WEB — ricerca sul web: SPENTA per l'utente ──────────────────────────────────
# Decisione del titolare (29/12 14:40): nessun testo per l'utente da GPT. La ricerca web passava da OpenAI
# (Responses + web_search_preview, gpt-4o-mini): in produzione ora non parte; ad_web risponde vuoto con
# l'errore «ricerca_web_spenta» e chi chiama ripiega sul banco (Claude), come già faceva per un web muto.
# Il gancio _web_fn resta per i test e per l'autodiagnosi admin. Ricerca web con Claude: passo separato,
# dopo un collaudo.
RICERCA_WEB_SPENTA = "ricerca_web_spenta"


def ad_web(ctx, accumulato=None):
    domanda = (ctx.get("domanda") or "").strip()
    web_fn = ctx.get("_web_fn")
    if web_fn is None:
        return {"testo": "", "tokens": 0, "errore": RICERCA_WEB_SPENTA}
    testo, err = web_fn(domanda, "gpt-4o-mini")
    if err:
        return {"testo": testo or "", "tokens": 0, "errore": _testo_errore(err, contesto="ad_web")}
    return {"testo": testo or "", "tokens": 0}


# ── CALCOLO — avvolge Motore.esegui (deterministico) ──────────────────────────
def ad_calcolo(ctx, accumulato=None):
    import motore as Motore
    par = ctx.get("parametri") or {}
    nome = par.get("calcolo") or ctx.get("calcolo") or ""
    parm = par.get("parametri") or par.get("params") or {}
    risultato = Motore.esegui(nome, parm)
    out = {"testo": "", "tokens": 0,
           "widget": {"tipo": "calcolatore", "calcolo": nome, "dati": risultato}}
    if isinstance(risultato, dict) and risultato.get("errore"):
        out["errore"] = str(risultato["errore"])[:140]
    return out


# ── FILE — avvolge generatore_file.genera + deposito temporaneo ───────────────
def ad_file(ctx, accumulato=None):
    import generatore_file as GF
    from routes.genera_file import salva_file_temporaneo, _slug
    par = ctx.get("parametri") or {}
    tipo = (par.get("tipo") or "pdf").lower()
    titolo = (str(par.get("titolo") or "Documento"))[:120]
    contenuto = par.get("fogli") if tipo in ("excel", "xlsx", "xls") else par.get("blocchi")
    contenuto = contenuto or []
    try:
        buf, mime, ext = GF.genera(tipo, titolo, contenuto)
        fid = salva_file_temporaneo(f"{_slug(titolo)}.{ext}", mime, buf.getvalue())
        return {"testo": "", "tokens": 0,
                "widget": {"tipo": "download", "id": fid, "nome": f"{_slug(titolo)}.{ext}",
                           "etichetta": titolo, "formato": ext}}
    except Exception as e:
        return {"testo": "", "tokens": 0, "errore": _testo_errore(e)}


# ── PULL SCIENZA (contesto) — grafo + Quaderno per la porta FAB ───────────────
def pull_scienza(ctx):
    """Recupera lo STESSO substrato scientifico della pagina (grafo + Quaderno +
    grounding), così una domanda scientifica dal FAB non riceve solo lo storico.
    Ritorna un dict che l'orchestratore attacca come base['grounding']."""
    from db import carica_grafo
    domanda = (ctx.get("domanda") or "").strip()
    lingua = ctx.get("lingua", "it")
    device_id = (ctx.get("device_id") or "")[:80]
    try:
        db = carica_grafo()
        asm = assembla_contesto_scienza(db, domanda, lingua, device_id)
        return {"prompt": asm["prompt"], "fen_ids": asm["fen_ids"],
                "grounding": asm["grounding"], "ha_contesto": bool(asm["contesto"]),
                "stato_grounding": asm.get("stato_grounding", "assente")}
    except Exception as e:
        return {"errore": _testo_errore(e)}


# ── Registro degli adattatori (iniettabile nell'orchestratore) ────────────────
def registro():
    """Mappa {tipo_intento: callable} da iniettare in orchestratore.esegui(adattatori=...).
    scienza è streaming (ritorna {'stream':...}); gli altri ritornano il dict-contratto."""
    return {
        "scienza": ad_scienza,
        "specialista": ad_scienza,   # la porta specialista condivide il fossato scientifico
        "navigazione": ad_navigazione,
        "generale": ad_generale,
        "web": ad_web,
        "calcolo": ad_calcolo,
        "file": ad_file,
        "_default": ad_generale,
    }
