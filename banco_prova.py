"""Banco di prova dei modelli (richiesta del titolare, 29/12/2026).

SOLO STRUMENTO ADMIN: nessun modulo pubblico lo importa (c'è un test).
Scopo: misurare se Opus 5.5 o Fable 5.2 portano qualità vera su compiti specifici del prodotto,
rispetto a Haiku 5.5 e Sonnet 5.5, prima di decidere costi e prezzo. Lo strumento non dà punteggi:
restituisce l'uscita di ogni caso, il modello che ha risposto davvero, token, costo stimato e tempi.

Regola: il compito si esegue con lo STESSO codice, contesto e istruzioni del prodotto; cambia solo
il modello. Due percorsi:
- CHAT (diagnosi, domanda lunga, carta del menu): il prompt di /chiedi/stream costruito da
  collaudo_esteso.prepara (stessi passi della chat, verificato byte per byte dai test del collaudo
  esteso), poi la chiamata al modello in prova con gli stessi strumenti e gli stessi max_tokens dello
  stream. L'estrazione dei termini-chiave resta su Haiku, come nel prodotto.
- GATEWAY (ricetta del Recipe Builder, variante, traduzione): si chiamano le funzioni vere di
  builder.py dentro una SESSIONE DEL BANCO. Nella sessione (solo nel thread della richiesta admin)
  le chiamate del gateway ad Anthropic vanno al modello in prova, con una chiamata diretta che non
  scrive il registro costi; i ripieghi su altri fornitori (GPT, Mistral, Gemini) sono bloccati e
  registrati. Fuori dalla sessione il gateway resta identico (involucri trasparenti, c'è un test).
Database: solo la connessione in sola lettura passata dal chiamante. Nessuna scrittura di file,
menu, ricette, cache delle traduzioni o registro costi.
"""
import hashlib
import json
import sys
import threading
import time
import urllib.error
import urllib.request

from errori_interni import testo_errore as _testo_errore

MODELLO_FABLE = "claude-fable-5-2"
NOMI_MODELLI = ("haiku", "sonnet", "opus", "fable")
# Prezzi in dollari per milione di token (in, out). Haiku, Sonnet e Opus: listino del gateway
# (ai_gateway._COSTS). Fable: prezzo comunicato dal titolare il 29/12 (8/40), non nel gateway.
PREZZO_FABLE = {"in": 8.00, "out": 40.00}

COMPITI = ("diagnosi", "ricetta", "variante", "carta", "traduzione", "domanda_lunga")
COMPITI_CHAT = ("diagnosi", "domanda_lunga", "carta")
DISCIPLINE = ("cucina", "bar", "pasticceria", "panificazione", "caffetteria", "gelateria")
MAX_PER_CHIAMATA = 2          # regola AI-7: al massimo 2 casi per chiamata (revisione interna #878, P1-1)
TEMPO_PER_CASO = 180          # secondi per caso: alla scadenza il caso si interrompe (nessuna chiamata nuova)
TEMPO_MAX_CHIAMATA = 150      # secondi per una singola chiamata al modello
MAX_DOMANDA = 4000            # caratteri
MAX_RICHIESTA = 500
MAX_JSON_RICETTA = 20000
MAX_TOKENS_CARTA = 400        # continuazione dopo «componi_menu», come /chiedi/stream
URL_ANTHROPIC = "https://api.anthropic.com/v1/messages"


def modello_id(nome):
    import ai_gateway as GW
    return {"haiku": GW._MODEL_HAIKU, "sonnet": GW._MODEL_SONNET, "opus": GW._MODEL_OPUS,
            "fable": MODELLO_FABLE}[nome]


def prezzo(model):
    import ai_gateway as GW
    if model == MODELLO_FABLE or (isinstance(model, str) and model.startswith(MODELLO_FABLE)):
        return dict(PREZZO_FABLE), "titolare 29/12"
    for mid, p in GW._COSTS.items():
        if model == mid or (isinstance(model, str) and model.startswith(mid + "-")):
            return dict(p), "ai_gateway._COSTS"
    return None, "prezzo non noto"


