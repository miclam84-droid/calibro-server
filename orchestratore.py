# ============================================================
# orchestratore.py — livello di orchestrazione della chat unificata (step 2).
#
# ISOLATO: non ancora cablato nei gestori chat. Unisce i due mattoni gia' pronti
# (quota.py, classificatore.py) e definisce il FLUSSO, SENZA riscrivere i motori.
#
# Confine (vincolo del revisore): l'orchestratore RICONOSCE e INSTRADA, non e' un
# motore. I motori veri (Sonnet ancorato, gpt-4o-mini, calcola, genera_file, guida)
# sono passati come ADATTATORI iniettabili: {tipo_intento: callable}. Cosi' la
# logica (quota, sequenza del misto, degrado parziale, scelta del contesto) si
# collauda con stub, e al cablaggio si iniettano gli adattatori reali — i motori
# restano intatti.
#
# Flusso:
#   1) quota.verifica_prenota (PRIMA di rispondere, atomica, per account)
#   2) classificatore.classifica  -> uno o piu' intenti (misto = sequenza)
#   3) per ogni intento: assembla il CONTESTO giusto (scienza -> grafo+Quaderno;
#      generale -> solo storico) e chiama l'adattatore; accumula il contesto.
#   4) DEGRADO PARZIALE: se un passo fallisce, tiene i passi riusciti + avviso.
#   5) token (costi) registrati; se NIENTE e' riuscito (errore nostro), rimborso
#      idempotente del messaggio.
# ============================================================
from errori_interni import testo_errore as _testo_errore  # PR errori-generici: errori interni mai al client
import quota
import classificatore


# ── messaggi trilingui ───────────────────────────────────────────────────────
def _msg_limite(lang):
    return {"en": "You've reached today's message limit. It resets at midnight.",
            "es": "Has alcanzado el limite de mensajes de hoy. Se renueva a medianoche."}.get(
        lang, "Hai raggiunto il limite di messaggi di oggi. Si ricarica a mezzanotte.")


def _msg_passo_fallito(lang, tipo):
    base = {"en": "I couldn't complete the %s step, but here's what I did.",
            "es": "No pude completar el paso de %s, pero esto es lo que hice."}.get(
        lang, "Non ho completato il passo di %s, ma questo e' quello che ho fatto.")
    return base % tipo


# ── contesto per intento (scienza/specialista -> grafo+Quaderno; resto -> storico) ──
def _ctx_per_intento(tipo, ctx, pull_scienza=None):
    base = {"lingua": ctx.get("lingua", "it"),
            "identita": ctx.get("identita", {}),
            "storico": ctx.get("storico", []),
            "domanda": ctx.get("domanda", ""),
            "device_id": ctx.get("device_id", ""),      # serve al Quaderno (identita' utente)
            "parametri": ctx.get("parametri", {})}
    # ganci di iniezione per i test (None in produzione): li si inoltra se presenti
    for _k in ("_stream_fn", "_web_fn", "_chat_fn"):
        if ctx.get(_k) is not None:
            base[_k] = ctx[_k]
    if tipo in ("scienza", "specialista"):
        extra = {}
        if pull_scienza:
            try:
                extra = pull_scienza(ctx) or {}
            except Exception:
                extra = {}
        base["grounding"] = extra          # grafo + Quaderno + memoria (lo stesso per entrambe le porte)
        base["tipo_contesto"] = "scienza"
    else:
        base["tipo_contesto"] = "generale"  # niente grafo/Quaderno: non pesare inutilmente
    return base


def _bufferizza(flusso):
    """Porta NON-streaming (es. FAB): accumula uno stream di eventi normalizzati in un
    risultato unico, SENZA perdere widget degli strumenti ne' lo stato del grounding.
    Decoupled: l'orchestratore non importa adattatori, itera il generatore iniettato."""
    testo = []
    widget = []
    errore = None
    stato_grounding = None
    for ev in flusso:
        t = ev.get("tipo")
        if t == "token":
            testo.append(ev.get("delta", ""))
        elif t == "widget":
            widget.append({k: v for k, v in ev.items() if k != "tipo"})
        elif t == "meta":
            stato_grounding = ev.get("stato_grounding")
        elif t == "error":
            errore = ev.get("messaggio")
    out = {"testo": "".join(testo), "tokens": 0, "widget": widget or None,
           "stato_grounding": stato_grounding}
    if errore:
        out["errore"] = errore
    return out


