"""
AI Gateway — Matter Lab
=======================
Layer di astrazione obbligatorio tra l'applicazione e i provider AI.
L'app non chiama mai i provider direttamente — passa sempre da qui.

Principio: ogni provider ha un adapter dedicato.
Aggiungere Gemini/Grok/Llama = 1 adapter, zero modifiche applicative.

Route disponibili:
  route_chat()        → modello Anthropic del piano → l'altro modello Anthropic collaudato (chat F&B con tool-calling)
  route_fast()        → Haiku → Sonnet (quiz, traduzioni, task rapidi)
  route_quality()     → Sonnet → Haiku (generazioni con JSON affidabile)
  route_embeddings()  → OpenAI text-embedding-3-small (ricerca semantica: non scrive testo per l'utente)
  route_stt()         → OpenAI Whisper (trascrizione della voce: non scrive testo per l'utente)
  route_analisi_foto() → Claude: Sonnet (Pro) → Haiku → None con avviso al titolare («Analisi foto» mostrata
                        all'utente in chat e in Causa, /v1/vision). Mai GPT.
  route_vision()      → lettura delle foto delle SCHEDE (dati estratti, mai mostrati come testo libero): OpenAI
                        Vision gpt-4o-mini con ripiego Claude Haiku, come oggi; con LETTURA_FOTO_SCHEDE=claude
                        Claude Haiku → Sonnet (da accendere dopo il collaudo con foto vere)
  route_moderation()  → OpenAI Moderation (filtra contenuti: non scrive testo per l'utente)

DECISIONE DEL TITOLARE (29/12 14:40): nessun testo mostrato all'utente viene da GPT o da altri fornitori non
collaudati (Mistral, Gemini). Gli adattatori _gpt_chat, _mistral_call e _gemini_call restano SOLO per gli
strumenti admin (routes/admin.py, routes/admin_migrazioni.py): tests/test_nessun_gpt_per_l_utente.py fallisce
se una funzione che produce testo per l'utente può chiamarli.

Logging centralizzato: ogni chiamata logga provider, modello, latenza, costo stimato.
"""

import json
import os
import time
import urllib.request
import urllib.error
import re

# ── Costanti ────────────────────────────────────────────────────────────────
_ANTHROPIC_URL  = "https://api.anthropic.com/v1/messages"
_ANTHROPIC_BATCH_URL = "https://api.anthropic.com/v1/messages/batches"
_MISTRAL_URL    = "https://api.mistral.ai/v1/chat/completions"
_OPENAI_URL     = "https://api.openai.com/v1"
_GEMINI_URL     = "https://generativelanguage.googleapis.com/v1beta/models"

_MODEL_SONNET   = "claude-sonnet-5-5"
_MODEL_OPUS     = "claude-opus-5-5"     # premium, per ragionamento ambiguo ad alta posta (diagnosi)
_MODEL_HAIKU    = "claude-haiku-5-5"    # 10x piu economico di 4.5 e migliore, per task rapidi
_MODEL_FABLE    = "claude-fable-5-2"    # solo collaudo comparativo admin (collaudo_esteso), mai agli utenti
_MODEL_MISTRAL  = "mistral-small-latest"
_MODEL_GEMINI   = "gemini-2.5-flash"
_MODEL_EMBED    = "text-embedding-3-small"
_MODEL_WHISPER  = "whisper-1"
_MODEL_VISION   = "gpt-4o-mini"
_MODEL_GPT_CHAT = "gpt-4o-mini"   # solo strumenti admin (mai testo per l'utente: vedi l'intestazione)
_MODEL_MODERAT  = "omni-moderation-latest"

# Costi stimati per MTok (USD) — per logging
_COSTS = {
    _MODEL_SONNET:  {"in": 2.00,  "out": 10.00},   # Sonnet 5.5 (era loggato a 3/15 del vecchio 4.5)
    _MODEL_OPUS:    {"in": 4.00,  "out": 20.00},    # Opus 5.5
    _MODEL_HAIKU:   {"in": 0.10,  "out": 0.50},     # Haiku 5.5 (era 1/5 del vecchio 4.5)
    _MODEL_FABLE:   {"in": 8.00,  "out": 40.00},    # Fable 5.2 (solo collaudo comparativo admin)
    _MODEL_MISTRAL: {"in": 0.10,  "out": 0.30},
    _MODEL_EMBED:   {"in": 0.02,  "out": 0.00},
    _MODEL_VISION:  {"in": 0.15,  "out": 0.60},
}


# Revisione interna #879 (P2-2): prezzo dei token della cache dei prompt (documentazione Anthropic «Prompt caching»
# e listino: la SCRITTURA in cache con durata di 5 minuti, quella del cache_control «ephemeral» che usiamo, costa
# 1,25 volte il prezzo d'ingresso; la LETTURA dalla cache 0,1 volte). Prima i token di cache si contavano a prezzo
# pieno nel collaudo («stima per eccesso»: falsa per la scrittura, che costa di più) e non si contavano affatto in
# ai_usage_log.
MOLTIPLICATORE_CACHE_SCRITTURA = 1.25
MOLTIPLICATORE_CACHE_LETTURA = 0.10
METODO_COSTO = ("token in ingresso non in cache × prezzo d'ingresso + token scritti in cache × 1,25 × prezzo "
                "d'ingresso + token letti dalla cache × 0,1 × prezzo d'ingresso + token in uscita × prezzo d'uscita "
                "(campi usage dell'API: input_tokens, cache_creation_input_tokens, cache_read_input_tokens, "
                "output_tokens; moltiplicatori della cache dalla documentazione Anthropic, scrittura a 5 minuti)")


def costo_usd(prezzi, tokens_in=0, tokens_out=0, cache_scritti=0, cache_letti=0):
    """Costo stimato in dollari col METODO_COSTO. `prezzi` = {"in", "out"} in $ per milione; `tokens_in` sono i
    token d'ingresso NON in cache (input_tokens dell'API)."""
    p_in, p_out = float(prezzi.get("in", 0)), float(prezzi.get("out", 0))
    return (int(tokens_in or 0) * p_in + int(cache_scritti or 0) * p_in * MOLTIPLICATORE_CACHE_SCRITTURA
            + int(cache_letti or 0) * p_in * MOLTIPLICATORE_CACHE_LETTURA + int(tokens_out or 0) * p_out) / 1_000_000


# ── Log centralizzato ────────────────────────────────────────────────────────
def _log(provider, model, route, latency_ms, tokens_in=0, tokens_out=0, error=None, cache_scritti=0, cache_letti=0):
    cost = _COSTS.get(model, {"in":0,"out":0})
    cost_usd = costo_usd(cost, tokens_in, tokens_out, cache_scritti, cache_letti)
    status = "ERROR" if error else "OK"
    print(
        f"[GW] {status} provider={provider} model={model} route={route} "
        f"lat={latency_ms:.0f}ms tok_in={tokens_in} tok_out={tokens_out} "
        + (f"cache_w={cache_scritti} cache_r={cache_letti} " if (cache_scritti or cache_letti) else "")
        + f"cost=${cost_usd:.6f}" + (f" err={error}" if error else ""),
        flush=True
    )
    # Scrittura in tabella ai_usage_log per il pannello costi.
    # NON deve MAI bloccare o rallentare la risposta all'utente: se il DB
    # è lento o giù, il log si perde ma la chiamata AI va comunque a buon fine.
    _log_db(provider, model, route, latency_ms, tokens_in, tokens_out, cost_usd, error)


def _ripulisci_err(error):
    """Testo d'errore per ai_usage_log.error: stessa ripulitura di errori_interni (revisore
    25/12, riserva su #839: le tabelle di log non ricevono email, token, chiavi o DETAIL)."""
    from errori_interni import ripulisci
    return ripulisci(str(error), 100_000)[:200]   # ripulito, poi i primi 200 come prima


def _log_db(provider, model, route, latency_ms, tokens_in, tokens_out, cost_usd, error):
    # Attribuzione per-utente: rimandata alla v2 (serve passare user_id in modo
    # thread-safe, allineato al modello condiviso con Cifra/Galileo). Per ora
    # tracciamo costo totale/periodo/modello/errori — il 90% del valore.
    try:
        from config import DATABASE_URL
        if not DATABASE_URL:
            return
        from db import _get_conn, _release_conn
        conn = _get_conn()
        try:
            cur = conn.cursor()
            cur.execute("""
                CREATE TABLE IF NOT EXISTS ai_usage_log (
                    id BIGSERIAL PRIMARY KEY,
                    ts TIMESTAMPTZ DEFAULT NOW(),
                    conto_id TEXT,
                    user_id TEXT,
                    provider TEXT,
                    model TEXT,
                    route TEXT,
                    tokens_in INTEGER DEFAULT 0,
                    tokens_out INTEGER DEFAULT 0,
                    cost_usd NUMERIC(12,8) DEFAULT 0,
                    latency_ms INTEGER DEFAULT 0,
                    error TEXT
                )
            """)
            cur.execute("""
                INSERT INTO ai_usage_log
                    (provider, model, route, tokens_in, tokens_out, cost_usd, latency_ms, error)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
            """, (provider, model, route, tokens_in, tokens_out,
                  cost_usd, int(latency_ms or 0), (_ripulisci_err(error) if error else None)))
            conn.commit(); cur.close()
        finally:
            _release_conn(conn)
    except Exception:
        # Log best-effort: qualsiasi errore qui viene ingoiato per non impattare l'utente.
        pass


