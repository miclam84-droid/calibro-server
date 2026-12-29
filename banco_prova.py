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
  scrive il registro costi; le chiamate ad altri fornitori (GPT, Mistral, Gemini) sono bloccate e
  registrate. Fuori dalla sessione il gateway resta identico (involucri trasparenti, c'è un test).
Dopo la #877 (chat mai vuote, solo Anthropic) il banco segue la STESSA catena del prodotto: primo giro
(modello, poi l'altro modello Anthropic collaudato), continuazione dopo uno strumento (continuazione,
istruzione esplicita, altro modello). Ogni passaggio a un modello diverso da quello in prova si esegue
davvero (come nel prodotto) ma rende il caso «ripiego», mai «ok», col modello effettivo nel registro.
L'avviso al titolare (ai_gateway.avvisa_titolare) dentro una sessione non parte: resta nel registro.
Database: solo la connessione in sola lettura passata dal chiamante. Nessuna scrittura di file,
menu, ricette, cache delle traduzioni o registro costi.
"""
import gc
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


def costo_stimato(model, token_in, token_out, cache_scritti=0, cache_letti=0):
    """Costo stimato col metodo di ai_gateway.costo_usd (revisione interna #879, P2-2): `token_in` comprende i token
    di cache, che si contano al loro prezzo (scrittura 1,25×, lettura 0,1× il prezzo d'ingresso). Prima tutta la
    cache valeva il prezzo pieno e la nota diceva «stima per eccesso»: falso per la scrittura in cache.
    None se il prezzo del modello non è noto (lo si dice, non si inventa)."""
    import ai_gateway as GW
    p, _ = prezzo(model)
    if p is None:
        return None
    base = max(0, int(token_in or 0) - int(cache_scritti or 0) - int(cache_letti or 0))
    return round(GW.costo_usd(p, base, token_out, cache_scritti, cache_letti), 6)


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
                "_gemini_call", "_log_db", "avvisa_titolare")

# Revisione interna #878, verifica di chiusura P2-a. Nel thread del banco, a sessione aperta, il GC ciclico può
# finalizzare un oggetto di un'ALTRA richiesta (lo stream di un utente rimasto in un ciclo di riferimenti): il
# suo «finally» chiama _log (riga dei costi dell'utente). Quella chiamata non è partita dal banco e non va
# intercettata. Un contextvar non basta (il finalizzatore gira nel contesto del thread del banco), né cercare
# esegui_caso nello stack (il finalizzatore gira SOPRA lo stack del banco, nel punto in cui è scattato il GC).
# Il GC chiama i finalizzatori fra le fasi «start» e «stop» delle sue callback, nello stesso thread: durante
# una raccolta in questo thread gli involucri passano la chiamata alla funzione originale, come fuori.
_GC = threading.local()


def _fase_gc(fase, info):
    _GC.in_corso = fase == "start"


def _in_raccolta_gc():
    return getattr(_GC, "in_corso", False)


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
        if s is None or _in_raccolta_gc():        # P2-a: un finalizzatore di un'altra richiesta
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
        if _fase_gc not in gc.callbacks:
            gc.callbacks.append(_fase_gc)
        for nome in INTERCETTATE:
            f = getattr(GW, nome)
            if not getattr(f, _MARCA, False):
                setattr(GW, nome, _avvolgi(nome, f))


def installato():
    import ai_gateway as GW
    return _fase_gc in gc.callbacks and all(getattr(getattr(GW, n), _MARCA, False) for n in INTERCETTATE)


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
        self.ripieghi_bloccati = []   # chiamate bloccate (altri fornitori, chiamate non previste)
        self.ripieghi = []            # passaggi del prodotto a un modello diverso da quello in prova (eseguiti)
        self.interruzione = None      # errore che ha interrotto il caso
        self._giri = []               # [(frame del gateway, primo modello chiesto dal prodotto in quel giro)]

    def __enter__(self):
        installa()
        if not installato():          # fail-closed: senza involucri il banco non parte
            raise RuntimeError("involucri del gateway non installati")
        _LOCALE.sessione = self
        return self

    def __exit__(self, *exc):
        _LOCALE.sessione = None
        self._giri = []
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
               registra_testi=True, registra_sistema=True, ripiego=None):
        """`ripiego`: None, oppure un dizionario che descrive il passaggio del prodotto a un modello diverso
        da quello in prova (la chiamata si fa comunque, come nel prodotto; esito «ripiego»)."""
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
            if ripiego is not None:
                voce["esito"] = "ripiego" if voce["esito"] == "ok" else "ripiego senza contenuto"
                self.ripieghi.append({**ripiego, "modello_richiesto": model,
                                      "modello_effettivo": voce["modello_effettivo"], "esito": voce["esito"]})
            if registra_testi:
                voce["risposta"] = _testi(data)
            return data
        except Exception as e:
            scaduto = isinstance(e, TempoEsaurito) or (
                isinstance(e, TimeoutError) and time.monotonic() >= self.scadenza - 1)
            errore = errore_scadenza(self.tempo) if scaduto else descrivi_errore(e)
            # P2-d: una risposta 200 malformata conserva il suo codice HTTP nel registro
            voce.update(esito="errore", errore=errore, http=errore.get("http", voce.get("http")))
            self._interrompi(errore)
        finally:
            voce["secondi"] = round(time.monotonic() - t0, 2)

    def chiama_estrazione(self, model, messages, max_tokens, **k):
        """Estrazione dei termini-chiave della chat: resta sul modello del prodotto (Haiku)."""
        return self.chiama(model, messages, max_tokens, ruolo="estrazione termini (modello del prodotto)")

    def chiama_passo(self, model, messages, max_tokens, giro, passo, **k):
        """Un passo della catena della chat (primo giro o continuazione), come il prodotto dopo la #877: se il
        passo va a un modello diverso da quello in prova la chiamata si fa (come nel prodotto) ma è un ripiego."""
        if model == self.modello:
            return self.chiama(model, messages, max_tokens, ruolo=f"compito ({giro}, passo {passo})", **k)
        return self.chiama(model, messages, max_tokens, ruolo=f"ripiego: altro modello ({giro}, passo {passo})",
                           ripiego={"funzione": "chat (chiamata diretta)", "giro": giro, "passo": passo}, **k)

    def _modello_primo(self, frame, model):
        """Il modello che il prodotto chiede PER PRIMO nel giro del gateway, cioè nella funzione che chiama
        _anthropic_call (route_chat, _testo_anthropic di route_fast/route_quality, _continuazione_route_chat).
        Nel banco quel modello diventa il modello in prova; ogni altro modello chiesto nello stesso giro è il
        passaggio del prodotto all'altro modello Anthropic (ripiego). La continuazione dopo lo strumento,
        chiamata direttamente da route_chat, eredita il giro di route_chat."""
        if frame is None:
            return model
        for f, primo in self._giri:
            if f is frame:
                return primo
        for f, primo in self._giri:
            if f is frame.f_back:
                self._giri.append((frame, primo))
                return primo
        self._giri.append((frame, model))
        return model

    def intercetta(self, nome, a, k, chiamante="", frame=None):
        if nome == "_log_db":                             # nessun registro costi nella sessione
            self.registro.append({"funzione": nome, "esito": "non scritto", "http": None, "modello": None})
            return None
        if nome == "avvisa_titolare":
            # Verifica di chiusura P2-c: un caso del banco non avvisa MAI il titolare (nessuna riga
            # [AVVISO-TITOLARE], nessun evento errori_interni, nessuna riga in ai_usage_log, quindi niente nel
            # contatore «avvisi_titolare» di /admin/costi-ai). Resta nel registro come «errore»: il prodotto qui
            # ha esaurito la catena senza risposta (l'utente avrebbe l'errore onesto). Come l'originale: non
            # solleva, ritorna None.
            codice = str(a[0] if a else k.get("codice", ""))[:60]
            self.registro.append({
                "funzione": nome, "esito": "errore", "http": None, "modello": None, "chiamante": chiamante,
                "codice": codice, "nota": "avviso al titolare soppresso nel banco",
                "errore": {"tipo": "AvvisoTitolare",
                           "messaggio": (f"qui il prodotto avrebbe avvisato il titolare ({codice}): catena esaurita "
                                         "senza risposta; nel banco l'avviso non parte")}})
            return None
        self._rifiuta_se_interrotta(nome)
        if nome == "_anthropic_call":
            return self._anthropic_call(*a, _frame=frame, _chiamante=chiamante, **k)
        # Dopo la #877 il gateway non chiama più GPT, Mistral o Gemini per l'utente, né lo stream fuori dalla
        # chat: dentro una sessione ogni altra chiamata è non prevista. Bloccata, caso interrotto («errore»).
        errore = {"tipo": "ChiamataBloccata", "messaggio": f"{nome}: chiamata non prevista nel banco, bloccata"}
        voce = {"funzione": nome, "esito": "errore", "http": None, "modello": None, "chiamante": chiamante,
                "errore": errore}
        self.registro.append(voce)
        self.ripieghi_bloccati.append(voce)
        self._interrompi(errore)

    def _anthropic_call(self, model, messages, max_tokens=800, temperature=0, tools=None, system=None, timeout=45,
                        _frame=None, _chiamante=""):
        """Stessa firma di ai_gateway._anthropic_call. Il primo modello che il prodotto chiede nel giro diventa
        quello in prova; l'estrazione dei termini-chiave (prompt di ai.estrai_entita) resta sul modello chiesto.
        Un altro modello nello stesso giro (route_fast Haiku → Sonnet, route_chat modello → altro modello) è il
        passaggio del prodotto all'altro modello Anthropic: la chiamata va a QUEL modello, come nel prodotto,
        ed è un ripiego (il caso non è «ok»). Se quel modello è proprio quello in prova, non è un ripiego."""
        ripiego = None
        if _primo_testo(messages).startswith(_prefisso_estrazione()):
            m, ruolo = model, "estrazione termini (modello del prodotto)"
        else:
            primo = self._modello_primo(_frame, model)
            if model == primo or model == self.modello:
                m, ruolo = self.modello, f"compito (il prodotto chiede {model})"
            else:
                m, ruolo = model, f"ripiego: altro modello del prodotto ({model}, dopo {primo})"
                ripiego = {"funzione": "_anthropic_call", "chiamante": _chiamante}
        t0 = time.monotonic()
        data = self.chiama(m, messages, max_tokens, system=system, tools=tools, timeout=timeout,
                           temperature=temperature, ruolo=ruolo, funzione="_anthropic_call", ripiego=ripiego)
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
    «senza_contenuto», non «ok». Nella chat l'esito «senza_contenuto» lo decide già il testo finale.
    Dopo la #877: se il prodotto è passato a un modello diverso da quello in prova (altro modello Anthropic),
    l'esito è «ripiego», mai «ok» (il caso non misura solo il modello in prova)."""
    if any(v.get("esito") == "errore" for v in registro):
        return "errore"
    if esito_compito != "ok":
        return esito_compito or "errore"
    if any(str(v.get("esito", "")).startswith("ripiego") for v in registro):
        return "ripiego"
    if gateway and any(
            v.get("esito") == "senza_contenuto" and str(v.get("ruolo", "")).startswith("compito") for v in registro):
        return "senza_contenuto"
    return "ok"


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
    # Primo giro come /chiedi/stream dopo la #877 (GW.aperture_primo_giro): il modello in prova, poi, per una
    # risposta senza contenuto, l'altro modello Anthropic collaudato (un ripiego: il caso non è «ok»). Un
    # errore (rete, tempo, 4xx/5xx) interrompe il caso con esito «errore» (il prodotto passerebbe all'altro
    # modello: il caso non misura il modello in prova).
    stop_giri = {"primo": [], "continuazione": []}
    out["passi_primo_giro"] = []
    r1, testo, usi, mod_giro = None, "", [], s.modello
    for passo, mod in zip(GW.PASSI_PRIMO_GIRO, (s.modello, GW.altro_modello_collaudato(s.modello))):
        out["passi_primo_giro"].append(passo)
        r1 = s.chiama_passo(mod, messages, C.MAX_TOKENS, "primo", passo, system=sistema, tools=_TOOLS,
                            cache_strumenti=True, registra_sistema=False)
        mod_giro = mod
        stop_giri["primo"].append(r1.get("stop_reason"))
        testo = C.testo_del_giro(r1)
        usi = [b for b in r1.get("content", []) if b.get("type") == "tool_use"]
        if usi or not GW.testo_senza_contenuto(testo):
            break
    strumenti, calcoli = [], []
    seguito = ""
    continuazione_vuota = False
    if usi:
        tu = usi[-1]                       # come /chiedi/stream: si esegue l'ultima richiesta di strumento
        nome, inp = tu.get("name") or "", tu.get("input") or {}
        max_seguito, ris = None, None
        if nome == "calcola":
            ris = Motore.esegui(inp.get("calcolo", ""), inp.get("parametri", {}))
            calcoli.append(ris)
            strumenti.append({"nome": nome, "input": inp, "risultato": ris, "eseguito": True})
            max_seguito = C.MAX_TOKENS_CALCOLA
        elif nome == "componi_menu":
            voci = _voci_carta(inp)
            out["carta"] = {"voci": voci, "allergeni_piatto_per_piatto": analisi_allergeni_carta(voci),
                            "nota": "analisi deterministica come /v1/menu/crea; nessun salvataggio, nessuna conferma"}
            ris = {"ok": True, "voci_n": len(voci),
                   "nota": ("anteprima mostrata all'utente; i prezzi sono suggeriti e da "
                            "verificare; ora l'utente corregge a parole o approva per generare")}
            strumenti.append({"nome": nome, "input": inp, "eseguito": True})
            max_seguito = MAX_TOKENS_CARTA
        else:
            strumenti.append({"nome": nome, "input": inp, "eseguito": False,
                              "nota": "strumento non eseguito nel banco (scrive file o legge altri archivi)"})
        if max_seguito:
            # Continuazione come /chiedi/stream dopo la #877: il turno dell'assistente tiene il testo scritto
            # prima dello strumento (GW.messaggi_dopo_strumento), senza strumenti; catena unica: continuazione,
            # istruzione esplicita (stesso modello), altro modello Anthropic collaudato (ripiego); un tentativo
            # nuovo parte solo entro GW.TEMPO_MASSIMO_NUOVO_TENTATIVO secondi; parte dal modello del primo giro.
            messages2 = GW.messaggi_dopo_strumento(messages, testo, tu, ris)
            m_istr = GW.messaggi_con_istruzione(messages2, "it")
            passi = [("continuazione", mod_giro, messages2), ("istruzione", mod_giro, m_istr),
                     ("altro_modello", GW.altro_modello_collaudato(mod_giro), m_istr)]
            out["passi_continuazione"] = []
            inizio = GW._orologio()
            for passo, mod, msgs in passi:
                if out["passi_continuazione"] and GW._orologio() - inizio >= GW.TEMPO_MASSIMO_NUOVO_TENTATIVO:
                    out["tempo_massimo_superato"] = True
                    break
                out["passi_continuazione"].append(passo)
                r2 = s.chiama_passo(mod, msgs, max_seguito, "continuazione", passo, system=sistema,
                                    registra_sistema=False)
                stop_giri["continuazione"].append(r2.get("stop_reason"))
                seguito = C.testo_del_giro(r2)
                if not GW.testo_senza_contenuto(seguito):
                    break
            continuazione_vuota = GW.testo_senza_contenuto(seguito)
            if continuazione_vuota:
                seguito = ""
    if caso["compito"] == "carta" and "carta" not in out:
        out["carta"] = None
        out["nota_carta"] = "il modello non ha usato lo strumento della carta (componi_menu)"
    totale = testo + seguito
    # senza contenuto: nessun testo vero; dopo uno strumento eseguito, la continuazione è rimasta senza testo
    # (il prodotto chiude con l'errore onesto per «calcola», con la nota sotto la carta per «componi_menu»)
    senza = continuazione_vuota or GW.testo_senza_contenuto(totale)
    out.update(esito="senza_contenuto" if senza and not out.get("carta") else "ok",
               uscita=totale.strip(), stop_reason=r1.get("stop_reason"), stop_reasons=stop_giri,
               strumenti=strumenti,
               controllo_numeri=C.controllo_numeri(totale, domanda, sistema + "\n\n" + messaggio, calcoli))
    if senza:
        out["nota_contenuto"] = ("risposta senza contenuto o rifiuto anche dopo la catena del prodotto (primo giro: "
                                 "modello, altro modello; dopo lo strumento: continuazione, istruzione esplicita, "
                                 "altro modello): l'utente riceverebbe l'errore onesto o la nota sotto il risultato")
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
    rec["ripieghi"] = s.ripieghi
    if s.ripieghi:
        rec["nota_ripiego"] = ("il prodotto qui è passato a un modello diverso da quello in prova ("
                               + ", ".join(sorted({r["modello_effettivo"] or r["modello_richiesto"] for r in s.ripieghi}))
                               + "): il caso non misura solo il modello in prova, mai «ok»")
    errori = [c["errore"] for c in s.registro if c.get("errore")]
    if errori:
        rec["errori_chiamate"] = errori
    rec["modelli_effettivi"] = [c.get("modello_effettivo", "") for c in s.chiamate if c.get("modello_effettivo")]
    tin = sum(c.get("token_in", 0) for c in s.chiamate)
    tout = sum(c.get("token_out", 0) for c in s.chiamate)
    costi = [costo_stimato(c["modello_richiesto"], c.get("token_in", 0), c.get("token_out", 0),
                           c.get("token_cache_scritti", 0), c.get("token_cache_letti", 0))
             for c in s.chiamate if c.get("token_in") or c.get("token_out")]
    rec.update(token_in=tin, token_out=tout,
               costo_stimato_usd=None if any(x is None for x in costi) else round(sum(costi), 6),
               secondi=round(time.monotonic() - t0, 2))
    return rec