def costo_stimato(model, token_in, token_out):
    """Stima PER ECCESSO: i token di cache (scritti e letti) sono contati al prezzo pieno d'ingresso.
    None se il prezzo del modello non è noto (lo si dice, non si inventa)."""
    p, _ = prezzo(model)
    if p is None:
        return None
    return round((token_in * p["in"] + token_out * p["out"]) / 1_000_000, 6)


# ── Validazione dei casi ───────────────────────────────────────────────────────────────────────
class CasoNonValido(ValueError):
    pass


def _testo(caso, campo, massimo, obbligatorio=True):
    v = caso.get(campo)
    if v is None and not obbligatorio:
        return None
    if not isinstance(v, str) or not v.strip():
        raise CasoNonValido(f"«{campo}» mancante o vuoto")
    if len(v) > massimo:
        raise CasoNonValido(f"«{campo}» oltre {massimo} caratteri")
    return v.strip()


def _ricetta(caso, campo, richiesti):
    v = caso.get(campo)
    if not isinstance(v, dict):
        raise CasoNonValido(f"«{campo}» deve essere un oggetto JSON")
    if len(json.dumps(v, ensure_ascii=False)) > MAX_JSON_RICETTA:
        raise CasoNonValido(f"«{campo}» oltre {MAX_JSON_RICETTA} caratteri")
    if not any(v.get(k) for k in richiesti):
        raise CasoNonValido(f"«{campo}» senza nessuno di: {', '.join(richiesti)}")
    return v


def valida_caso(caso):
    """Ritorna il caso normalizzato (solo i campi che servono al compito) o solleva CasoNonValido."""
    if not isinstance(caso, dict):
        raise CasoNonValido("ogni caso è un oggetto JSON")
    cid = caso.get("id")
    if not isinstance(cid, str) or not (1 <= len(cid) <= 40) or not all(c.isalnum() or c in "-_." for c in cid):
        raise CasoNonValido("«id»: da 1 a 40 caratteri tra lettere, cifre, - _ .")
    compito = caso.get("compito")
    if compito not in COMPITI:
        raise CasoNonValido(f"«compito»: uno tra {', '.join(COMPITI)}")
    out = {"id": cid, "compito": compito}
    if compito in COMPITI_CHAT:
        out["domanda"] = _testo(caso, "domanda", MAX_DOMANDA)
    elif compito == "ricetta":
        out["richiesta"] = _testo(caso, "richiesta", MAX_RICHIESTA)
        d = caso.get("disciplina", "cucina")
        if d not in DISCIPLINE:
            raise CasoNonValido(f"«disciplina»: una tra {', '.join(DISCIPLINE)}")
        out["disciplina"] = d
    elif compito == "variante":
        out["ricetta_madre"] = _ricetta(caso, "ricetta_madre", ("nome",))
        out["modifica"] = _testo(caso, "modifica", MAX_RICHIESTA)
        lingua = caso.get("lingua", "it")
        if lingua not in ("it", "en", "es"):
            raise CasoNonValido("«lingua»: it, en o es")
        out["lingua"] = lingua
    elif compito == "traduzione":
        out["ricetta"] = _ricetta(caso, "ricetta", ("nome", "procedimento", "applicazioni", "punto_critico"))
        if caso.get("lingua") not in ("en", "es"):
            raise CasoNonValido("«lingua»: en o es")
        out["lingua"] = caso["lingua"]
    return out


# ── Sessione del banco: chiamate al modello in prova, nessun registro, nessun ripiego ───────────
_LOCALE = threading.local()
_LUCCHETTO = threading.Lock()
_MARCA = "_involucro_banco_prova"
# funzioni del gateway che la sessione intercetta (fuori dalla sessione: identiche)
INTERCETTATE = ("_anthropic_call", "_anthropic_stream", "_gpt_chat", "_openai_call", "_mistral_call",
                "_gemini_call", "_log_db")


class ErroreFornitore(RuntimeError):
    """Errore HTTP del fornitore: codice e tipo d'errore dichiarato dall'API (mai il corpo intero)."""
    def __init__(self, codice, tipo):
        super().__init__(f"Anthropic API {codice} {tipo}")
        self.codice, self.tipo = codice, tipo