# ── Avviso al titolare quando la chat resta senza risposta (decisione del titolare, 29/12 14:40) ─────────
# Ordine unico della chat: modello del piano → l'altro modello Anthropic collaudato → errore onesto con
# rimborso + AVVISO al titolare. L'avviso usa i registri che esistono già nel progetto, senza dati dell'utente
# (né la domanda né il testo: solo codice, modelli e nomi delle eccezioni):
# - riga di log «[AVVISO-TITOLARE] codice=… rif=…» ed errori_interni.registra (log protetto + Sentry, che
#   avvisa il titolare quando è configurato);
# - una riga in ai_usage_log con route «avviso:<codice>»: il contatore si legge da /admin/costi-ai
#   (campo «avvisi_titolare»).
AVVISO_MODELLI_NON_RAGGIUNGIBILI = "chat_modelli_non_raggiungibili"   # tutti i tentativi: rete, timeout, 5xx
AVVISO_SENZA_RISPOSTA = "chat_senza_risposta"                         # almeno un modello ha risposto senza testo
# PR chat-seguito-877: l'«Analisi foto» (/v1/vision) passa su Claude con lo stesso ordine e lo stesso avviso
AVVISO_FOTO_NON_RAGGIUNGIBILE = "foto_modelli_non_raggiungibili"
AVVISO_FOTO_SENZA_RISPOSTA = "foto_senza_risposta"
# Revisione interna #879 (P1): una foto già controllata e preparata (preparazione_foto) che l'API rifiuta con 400 su
# tutti e due i modelli non è un errore dell'utente riconosciuto né un servizio giù: avviso col suo codice (la
# preparazione ha lasciato passare qualcosa) e all'utente «non sono riuscito a leggere questa foto», mai «servizio
# non disponibile». Errore inatteso nel percorso della foto (un difetto del codice): avviso col suo codice.
AVVISO_FOTO_RIFIUTATA = "foto_rifiutata_dal_fornitore"
AVVISO_FOTO_ERRORE_INTERNO = "foto_errore_interno"
ROUTE_AVVISO = "avviso:"


def avvisa_titolare(codice, dettaglio=""):
    """Registra l'avviso al titolare (vedi sopra). Non solleva mai: ritorna il codice di riferimento o None."""
    try:
        from errori_interni import nuovo_rif, registra, ripulisci
        rif = nuovo_rif()
        dett = ripulisci(dettaglio, 300)
        print(f"[AVVISO-TITOLARE] codice={codice} rif={rif} {dett}", flush=True)
        registra(RuntimeError(f"[AVVISO-TITOLARE] {codice}: {dett}"), rif, "avviso al titolare: " + codice)
        _log_db("matter", "-", ROUTE_AVVISO + codice, 0, 0, 0, 0, f"rif={rif} {dett}")
        return rif
    except Exception:
        return None


# Orologio della chat (monotono). Un solo punto, così i test del limite dei 100 s lo possono sostituire.
_orologio = time.monotonic


def _adesso():
    """Il valore di _orologio al momento della chiamata (i test lo sostituiscono sul modulo)."""
    return _orologio()


# ── Sanitize output ──────────────────────────────────────────────────────────
# ── Risposte senza contenuto (collaudo C1 del 29/12, correzione 2) ──────────────────────────────
# Su una domanda innocua il modello ha restituito solo «<reasoning>» con stop_reason «refusal», e la
# chat lo mostrava come risposta. Una risposta è «senza contenuto» se, tolti i marcatori fra parentesi
# angolari («<reasoning>», «</thinking>», «<answer/>»…), i segni di formattazione e gli spazi, non resta
# nessuna lettera o cifra. Il rifiuto (stop_reason «refusal») si tratta come risposta senza contenuto.
# Revisione interna #875 (P2): elenco CHIUSO dei marcatori del modello. Prima bastava una parola fra
# parentesi angolari e la regola toglieva anche «<pH>» o un tag qualunque: ora si tolgono solo questi
# nomi (con o senza «/», attributi o chiusura «/>»), senza distinguere maiuscole e minuscole.
MARCATORI_DEL_MODELLO = ("reasoning", "thinking", "think", "answer", "response", "output", "scratchpad",
                         "reflection")
_MARCATORE = re.compile(r"</?\s*(?:" + "|".join(MARCATORI_DEL_MODELLO) + r")\b[^<>]*>", re.IGNORECASE)
_STOP_RIFIUTO = "refusal"


# PR chat-mai-vuote (collaudo C1 bis del 29/12, Sonnet Q4: «continua ad======= arrivare»): una fila di
# cinque o più «=» attaccata a una lettera, in mezzo al testo, è un residuo del modello e si toglie. Non
# tocca le righe fatte solo di «=» (sotto un titolo o come separatore: non sono attaccate a una lettera),
# né formule e confronti («a = b», «==»: meno di cinque), né le tabelle (che usano «|» e «-»).
_UGUALI_SPURI = re.compile(r"(?<=[^\W\d_])={5,}")
# Revisione interna #877 (P2-6): fra DUE lettere la fila diventa uno spazio («ad=======arrivare» → «ad
# arrivare», non «adarrivare»); dentro un blocco di codice ``` non si tocca niente («TOTAL========»).
# Revisione interna #877, secondo giro (P2 della verifica): anche fra una lettera e una CIFRA la fila diventa
# uno spazio («ad=====5» → «ad 5», non «ad5»).
_UGUALI_TRA_LETTERE = re.compile(r"(?<=[^\W\d_])={5,}(?=[^\W_])")
_RECINTO_CODICE = "```"


def _togli_uguali(testo, in_codice=False):
    """(testo senza le file di «=» spurie fuori dai blocchi di codice ```, stato «dentro un blocco» alla fine).
    `in_codice`: il testo comincia dentro un blocco (lo stream lo porta da un pezzo all'altro)."""
    parti = testo.split(_RECINTO_CODICE)
    out = []
    for i, parte in enumerate(parti):
        dentro = in_codice != (i % 2 == 1)
        out.append(parte if dentro else _UGUALI_SPURI.sub("", _UGUALI_TRA_LETTERE.sub(" ", parte)))
    return _RECINTO_CODICE.join(out), in_codice != ((len(parti) - 1) % 2 == 1)


def togli_marcatori(testo):
    """Il testo senza i marcatori del modello (elenco chiuso MARCATORI_DEL_MODELLO) e senza le file di
    «=» spurie (_UGUALI_SPURI, fuori dai blocchi di codice); il resto, compresi «<pH>» o «<4,6», resta com'è."""
    return _togli_uguali(_MARCATORE.sub("", testo))[0] if isinstance(testo, str) else testo


def testo_senza_contenuto(testo):
    """True se il testo è None, vuoto o fatto solo di marcatori, segni e spazi (nessuna lettera o cifra)."""
    if not isinstance(testo, str):
        return True
    return not re.search(r"[^\W_]", togli_marcatori(testo))


# ── Nessun giro della chat senza testo vero (PR chat-mai-vuote, collaudo C1 bis del 29/12) ─────────
# Sonnet D5: il primo giro ha chiamato «calcola», la continuazione dopo il risultato è tornata senza testo e
# l'utente avrebbe visto solo il widget del calcolatore. La #875 tratteneva il testo e riprovava solo nel
# primo giro senza strumenti. Ora OGNI giro dello stream (primo giro e continuazione dopo qualunque
# strumento) passa da giro_mai_vuoto: il testo si trattiene finché ha CARATTERI_PRIMA_DI_MOSTRARE lettere o
# cifre vere (marcatori esclusi); un giro che finisce senza contenuto (vuoto, solo marcatori, rifiuto) non
# mostra niente e si ripete UNA volta; se resta senza contenuto, lo stato lo dice e chi chiama manda
# l'errore onesto (codice di riferimento, quota rimborsata). Un widget non è una risposta.
CARATTERI_PRIMA_DI_MOSTRARE = 40
_CONTENUTO = re.compile(r"[^\W_]")


class _FiltroUguali:
    """Toglie le file di «=» spurie anche quando arrivano spezzate fra due pezzi dello stream: una coda di
    «=» in fondo a un pezzo si trattiene finché arriva il pezzo dopo (o la fine del giro)."""

    def __init__(self):
        self.coda = ""
        self.prec = ""
        self.in_codice = False

    def passa(self, pezzo, fine=False):
        testo = self.coda + (pezzo or "")
        self.coda = ""
        if not fine:
            # si trattengono anche gli apici inversi in coda: un recinto ``` può arrivare spezzato
            m = re.search(r"[=`]+$", testo)
            if m:
                self.coda, testo = testo[m.start():], testo[:m.start()]
        out, self.in_codice = _togli_uguali(self.prec + testo, self.in_codice)
        out = out[len(self.prec):]
        if out:
            self.prec = out[-1]
        return out


def giro_trattenuto(eventi, stato, soglia=CARATTERI_PRIMA_DI_MOSTRARE):
    """Un giro del modello. `eventi`: gli eventi di _anthropic_stream (testo, tool_inizio, tool_use, stop).
    Restituisce gli stessi eventi, ma il testo come {"tipo": "testo", "delta"} solo quando è vero: trattenuto
    finché ha `soglia` lettere o cifre (marcatori esclusi), poi scorre; una risposta breve ma vera si mostra
    intera alla fine; senza contenuto, o con un rifiuto prima della soglia, non si mostra niente. L'evento
    «stop» non si restituisce: lo stop_reason va in stato["stop"]. stato["mostrato"]: è uscito testo vero;
    stato["tool"]: il modello ha chiesto uno strumento. Se il giro si interrompe con un'eccezione, il testo
    vero già arrivato si mostra e l'eccezione prosegue."""
    stato["mostrato"] = False
    stato["stop"] = None
    stato.setdefault("tool", False)
    filtro = _FiltroUguali()
    trattenuto = []
    try:
        for ev in eventi:
            tipo = ev.get("tipo")
            if tipo == "testo":
                if stato["mostrato"]:
                    out = filtro.passa(ev.get("delta") or "")
                    if out:
                        yield {"tipo": "testo", "delta": out}
                    continue
                trattenuto.append(ev.get("delta") or "")
                pulito = _MARCATORE.sub("", "".join(trattenuto)).lstrip()
                if len(_CONTENUTO.findall(pulito)) >= soglia:
                    stato["mostrato"] = True
                    trattenuto.clear()
                    out = filtro.passa(pulito)
                    if out:
                        yield {"tipo": "testo", "delta": out}
            elif tipo == "stop":
                stato["stop"] = ev.get("stop_reason")
                break
            else:
                if tipo == "tool_use":
                    stato["tool"] = True
                yield ev
    except Exception:
        resto = "".join(trattenuto)
        if not stato["mostrato"] and not testo_senza_contenuto(resto):
            stato["mostrato"] = True
            yield {"tipo": "testo", "delta": filtro.passa(_MARCATORE.sub("", resto).strip(), fine=True)}
        elif stato["mostrato"]:
            coda = filtro.passa("", fine=True)
            if coda:
                yield {"tipo": "testo", "delta": coda}
        raise
    resto = "".join(trattenuto)
    if not stato["mostrato"] and stato["stop"] != _STOP_RIFIUTO and not testo_senza_contenuto(resto):
        stato["mostrato"] = True                       # risposta breve ma vera: si mostra intera
        yield {"tipo": "testo", "delta": filtro.passa(_MARCATORE.sub("", resto).strip(), fine=True)}
    elif stato["mostrato"]:
        coda = filtro.passa("", fine=True)
        if coda:
            yield {"tipo": "testo", "delta": coda}