def esegui(ctx, adattatori, pull_scienza=None, usa_llm=True, salta_quota=False):
    """ctx = ContestoChat: {domanda, lingua, identita:{account,piano}, storico, porta,
    sezione_corrente, turn_id}. adattatori = {tipo: callable(ctx_intento, accumulato)
    -> {testo, tokens, widget?, errore?}}; '_default' per i tipi non coperti.
    Ritorna il risultato assemblato (degrado parziale onesto)."""
    ident = ctx.get("identita") or {}
    account = ident.get("account", "anon")
    piano = ident.get("piano", "free")
    turn_id = ctx.get("turn_id")
    lang = ctx.get("lingua", "it")

    # 1) QUOTA (per account, non per porta; atomica; fail-open se la quota si rompe).
    # salta_quota=True quando la porta ha gia' il suo limitatore (es. il FAB con l'energia cap):
    # in step 2 la quota unificata NON e' ancora cablata (decisione del revisore).
    motivo_q = "quota_non_cablata"
    if not salta_quota:
        ok_q, motivo_q = quota.verifica_prenota(account, piano, turn_id)
        if not ok_q:
            return {"ok": False, "motivo": "quota", "quota": motivo_q,
                    "testo": _msg_limite(lang), "passi": [], "intenti": []}

    # 2) CLASSIFICA
    ris = classificatore.classifica(ctx.get("domanda", ""), lang, usa_llm=usa_llm)
    intenti = ris.get("intenti", []) or []

    # 3) SEQUENZA (misto) con DEGRADO PARZIALE
    passi = []
    accumulato = []
    token_tot = 0
    fallito = None
    for it in intenti:
        tipo = it.get("tipo", "generale")
        ad = adattatori.get(tipo) or adattatori.get("_default")
        ctx_i = _ctx_per_intento(tipo, ctx, pull_scienza)
        if it.get("parametri"):          # parametri estratti dal classificatore (calcolo/file)
            ctx_i["parametri"] = it["parametri"]
        try:
            if not ad:
                raise RuntimeError("nessun adattatore per intento '%s'" % tipo)
            res = ad(ctx_i, accumulato) or {}
            # Adattatore streaming (scienza): per una porta non-streaming lo bufferizziamo.
            if res.get("streaming") and res.get("stream") is not None:
                res = _bufferizza(res["stream"])
            if res.get("errore"):
                fallito = {"tipo": tipo, "errore": str(res["errore"])[:160]}
                break
            token_tot += int(res.get("tokens", 0) or 0)
            passi.append({"tipo": tipo, "testo": res.get("testo", ""), "widget": res.get("widget"),
                          "stato_grounding": res.get("stato_grounding")})
            # il contesto accumulato alimenta il passo successivo (misto)
            accumulato.append({"intento": tipo, "sintesi": (res.get("testo", "") or "")[:500],
                               "valori": res.get("valori")})
        except Exception as e:
            fallito = {"tipo": tipo, "errore": _testo_errore(e)}
            break

    # 4) token (costi) + eventuale RIMBORSO del messaggio se NIENTE e' riuscito.
    # Saltato quando la quota unificata non e' cablata (la porta ha il suo limitatore).
    if not salta_quota:
        if token_tot:
            quota.registra_token(account, token_tot)
        if fallito and not passi:
            quota.rimborsa(account, turn_id)   # errore nostro, nessun output -> l'utente non paga

    # 5) ASSEMBLA (onesto: successo parziale, mai fallimento totale se un passo e' riuscito)
    testo = "\n\n".join(p["testo"] for p in passi if p.get("testo"))
    avviso = None
    if fallito and passi:
        avviso = _msg_passo_fallito(lang, fallito["tipo"])
        testo = (testo + "\n\n" + avviso).strip()

    # stato del grounding del passo scientifico (per NON spacciare un contesto vuoto come
    # grounding riuscito): il primo passo che lo riporta.
    _grounding = next((p.get("stato_grounding") for p in passi if p.get("stato_grounding")), None)

    return {"ok": bool(passi) and fallito is None,
            "testo": testo, "passi": passi, "avviso": avviso, "fallito": fallito,
            "intenti": [i.get("tipo") for i in intenti], "stato_grounding": _grounding,
            "token": token_tot, "quota": motivo_q, "motivo_classif": ris.get("motivo")}