class TempoEsaurito(TimeoutError):
    pass


class CasoInterrotto(BaseException):
    """Interrompe il caso alla prima chiamata fallita, alla scadenza del tempo per caso o a una
    chiamata non prevista (revisione interna #878, P1-2 e P2-1). Deriva da BaseException di proposito:
    il gateway e builder.py catturano solo Exception, quindi non possono ingoiarla, non dormono i 2 s
    del nuovo tentativo e non proseguono voce per voce. La cattura solo esegui_caso."""
    def __init__(self, errore):
        super().__init__(errore.get("tipo", "errore"))
        self.errore = errore


def _sessione():
    return getattr(_LOCALE, "sessione", None)


def _avvolgi(nome, originale):
    def involucro(*a, **k):
        s = _sessione()
        if s is None:
            return originale(*a, **k)
        f = sys._getframe(1)                      # chi chiama nel gateway (route_chat, route_fast, …)
        return s.intercetta(nome, a, k, chiamante=f.f_code.co_name, frame=f)
    setattr(involucro, _MARCA, True)
    involucro.__wrapped__ = originale
    involucro.__name__ = getattr(originale, "__name__", nome)
    involucro.__doc__ = getattr(originale, "__doc__", None)
    return involucro


def installa():
    """Mette gli involucri sulle funzioni del gateway (una volta; di nuovo se qualcuno li ha tolti).
    Trasparenti fuori da una sessione del banco."""
    import ai_gateway as GW
    with _LUCCHETTO:
        for nome in INTERCETTATE:
            f = getattr(GW, nome)
            if not getattr(f, _MARCA, False):
                setattr(GW, nome, _avvolgi(nome, f))


def installato():
    import ai_gateway as GW
    return all(getattr(getattr(GW, n), _MARCA, False) for n in INTERCETTATE)


def _prefisso_estrazione():
    import collaudo_esteso as C
    return C.prompt_estrazione("x").split("\n\n")[0]


def _primo_testo(messages):
    for m in messages or []:
        c = m.get("content") if isinstance(m, dict) else None
        if isinstance(c, str):
            return c
        if isinstance(c, list):
            for b in c:
                if isinstance(b, dict) and b.get("type") == "text":
                    return b.get("text") or ""
        break
    return ""


def _urlopen(req, timeout):
    return urllib.request.urlopen(req, timeout=timeout)