# ── Continuazione dopo uno strumento: la spiegazione deve arrivare (titolare, 29/12 13:03) ─────────────
# Causa alla radice di D5 (Sonnet, «calcola» → continuazione senza testo), trovata nel codice:
# 1) il secondo tentativo della PR rimandava al modello GLI STESSI messaggi. La guida Anthropic sulle risposte
#    vuote con end_turn dopo un tool_result dice che così non serve (il modello ha già deciso che il turno è
#    finito) e indica un messaggio utente nuovo che chieda di continuare;
# 2) lo stream (e l'orchestratore) ricostruivano il messaggio dell'assistente col solo tool_use, perdendo il
#    testo che il modello aveva scritto prima dello strumento (route_chat lo teneva): messaggi_dopo_strumento;
# 3) nessuna regola diceva che dopo il risultato di uno strumento la risposta va scritta comunque, e il
#    risultato di «calcola» contiene già «spiegazione» e «interpretazione» (ai.REGOLA_DOPO_STRUMENTO).
# Lo stop_reason della continuazione di D5 non era registrato: la causa esatta di quella chiamata non è
# provata; ora si registra (stato["stop_reasons"], collaudo «stop_reasons» e «modelli_effettivi»).
# Catena UNICA per pagina, orchestratore, /chiedi e collaudo: (1) continuazione normale; (2) stessi messaggi
# più ISTRUZIONE_CONTINUAZIONE come ultimo messaggio utente, senza strumenti; (3) la stessa richiesta all'ALTRO
# modello Anthropic già collaudato (Haiku ↔ Sonnet). Mai GPT né altri fornitori. Un tentativo nuovo parte solo
# entro TEMPO_MASSIMO_NUOVO_TENTATIVO secondi dall'inizio del primo giro (PR chat-seguito-877; sotto il timeout di 120 s dei
# worker per il silenzio: la pagina riceve uno stato prima di ogni tentativo). Solo se falliscono tutti, chi
# chiama manda l'errore onesto (calcola) o la riga onesta sotto il risultato (file, carta, food cost).
ISTRUZIONE_CONTINUAZIONE = {
    "it": "Scrivi ora la risposta per l'utente usando il risultato qui sopra: cosa significa, cosa fare al banco.",
    "en": "Now write the answer for the user using the result above: what it means, what to do at the bench.",
    "es": "Escribe ahora la respuesta para el usuario usando el resultado de arriba: qué significa, qué hacer "
          "en el banco.",
}
TEMPO_MASSIMO_NUOVO_TENTATIVO = 100
PASSI_CONTINUAZIONE = ("continuazione", "istruzione", "altro_modello")


def altro_modello_collaudato(modello):
    """L'altro modello Anthropic già collaudato per la chat: Haiku se il giro era Sonnet, Sonnet altrimenti."""
    return _MODEL_HAIKU if modello == _MODEL_SONNET else _MODEL_SONNET


# Decisione del titolare (29/12 14:40): ordine UNICO della chat, anche nel primo giro. Prima il primo giro dello
# stream ripeteva lo stesso modello dopo una risposta senza contenuto e, per un errore di rete, chiudeva subito
# (lo stream) o passava a GPT-4o-mini (/chiedi, /nodo, foto, multimodale, assistente generale). Ora: modello del
# piano, poi l'altro modello Anthropic collaudato (per una risposta senza contenuto O per un errore di rete,
# timeout o 5xx), poi l'errore onesto. Mai GPT né altri fornitori.
PASSI_PRIMO_GIRO = ("primo", "altro_modello")
# Caso peggiore di chiamate al modello per UNA domanda della chat (stream, /chiedi, orchestratore, collaudo
# esteso): 2 nel primo giro (modello del piano + altro modello) + 3 nella continuazione dopo uno strumento
# (continuazione, istruzione esplicita, altro modello) = 5. Un tentativo nuovo della continuazione parte solo
# entro TEMPO_MASSIMO_NUOVO_TENTATIVO secondi dall'inizio del primo giro (sotto).
CHIAMATE_MASSIME_PER_DOMANDA = len(PASSI_PRIMO_GIRO) + len(PASSI_CONTINUAZIONE)
# PR chat-seguito-877 (P2-7 della verifica finale #877, tempo totale non coperto): UN orologio per domanda. I
# TEMPO_MASSIMO_NUOVO_TENTATIVO secondi contano dall'inizio del PRIMO giro (prima: dall'inizio della continuazione,
# con il primo giro fuori dal conto) e valgono per OGNI tentativo nuovo: l'altro modello del primo giro e ogni passo
# della continuazione. L'estrazione dei termini-chiave, prima del primo giro, ha un tetto suo
# (TEMPO_MASSIMO_ESTRAZIONE: route_fast con tempo_totale; prima fino a 2 × 45 s fuori da ogni conto). Caso peggiore
# DICHIARATO (TEMPO_TOTALE_DICHIARATO): estrazione + finestra dei tentativi nuovi + durata dell'ultimo tentativo
# partito dentro la finestra, che ha il suo timeout: /chiedi 45 s per chiamata (TIMEOUT_CHIAMATA); stream 90 s di
# SILENZIO della connessione (TIMEOUT_STREAM_SILENZIO: mentre il testo scorre l'utente lo vede, e una risposta lunga
# che scorre non si taglia). Una pagina che dichiara un'attesa sua (Causa, 40 s) usa route_fast(tempo_totale).
TEMPO_MASSIMO_ESTRAZIONE = 20
TIMEOUT_CHIAMATA = 45
TIMEOUT_STREAM_SILENZIO = 90
# Revisione interna #879 (P2-5, SCELTA DELLO SVILUPPO IN ATTESA DEL SÌ DEL TITOLARE): con l'orologio unico un primo
# giro oltre i 100 s (Sonnet in timeout e poi Haiku, o un giro lento) lasciava la continuazione dopo uno strumento
# SENZA nessun nuovo tentativo: una continuazione vuota chiudeva subito con l'errore onesto, anche col risultato
# dello strumento già pronto. Ora la continuazione ha SEMPRE almeno un nuovo tentativo (il secondo della sua catena)
# se parte entro TETTO_RIPROVA_CONTINUAZIONE secondi dall'inizio del primo giro; gli altri tentativi nuovi restano
# entro i TEMPO_MASSIMO_NUOVO_TENTATIVO secondi. Il tetto massimo totale DICHIARATO cresce di conseguenza:
# estrazione + tetto della riprova + durata dell'ultimo tentativo (/chiedi 20 + 150 + 45 = 215 s; stream 20 + 150 +
# 90 = 260 s, dove 90 s è il silenzio della connessione; nello stream la pagina riceve un evento almeno ogni
# KEEPALIVE_STREAM secondi, quindi il suo timer di silenzio non scatta mentre lo stream è vivo).
TETTO_RIPROVA_CONTINUAZIONE = 150
TEMPO_TOTALE_DICHIARATO = {
    "chiedi": TEMPO_MASSIMO_ESTRAZIONE + TETTO_RIPROVA_CONTINUAZIONE + TIMEOUT_CHIAMATA,           # 215 s
    "stream": TEMPO_MASSIMO_ESTRAZIONE + TETTO_RIPROVA_CONTINUAZIONE + TIMEOUT_STREAM_SILENZIO,    # 260 s
}
# Revisione interna #879 (P2-5): mentre aspetta il modello, lo stream manda un evento {"tipo": "attesa"} almeno ogni
# KEEPALIVE_STREAM secondi (routes.chat): la pagina, che ripiega dopo 75 s di silenzio, non scatta mai a stream vivo.
KEEPALIVE_STREAM = 15


def nuovo_tentativo_consentito(trascorso, fatti, continuazione=False, tempo_massimo=None):
    """True se può partire un tentativo NUOVO dopo `fatti` tentativi, a `trascorso` secondi dall'inizio del primo
    giro (orologio unico). Primo giro e tentativi successivi: entro `tempo_massimo` (TEMPO_MASSIMO_NUOVO_TENTATIVO).
    Continuazione dopo uno strumento: il PRIMO nuovo tentativo (fatti == 1) ha il tetto TETTO_RIPROVA_CONTINUAZIONE
    (revisione interna #879, P2-5)."""
    limite = TEMPO_MASSIMO_NUOVO_TENTATIVO if tempo_massimo is None else tempo_massimo
    if trascorso < limite:
        return True
    return bool(continuazione and fatti == 1 and trascorso < max(limite, TETTO_RIPROVA_CONTINUAZIONE))


def aperture_primo_giro(apri, modello):
    """I due tentativi del primo giro come [(passo, apri_giro)]: il modello del piano, poi l'altro modello
    Anthropic collaudato. `apri(modello)` apre la chiamata in streaming (con gli strumenti)."""
    altro = altro_modello_collaudato(modello)
    return [("primo", lambda: apri(modello)), ("altro_modello", lambda: apri(altro))]


def modello_del_giro(modello, stato):
    """Il modello che ha davvero risposto al giro (stato di giro_mai_vuoto): l'altro modello se l'ultimo passo
    è stato «altro_modello», altrimenti `modello`. La continuazione parte da lì."""
    passi = (stato or {}).get("passi") or []
    return altro_modello_collaudato(modello) if passi and passi[-1] == "altro_modello" else modello


