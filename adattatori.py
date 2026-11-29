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
            prompt = prompt + ("\n\nPARAMETRI VERIFICATI DA FONTI PROFESSIONALI (usa ESATTAMENTE questi se pertinenti):\n"
                               + "\n".join(f"- {g}" for g in grounding_note) + "\n")
    except Exception:
        pass

    # Gli stessi quattro arricchimenti della pagina: ricette/abbinamenti, Quaderno
    # dell'utente, knowledge module di dominio, manifest. Isolati: se falliscono,
    # il prompt resta valido (come nel live).
    for _fn in (lambda: RC._contesto_ricette_abbinamenti(db, domanda),
                lambda: RC._contesto_memoria_utente(device_id),
                lambda: RC._contesto_knowledge_module(domanda, contesto),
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
    try:
        import ai_gateway as GW
        import motore as Motore
        from ai import _TOOLS
        stream_fn = ctx.get("_stream_fn") or GW._anthropic_stream
        from db import carica_grafo

        yield {"tipo": "status", "testo": "Sto cercando nel grafo scientifico..."}
        db = carica_grafo()
        asm = assembla_contesto_scienza(db, domanda, lingua, device_id)
        prompt = asm["prompt"]
        fen_ids = asm["fen_ids"]
        # Stato del grounding esposto al consumatore (il buffer / la porta lo usa per NON
        # spacciare un contesto vuoto come grounding scientifico riuscito — condizione revisore).
        yield {"tipo": "meta", "stato_grounding": asm.get("stato_grounding", "assente")}
        messages = _messaggi_da_storico(storico, prompt)
        _min = GW._MODEL_SONNET

        yield {"tipo": "status", "testo": "Elaboro la risposta..."}
        tool_da_eseguire = None
        # max_tokens alto: se il modello chiama genera_file deve emettere TUTTA la
        # tabella come JSON del tool-call (altrimenti troncato, output vuoto).
        for ev in stream_fn(_min, messages, max_tokens=8192, tools=_TOOLS):
            if ev["tipo"] == "testo":
                yield {"tipo": "token", "delta": ev["delta"]}
            elif ev["tipo"] == "tool_use":
                tool_da_eseguire = ev
            elif ev["tipo"] == "stop":
                break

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
                    yield {"tipo": "widget", "widget": "download", "id": fid,
                           "nome": f"{_slug(titolo)}.{ext}", "etichetta": titolo, "formato": ext}
                    ris_tool = {"ok": True, "file": f"{titolo}.{ext}", "scaricabile": True}
                except Exception as _e:
                    ris_tool = {"ok": False, "errore": str(_e)[:140]}
                messages2 = messages + [
                    {"role": "assistant", "content": [{"type": "tool_use",
                        "id": tool_da_eseguire["id"], "name": tool_da_eseguire["name"], "input": _inp}]},
                    {"role": "user", "content": [{"type": "tool_result",
                        "tool_use_id": tool_da_eseguire["id"],
                        "content": _json.dumps(ris_tool, ensure_ascii=False)}]},
                ]
                for ev in stream_fn(_min, messages2, max_tokens=500):
                    if ev["tipo"] == "testo":
                        yield {"tipo": "token", "delta": ev["delta"]}
                    elif ev["tipo"] == "stop":
                        break
            else:
                calc = _inp.get("calcolo", "")
                parm = _inp.get("parametri", {})
                risultato = Motore.esegui(calc, parm)
                yield {"tipo": "widget", "widget": "calcolatore", "calcolo": calc, "dati": risultato}
                messages2 = messages + [
                    {"role": "assistant", "content": [{"type": "tool_use",
                        "id": tool_da_eseguire["id"], "name": tool_da_eseguire["name"], "input": _inp}]},
                    {"role": "user", "content": [{"type": "tool_result",
                        "tool_use_id": tool_da_eseguire["id"],
                        "content": _json.dumps(risultato, ensure_ascii=False)}]},
                ]
                for ev in stream_fn(_min, messages2, max_tokens=1400):
                    if ev["tipo"] == "testo":
                        yield {"tipo": "token", "delta": ev["delta"]}
                    elif ev["tipo"] == "stop":
                        break

        if fen_ids:
            yield {"tipo": "widget", "widget": "fenomeno", "id": fen_ids[0]}
        yield {"tipo": "done"}
    except GeneratorExit:
        # L'utente ha chiuso la connessione: chiusura pulita, nessun errore propagato.
        return
    except Exception as e:
        yield {"tipo": "error", "messaggio": str(e)[:120]}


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


# ── GENERALE — avvolge route_chat (Sonnet→gpt-4o-mini, no web) ─────────────────
def ad_generale(ctx, accumulato=None):
    import ai_gateway as GW
    domanda = (ctx.get("domanda") or "").strip()
    storico = ctx.get("storico", [])
    history = None
    if isinstance(storico, list) and storico:
        history = []
        for _h in storico[-3:]:
            if isinstance(_h, dict) and _h.get("q") and _h.get("r"):
                history.append({"role": "user", "content": _h["q"]})
                history.append({"role": "assistant", "content": _h["r"]})
    chat_fn = ctx.get("_chat_fn") or GW.route_chat
    try:
        out = chat_fn(domanda, history=history)
        if not out:
            return {"testo": "", "tokens": 0, "errore": "risposta_vuota"}
        return {"testo": out, "tokens": 0}
    except Exception as e:
        return {"testo": "", "tokens": 0, "errore": str(e)[:140]}


# ── WEB — avvolge _ricerca_web_openai (OpenAI Responses + web_search_preview) ──
def ad_web(ctx, accumulato=None):
    domanda = (ctx.get("domanda") or "").strip()
    web_fn = ctx.get("_web_fn")
    if web_fn is None:
        from routes.admin import _ricerca_web_openai as web_fn
    testo, err = web_fn(domanda, "gpt-4o-mini")
    if err:
        return {"testo": testo or "", "tokens": 0, "errore": str(err)[:140]}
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
        return {"testo": "", "tokens": 0, "errore": str(e)[:140]}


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
        return {"errore": str(e)[:140]}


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