class Sessione:
    """Una per caso. REGISTRO di ogni chiamata intercettata o fatta dal banco (funzione, esito, codice
    HTTP, modello) e dettaglio delle chiamate al modello (ruolo, modello chiesto ed effettivo, token,
    tempi, prompt, risposta, errore). L'esito del caso si decide dal registro, non dal valore che la
    funzione del prodotto restituisce (revisione interna #878, P1-2). Attiva solo nel thread che la apre.
    Alla prima chiamata fallita, alla scadenza o a una chiamata non prevista il caso si interrompe
    (CasoInterrotto) e ogni chiamata successiva è rifiutata subito."""

    def __init__(self, nome_modello, tempo=None):
        self.nome_modello = nome_modello
        self.modello = modello_id(nome_modello)
        self.tempo = TEMPO_PER_CASO if tempo is None else tempo
        self.scadenza = time.monotonic() + self.tempo
        self.chiamate = []            # solo le chiamate al modello (token, costi, tempi)
        self.registro = []            # ogni chiamata intercettata o fatta dal banco
        self.ripieghi_bloccati = []
        self.interruzione = None      # errore che ha interrotto il caso
        self._frame_claude = []       # frame del gateway che hanno già chiamato Claude (vedi _gpt_chat)

    def __enter__(self):
        installa()
        if not installato():          # fail-closed: senza involucri il banco non parte
            raise RuntimeError("involucri del gateway non installati")
        _LOCALE.sessione = self
        return self

    def __exit__(self, *exc):
        _LOCALE.sessione = None
        self._frame_claude = []
        return False

    def _interrompi(self, errore):
        if self.interruzione is None:
            self.interruzione = errore
        raise CasoInterrotto(self.interruzione)

    def _rifiuta_se_interrotta(self, funzione):
        if self.interruzione is not None:
            self.registro.append({"funzione": funzione, "esito": "rifiutata: caso già interrotto",
                                  "http": None, "modello": None})
            raise CasoInterrotto(self.interruzione)

    # chiamata diretta all'API: stessa richiesta del gateway, senza registro costi
    def chiama(self, model, messages, max_tokens, system=None, tools=None, timeout=TEMPO_MAX_CHIAMATA,
               temperature=0, cache_strumenti=False, ruolo="compito", funzione="chat (chiamata diretta)",
               registra_testi=True, registra_sistema=True):
        import os
        self._rifiuta_se_interrotta(funzione)
        voce = {"funzione": funzione, "ruolo": ruolo, "modello_richiesto": model, "max_tokens": max_tokens,
                "esito": None, "http": None}
        if registra_testi:            # regola AI-7: si registra il prompt (P2-3)
            voce["prompt"] = _testo_messaggi(messages)
            if system and registra_sistema:
                voce["sistema"] = system if isinstance(system, str) else json.dumps(system, ensure_ascii=False)
        self.chiamate.append(voce)
        self.registro.append(voce)
        t0 = time.monotonic()
        try:
            resto = self.scadenza - t0
            if resto <= 1:
                raise TempoEsaurito(f"tempo per caso ({self.tempo} s) esaurito")
            key = os.environ.get("ANTHROPIC_API_KEY")
            if not key:
                raise RuntimeError("ANTHROPIC_API_KEY non configurata")
            payload = {"model": model, "max_tokens": max_tokens, "messages": messages}
            if ("-5-5" not in model) and ("fable" not in model):      # stessa regola del gateway
                payload["temperature"] = temperature
            if system:
                payload["system"] = ([{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]
                                     if isinstance(system, str) else system)
            if tools:
                tp = [dict(t) for t in tools]
                if cache_strumenti:                                     # come _anthropic_stream
                    tp[-1] = {**tp[-1], "cache_control": {"type": "ephemeral"}}
                payload["tools"] = tp
            req = urllib.request.Request(URL_ANTHROPIC, data=json.dumps(payload).encode("utf-8"), method="POST",
                                         headers={"x-api-key": key, "anthropic-version": "2023-06-01",
                                                  "Content-Type": "application/json"})
            try:
                with _urlopen(req, timeout=max(1, min(timeout or TEMPO_MAX_CHIAMATA, TEMPO_MAX_CHIAMATA, resto))) as r:
                    voce["http"] = getattr(r, "status", None)
                    data = json.loads(r.read().decode("utf-8"))
            except urllib.error.HTTPError as he:
                tipo = ""
                try:
                    tipo = str((json.loads(he.read().decode("utf-8", "ignore")).get("error") or {}).get("type") or "")[:60]
                except Exception:
                    tipo = ""
                raise ErroreFornitore(he.code, tipo)
            u = data.get("usage") or {}
            cache_w = int(u.get("cache_creation_input_tokens") or 0)
            cache_r = int(u.get("cache_read_input_tokens") or 0)
            voce.update(modello_effettivo=data.get("model", ""), stop_reason=data.get("stop_reason"),
                        token_in=int(u.get("input_tokens") or 0) + cache_w + cache_r,
                        token_out=int(u.get("output_tokens") or 0),
                        token_cache_scritti=cache_w, token_cache_letti=cache_r,
                        esito="ok" if _con_contenuto(data) else "senza_contenuto")
            if registra_testi:
                voce["risposta"] = _testi(data)
            return data
        except Exception as e:
            scaduto = isinstance(e, TempoEsaurito) or (
                isinstance(e, TimeoutError) and time.monotonic() >= self.scadenza - 1)
            errore = errore_scadenza(self.tempo) if scaduto else descrivi_errore(e)
            voce.update(esito="errore", errore=errore, http=errore.get("http"))
            self._interrompi(errore)
        finally:
            voce["secondi"] = round(time.monotonic() - t0, 2)

    def chiama_estrazione(self, model, messages, max_tokens, **k):
        """Estrazione dei termini-chiave della chat: resta sul modello del prodotto (Haiku)."""
        return self.chiama(model, messages, max_tokens, ruolo="estrazione termini (modello del prodotto)")

    def intercetta(self, nome, a, k, chiamante="", frame=None):
        if nome == "_log_db":                             # nessun registro costi nella sessione
            self.registro.append({"funzione": nome, "esito": "non scritto", "http": None, "modello": None})
            return None
        self._rifiuta_se_interrotta(nome)
        if nome == "_anthropic_call":
            if frame is not None and not any(f is frame for f in self._frame_claude):
                self._frame_claude.append(frame)
            return self._anthropic_call(*a, **k)
        if nome == "_gpt_chat":
            if not any(f is frame for f in self._frame_claude):
                # GPT prima di qualsiasi chiamata a Claude nello stesso giro del gateway: è il PRIMO
                # percorso (route_chat manda a GPT-4o-mini i prompt «semplici» prima di Claude, P2-5),
                # non un ripiego. Nel banco si blocca e la chiamata prosegue sul modello in prova.
                voce = {"funzione": nome, "esito": "bloccato: primo percorso GPT", "http": None,
                        "modello": "GPT-4o-mini", "chiamante": chiamante,
                        "nota": ("nel prodotto questo prompt va prima a GPT-4o-mini (nessuna unità di misura): "
                                 "l'utente riceverebbe la risposta di GPT; il banco misura il modello in prova")}
                self.registro.append(voce)
                self.ripieghi_bloccati.append(voce)
                return None
            # GPT dopo Claude nello stesso giro del gateway: il prodotto risponderebbe con GPT al posto
            # del modello in prova (risposte vuote, o un errore ingoiato dal gateway). Il caso non misura
            # il modello: esito «errore», mai «ok».
            errore = {"tipo": "RipiegoBloccato",
                      "messaggio": (f"il prodotto qui avrebbe risposto con GPT-4o-mini ({chiamante or 'gateway'}, "
                                    "dopo una risposta vuota o un errore di Claude): bloccato, il caso non misura il modello")}
            voce = {"funzione": nome, "esito": "errore", "http": None, "modello": "GPT-4o-mini",
                    "chiamante": chiamante, "errore": errore}
            self.registro.append(voce)
            self.ripieghi_bloccati.append(voce)
            self._interrompi(errore)
        errore = {"tipo": "ChiamataBloccata", "messaggio": f"{nome}: chiamata non prevista nel banco, bloccata"}
        voce = {"funzione": nome, "esito": "errore", "http": None, "modello": None, "chiamante": chiamante,
                "errore": errore}
        self.registro.append(voce)
        self.ripieghi_bloccati.append(voce)
        self._interrompi(errore)

    def _anthropic_call(self, model, messages, max_tokens=800, temperature=0, tools=None, system=None, timeout=45):
        """Stessa firma di ai_gateway._anthropic_call. Il modello diventa quello in prova, salvo
        l'estrazione dei termini-chiave (prompt di ai.estrai_entita), che resta sul modello chiesto."""
        if _primo_testo(messages).startswith(_prefisso_estrazione()):
            m, ruolo = model, "estrazione termini (modello del prodotto)"
        else:
            m, ruolo = self.modello, f"compito (il prodotto chiede {model})"
        t0 = time.monotonic()
        data = self.chiama(m, messages, max_tokens, system=system, tools=tools, timeout=timeout,
                           temperature=temperature, ruolo=ruolo, funzione="_anthropic_call")
        return data, (time.monotonic() - t0) * 1000


def _testo_messaggi(messages):
    """Il testo dell'ultimo messaggio inviato (stringa, blocchi di testo o risultati di strumento)."""
    if not messages:
        return ""
    c = messages[-1].get("content") if isinstance(messages[-1], dict) else None
    if isinstance(c, str):
        return c
    parti = []
    for b in c or []:
        if isinstance(b, dict):
            if b.get("type") == "text":
                parti.append(b.get("text") or "")
            elif b.get("type") == "tool_result":
                parti.append(str(b.get("content") or ""))
    return "\n".join(parti)


def _con_contenuto(data):
    """True se la risposta ha testo con lettere o cifre, o una richiesta di strumento, e non è un rifiuto."""
    import ai_gateway as GW
    if (data or {}).get("stop_reason") == GW._STOP_RIFIUTO:
        return False
    if any(b.get("type") == "tool_use" for b in (data or {}).get("content", [])):
        return True
    return not GW.testo_senza_contenuto(_testi(data))


def errore_scadenza(tempo):
    """Scadenza del tempo per caso: un esito atteso, non un guasto. Nessun evento Sentry, nessun
    codice di riferimento (P2-1)."""
    return {"tipo": "TempoEsaurito", "messaggio": f"tempo per caso ({tempo} s) esaurito: caso interrotto",
            "nota": "tempo scaduto"}


def descrivi_errore(e):
    """Errore riportato, non nascosto: tipo, codice HTTP e tipo del fornitore se ci sono, messaggio
    generico col codice di riferimento (il dettaglio ripulito va nel log del server e a Sentry: un solo
    evento per caso, perché il caso si interrompe al primo errore)."""
    d = {"tipo": type(e).__name__, "messaggio": _testo_errore(e)}
    if isinstance(e, ErroreFornitore):
        d["http"] = e.codice
        if e.tipo:
            d["tipo_fornitore"] = e.tipo
    elif isinstance(e, (TempoEsaurito, TimeoutError)):
        d["nota"] = "tempo scaduto"
    return d


def esito_dal_registro(registro, esito_compito, gateway=False):
    """L'esito del caso: «errore» se una qualsiasi chiamata del registro è fallita o è stata bloccata
    come ripiego; altrimenti l'esito del compito. Mai «ok» con un errore nel registro.
    Percorso del gateway: se una chiamata del compito ha risposto senza contenuto, il prodotto può
    restituire lo stesso un valore di ripiego (traduci_campi_ricetta torna l'italiano): esito
    «senza_contenuto», non «ok». Nella chat l'esito «senza_contenuto» lo decide già il testo finale."""
    if any(v.get("esito") == "errore" for v in registro):
        return "errore"
    if gateway and esito_compito == "ok" and any(
            v.get("esito") == "senza_contenuto" and str(v.get("ruolo", "")).startswith("compito") for v in registro):
        return "senza_contenuto"
    return esito_compito or "errore"


# ── Esecuzione dei compiti ─────────────────────────────────────────────────────────────────────
def _sha(t):
    return hashlib.sha256((t or "").encode("utf-8")).hexdigest()


def _testi(data):
    return "".join(b.get("text", "") for b in (data or {}).get("content", []) if b.get("type") == "text")


def _voci_carta(inp):
    """Le voci dell'anteprima come le normalizza /chiedi/stream per «componi_menu» (routes/chat.py)."""
    voci = []
    for v in (inp or {}).get("voci") or []:
        if not isinstance(v, dict):
            continue
        nm = str(v.get("nome") or "").strip()
        if not nm:
            continue
        voci.append({"nome": nm, "prezzo": str(v.get("prezzo") or "").strip(),
                     "descrizione": str(v.get("descrizione") or "").strip(),
                     "sezione": str(v.get("sezione") or "").strip()})
    return voci


def analisi_allergeni_carta(voci):
    """Analisi degli allergeni che il prodotto fa quando la carta diventa un menu (/v1/menu/crea), su
    COPIE delle voci, e stato piatto per piatto per la conferma del ristoratore. Nessun salvataggio,
    nessuna conferma: la funzione di analisi è deterministica (nessun modello)."""
    import copy
    from routes.menu_builder import _analizza_voci_allergeni, stato_allergeni_voci
    copie = copy.deepcopy(voci)
    _analizza_voci_allergeni(copie, "it")
    return stato_allergeni_voci(copie, "it")


def _esegui_chat(s, db, caso):
    import collaudo_esteso as C
    import ai_gateway as GW
    import motore as Motore
    from ai import _TOOLS
    domanda = caso["domanda"]
    out = {"percorso": "/chiedi/stream (prompt di collaudo_esteso.prepara, istruzioni attuali)"}
    estrazione = {}
    p = C.prepara(db, domanda, "attuale", lambda q: C.estrai_entita_diretta(q, s.chiama_estrazione, estrazione))
    out["termini_estratti"] = p.get("termini_estratti")
    if "guida_navigazione" in p:
        out.update(esito="guida_navigazione", uscita=p["guida_navigazione"],
                   nota="la chat risponde con la guida di navigazione, senza modello")
        return out
    sistema, messaggio = p["sistema"], p["messaggio"]
    out.update(fenomeni_grafo=p["fenomeni_grafo"], grounding=p["grounding"], sistema_sha256=_sha(sistema),
               prompt_sha256=_sha(messaggio), sistema_caratteri=len(sistema), prompt_caratteri=len(messaggio),
               sistema=sistema, prompt=messaggio)          # regola AI-7: prompt registrato per intero
    messages = [{"role": "user", "content": messaggio}]
    r1 = s.chiama(s.modello, messages, C.MAX_TOKENS, system=sistema, tools=_TOOLS, cache_strumenti=True,
                  registra_sistema=False)
    testo = _testi(r1)
    usi = [b for b in r1.get("content", []) if b.get("type") == "tool_use"]
    strumenti, calcoli = [], []
    if usi:
        tu = usi[-1]                       # come /chiedi/stream: si esegue l'ultima richiesta di strumento
        nome, inp = tu.get("name") or "", tu.get("input") or {}
        seguito, ris = None, None
        if nome == "calcola":
            ris = Motore.esegui(inp.get("calcolo", ""), inp.get("parametri", {}))
            calcoli.append(ris)
            strumenti.append({"nome": nome, "input": inp, "risultato": ris, "eseguito": True})
            seguito = C.MAX_TOKENS_CALCOLA
        elif nome == "componi_menu":
            voci = _voci_carta(inp)
            out["carta"] = {"voci": voci, "allergeni_piatto_per_piatto": analisi_allergeni_carta(voci),
                            "nota": "analisi deterministica come /v1/menu/crea; nessun salvataggio, nessuna conferma"}
            ris = {"ok": True, "voci_n": len(voci),
                   "nota": ("anteprima mostrata all'utente; i prezzi sono suggeriti e da "
                            "verificare; ora l'utente corregge a parole o approva per generare")}
            strumenti.append({"nome": nome, "input": inp, "eseguito": True})
            seguito = MAX_TOKENS_CARTA
        else:
            strumenti.append({"nome": nome, "input": inp, "eseguito": False,
                              "nota": "strumento non eseguito nel banco (scrive file o legge altri archivi)"})
        if seguito:
            messages2 = messages + [
                {"role": "assistant", "content": [{"type": "tool_use", "id": tu.get("id"), "name": tu.get("name"), "input": inp}]},
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tu.get("id"),
                                              "content": json.dumps(ris, ensure_ascii=False)}]},
            ]
            testo += _testi(s.chiama(s.modello, messages2, seguito, system=sistema, cache_strumenti=True,
                                     ruolo="compito (continuazione dopo lo strumento)", registra_sistema=False))
    if caso["compito"] == "carta" and "carta" not in out:
        out["carta"] = None
        out["nota_carta"] = "il modello non ha usato lo strumento della carta (componi_menu)"
    senza = GW.testo_senza_contenuto(testo) or r1.get("stop_reason") == GW._STOP_RIFIUTO
    out.update(esito="senza_contenuto" if senza and not out.get("carta") else "ok",
               uscita=GW.togli_marcatori(testo).strip(), stop_reason=r1.get("stop_reason"), strumenti=strumenti,
               controllo_numeri=C.controllo_numeri(testo, domanda, sistema + "\n\n" + messaggio, calcoli))
    if senza:
        out["nota_contenuto"] = ("risposta senza contenuto o rifiuto: il prodotto riproverebbe una volta, "
                                 "il banco la registra così com'è")
    return out