def messaggi_dopo_strumento(messages, testo_prima, tool_use, risultato):
    """I messaggi della continuazione: il turno dell'assistente com'era (il testo scritto prima dello strumento,
    se c'è, e il tool_use), poi il SOLO tool_result (nessun testo dopo il risultato: la guida Anthropic dice
    che insegna al modello a chiudere il turno). `risultato`: dizionario o testo."""
    contenuto = []
    if isinstance(testo_prima, str) and testo_prima.strip():
        contenuto.append({"type": "text", "text": testo_prima.strip()})
    contenuto.append({"type": "tool_use", "id": tool_use.get("id"), "name": tool_use.get("name"),
                      "input": tool_use.get("input") or {}})
    return list(messages) + [
        {"role": "assistant", "content": contenuto},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tool_use.get("id"),
                                      "content": risultato if isinstance(risultato, str)
                                      else json.dumps(risultato, ensure_ascii=False)}]},
    ]


def messaggi_con_istruzione(messages2, lingua="it"):
    """I messaggi della continuazione più l'istruzione esplicita come ultimo messaggio utente."""
    return list(messages2) + [{"role": "user", "content": ISTRUZIONE_CONTINUAZIONE.get(
        lingua, ISTRUZIONE_CONTINUAZIONE["it"])}]


def aperture_continuazione(apri, modello, messages2, lingua="it"):
    """I tre tentativi della continuazione come [(passo, apri_giro)]. `apri(modello, messaggi)` apre una
    chiamata in streaming SENZA strumenti e ne restituisce gli eventi."""
    m_istr = messaggi_con_istruzione(messages2, lingua)
    altro = altro_modello_collaudato(modello)
    return [("continuazione", lambda: apri(modello, messages2)),
            ("istruzione", lambda: apri(modello, m_istr)),
            ("altro_modello", lambda: apri(altro, m_istr))]


def giro_mai_vuoto(apri_giro, stato, tentativi=2, soglia=CARATTERI_PRIMA_DI_MOSTRARE, aperture=None,
                   riprova_su_eccezione=False, tempo_massimo=None, orologio=None, inizio=None, continuazione=False):
    """Funzione UNICA per ogni giro della chat in streaming (primo giro e continuazione dopo uno
    strumento). `apri_giro()` apre una nuova chiamata al modello e ne restituisce gli eventi. Si ripete
    finché arriva testo vero o uno strumento, al massimo `tentativi` volte (2 = un secondo tentativo).
    `aperture`: in alternativa, [(passo, apri_giro)] un'apertura diversa per tentativo (la continuazione:
    aperture_continuazione). `riprova_su_eccezione`: un tentativo che solleva (rete, timeout, 5xx) senza
    testo mostrato passa al successivo (tutti Anthropic). `tempo_massimo`: secondi dall'inizio oltre i quali
    non parte un tentativo nuovo. `inizio`: l'istante (sullo stesso orologio) da cui contano: chi chiama passa
    l'inizio del PRIMO giro, così primo giro e continuazione hanno un solo orologio per domanda (PR
    chat-seguito-877). None = l'inizio di questo giro. `orologio`: None = ai_gateway._orologio.
    Fra un tentativo e l'altro restituisce {"tipo": "riprova", "tentativo": n} (chi chiama lo inoltra come
    stato alla pagina). Dopo un giro senza contenuto, un tentativo che solleva un'eccezione non esce:
    stato["errore"] (P1 della #877: mai un altro fornitore).
    Alla fine: stato["mostrato"] (testo vero uscito), stato["tool"], stato["stop"] (ultimo stop_reason),
    stato["stop_reasons"] (uno per tentativo), stato["passi"] (passo di ogni tentativo), stato["tentativi"],
    stato["vuoto"] (nessun testo vero e nessuno strumento: chi chiama manda l'errore onesto) e
    stato["interrotto"] (testo uscito e poi un rifiuto: chi chiama manda l'avviso di risposta interrotta)."""
    if aperture is None:
        aperture = [(f"tentativo_{i}", apri_giro) for i in range(1, max(1, tentativi) + 1)]
    stato["stop_reasons"] = []
    stato["passi"] = []
    stato["tool"] = False
    stato["errore"] = None
    stato["mostrato"] = False
    stato["rif_avviso"] = None
    orologio = orologio or _adesso
    inizio = orologio() if inizio is None else inizio
    n = 0
    for n, (passo, apri) in enumerate(aperture, start=1):
        stato["passi"].append(passo)
        try:
            yield from giro_trattenuto(apri(), stato, soglia)
        except Exception as e:
            # Revisione interna #877 (P1, regola di classe come la #875): dopo un giro senza contenuto
            # (vuoto, solo marcatori, rifiuto) un tentativo che fallisce per rete, timeout o 5xx NON porta
            # altrove: o il tentativo successivo della stessa catena Anthropic, o l'errore onesto. Al primo
            # tentativo di un primo giro, o con testo già mostrato, l'eccezione prosegue come prima.
            if stato["mostrato"] or stato["tool"] or (n == 1 and not riprova_su_eccezione):
                raise
            stato["errore"] = e
            stato["stop"] = None
            stato["stop_reasons"].append(f"errore:{type(e).__name__}")
            print(f"[CHAT] tentativo {n} ({passo}) fallito ({type(e).__name__}): nessun altro fornitore",
                  flush=True)
            if not riprova_su_eccezione:
                break
        else:
            stato["stop_reasons"].append(stato["stop"])
            if stato["mostrato"] or stato["tool"]:
                break
        if n < len(aperture):
            if tempo_massimo is not None and not nuovo_tentativo_consentito(
                    orologio() - inizio, n, continuazione=continuazione, tempo_massimo=tempo_massimo):
                print(f"[CHAT] tempo massimo della continuazione superato: niente tentativo {n + 1}", flush=True)
                break
            print(f"[CHAT] giro senza contenuto (stop_reason={stato['stop']}): tentativo {n + 1}", flush=True)
            # Revisione interna #877 (P2-4): un evento per la pagina prima del nuovo tentativo, così il suo
            # timer di silenzio (75 s) riparte e non fa scattare il ripiego su /chiedi, che rifarebbe tutto.
            yield {"tipo": "riprova", "tentativo": n + 1}
    stato["tentativi"] = n
    stato["vuoto"] = not stato["mostrato"] and not stato["tool"]
    stato["interrotto"] = stato["mostrato"] and stato["stop"] == _STOP_RIFIUTO
    # decisione del titolare (29/12 14:40): tutti i tentativi falliti per rete/timeout/5xx = nessun modello
    # raggiungibile (chi chiama dice «servizio non disponibile»); in ogni caso, catena esaurita senza testo =
    # avviso al titolare (registro errori + contatore in /admin/costi-ai)
    stato["tutti_errori"] = bool(stato["vuoto"] and stato["stop_reasons"]
                                 and all(str(x).startswith("errore:") for x in stato["stop_reasons"]))
    if stato["vuoto"]:
        # PR chat-seguito-877 (P2-6 della verifica finale #877): l'avviso è l'UNICO evento Sentry dell'episodio; chi
        # chiama (routes.chat._fine_giro_chat) usa il suo codice di riferimento e scrive solo una riga di log
        stato["rif_avviso"] = avvisa_titolare(
            AVVISO_MODELLI_NON_RAGGIUNGIBILI if stato["tutti_errori"] else AVVISO_SENZA_RISPOSTA,
            "giro della chat in streaming senza testo: passi=" + "/".join(stato["passi"])
            + " stop_reason=" + "/".join(str(x) for x in stato["stop_reasons"]))


def _sanitize(text):
    """Rimuove caratteri di controllo non validi in JSON."""
    if not text:
        return text
    text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', '', text)
    text = re.sub(r'\n{3,}', '\n\n', text).strip()
    return text


# ── Adapter Anthropic ────────────────────────────────────────────────────────
def _anthropic_call(model, messages, max_tokens=800, temperature=0, tools=None, system=None, timeout=45):
    """Chiamata grezza all'API Anthropic. Ritorna (data_dict, latency_ms).
    system: se fornito (stringa o lista di blocchi), va nel campo system. Se stringa lunga,
    la marco con cache_control ephemeral per il prompt caching (riduce costi su contenuto ripetuto)."""
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise ValueError("ANTHROPIC_API_KEY non configurata")

    payload = {
        "model": model,
        "max_tokens": max_tokens,
        "messages": messages
    }
    # I modelli di nuova generazione (Sonnet/Opus/Haiku 5.5, Fable) hanno DEPRECATO
    # 'temperature': l'API risponde 400 se lo si passa. Per questi NON lo mandiamo
    # (il default del modello e' gia' deterministico a sufficienza); per gli altri
    # (es. Haiku 4.5) manteniamo il valore richiesto. Stesso criterio dello streaming.
    if ("-5-5" not in model) and ("fable" not in model):
        payload["temperature"] = temperature
    if system:
        if isinstance(system, str):
            # blocco system con caching (ephemeral) sul contenuto statico
            payload["system"] = [{"type": "text", "text": system,
                                   "cache_control": {"type": "ephemeral"}}]
        else:
            payload["system"] = system
    if tools:
        payload["tools"] = tools

    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        _ANTHROPIC_URL,
        data=body,
        headers={
            "x-api-key": key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json"
        },
        method="POST"
    )
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8"))
    latency = (time.time() - t0) * 1000

    usage = data.get("usage", {}) or {}
    _log(
        "anthropic", model, "call",
        latency,
        tokens_in=usage.get("input_tokens", 0),
        tokens_out=usage.get("output_tokens", 0),
        cache_scritti=usage.get("cache_creation_input_tokens") or 0,
        cache_letti=usage.get("cache_read_input_tokens") or 0,
    )
    return data, latency


def _anthropic_stream(model, messages, max_tokens=1500, temperature=0, tools=None, system=None, riporta_modello=False):
    """Chiamata all'API Anthropic in modalità STREAMING. Generatore che fa yield di dict:
      {"tipo":"testo", "delta": "..."}          → token di testo man mano
      {"tipo":"tool_use", "id":.., "name":.., "input":{...}}  → il modello chiama un tool
      {"tipo":"stop", "stop_reason": ...}       → fine del turno
    Non tocca _anthropic_call (la chat sincrona resta identica)."""
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise ValueError("ANTHROPIC_API_KEY non configurata")
    payload = {
        "model": model, "max_tokens": max_tokens,
        "messages": messages, "stream": True,
    }
    # NB: Claude Sonnet 5.5 ha DEPRECATO 'temperature' (risponde 400 se passato). Lo streaming
    # usa Sonnet e vuole comunque output deterministico (= default del modello), quindi NON lo
    # passiamo. Lo manteniamo solo se esplicitamente > 0 (modelli che ancora lo accettano).
    if temperature and temperature > 0:
        payload["temperature"] = temperature
    if system:
        # blocco system STATICO con prompt caching (ephemeral): dopo la 1a chiamata la parte
        # ripetuta (le regole) costa ~-90%. Prima lo streaming non lo usava -> zero riuso.
        if isinstance(system, str):
            payload["system"] = [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]
        else:
            payload["system"] = system
    if tools:
        # cache anche le definizioni dei tool (grandi e statiche): breakpoint sull'ultimo tool.
        # Copia superficiale per NON mutare la lista condivisa _TOOLS del modulo ai.
        _tp = [dict(t) for t in tools]
        _tp[-1] = {**_tp[-1], "cache_control": {"type": "ephemeral"}}
        payload["tools"] = _tp
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        _ANTHROPIC_URL, data=body,
        headers={"x-api-key": key, "anthropic-version": "2023-06-01",
                 "Content-Type": "application/json", "accept": "text/event-stream"},
        method="POST")
    # accumulatori per i blocchi tool_use (input arriva a pezzi JSON)
    _tool_acc = {}
    _tin = 0; _tout = 0; _t0 = time.time()   # per il log spesa (lo stream prima non loggava)
    _cw = 0; _cr = 0                          # token di cache (revisione interna #879, P2-2)
    try:
        _stream_ctx = urllib.request.urlopen(req, timeout=90)
    except urllib.error.HTTPError as _he:
        # cattura il dettaglio dell'errore (400 = payload malformato: dice COSA è sbagliato)
        try:
            _errbody = _he.read().decode("utf-8", "ignore")[:300]
        except Exception:
            _errbody = str(_he)
        raise ValueError(f"Anthropic API {_he.code}: {_errbody}")
    try:
        with _stream_ctx as r:
            for raw in r:
                line = raw.decode("utf-8", "ignore").strip()
                if not line or not line.startswith("data:"):
                    continue
                dato = line[5:].strip()
                if dato == "[DONE]":
                    break
                try:
                    ev = json.loads(dato)
                except Exception:
                    continue
                etype = ev.get("type", "")
                if etype == "message_start":
                    # COLLAUDO (revisore 12/12): solo se richiesto, riporto l'id del modello che ha
                    # risposto davvero (non quello chiesto). Default False: altri chiamanti invariati.
                    if riporta_modello:
                        yield {"tipo": "modello", "model": (ev.get("message", {}) or {}).get("model", "")}
                    try:
                        _u = ev.get("message", {}).get("usage", {}) or {}
                        _tin = int(_u.get("input_tokens", 0) or 0)
                        _tout = int(_u.get("output_tokens", 0) or 0)
                        _cw = int(_u.get("cache_creation_input_tokens", 0) or 0)
                        _cr = int(_u.get("cache_read_input_tokens", 0) or 0)
                    except Exception:
                        pass
                elif etype == "content_block_start":
                    blk = ev.get("content_block", {})
                    if blk.get("type") == "tool_use":
                        idx = ev.get("index", 0)
                        _tool_acc[idx] = {"id": blk.get("id", ""), "name": blk.get("name", ""), "json": ""}
                        # Segnale precoce: il modello ha iniziato una tool-call (l'input JSON puo'
                        # scorrere per secondi senza testo). Serve al frontend per mostrare un passo
                        # concreto ("Sto calcolando…") invece dei puntini muti.
                        yield {"tipo": "tool_inizio", "name": blk.get("name", "")}
                elif etype == "content_block_delta":
                    d = ev.get("delta", {})
                    if d.get("type") == "text_delta":
                        yield {"tipo": "testo", "delta": d.get("text", "")}
                    elif d.get("type") == "input_json_delta":
                        idx = ev.get("index", 0)
                        if idx in _tool_acc:
                            _tool_acc[idx]["json"] += d.get("partial_json", "")
                elif etype == "content_block_stop":
                    idx = ev.get("index", 0)
                    if idx in _tool_acc:
                        t = _tool_acc[idx]
                        try:
                            t_input = json.loads(t["json"]) if t["json"] else {}
                        except Exception:
                            t_input = {}
                        yield {"tipo": "tool_use", "id": t["id"], "name": t["name"], "input": t_input}
                elif etype == "message_delta":
                    try:
                        _ud = ev.get("usage", {}) or {}
                        if _ud.get("output_tokens") is not None:
                            _tout = int(_ud.get("output_tokens") or 0)
                    except Exception:
                        pass
                    sr = ev.get("delta", {}).get("stop_reason")
                    if sr:
                        yield {"tipo": "stop", "stop_reason": sr}
                elif etype == "message_stop":
                    yield {"tipo": "stop", "stop_reason": "end_turn"}
    finally:
        # LOG SPESA: prima lo streaming non loggava -> la chat Sonnet (la spesa principale di Matter)
        # era invisibile al pannello/costi. Logghiamo sempre, anche su stop anticipato del consumer.
        try:
            _log("anthropic", model, "chiedi_stream", (time.time() - _t0) * 1000.0,
                 tokens_in=_tin, tokens_out=_tout, cache_scritti=_cw, cache_letti=_cr)
        except Exception:
            pass


def _batch_headers():
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise ValueError("ANTHROPIC_API_KEY non configurata")
    return {"x-api-key": key, "anthropic-version": "2023-06-01", "Content-Type": "application/json"}


def batch_crea(requests_list):
    """Crea un Message Batch. requests_list: lista di dict
    {custom_id, params:{model, max_tokens, messages, ...}}. Ritorna il batch (con id)."""
    payload = json.dumps({"requests": requests_list}).encode("utf-8")
    req = urllib.request.Request(_ANTHROPIC_BATCH_URL, data=payload,
                                 headers=_batch_headers(), method="POST")
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))


def batch_stato(batch_id):
    """Recupera lo stato di un batch (processing_status: in_progress|ended)."""
    req = urllib.request.Request(f"{_ANTHROPIC_BATCH_URL}/{batch_id}",
                                 headers=_batch_headers(), method="GET")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def batch_risultati(results_url):
    """Scarica i risultati (.jsonl) di un batch concluso. Ritorna lista di dict per riga."""
    req = urllib.request.Request(results_url, headers=_batch_headers(), method="GET")
    out = []
    with urllib.request.urlopen(req, timeout=120) as r:
        for line in r:
            line = line.decode("utf-8", "ignore").strip()
            if line:
                try:
                    out.append(json.loads(line))
                except Exception:
                    pass
    return out


def _mistral_call(prompt, max_tokens=None):
    """Chiamata grezza all'API Mistral. Ritorna (testo, latency_ms)."""
    key = os.environ.get("MISTRAL_API_KEY")
    if not key:
        raise ValueError("MISTRAL_API_KEY non configurata")

    payload = {
        "model": _MODEL_MISTRAL,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0
    }
    if max_tokens:
        payload["max_tokens"] = max_tokens

    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        _MISTRAL_URL,
        data=body,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json"
        },
        method="POST"
    )
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.loads(r.read().decode("utf-8"))
    latency = (time.time() - t0) * 1000

    usage = data.get("usage", {})
    _log(
        "mistral", _MODEL_MISTRAL, "call",
        latency,
        tokens_in=usage.get("prompt_tokens", 0),
        tokens_out=usage.get("completion_tokens", 0)
    )
    return data["choices"][0]["message"]["content"], latency


def _gemini_call(prompt, max_tokens=None):
    """Chiamata grezza all'API Gemini (piano free). Ritorna (testo, latency_ms).
    Rete di sicurezza gratuita accanto a Mistral, per compiti semplici e fallback."""
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        raise ValueError("GEMINI_API_KEY non configurata")

    url = f"{_GEMINI_URL}/{_MODEL_GEMINI}:generateContent"
    payload = {"contents": [{"parts": [{"text": prompt}]}]}
    if max_tokens:
        payload["generationConfig"] = {"maxOutputTokens": max_tokens}

    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "x-goog-api-key": key,
            "Content-Type": "application/json"
        },
        method="POST"
    )
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.loads(r.read().decode("utf-8"))
    latency = (time.time() - t0) * 1000

    # estrai il testo dalla struttura candidates[0].content.parts[0].text
    testo = ""
    try:
        testo = data["candidates"][0]["content"]["parts"][0]["text"]
    except (KeyError, IndexError):
        testo = ""

    usage = data.get("usageMetadata", {})
    _log(
        "gemini", _MODEL_GEMINI, "call",
        latency,
        tokens_in=usage.get("promptTokenCount", 0),
        tokens_out=usage.get("candidatesTokenCount", 0)
    )
    return testo, latency


# ── Adapter OpenAI ───────────────────────────────────────────────────────────
def tts_openai(testo, voce="onyx", lang="it"):
    """Text-to-speech via OpenAI. Ritorna bytes audio MP3 (o None se errore).
    Costo: ~$15/1M caratteri (tts-1). Un output foto ~600 char = ~$0.009."""
    key = os.environ.get("OPENAI_API_KEY")
    if not key:
        raise ValueError("OPENAI_API_KEY non configurata")
    # limito la lunghezza per sicurezza sui costi (max ~1200 char = ~$0.018)
    testo = (testo or "").strip()[:1200]
    if not testo:
        return None
    payload = {"model": "tts-1", "voice": voce, "input": testo}
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"{_OPENAI_URL}/audio/speech",
        data=body,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST"
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()  # audio MP3 binario