def _esegui_gateway(db, caso):
    import builder
    c = caso["compito"]
    if c == "ricetta":
        r = builder.genera_ricetta(db, caso["richiesta"], disciplina=caso["disciplina"], lang="it")
        percorso = "builder.genera_ricetta (come /v1/genera-ricetta, lang it, senza salvataggio)"
    elif c == "variante":
        r = builder.genera_twist(caso["ricetta_madre"], caso["modifica"], lang=caso["lingua"])
        percorso = "builder.genera_twist (come /v1/ricetta/<id>/twist, senza salvataggio)"
    else:
        r = builder.traduci_campi_ricetta(caso["ricetta"], caso["lingua"])
        percorso = ("builder.traduci_campi_ricetta (traduzione dei campi di una ricetta, nessuna cache; "
                    "NON usata da nessuna rotta del prodotto)")
    out = {"percorso": percorso, "uscita": r}
    if isinstance(r, dict) and r.get("errore"):
        out.update(esito="errore_prodotto", errore_prodotto=str(r.get("errore"))[:300])
    else:
        out["esito"] = "ok"          # provvisorio: l'esito vero lo decide il registro (esegui_caso)
    return out


def esegui_caso(db, caso, nome_modello, tempo=None):
    """Un caso già validato, un modello. Non solleva: l'errore finisce nel risultato."""
    t0 = time.monotonic()
    tempo = TEMPO_PER_CASO if tempo is None else tempo
    rec = {"id": caso["id"], "compito": caso["compito"], "modello_in_prova": nome_modello,
           "modello_richiesto": modello_id(nome_modello)}
    s = Sessione(nome_modello, tempo)
    try:
        with s:
            if caso["compito"] in COMPITI_CHAT:
                rec.update(_esegui_chat(s, db, caso))
            else:
                rec.update(_esegui_gateway(db, caso))
    except CasoInterrotto as ci:
        rec.update(esito="errore", errore=ci.errore)
    except Exception as e:
        rec.update(esito="errore", errore=descrivi_errore(e))
    # l'esito si decide dal REGISTRO, non dal valore restituito dal prodotto (P1-2)
    rec["esito"] = esito_dal_registro(s.registro, rec.get("esito"), gateway=caso["compito"] not in COMPITI_CHAT)
    if rec["esito"] == "senza_contenuto" and caso["compito"] not in COMPITI_CHAT:
        rec["nota_contenuto"] = ("almeno una chiamata del compito ha risposto senza contenuto: l'uscita può "
                                 "essere il ripiego del prodotto (per la traduzione: il testo italiano)")
    if rec["esito"] == "errore" and "errore" not in rec:
        rec["errore"] = s.interruzione or next(v["errore"] for v in s.registro if v.get("errore"))
    rec["chiamate"] = s.chiamate
    rec["registro"] = [{"funzione": v.get("funzione"), "esito": v.get("esito"), "http": v.get("http"),
                        "modello": v.get("modello_effettivo") or v.get("modello_richiesto") or v.get("modello")}
                       for v in s.registro]
    rec["http"] = [v["http"] for v in s.registro if v.get("http") is not None]
    rec["ripieghi_bloccati"] = s.ripieghi_bloccati
    if any(v.get("esito") == "bloccato: primo percorso GPT" for v in s.registro):
        rec["nota_fedelta"] = ("nel prodotto almeno un prompt di questo caso va prima a GPT-4o-mini: l'utente "
                               "riceverebbe GPT, il banco mostra il modello in prova")
    errori = [c["errore"] for c in s.registro if c.get("errore")]
    if errori:
        rec["errori_chiamate"] = errori
    rec["modelli_effettivi"] = [c.get("modello_effettivo", "") for c in s.chiamate if c.get("modello_effettivo")]
    tin = sum(c.get("token_in", 0) for c in s.chiamate)
    tout = sum(c.get("token_out", 0) for c in s.chiamate)
    costi = [costo_stimato(c["modello_richiesto"], c.get("token_in", 0), c.get("token_out", 0))
             for c in s.chiamate if c.get("token_in") or c.get("token_out")]
    rec.update(token_in=tin, token_out=tout,
               costo_stimato_usd=None if any(x is None for x in costi) else round(sum(costi), 6),
               secondi=round(time.monotonic() - t0, 2))
    return rec