def _openai_call(endpoint, payload, timeout=30):
    """Chiamata grezza all'API OpenAI. Ritorna (data_dict, latency_ms)."""
    key = os.environ.get("OPENAI_API_KEY")
    if not key:
        raise ValueError("OPENAI_API_KEY non configurata")

    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"{_OPENAI_URL}/{endpoint}",
        data=body,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json"
        },
        method="POST"
    )
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8"))
    latency = (time.time() - t0) * 1000
    return data, latency


# ── ROUTE PUBBLICHE ───────────────────────────────────────────────────────────

def _gpt_chat(prompt, history=None, max_tokens=1500, sistema=None):
    """Chat via GPT-4o mini. SOLO strumenti admin (routes/admin.py, routes/admin_migrazioni.py): mai testo per
    l'utente (decisione del titolare, 29/12 14:40; tests/test_nessun_gpt_per_l_utente.py). Ritorna testo o None."""
    messages = [{"role": "system", "content": sistema}] if sistema else []
    if history:
        for h in history[-6:]:
            # normalizzo il formato Anthropic → OpenAI (content può essere lista)
            c = h.get("content", "")
            if isinstance(c, list):
                c = " ".join(b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text")
            messages.append({"role": h.get("role", "user"), "content": c})
    messages.append({"role": "user", "content": prompt})
    try:
        data, _ = _openai_call("chat/completions", {
            "model": _MODEL_GPT_CHAT,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": 0
        })
        return (data.get("choices", [{}])[0].get("message", {}).get("content") or "").strip() or None
    except Exception as e:
        print(f"[GW] GPT chat fallito: {e}", flush=True)
        return None


def route_chat(prompt, tools=None, history=None, modello=None, sistema=None, esito=None, ripiego=True,
               lingua="it"):
    """
    Route principale per la chat F&B, SOLO Anthropic (decisione del titolare, 29/12 14:40).
    Ordine unico: il modello del PIANO (`modello`: Pro → Sonnet, gratuito/prova → Haiku; None = Sonnet, per i
    chiamanti che non riguardano un piano) → l'altro modello Anthropic collaudato (Haiku ↔ Sonnet) → None, e
    chi chiama dà l'errore onesto. Mai GPT né altri fornitori, in nessun caso: prima una domanda «semplice»
    (senza unità di misura) andava PRIMA a GPT-4o-mini, e un errore di rete di Claude ripiegava su GPT.
    Il passaggio all'altro modello vale sia per un errore (rete, timeout, 5xx) sia per una risposta senza
    contenuto (rifiuto, vuota, solo marcatori). Se il modello chiede uno strumento, lo strumento si esegue e la
    continuazione ha la catena unica (continuazione, istruzione esplicita, altro modello), che parte dal modello
    che ha chiesto lo strumento. Caso peggiore: CHIAMATE_MASSIME_PER_DOMANDA chiamate (2 + 3).

    Args:
        prompt: stringa del prompt completo (system + contesto + domanda)
        tools: lista tool definitions (per il motore deterministico)
        history: lista di dict {"role","content"} per mini-history
        sistema: istruzioni di sistema esplicite (adattatori.ad_generale), per un prompt che non contiene
            «CONTESTO DAL GRAFO:». None = come prima.
        esito: dizionario facoltativo che chi chiama legge: esito["senza_contenuto"] (un modello ha risposto ma
            senza contenuto), esito["ai_non_disponibile"] (nessun modello raggiungibile), esito["continuazione"]
            e esito["stop_continuazione"] (catena dopo lo strumento), esito["modelli_effettivi"] (OGNI modello
            chiamato, in ordine: primo giro e continuazione).
        ripiego: False = solo il modello indicato, senza l'altro modello Anthropic (nessuno lo usa più nella
            chat: resta per chi vuole una sola chiamata).

    Returns:
        str: testo della risposta, sanitizzato; None se nessun modello ha dato testo vero (con l'avviso al
        titolare già registrato).
    """
    import motore as Motore

    # CACHING: separo le regole statiche (grandi, ripetute) dal contesto dinamico.
    # Le regole vanno in system con cache_control → -90% sul loro costo dopo la prima chiamata.
    _system_cache = None
    _prompt_msg = prompt
    if "CONTESTO DAL GRAFO:" in prompt:
        _parti = prompt.split("CONTESTO DAL GRAFO:", 1)
        _system_cache = _parti[0].strip()          # le regole (statiche → cachate)
        _prompt_msg = "CONTESTO DAL GRAFO:" + _parti[1]  # contesto + domanda (dinamico)
    elif sistema:
        _system_cache = sistema

    messages = []
    if history:
        messages.extend(history[-6:])  # max 3 scambi precedenti
    messages.append({"role": "user", "content": _prompt_msg})

    def _registra_modello(m):
        if isinstance(esito, dict):
            esito.setdefault("modelli_effettivi", []).append(m)

    _mod = modello or _MODEL_SONNET
    _modelli_primo = [_mod, altro_modello_collaudato(_mod)] if ripiego else [_mod]
    _stop_primo = []
    # PR chat-seguito-877: un solo orologio per domanda (TEMPO_TOTALE_DICHIARATO), dall'inizio del primo giro
    _inizio = _orologio()
    for _i, _m in enumerate(_modelli_primo):
        if _i and _orologio() - _inizio >= TEMPO_MASSIMO_NUOVO_TENTATIVO:
            print(f"[GW] primo giro: tempo massimo superato, niente {_m}", flush=True)
            _stop_primo.append("errore:TempoMassimo")
            break
        _registra_modello(_m)
        try:
            data, _ = _anthropic_call(_m, messages, max_tokens=1500, temperature=0, tools=tools,
                                      system=_system_cache)
        except Exception as e:
            print(f"[GW] {_m}: primo giro fallito ({type(e).__name__}): provo l'altro modello Anthropic, mai GPT",
                  flush=True)
            _stop_primo.append(f"errore:{type(e).__name__}")
            continue
        _stop_primo.append(data.get("stop_reason"))
        # Rifiuto del modello (collaudo C1, correzione 2): il testo che l'accompagna («<reasoning>»…) non è una
        # risposta e non si restituisce; come una risposta vuota.
        if data.get("stop_reason") == _STOP_RIFIUTO:
            print(f"[GW] {_m}: stop_reason={_STOP_RIFIUTO}, testo scartato", flush=True)
            data = {"content": []}
        testo = [b.get("text", "") for b in data.get("content", []) if b.get("type") == "text"]
        usi = [b for b in data.get("content", []) if b.get("type") == "tool_use"]
        if usi:
            return _continuazione_route_chat(Motore, data, usi, messages, _m, _system_cache, lingua, esito,
                                             _registra_modello, inizio=_inizio)
        out = "".join(testo)
        if out and not testo_senza_contenuto(out):
            return _sanitize(out)
        print(f"[GW] {_m}: risposta senza contenuto (primo giro)", flush=True)

    # Nessun testo vero dal primo giro: niente GPT. Chi chiama dà l'errore onesto (con rimborso).
    tutti_errori = all(str(x).startswith("errore:") for x in _stop_primo)
    if isinstance(esito, dict):
        esito["ai_non_disponibile" if tutti_errori else "senza_contenuto"] = True
    # l'avviso NON contiene mai il testo della domanda né del prompt: solo modelli e stop_reason
    _rif = avvisa_titolare(AVVISO_MODELLI_NON_RAGGIUNGIBILI if tutti_errori else AVVISO_SENZA_RISPOSTA,
                           "route_chat primo giro senza testo: modelli=" + "/".join(_modelli_primo)
                           + " stop_reason=" + "/".join(str(x) for x in _stop_primo))
    if isinstance(esito, dict):
        esito["rif_avviso"] = _rif
    return None


def _continuazione_route_chat(Motore, data, usi, messages, modello, system, lingua, esito, registra_modello,
                              inizio=None):
    """Esegue gli strumenti chiesti nel primo giro di route_chat e fa la continuazione con la catena unica
    (come lo stream, aperture_continuazione): continuazione normale, poi con l'istruzione esplicita, poi l'altro
    modello Anthropic collaudato. Un tentativo nuovo parte solo entro TEMPO_MASSIMO_NUOVO_TENTATIVO secondi
    da `inizio` (l'inizio del primo giro di route_chat; None = l'inizio della continuazione) (_orologio). Un errore dello strumento o della rete non porta MAI a un altro
    fornitore: None con esito["senza_contenuto"] (chi chiama dà l'errore onesto)."""
    if isinstance(esito, dict):
        esito["continuazione"] = True
    try:
        tool_results = []
        for block in usi:
            tool_input = block.get("input", {})
            risultato = Motore.esegui(tool_input.get("calcolo", ""), tool_input.get("parametri", {}))
            tool_results.append({"type": "tool_result", "tool_use_id": block.get("id", ""),
                                 "content": json.dumps(risultato, ensure_ascii=False)})
    except Exception as e:
        print(f"[GW] {modello}: strumento fallito ({type(e).__name__}): nessun altro fornitore", flush=True)
        if isinstance(esito, dict):
            esito["senza_contenuto"] = True
            esito.setdefault("stop_continuazione", []).append(f"errore_strumento:{type(e).__name__}")
        avvisa_titolare(AVVISO_SENZA_RISPOSTA, f"route_chat: strumento fallito ({type(e).__name__}), "
                                               f"modello={modello}")
        return None
    messages2 = messages + [
        {"role": "assistant", "content": data.get("content", [])},
        {"role": "user", "content": tool_results},
    ]
    # esito["stop_continuazione"]: gli stop_reason; esito["modelli_effettivi"]: i modelli chiamati.
    out = ""
    _stop = []
    _inizio = _orologio() if inizio is None else inizio
    _m_istr = messaggi_con_istruzione(messages2, lingua)
    _passi = [(modello, messages2), (modello, _m_istr), (altro_modello_collaudato(modello), _m_istr)]
    for _n, (_m, _msgs) in enumerate(_passi):
        if _n and not nuovo_tentativo_consentito(_orologio() - _inizio, _n, continuazione=True):
            print(f"[GW] continuazione: tempo massimo superato, niente tentativo {_n + 1}", flush=True)
            break
        registra_modello(_m)
        try:
            data2, _ = _anthropic_call(_m, _msgs, max_tokens=1500, temperature=0, system=system)
        except Exception as _ec:
            print(f"[GW] {_m}: continuazione fallita (tentativo {_n + 1}): {type(_ec).__name__}", flush=True)
            _stop.append(f"errore:{type(_ec).__name__}")
            if isinstance(esito, dict):
                esito.setdefault("stop_continuazione", []).append(f"errore:{type(_ec).__name__}")
            out = ""
            continue
        out = "" if data2.get("stop_reason") == _STOP_RIFIUTO else "".join(
            b.get("text", "") for b in data2.get("content", []) if b.get("type") == "text")
        _stop.append(data2.get("stop_reason"))
        if isinstance(esito, dict):
            esito.setdefault("stop_continuazione", []).append(data2.get("stop_reason"))
        if out and not testo_senza_contenuto(out):
            return _sanitize(out)
        print(f"[GW] {_m}: continuazione dopo lo strumento senza contenuto (tentativo {_n + 1})", flush=True)
    print(f"[GW] {modello}: continuazione senza contenuto, nessun altro fornitore", flush=True)
    if isinstance(esito, dict):
        esito["senza_contenuto"] = True
    _rif = avvisa_titolare(AVVISO_MODELLI_NON_RAGGIUNGIBILI if _stop and all(str(x).startswith("errore:") for x in _stop)
                           else AVVISO_SENZA_RISPOSTA,
                           f"route_chat: continuazione dopo lo strumento senza testo, modello={modello}, "
                           f"stop_reason={'/'.join(str(x) for x in _stop)}")
    if isinstance(esito, dict):
        esito["rif_avviso"] = _rif
    return None


def _testo_anthropic(modelli, prompt, max_tokens, temperature, nome, tempo_totale=None):
    """Una chiamata per modello, nell'ordine, finché arriva testo; None se nessuno risponde. Solo Anthropic.
    `tempo_totale`: secondi in tutto per l'insieme dei tentativi (una pagina che dichiara un'attesa massima, come
    Causa con «fino a 40 secondi»): ogni chiamata ha come timeout il tempo che resta, e sotto i 5 s non parte un
    tentativo nuovo. None = timeout normale di ogni chiamata."""
    inizio = _orologio()
    for m in modelli:
        k = {}
        if tempo_totale is not None:
            resto = tempo_totale - (_orologio() - inizio)
            if resto < 5:
                print(f"[GW] {nome}: tempo totale ({tempo_totale} s) esaurito, niente {m}", flush=True)
                break
            k["timeout"] = resto
        try:
            data, _ = _anthropic_call(m, [{"role": "user", "content": prompt}],
                                      max_tokens=max_tokens, temperature=temperature, **k)
            out = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
            if out:
                return _sanitize(out)
        except Exception as e:
            print(f"[GW] {nome} {m} fallito: {type(e).__name__}", flush=True)
    return None


def route_fast(prompt, max_tokens=600, temperature=0, tempo_totale=None):
    """
    Route per task rapidi e a basso costo: Haiku → Sonnet, mai GPT (decisione del titolare, 29/12 14:40:
    i testi che l'utente vede, come traduzioni e nomi, non vengono da fornitori non collaudati).
    Usa per: quiz, traduzioni, classificazioni, entity extraction.
    temperature: 0 per task deterministici, >0 per task creativi (naming).

    Returns:
        str: testo della risposta; None se nessun modello risponde (chi chiama gestisce, come prima)
    tempo_totale: vedi _testo_anthropic (None = come prima).
    """
    return _testo_anthropic((_MODEL_HAIKU, _MODEL_SONNET), prompt, max_tokens, temperature, "route_fast",
                            tempo_totale)


def route_quality(prompt, max_tokens=600, temperature=0):
    """Route per generazioni che richiedono qualità/JSON affidabile (es. quiz didattici).
    Provider: Sonnet (JSON più affidabile) → Haiku, mai GPT. None se nessuno risponde."""
    return _testo_anthropic((_MODEL_SONNET, _MODEL_HAIKU), prompt, max_tokens, temperature, "route_quality")


def route_free(prompt, max_tokens=600):
    """Compiti economici/non critici (es. completamento abbinamenti): come route_fast (Haiku → Sonnet), mai
    GPT, Mistral o Gemini."""
    return route_fast(prompt, max_tokens=max_tokens)


def route_embeddings(texts):
    """
    Route per embedding semantici.
    Provider: OpenAI text-embedding-3-small.
    Usa per: ricerca semantica flavor network, similarity search.

    Args:
        texts: str o list[str]

    Returns:
        list[list[float]]: vettori embedding, uno per testo
    """
    if isinstance(texts, str):
        texts = [texts]

    t0 = time.time()
    try:
        data, latency = _openai_call("embeddings", {
            "model": _MODEL_EMBED,
            "input": texts,
            "encoding_format": "float"
        })
        _log(
            "openai", _MODEL_EMBED, "embeddings",
            latency,
            tokens_in=data.get("usage", {}).get("total_tokens", 0)
        )
        return [item["embedding"] for item in sorted(
            data["data"], key=lambda x: x["index"]
        )]
    except Exception as e:
        _log("openai", _MODEL_EMBED, "embeddings",
             (time.time()-t0)*1000, error=str(e))
        raise


def route_stt(audio_bytes, filename="audio.webm", language="it"):
    """
    Route per Speech-to-Text.
    Provider: OpenAI Whisper.
    Usa per: voce al banco ("Chiedi con la voce").

    Args:
        audio_bytes: bytes dell'audio
        filename: nome file con estensione (webm, mp4, wav, m4a)
        language: codice lingua ISO 639-1

    Returns:
        str: trascrizione del testo
    """
    key = os.environ.get("OPENAI_API_KEY")
    if not key:
        raise ValueError("OPENAI_API_KEY non configurata")

    import io
    boundary = "----MatterLabBoundary"
    body_parts = []
    body_parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="model"\r\n\r\nwhisper-1\r\n'.encode())
    body_parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="language"\r\n\r\n{language}\r\n'.encode())
    body_parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\nContent-Type: audio/webm\r\n\r\n'.encode()
        + audio_bytes
        + b'\r\n'
    )
    body_parts.append(f'--{boundary}--\r\n'.encode())
    body = b''.join(body_parts)

    t0 = time.time()
    req = urllib.request.Request(
        f"{_OPENAI_URL}/audio/transcriptions",
        data=body,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": f"multipart/form-data; boundary={boundary}"
        },
        method="POST"
    )
    with urllib.request.urlopen(req, timeout=60) as r:
        data = json.loads(r.read().decode("utf-8"))
    latency = (time.time() - t0) * 1000
    _log("openai", _MODEL_WHISPER, "stt", latency)
    return data.get("text", "")


# ── Lettura delle foto delle SCHEDE (dati estratti) e «Analisi foto» per l'utente ──────────────────────────────
# PR chat-seguito-877 (P2-1 della verifica finale #877; decisione del titolare: GPT fuori da tutto ciò che parla
# all'utente). Due usi diversi delle foto:
# 1. route_analisi_foto: l'«Analisi foto» di chat e Causa (/v1/vision, solo Pro) è TESTO LIBERO mostrato
#    all'utente così com'è. Era gpt-4o-mini: ora solo Claude, con l'immagine come blocco «image» dell'API
#    Anthropic, nell'ordine della chat (Sonnet per il Pro → Haiku → None con avviso al titolare; chi chiama dà
#    l'errore onesto col codice) e con le stesse regole di sicurezza della chat (ai.istruzioni_analisi_foto).
# 2. route_vision: la lettura delle schede, dei riconoscimenti e della multimodale estrae DATI (JSON o un
#    elenco) che il codice usa o passa a Claude: non è testo mostrato all'utente. Resta su OpenAI per ora,
#    DICHIARATA; con la variabile d'ambiente LETTURA_FOTO_SCHEDE=claude passa a Claude (Haiku → Sonnet) senza
#    toccare il codice, dopo il collaudo con foto vere. Default: openai (comportamento di oggi).
LETTURA_FOTO_SCHEDE_VARIABILE = "LETTURA_FOTO_SCHEDE"
LETTURA_FOTO_SCHEDE_DEFAULT = "openai"
_MEDIA_IMMAGINE_ANTHROPIC = ("image/jpeg", "image/png", "image/gif", "image/webp")


def fornitore_lettura_schede():
    """«openai» (default, come oggi) o «claude», dalla variabile LETTURA_FOTO_SCHEDE (letta a ogni chiamata)."""
    v = (os.environ.get(LETTURA_FOTO_SCHEDE_VARIABILE) or LETTURA_FOTO_SCHEDE_DEFAULT).strip().lower()
    return "claude" if v in ("claude", "anthropic") else "openai"


def _blocco_immagine(image_bytes, media_type):
    """Il blocco «image» dell'API Anthropic (base64). Anthropic accetta jpeg, png, gif e webp: il resto vale jpeg."""
    import base64
    mt = media_type if media_type in _MEDIA_IMMAGINE_ANTHROPIC else "image/jpeg"
    return {"type": "image", "source": {"type": "base64", "media_type": mt,
                                        "data": base64.b64encode(image_bytes).decode("utf-8")}}


def route_analisi_foto(image_bytes, istruzioni, richiesta, media_type="image/jpeg", modello=None, esito=None):
    """«Analisi foto» mostrata all'utente (chat e Causa, /v1/vision): SOLO Claude, mai GPT.
    Ordine della chat: `modello` (il Pro → Sonnet; None = Sonnet) → l'altro modello collaudato (Haiku ↔ Sonnet),
    sia per un errore (rete, timeout, 5xx) sia per una risposta senza contenuto (rifiuto, vuota, solo marcatori)
    → None, con l'avviso al titolare già registrato (senza la foto né il testo: solo modelli e stop_reason).
    `istruzioni`: testo di sistema (ai.istruzioni_analisi_foto, con le regole di sicurezza della chat).
    `richiesta`: il testo che accompagna l'immagine nel messaggio dell'utente.
    `esito`: dizionario facoltativo: «modelli_effettivi», «senza_contenuto» o «ai_non_disponibile», «rif_avviso».
    Ritorna il testo (sanitizzato, senza marcatori) o None.
    Revisione interna #879 (P1): la foto passa prima da preparazione_foto.prepara_foto (tipo dai byte, orientamento,
    lato lungo, peso): una foto non valida solleva FotoNonValida PRIMA di ogni chiamata (errore dell'utente: niente
    avviso). Se l'API rifiuta la foto con 400 su tutti e due i modelli: esito["foto_rifiutata"] e avviso
    AVVISO_FOTO_RIFIUTATA (all'utente «non sono riuscito a leggere questa foto», non «servizio non disponibile»)."""
    from preparazione_foto import prepara_foto
    image_bytes, media_type = prepara_foto(image_bytes)
    contenuto = [_blocco_immagine(image_bytes, media_type), {"type": "text", "text": richiesta}]
    primo = modello or _MODEL_SONNET
    stop = []
    for m in (primo, altro_modello_collaudato(primo)):
        if isinstance(esito, dict):
            esito.setdefault("modelli_effettivi", []).append(m)
        try:
            data, _ = _anthropic_call(m, [{"role": "user", "content": contenuto}], max_tokens=1200,
                                      system=istruzioni, timeout=TIMEOUT_CHIAMATA)
        except Exception as e:
            print(f"[GW] analisi foto {m} fallita ({type(e).__name__}): provo l'altro modello Anthropic, mai GPT",
                  flush=True)
            stop.append("errore:HTTP400" if _e_rifiuto_400(e) else f"errore:{type(e).__name__}")
            continue
        stop.append(data.get("stop_reason"))
        if data.get("stop_reason") == _STOP_RIFIUTO:
            continue
        out = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        if not testo_senza_contenuto(out):
            return _sanitize(togli_marcatori(out))
    tutti_errori = all(str(x).startswith("errore:") for x in stop)
    rifiutata = bool(stop) and all(x == "errore:HTTP400" for x in stop)
    codice = (AVVISO_FOTO_RIFIUTATA if rifiutata else
              AVVISO_FOTO_NON_RAGGIUNGIBILE if tutti_errori else AVVISO_FOTO_SENZA_RISPOSTA)
    rif = avvisa_titolare(codice, "analisi foto senza testo: modelli=" + primo + "/" + altro_modello_collaudato(primo)
                          + " stop_reason=" + "/".join(str(x) for x in stop))
    if isinstance(esito, dict):
        esito["foto_rifiutata" if rifiutata else "ai_non_disponibile" if tutti_errori else "senza_contenuto"] = True
        esito["rif_avviso"] = rif
    return None


def _e_rifiuto_400(e):
    """True se l'API ha rifiutato la richiesta con 400 (HTTPError di urllib o «Anthropic API 400» nel testo)."""
    return getattr(e, "code", None) == 400 or bool(re.search(r"\bAPI 400\b", str(e)))


def _route_vision_claude(image_bytes, prompt, media_type, prima_del_ripiego=None):
    """Lettura delle schede su Claude (LETTURA_FOTO_SCHEDE=claude): Haiku, poi Sonnet. `prima_del_ripiego` come in
    route_vision (consultato prima della seconda chiamata). Solleva l'errore del primo modello se nessuno risponde.
    Revisione interna #879 (P1): stessa preparazione della foto dell'Analisi foto (preparazione_foto): una foto
    vuota, non immagine, HEIC o enorme solleva FotoNonValida prima di ogni chiamata (errore dell'utente)."""
    import base64
    from preparazione_foto import prepara_foto
    image_bytes, media_type = prepara_foto(image_bytes)
    b64 = base64.b64encode(image_bytes).decode("utf-8")
    try:
        out = _route_vision_anthropic(b64, prompt, media_type)
        if out:
            return out
        e = ValueError("lettura foto senza testo")
    except Exception as e1:
        e = e1
    if prima_del_ripiego is not None and not prima_del_ripiego():
        raise e
    try:
        out = _route_vision_anthropic(b64, prompt, media_type, modello=_MODEL_SONNET)
    except Exception:
        raise e
    if not out:
        raise e
    return out


def route_vision(image_bytes, prompt, media_type="image/jpeg", prima_del_ripiego=None):
    """
    Route per la LETTURA delle foto (schede tecniche, riconoscimento, multimodale): estrae dati, non scrive testo
    per l'utente (l'«Analisi foto» mostrata all'utente è route_analisi_foto, solo Claude).
    Provider: OpenAI Vision gpt-4o-mini con ripiego Claude Haiku (default, come oggi: DICHIARATO, da spostare
    dopo il collaudo con foto vere); con LETTURA_FOTO_SCHEDE=claude: Claude Haiku → Sonnet.

    Args:
        image_bytes: bytes dell'immagine
        prompt: cosa analizzare
        media_type: "image/jpeg" o "image/png" o "image/webp"
        prima_del_ripiego: opzionale. Funzione senza argomenti chiamata SUBITO PRIMA del ripiego
            su Claude vision (che è una seconda chiamata AI). Se restituisce False il ripiego non
            parte e si rilancia l'errore del primo provider. Serve al limitatore per contare
            anche il ripiego come chiamata. None = comportamento di prima.

    Returns:
        str: testo della risposta
    """
    if fornitore_lettura_schede() == "claude":
        return _route_vision_claude(image_bytes, prompt, media_type, prima_del_ripiego)
    import base64
    b64 = base64.b64encode(image_bytes).decode("utf-8")

    # Provider primario: OpenAI Vision (gpt-4o-mini). Se fallisce per QUALSIASI motivo
    # (chiave mancante/scaduta, quota esaurita, 429, rete), NON si perde la feature:
    # si ripiega su Claude vision, che usa ANTHROPIC_API_KEY — la stessa chiave della
    # chat, quindi quasi sempre presente. La foto è l'effetto-WOW d'ingresso: non deve
    # dipendere da un solo provider.
    t0 = time.time()
    try:
        data, latency = _openai_call("chat/completions", {
            "model": _MODEL_VISION,
            "max_tokens": 800,
            "messages": [{
                "role": "user",
                "content": [
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:{media_type};base64,{b64}",
                            "detail": "low"
                        }
                    },
                    {"type": "text", "text": prompt}
                ]
            }]
        }, timeout=30)
        _log(
            "openai", _MODEL_VISION, "vision", latency,
            tokens_in=data.get("usage", {}).get("prompt_tokens", 0),
            tokens_out=data.get("usage", {}).get("completion_tokens", 0)
        )
        return _sanitize(data["choices"][0]["message"]["content"])
    except Exception as e:
        _log("openai", _MODEL_VISION, "vision", (time.time()-t0)*1000, error=str(e))
        # fallback: Claude vision (Haiku). Se anche questo manca, rilancia l'errore originale.
        if prima_del_ripiego is not None and not prima_del_ripiego():
            raise e
        try:
            return _route_vision_anthropic(b64, prompt, media_type)
        except Exception as e2:
            _log("anthropic", _MODEL_HAIKU, "vision", 0, error=str(e2))
            raise e


def _route_vision_anthropic(b64, prompt, media_type="image/jpeg", modello=None):
    """Fallback vision via Claude (Haiku; `modello` per la lettura delle schede su Claude). b64 già codificato.
    Anthropic accetta image/jpeg|png|gif|webp; normalizzo tutto il resto a jpeg."""
    modello = modello or _MODEL_HAIKU
    mt = media_type if media_type in _MEDIA_IMMAGINE_ANTHROPIC else "image/jpeg"
    data, _ = _anthropic_call(modello, [{
        "role": "user",
        "content": [
            {"type": "image", "source": {"type": "base64", "media_type": mt, "data": b64}},
            {"type": "text", "text": prompt},
        ],
    }], max_tokens=800, timeout=30)
    # Revisione interna #879 (P2-7): il costo lo registra già _anthropic_call (riga «call» in ai_usage_log); prima
    # qui si scriveva una seconda riga «vision» con gli stessi token e la spesa contava due volte.
    blocchi = data.get("content", [])
    txt = "".join(b.get("text", "") for b in blocchi if isinstance(b, dict) and b.get("type") == "text")
    return _sanitize(txt)


def route_moderation(text):
    """
    Route per content moderation.
    Provider: OpenAI Moderation (gratuita).
    Usa per: filtrare contenuti inappropriati nella chat libera.

    Returns:
        dict: {"flagged": bool, "categories": dict}
    """
    t0 = time.time()
    try:
        data, latency = _openai_call("moderations", {
            "model": _MODEL_MODERAT,
            "input": text
        })
        _log("openai", _MODEL_MODERAT, "moderation", latency)
        result = data["results"][0]
        return {
            "flagged": result.get("flagged", False),
            "categories": result.get("categories", {})
        }
    except Exception as e:
        _log("openai", _MODEL_MODERAT, "moderation",
             (time.time()-t0)*1000, error=str(e))
        # in caso di errore non bloccare — lascia passare
        return {"flagged": False, "categories": {}}


# ── Backward compatibility ────────────────────────────────────────────────────
# Questi alias mantengono la compatibilità con il codice esistente in app.py
# che chiama le vecchie funzioni. Si rimuovono gradualmente.

def compat_anthropic_raw(prompt, tools=None):
    """Alias per route_chat — compatibilità con _anthropic_raw()."""
    return route_chat(prompt, tools=tools)


def compat_haiku_raw(prompt, max_tokens=600):
    """Alias per route_fast — compatibilità con _haiku_raw()."""
    return route_fast(prompt, max_tokens=max_tokens)


def compat_mistral_raw(prompt, max_tokens=None):
    """Nome storico (_mistral_raw): ora route_fast (Haiku → Sonnet). Mistral non scrive testo per l'utente
    (decisione del titolare, 29/12 14:40)."""
    return route_fast(prompt, max_tokens=max_tokens or 600)
