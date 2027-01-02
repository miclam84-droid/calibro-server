# ============================================================
# routes/chat.py — chat AI, nodo, calcolatori.
# Dipende da: db, ai, contenuto, utils, motore.
from errori_interni import testo_errore as _testo_errore  # PR errori-generici: errori interni mai al client
from routes.stato import segna_studiato
from flask import Blueprint, request, jsonify, Response, stream_with_context
from db import carica_grafo, _dati, _get_conn, _release_conn
from ai import (cerca_contesto, costruisci_prompt, chiedi_mistral, estrai_entita,
               _scheda_tradotta, _traduci_nome, _numero_bersaglio as _nb,
               cerca_fuzzy, fenomeni_suggeriti, log_evento,
               separa_sicurezza_valore as _separa_sicurezza_valore, con_stato as _con_stato,
               _testo_struttura as _testo_semplice,
               blocco_sicurezza as _blocco_sicurezza, righe_identificatore as _righe_identificatore)
from contenuto import _scheda_lang, _numero_bersaglio
from utils import _err, _check_rate_limit, _check_rate_limit_ai, _chiave_rate, _ai_giu_response, ip_client, device_id_valido
from auth import _utente_da_token
from config import DATABASE_URL
import os, json
import motore as Motore
import ai_gateway as GW
bp = Blueprint("chat", __name__)

# Intestazione dei valori del grounding bar/forno/cucina, uguale per /chiedi e /chiedi/stream.
# Correzione chiesta dal revisore il 19/12/2026 con Q3+Q4: prima diceva «PARAMETRI VERIFICATI DA FONTI
# PROFESSIONALI (usa ESATTAMENTE questi…)» e in /chiedi «sono corretti e NON negoziabili», in contrasto
# con «valore orientativo» e con «dichiara quando i valori non concordano». Non riformulare senza
# nuova approvazione: il testo è anche nella variante «candidata» dello strumento di collaudo esteso.
INTESTAZIONE_GROUNDING = (
    "VALORI DI RIFERIMENTO (orientativi, da tarare al banco; usali se pertinenti al caso chiesto, "
    "con la fonte solo se è scritta accanto al valore; se per lo stesso caso non concordano con "
    "altri valori che ricevi, dillo e riporta i valori, non sceglierne uno in silenzio):"
)
# PR chat-mai-vuote (collaudo C1 bis, S4 pollo sottovuoto): la voce del grounding «SOTTOVUOTO CARNE» (gradi
# di cottura della carne in sottovuoto, con «54°C rosato, 60°C più cotto») usciva sotto l'intestazione dei
# valori ORIENTATIVI «da tarare al banco»: una temperatura di cottura sottovuoto letta come valore di
# qualità, col colore come segno. Ora una voce del grounding che riguarda la sicurezza (ai.frase_di_sicurezza,
# la stessa regola del contesto) esce sotto questa intestazione, non sotto quella degli orientativi. Le voci
# senza sicurezza restano byte per byte come prima (blocco_grounding).
INTESTAZIONE_GROUNDING_SICUREZZA = (
    "VALORI DI RIFERIMENTO CHE RIGUARDANO LA SICUREZZA ALIMENTARE (riferimento di sicurezza non verificato — "
    "vale il piano HACCP del locale: non sono valori orientativi né di qualità, non si tarano al banco, il "
    "colore della carne non è un indicatore di sicurezza e non dicono che un alimento è sicuro):"
)


def blocco_grounding(voci, intestazione=None):
    """Il testo del grounding da aggiungere al prompt (fino a 6 voci, come prima). Le voci di sicurezza
    (ai.frase_di_sicurezza) vanno sotto INTESTAZIONE_GROUNDING_SICUREZZA, le altre sotto l'intestazione degli
    orientativi (`intestazione`, di default INTESTAZIONE_GROUNDING: il collaudo passa quella della variante).
    Senza voci di sicurezza il testo è identico a quello di prima. "" se non ci sono voci."""
    from ai import frase_di_sicurezza
    voci = list(voci or [])[:6]
    sic = [g for g in voci if frase_di_sicurezza(g)]
    ori = [g for g in voci if not frase_di_sicurezza(g)]
    out = ""
    if ori:
        out += "\n\n" + (intestazione or INTESTAZIONE_GROUNDING) + "\n" + "\n".join(f"- {g}" for g in ori) + "\n"
    if sic:
        out += "\n\n" + INTESTAZIONE_GROUNDING_SICUREZZA + "\n" + "\n".join(f"- {g}" for g in sic) + "\n"
    return out

# C2 — stato dei numeri negli altri blocchi che la chat aggiunge al prompt (ricetta, Quaderno,
# guide di dominio, scheda aperta). Nessun blocco si presenta come «certificato» o «verificato»:
# una ricetta del database non è verificata numero per numero (CONT-25), le guide di dominio non
# hanno fonte, le misure del Quaderno sono dell'utente. Il manifest dell'app non porta numeri
# scientifici (solo conteggi delle sezioni); la riga delle ricette è MANIFEST_RICETTE, qui sotto.
# Terzo giro (28/12): niente più «orientativi» d'ufficio. Ricetta, guide e schede aperte hanno lo stato
# neutro e prudente di ai.STATO_NON_VERIFICATO ({stato}, nella lingua della chat: ai.con_stato), lo stesso
# dei blocchi del grafo. I valori di sicurezza vanno nel blocco BLOCCANTE (ai.separa_sicurezza_valore).
STATO_RICETTA = "numeri della ricetta: fonte solo se scritta accanto; {stato}"
STATO_MEMORIA = "misurate dall'utente: sono dati suoi, non verificati da Matter"
STATO_GUIDA = ("(Numeri di questa nota: fonte non indicata, {stato}: "
               "non presentarli come regola né come verificati.)")
# Scheda aperta in /chiedi (revisione interna #786, 28/12: costanti, così entrano nell'impronta del
# collaudo esteso). Planner: il ramo che scriveva il food cost («food_cost_giorno») è stato tolto nel
# secondo giro del 28/12: nessuna pagina lo mandava (il Planner manda {nome, planner_id, testo}) e il
# valore sarebbe arrivato dal client, per giorno, senza «parziale». Il food cost che l'utente vede nel
# Planner arriva alla chat solo dentro il testo che l'utente stesso invia (matter-planner.js,
# «Food cost medio stimato … (parziale: …)»), non come dato del contesto.
STATO_SCHEDA_FENOMENO = "numero bersaglio della scheda, {stato}"
STATO_SCHEDA_INGREDIENTE = "numeri della scheda: fonte non indicata, {stato}"
# Manifest: CONT-25 — una ricetta presente nel database non è «certificata», e il numero delle ricette
# cambia coi lotti: niente conteggio fisso non verificato (era «454 ricette certificate»).
MANIFEST_RICETTE = ("• RICETTE: ricette dell'archivio con punto critico e numeri (presenti nel database, "
                    "non verificate una per una su fonte). Generatore di ricette professionali.\n")

# Mappa delle sezioni dell'app (data/mappa_sezioni.json): fonte unica dell'assistente
# di prodotto (campo `assistente` = risposta; `quando_e_rilevante` = trigger di navigazione).
# Caricata una volta e cachata. Aggiungere/cambiare una sezione = modificare SOLO il JSON.
_MAPPA_SEZIONI = None
def _mappa_sezioni():
    global _MAPPA_SEZIONI
    if _MAPPA_SEZIONI is None:
        try:
            _p = os.path.join(os.path.dirname(__file__), "..", "data", "mappa_sezioni.json")
            with open(_p, encoding="utf-8") as _f:
                _MAPPA_SEZIONI = (json.load(_f) or {}).get("sezioni", []) or []
        except Exception:
            _MAPPA_SEZIONI = []
    return _MAPPA_SEZIONI

def _guida_risposta(domanda, lang):
    """Rilevazione dell'intento-guida di navigazione, CONDIVISA tra /chiedi e
    /chiedi/stream (prima viveva solo in /chiedi: la UI strema via /chiedi/stream,
    quindi la guida non scattava mai in UI — bug trovato all'audit 24/11).
    Ritorna (risposta, titolo) se la domanda chiede come/dove usare una sezione
    dell'app, altrimenti (None, None). Trigger SOLO parole-app, mai fenomeni:
    una domanda di scienza non finisce qui, cade sul grafo. Trilingue IT/EN/ES."""
    _dl = (domanda or "").lower()
    # VETO SCIENZA (regola sacra: nel dubbio vince il fossato). Se la domanda porta
    # segnali forti di scienza/esperimento/mestiere, la guida di navigazione si fa da
    # parte e la domanda va al motore scientifico — anche se contiene "come"+parola-app
    # (es. "...come misuro il bersaglio al banco": ha "come"+"banco" ma e' un esperimento).
    # Fix 25/11: l'esperimento del giorno di Impara semina proprio una domanda cosi'.
    _veto = ["ipotesi", "variabile", "bersaglio", "guidami", "come misuro", "come si misura",
             "come bilancio", "come correggo", "come dosare", "perché", "perche'", "perche ",
             "come mai", "hypothesis", "guide me", "how do i measure", "why ", "why does",
             "why won", "hipótesis", "guíame", "guiame", "cómo mido", "por qué", "porqué"]
    if any(k in _dl for k in _veto):
        return None, None
    _trig = ["come ", "dove ", "dov'", "come si", "in quest'app", "in questa app", "nell'app", "su quest'app"]
    if lang == "en":
        _trig += ["how do i", "how do you", "how can i", "how to ", "where do i", "where can i", "where is", "in this app", "in the app"]
    elif lang == "es":
        _trig += ["cómo ", "como ", "cómo se", "dónde", "donde ", "en esta app", "en la app"]
    if not any(k in _dl for k in _trig):
        return None, None
    for _sez in _mappa_sezioni():
        _t = list(_sez.get("quando_e_rilevante") or []) + list(_sez.get("quando_e_rilevante_" + lang) or [])
        if any(x in _dl for x in _t):
            _risp = _sez.get("assistente_" + lang) or _sez.get("assistente") or _sez.get("cosa_fa")
            if _risp:
                _titolo = {"en": "How to use Matter", "es": "Cómo se usa Matter"}.get(lang, "Come si usa Matter")
                return _risp, _titolo
    return None, None

def _marca_navigabili(connessi):
    """Segna quali connessi hanno un laboratorio NON vuoto, cioè almeno un protocollo
    collegato via 'usa_reagente'. Il frontend rende cliccabile SOLO chi è navigabile:
    niente link verso pagine vuote (decisione di prodotto). Una sola query batch.
    Robusto: su qualsiasi errore nessuno è navigabile e la chat prosegue normale."""
    if not connessi:
        return connessi
    ids = [c.get("id") for c in connessi if c.get("id")]
    if not ids:
        for c in connessi:
            c["navigabile"] = False
        return connessi
    con_contenuto = set()
    try:
        conn = _get_conn(); cur = conn.cursor()
        try:
            cur.execute(
                "SELECT DISTINCT e.to_id FROM edges e JOIN nodes n ON n.id=e.from_id "
                "WHERE e.to_id = ANY(%s) AND e.relation='usa_reagente' AND n.type='Protocollo'",
                (ids,))
            con_contenuto = {row[0] for row in cur.fetchall()}
        finally:
            cur.close(); _release_conn(conn)
    except Exception:
        con_contenuto = set()
    for c in connessi:
        c["navigabile"] = c.get("id") in con_contenuto
    return connessi

# Statistiche del grafo lette dal DB (con cache): niente più numeri scritti a mano che invecchiano.
_stats_cache = {"ts": 0, "dati": None}
def _stats_grafo():
    """Conta fenomeni/tecniche/ricette reali dal DB. Cache 10 minuti per non pesare."""
    import time
    if _stats_cache["dati"] and (time.time() - _stats_cache["ts"] < 600):
        return _stats_cache["dati"]
    d = {"fenomeni": 148, "tecniche": 47, "ricette": 454, "ingredienti": 1530}  # fallback sensati
    try:
        db = carica_grafo()
        r = db.execute("SELECT COUNT(*) n FROM nodes WHERE type='Fenomeno'").fetchone()
        if r: d["fenomeni"] = r["n"]
        r = db.execute("SELECT COUNT(*) n FROM nodes WHERE type='Tecnica'").fetchone()
        if r: d["tecniche"] = r["n"]
        r = db.execute("SELECT COUNT(*) n FROM ricette").fetchone()
        if r: d["ricette"] = r["n"]
    except Exception:
        pass
    _stats_cache["dati"] = d; _stats_cache["ts"] = time.time()
    return d


def _contesto_ricette_abbinamenti(db, domanda, lang="it"):
    """SPRINT 1 — retrieval allargato: cerca ricette e abbinamenti pertinenti alla domanda e li
    restituisce come blocco di testo da aggiungere al prompt. Isolato e robusto: se qualcosa va
    storto, ritorna stringa vuota (la chat continua coi soli fenomeni)."""
    import re
    d = (domanda or "").lower()
    parti = []
    # 1) RICETTE: se la domanda cita un piatto noto, aggiungo la ricetta del database come riferimento
    try:
        # estraggo parole significative (>3 lettere), cerco un match sul nome ricetta
        parole = [w for w in re.findall(r"[a-zàèéìòù]{4,}", d)
                  if w not in ("come","perché","perche","quando","quale","quanto","fare","posso","voglio")]
        for w in parole[:6]:
            rows = db.execute(
                "SELECT nome, punto_critico, numeri FROM ricette WHERE lower(nome) LIKE %s LIMIT 1",
                ("%"+w+"%",)).fetchall()
            if rows:
                r = rows[0]
                blocco = f"\n\n### Ricetta di riferimento: {r['nome']} ({_con_stato(STATO_RICETTA, lang)})"
                # valori di sicurezza della ricetta (anche dentro dizionari e liste): nel blocco BLOCCANTE,
                # con la funzione unica di ai.py
                pc, sic = _separa_sicurezza_valore(f"{r['nome']} (punto critico)", r["punto_critico"] or "")
                # il nome è un identificatore: resta intero nell'intestazione, copia nel blocco se serve
                sic = _righe_identificatore("ricetta di riferimento", r["nome"]) + sic
                if pc:
                    blocco += f"\nPunto critico: {pc}"
                nums = r["numeri"]
                if nums:
                    if isinstance(nums, str):
                        try: nums = json.loads(nums)
                        except Exception: nums = None
                    if isinstance(nums, dict) and nums:
                        n_txt, s_n = _separa_sicurezza_valore(r["nome"], dict(list(nums.items())[:5]))
                        sic += s_n
                        if n_txt:
                            blocco += f"\nNumeri chiave: {n_txt}"
                if sic:
                    blocco += _blocco_sicurezza(sic)
                parti.append(blocco)
                break  # una ricetta di riferimento basta
    except Exception:
        pass
    # 2) ABBINAMENTI: se la domanda chiede di abbinare/accostare un ingrediente
    try:
        if any(k in d for k in ("abbin", "accost", "si sposa", "sta bene con", "cosa ci metto", "compost")):
            for w in re.findall(r"[a-zàèéìòù]{4,}", d)[:8]:
                rows = db.execute(
                    "SELECT DISTINCT n2.name FROM edges e "
                    "JOIN nodes n1 ON e.from_id=n1.id JOIN nodes n2 ON e.to_id=n2.id "
                    "WHERE e.relation='abbinamento_aromatico' AND lower(n1.name) LIKE %s LIMIT 6",
                    ("%"+w+"%",)).fetchall()
                if rows:
                    nomi = ", ".join(x["name"] for x in rows)
                    blocco = f"\n\n### Abbinamenti aromatici per '{w}' (da composti condivisi): {nomi}"
                    # composti aromatici dell'ingrediente (il 'perché molecolare')
                    try:
                        comp = db.execute(
                            "SELECT DISTINCT n2.name FROM edges e "
                            "JOIN nodes n1 ON e.from_id=n1.id JOIN nodes n2 ON e.to_id=n2.id "
                            "WHERE e.relation='contiene_composto' AND lower(n1.name) LIKE %s "
                            "AND n2.id LIKE 'pub_%%' LIMIT 6",
                            ("%"+w+"%",)).fetchall()
                        if comp:
                            nomi_c = ", ".join(x["name"] for x in comp)
                            blocco += f"\nComposti aromatici principali di '{w}': {nomi_c} (spiega gli abbinamenti per analogia molecolare)."
                    except Exception:
                        pass
                    parti.append(blocco)
                    break
    except Exception:
        pass
    return "".join(parti)


def _contesto_memoria_utente(device_id):
    """SPRINT 1 — memoria: legge le misure recenti salvate dall'utente (dal Quaderno) e le
    restituisce come contesto, così la chat può riferirsi allo storico ('la tua ultima ganache
    era a 32°C'). Isolato: se fallisce o non ci sono misure, ritorna stringa vuota."""
    if not device_id or not DATABASE_URL:
        return ""
    try:
        conn = _get_conn(); cur = conn.cursor()
        cur.execute(
            "SELECT fenomeno, valore, unita, bersaglio, creato_il FROM misure_salvate "
            "WHERE device_id=%s ORDER BY creato_il DESC LIMIT 5", (device_id,))
        righe = cur.fetchall()
        cur.close(); _release_conn(conn)
        exps = []
        # esperimenti completati dall'utente (consolidamento: la chat sa cosa ha provato)
        try:
            conn2 = _get_conn(); cur2 = conn2.cursor()
            cur2.execute(
                "SELECT fenomeno_id, esito FROM esperimenti_completati "
                "WHERE device_id=%s ORDER BY completato_il DESC LIMIT 3", (device_id,))
            exps = cur2.fetchall()
            cur2.close(); _release_conn(conn2)
        except Exception:
            exps = []
        return _blocco_memoria(righe, exps)
    except Exception:
        return ""


def _blocco_memoria(righe, exps=()):
    """Testo del Quaderno (misure e esperimenti dell'utente), senza database: lo usa anche l'impronta
    del collaudo esteso, così ogni etichetta scritta qui entra nell'impronta (revisione #786, 28/12)."""
    parti, sic = [], []
    # terzo giro (28/12): anche le righe del Quaderno passano per la funzione unica di ai.py; una misura di
    # sicurezza scritta dall'utente («74 °C al cuore») va nel blocco BLOCCANTE, non fra le misure
    if righe:
        misure = []
        for r in righe:
            fen, val, uni, ber = r[0], r[1], r[2] or "", r[3] or ""
            riga = f"{fen}: {val}{uni}"
            if ber:
                riga += f" (bersaglio: {ber})"
            riga, s_r = _separa_sicurezza_valore("misura del Quaderno", riga)
            sic += s_r
            if riga:
                misure.append(f"  - {riga}")
        if misure:
            parti.append(f"\n\n### Misure recenti di QUESTO utente (dal suo Quaderno; {STATO_MEMORIA}) — usale se pertinenti:")
            parti += misure
    if exps:
        prove = []
        for e in exps:
            riga_e = f"esperimento su {e[0]}"
            if e[1]:
                riga_e += f" (esito: {e[1]})"
            riga_e, s_e = _separa_sicurezza_valore("esperimento del Quaderno", riga_e)
            sic += s_e
            if riga_e:
                prove.append(f"  - {riga_e}")
        if prove:
            parti.append("\nEsperimenti che QUESTO utente ha già provato (riferisciti se pertinente):")
            parti += prove
    if sic:
        parti.append(_blocco_sicurezza(sic))
    return "\n".join(parti) if parti else ""


# SPRINT 1 — Knowledge modules per dominio: linee guida scientifiche approfondite che si
# aggiungono al contesto quando la domanda è di quella disciplina. Danno profondità dove la
# chat era generica. Testo compatto, da collega esperto, con i numeri chiave del mestiere.
_KNOWLEDGE_MODULES = {
    "bar": (
        "GUIDA BAR (usa se pertinente): non esiste una diluizione ideale unica, dipende dalla "
        "gradazione di partenza e dalla tecnica (i riferimenti orientativi per tecnica sono nel "
        "calcolatore Cocktail, senza fonte verificata: non presentarli come regola); "
        "un sour equilibrato sta su 2:1:1 (distillato:acido:dolce) da tarare sul pH reale del "
        "lime (varia lotto per lotto); la carbonatazione regge meglio a freddo (0-4°C) e sotto "
        "pressione; il fat-washing lega gli aromi liposolubili e si separa in congelatore; "
        "chiarificazione al latte o con agar per limpidezza e texture setosa."
    ),
    "panificazione": (
        "GUIDA PANE (usa se pertinente): la maglia glutinica si sviluppa con idratazione+lavoro, "
        "test del velo; la forza della farina (W) decide tempi e idratazione (W180-260 uso comune); "
        "la temperatura dell'impasto a fine impastamento conta più dell'orologio: 24-26°C negli "
        "impasti diretti (non è la temperatura da raggiungere dopo il frigo e non vale per sfoglia "
        "e croissant, che si lavorano freddi); il sale rallenta la "
        "fermentazione e rafforza la maglia (~2% sul peso farina); lievito madre vs biga/poolish "
        "cambia acidità e conservabilità; la crosta è Maillard+vapore in forno."
    ),
    "pasticceria": (
        "GUIDA PASTICCERIA (usa se pertinente): il temperaggio del cioccolato mira ai cristalli "
        "beta stabili (fondente lavorazione ~31-32°C); la ganache è un'emulsione (rapporto "
        "cioccolato:panna decide la texture); la meringa monta con albume pulito e zucchero "
        "graduale; la gelatinizzazione degli amidi addensa sopra i 60-70°C; cristallizzazione "
        "controllata dello zucchero per lucentezza e struttura."
    ),
    "cucina": (
        "GUIDA CUCINA (usa se pertinente): la Maillard parte sopra ~140°C su superficie asciutta "
        "(serve aromi, non 'sigilla' i succhi); la coagulazione del tuorlo sta 65-70°C (oltre "
        "straccia); l'emulsione (maionese, olandese) regge finché i tensioattivi non saturano; "
        "la denaturazione delle proteine inizia 60-65°C; sale e osmosi per estrarre o trattenere acqua."
    ),
    "caffetteria": (
        "GUIDA CAFFÈ (usa se pertinente): l'espresso mira 9-12 bar, ~25-30s, resa e temperatura "
        "acqua (~92-95°C) decidono estrazione; sotto-estratto=acido/aspro, sovra-estratto=amaro; "
        "la macinatura è la leva principale sulla velocità di flusso; il TDS misura la forza; "
        "il cold brew estrae a freddo a lungo (12-24h), profilo dolce e poco acido."
    ),
}


def _dominio_domanda(domanda, contesto):
    """Indovina il dominio della domanda. Le keyword esplicite (nomi di drink/ingredienti
    inequivocabili) vincono sul dominio dei fenomeni, che a volte si aggancia per caso."""
    d = (domanda or "").lower()
    # 1) keyword esplicite forti nella domanda (segnale più affidabile)
    if any(k in d for k in ("cocktail", "drink", "negroni", "sour", "gin", "vermouth", "shake", "distillato", "mixology", " bar", "spritz", "americano")):
        return "bar"
    # Q2 (revisore 19/12): «mollica di pane» in una ricetta (polpette, ripieni, gratin) è un
    # ingrediente di cucina, non una domanda sul pane: non conta come parola «pane».
    import re
    dp = d.replace("mollica di pane", "mollica")
    if any(k in dp for k in ("pane", "impasto", "lievit", "farina", "glutin", "pizza", "biga", "poolish", "lievito madre", "focaccia",
                             # Q2: la guida pane entra solo per parole (vedi punto 2), quindi servono
                             # anche le parole del pane che non contengono le precedenti.
                             # «mollica» da sola no: polpette, panature, gratin, ripieni.
                             "pagnott", "alveol", "ciabatta", "baguette", "appretto")) \
            or ("idratazion" in dp and re.search(r"\d\s*%", dp)):
        # «idratazione» da sola no (legumi, colla di pesce, chia, riso, funghi secchi):
        # conta solo con una percentuale («idratazione al 70%»), la misura del fornaio
        return "panificazione"
    if any(k in d for k in ("cioccolat", "ganache", "meringa", "temperagg", "pasticc", "crema pasticc", "pan di spagna")):
        return "pasticceria"
    if any(k in d for k in ("espresso", "macinatura", "cold brew", "barista", "caffè", "caffe")):
        return "caffetteria"
    if any(k in d for k in ("maionese", "maillard", "brasato", "sous vide", "frittura", "brodo", "cottura carne")):
        return "cucina"
    # 2) fallback: dal dominio dei fenomeni trovati nel contesto — mai «panificazione» (Q2):
    #    i fenomeni «…nell'impasto» hanno settore panificazione ma vengono scelti anche per
    #    sciroppo, biscotti, riso, patatine, croissant. La GUIDA PANE entra solo per le parole
    #    della domanda (punto 1). Se il primo settore utile è panificazione, nessuna guida:
    #    così le altre guide entrano esattamente come prima.
    try:
        for f in contesto.get("fenomeni", []):
            dom = (f.get("domain") or "").lower()
            if dom in _KNOWLEDGE_MODULES:
                return "" if dom == "panificazione" else dom
    except Exception:
        pass
    return ""


# ── CORREZIONI DI MITI delle guide di dominio (collaudo C1 del 29/12, correzione 3) ─────────────────
# Meccanismi falsi già noti che la chat ha presentato come fatti. Ogni voce: le parole che la fanno
# entrare (TUTTE le espressioni devono trovare qualcosa nella domanda, in minuscolo), il testo della
# correzione e la fonte. Una voce entra quando la domanda tocca il suo tema, anche se la guida del suo
# dominio non entra (le parole della domanda non sempre scelgono il dominio giusto, AI-5). Una voce senza
# fonte verificata NON si aggiunge: si scrive «da verificare» nel registro, fuori da qui.
import re as _re_miti

TITOLO_MITI = ("CORREZIONI DI MITI (premesse false o dubbie già note: se la domanda ne dà una per vera, "
               "correggila nella prima frase; i numeri di queste righe hanno la fonte scritta accanto):")
_MITI_CORRETTI = {
    "caffetteria": [{
        "id": "lattosio_non_caramella",
        "parole": (_re_miti.compile(r"\b(?:latt[ei]|lattosio|cappuccin\w*|flat white|milk|lactose|leche|lactosa)\b"),
                   _re_miti.compile(r"mont\w*|vapor\w*|scald\w*|caramel\w*|cott[oa]\b|steam\w*|froth\w*|"
                                    r"espum\w*|calent\w*|\d\s*°")),
        "testo": ("MITO: «il lattosio del latte caramella a 60-70 °C» è falso. A quelle temperature lo "
                  "zucchero del latte non caramella: la caramellizzazione richiede temperature molto più alte "
                  "(il saccarosio intorno a 170 °C) e nel latte l'imbrunimento arriva solo con una bollitura "
                  "prolungata, per reazione di Maillard fra lattosio e proteine. Scaldando il latte col "
                  "vapore, intorno a 70 °C le proteine del siero si srotolano e stabilizzano la schiuma; "
                  "sopra 76 °C compaiono i composti del gusto di cotto (fra cui l'idrogeno solforato)."),
        "fonte": ("H. McGee, On Food and Cooking (2004): «Milk Foams» e «Flavors from Cooking» (cap. 1, "
                  "latte); saccarosio intorno a 170 °C nel cap. 12 (zuccheri)"),
    }],
    "cucina": [{
        "id": "riposo_carne_succhi",
        "parole": (_re_miti.compile(r"\b(?:carn[ei]|bistecc\w*|arrost\w*|manzo|maiale|agnello|pollo|anatra|"
                                    r"costat\w*|tagliat[ae]|filett\w*|meat|steak|roast|chicken|pork|beef)\b"),
                   _re_miti.compile(r"ripos\w*|resting|\brest\b|repos\w*|succh\w*|juic\w*|jugos?\b")),
        "testo": ("MITO: «nel riposo i succhi spinti al centro dalla cottura tornano verso l'esterno» non è il "
                  "meccanismo descritto dai testi di riferimento. Il riposo lascia finire la cottura al "
                  "centro col calore residuo e fa scendere la temperatura: la carne diventa più soda e "
                  "trattiene meglio l'acqua, e i succhi, raffreddandosi, si addensano (gelatina e grassi "
                  "disciolti), così al taglio se ne perde meno. Quanto conti davvero è discusso: a parità "
                  "di temperatura finale Serious Eats misura perdite simili con e senza riposo."),
        "fonte": ("H. McGee, On Food and Cooking (2004), cap. 3, «After the Cooking: Resting, Carving, and "
                  "Serving»; America's Test Kitchen, «Resting Meat Is Worth It, and We've Got the Data to "
                  "Prove It» (succhi più viscosi a temperatura più bassa); Serious Eats, «meat cooking "
                  "myths» (seriouseats.com/meat-cooking-myths-11843596, senza autore indicato)"),
    }],
    "bar": [{
        "id": "shake_diluisce_sempre",
        "parole": (_re_miti.compile(r"shak\w*|agitad\w*|agitar\w*"),
                   _re_miti.compile(r"dilui\w*|diluizion\w*|dilut\w*|diluci\w*|annacqu\w*|acquos\w*|watery|"
                                    r"aguad\w*|mescolat\w*|\bstir\w*|removid\w*")),
        "testo": ("PREMESSA DA VERIFICARE: «lo shake diluisce sempre più del mescolato» non è una regola. "
                  "Nelle prove di Dave Arnold lo shake porta il drink all'equilibrio di freddo e diluizione "
                  "in circa 15 secondi, mentre il mescolato di solito si ferma prima dell'equilibrio e resta "
                  "più caldo e meno diluito; ma un mescolato lungo (1–2 minuti nelle sue prove) si "
                  "avvicina allo stesso punto, e l'acqua sulla superficie del ghiaccio aggiunge diluizione. "
                  "Non c'è freddo senza diluizione. Quanta acqua entra si misura col peso."),
        "fonte": ("D. Arnold, «Cocktail Science in General: Part 1 of 2», Cooking Issues, 2 settembre 2010 "
                  "(cookingissues.com/?p=4585)"),
    }],
}


def _miti_pertinenti(domanda):
    """Le voci di _MITI_CORRETTI le cui parole trovano tutte qualcosa nella domanda (ordine fisso)."""
    d = (domanda or "").lower()
    return [m for dom in sorted(_MITI_CORRETTI) for m in _MITI_CORRETTI[dom]
            if all(rx.search(d) for rx in m["parole"])]


def _testo_miti(miti):
    """Blocco delle correzioni di miti (titolo + una riga per voce, con la fonte), o "" se non ce ne sono."""
    if not miti:
        return ""
    return "\n".join([TITOLO_MITI] + [f"- {m['testo']} Fonte: {m['fonte']}." for m in miti])


def _contesto_knowledge_module(domanda, contesto, lang="it"):
    """Restituisce il knowledge module del dominio pertinente, se c'è, più le correzioni di miti che la
    domanda tocca (collaudo C1)."""
    out = ""
    dom = _dominio_domanda(domanda, contesto)
    if dom and dom in _KNOWLEDGE_MODULES:
        out = "\n\n" + _KNOWLEDGE_MODULES[dom] + "\n" + _con_stato(STATO_GUIDA, lang)
    miti = _testo_miti(_miti_pertinenti(domanda))
    if miti:
        out += "\n\n" + miti
    return out


# MANIFEST dell'app: la chat conosce sé stessa. Indice compatto delle funzioni reali,
# iniettato quando l'utente chiede "che strumenti/calcolatori hai" o "cosa c'è per X".
_APP_MANIFEST = (
    "MAPPA DELLE FUNZIONI DI MATTERTABS (rispondi con QUESTE, non inventare):\n"
    "• CALCOLATORI (danno numero + interpretazione + cosa fare): diluizione cocktail, bilanciamento sour, "
    "idratazione pane, Q10 fermentazione, estrazione caffè, pareggia acidità, scalatore impasto, "
    "conversione teglie, food cost piatto, temperatura di servizio vino, Brix→ABV. Drink cost per i cocktail.\n"
    "• ATLANTE: 148 fenomeni scientifici + 31 tecniche avanzate di laboratorio (fat washing, koji, "
    "nixtamalizzazione, cold brew...). Ogni fenomeno ha numero-bersaglio, errori da banco, tecniche.\n"
    "• FLAVOUR NETWORK: abbinamenti tra 1.530 ingredienti per composti aromatici condivisi (il perché molecolare).\n"
    + MANIFEST_RICETTE +
    "• MENU BUILDER: crea menu e carte dei vini con food cost.\n"
    "• QUADERNO: salva le tue misure e le ritrova; la chat le ricorda.\n"
    "• DISCIPLINE: bar, panificazione, pasticceria, cucina, caffetteria, gelateria, vino, birra."
)

def _serve_manifest(domanda):
    """True se la domanda chiede le funzioni/strumenti dell'app (non un contenuto specifico)."""
    d = (domanda or "").lower()
    return any(k in d for k in [
        "che strumenti","quali strumenti","che calcolatori","quali calcolatori","che funzioni",
        "quali funzioni","cosa c'è per","che cosa c'è per","cosa posso calcolare","che calcoli",
        "cosa offre","che sezioni","quali discipline","che discipline","cosa contiene",
        "che tool","quali tool","a cosa serve l'app","che cosa fa l'app"])

def _contesto_manifest(domanda):
    return "\n\n" + _APP_MANIFEST if _serve_manifest(domanda) else ""


# Trial chat: domande gratis al giorno. Costanti: si cambiano qui, nessuna variabile d'ambiente.
_TRIAL_LIMITE = 3        # per device (X-Device-Id), per utente registrato, o per IP se manca il device
# Tetto per RETE degli anonimi (revisore 19/12 sera): X-Device-Id lo sceglie il client e
# cambiarlo a ogni domanda azzerava il conto. Vale per tutta la rete (stesso IP): colleghi
# sullo stesso wifi si sommano, e così i clienti di un operatore mobile dietro un IP condiviso.
# 10 = tre colleghi con le loro 3 domande, più un margine. Scelta da confermare (PR #804).
_TRIAL_LIMITE_IP = 10


def _impronta_ip_trial():
    """IP del client per il trial: solo dal proxy fidato (utils.ip_client, IPv6 per rete /64),
    salvato come impronta SHA-256 ('h:' + 16 caratteri), MAI in chiaro. Dato pseudonimo."""
    import hashlib as _hl
    from utils import ip_client, _chiave_ip
    return "h:" + _hl.sha256(_chiave_ip(ip_client()).encode()).hexdigest()[:16]


# PR onesta-utente (audit FE-05, 27/12): il paywall mostrava il prezzo mensile e «Passa a Matter
# Pro →» per un piano che la pagina Account dice «non ancora attivabile» (e il checkout risponde
# «si attiva a breve»). Finché il piano non è attivabile: niente prezzo, niente pulsante di
# acquisto, niente elenco di vantaggi promessi; «Matter Pro: in arrivo», come Account e Landing.
# Quando il titolare apre gli abbonamenti si cambia QUI (e nelle pagine), con una PR dedicata.
PRO_ATTIVABILE = False

_PAYWALL_TESTI = {
    "it": {"tit_rete": "Da questa rete sono già state usate le domande gratuite di oggi.",
           "sot_rete": "Il piano gratuito ha un limite giornaliero anche per rete (stesso wifi). "
                       "Torna domani.",
           "tit": "Hai usato le 3 domande di oggi.",
           "sot": "Il piano gratuito dà 3 domande al giorno. Torna domani.",
           "pro": "Matter Pro: in arrivo. Non è ancora attivabile.",
           "nota": "L'Atlante, il Mirino e i Calcolatori restano sempre gratuiti."},
    "en": {"tit_rete": "Today's free questions have already been used from this network.",
           "sot_rete": "The free plan also has a daily limit per network (same wifi). "
                       "Come back tomorrow.",
           "tit": "You've used today's 3 questions.",
           "sot": "The free plan gives 3 questions a day. Come back tomorrow.",
           "pro": "Matter Pro: coming soon. It can't be activated yet.",
           "nota": "The Atlas, the Sight and the Calculators are always free."},
    "es": {"tit_rete": "Desde esta red ya se han usado las preguntas gratuitas de hoy.",
           "sot_rete": "El plan gratuito también tiene un límite diario por red (mismo wifi). "
                       "Vuelve mañana.",
           "tit": "Has usado las 3 preguntas de hoy.",
           "sot": "El plan gratuito da 3 preguntas al día. Vuelve mañana.",
           "pro": "Matter Pro: próximamente. Todavía no se puede activar.",
           "nota": "El Atlas, la Mira y las Calculadoras siempre son gratuitos."},
}


def _paywall_nella_lingua(blocco, lang):
    """Testi del paywall (gate qui sotto, in italiano) nella lingua della pagina: lo chiamano
    /chiedi e /chiedi/stream sul blocco restituito dal gate. La firma del gate non cambia."""
    if not isinstance(blocco, dict) or not isinstance(blocco.get("paywall"), dict):
        return blocco
    _t = _PAYWALL_TESTI.get(lang if lang in _PAYWALL_TESTI else "it")
    rete = blocco.get("motivo") == "rete"
    blocco["messaggio"] = _t["tit_rete"] if rete else _t["tit"]
    blocco["paywall"].update({"titolo": blocco["messaggio"],
                              "sottotitolo": _t["sot_rete"] if rete else _t["sot"],
                              "pro": _t["pro"], "nota": _t["nota"]})
    return blocco


def _gate_trial_chat(token_sess, device_id, ip):
    """Gate trial/paywall condiviso tra /chiedi e /chiedi/stream (prima lo stream non
    aveva gate: Sonnet gratis illimitato agli anonimi). Ritorna (blocco, status, trial_info):
    blocco = dict da restituire al client se bloccato, altrimenti None. Fail-CLOSED: se non
    si puo' verificare, blocca (503) invece di servire AI gratis. _TRIAL_LIMITE domande al
    giorno per device/utente; anonimi anche _TRIAL_LIMITE_IP per rete.
    ip: NON più usato per contare né salvare (resta nella firma per i chiamanti): il gate
    calcola da sé l'impronta dell'IP vero con utils.ip_client()."""
    if not DATABASE_URL:
        return None, 200, {}
    conn_t = None; cur_t = None
    try:
        conn_t = _get_conn()
        cur_t = conn_t.cursor()
        user_id_t = _utente_da_token(token_sess) if token_sess else None
        # prima istruzione della transazione (prima di CREATE/ALTER): account cancellato dopo
        # la verifica del token → come anonimo, nessuna riga col suo id (revisore 19/12 sera)
        if user_id_t:
            from auth import id_per_registro
            user_id_t = id_per_registro(cur_t, user_id_t)
        cur_t.execute("""CREATE TABLE IF NOT EXISTS trial_chat (
            id SERIAL PRIMARY KEY, ip TEXT, user_id INTEGER, ts TIMESTAMPTZ DEFAULT NOW())""")
        try:
            cur_t.execute("ALTER TABLE trial_chat ADD COLUMN IF NOT EXISTS device_id TEXT")
        except Exception:
            pass
        piano_t = "free"
        if user_id_t:
            cur_t.execute("SELECT piano FROM utenti WHERE id=%s", (user_id_t,))
            rp = cur_t.fetchone()
            piano_t = rp[0] if rp else "free"
        if piano_t == "pro":
            cur_t.close(); _release_conn(conn_t)
            return None, 200, {"piano": "pro"}
        # conteggio SOLO di oggi (giorno di calendario, ora di Roma): 3 domande/giorno, reset a mezzanotte
        _oggi = "ts >= date_trunc('day', now() AT TIME ZONE 'Europe/Rome') AT TIME ZONE 'Europe/Rome'"
        _ip_h = _impronta_ip_trial()

        def _conta(sql, *valori):
            cur_t.execute(f"SELECT COUNT(*) FROM trial_chat WHERE {sql} AND {_oggi}", valori)
            rt = cur_t.fetchone()
            return int(rt[0]) if rt and rt[0] else 0

        motivo = None
        if user_id_t:
            # PR chiedi-token: collegato e gratuito = le 3 domande sono UNA quota condivisa tra
            # l'account e il dispositivo da cui chiede. Si contano le righe di oggi dell'account
            # (da qualunque telefono) PIÙ quelle di questo dispositivo (anche anonime). Così
            # alternare anonimo/collegato (o più account gratuiti) sullo stesso telefono non
            # azzera il conto: 3 da anonimo e poi l'accesso → già esaurite.
            if device_id:
                n_chat = _conta("(user_id=%s OR device_id=%s)", user_id_t, device_id)
            else:
                n_chat = _conta("user_id=%s", user_id_t)
            if n_chat >= _TRIAL_LIMITE:
                motivo = "utente"
        elif device_id:
            n_chat = _conta("device_id=%s", device_id)
            if n_chat >= _TRIAL_LIMITE:
                motivo = "device"
            else:
                # anche per rete: cambiare X-Device-Id non basta più (solo righe anonime)
                n_rete = _conta("ip=%s AND user_id IS NULL", _ip_h)
                if n_rete >= _TRIAL_LIMITE_IP:
                    motivo = "rete"
        else:
            n_chat = _conta("ip=%s AND user_id IS NULL", _ip_h)
            if n_chat >= _TRIAL_LIMITE:
                motivo = "ip"
        if motivo:
            cur_t.close(); _release_conn(conn_t)
            try:
                import oss; oss.funnel_write("paywall_hit", user_id=user_id_t, email=None)
            except Exception:
                pass
            _t = _PAYWALL_TESTI["it"]          # le pagine li rimettono nella loro lingua
            if motivo == "rete":
                _tit, _sot = _t["tit_rete"], _t["sot_rete"]
            else:
                _tit, _sot = _t["tit"], _t["sot"]
            # PRO_ATTIVABILE è False: nessun prezzo, nessun «cta» di acquisto (vedi sopra)
            return ({"errore": "trial_esaurito", "n_chat": n_chat, "limite": _TRIAL_LIMITE, "periodo": "giorno",
                "motivo": motivo,
                "messaggio": _tit,
                "paywall": {
                    "titolo": _tit,
                    "sottotitolo": _sot,
                    "pro_attivabile": PRO_ATTIVABILE,
                    "pro": _t["pro"],
                    "nota": _t["nota"]},
                "trial_esaurito": True}, 402, {})
        if user_id_t:
            cur_t.execute("INSERT INTO trial_chat (user_id,ip,device_id) VALUES (%s,%s,%s) RETURNING id", (user_id_t, _ip_h, device_id or None))
        else:
            cur_t.execute("INSERT INTO trial_chat (ip,device_id) VALUES (%s,%s) RETURNING id", (_ip_h, device_id or None))
        _rid = cur_t.fetchone()
        _trial_row_id = _rid[0] if _rid else None
        conn_t.commit()
        n_usate = n_chat + 1
        # trial_row_id: la riga appena inserita. Serve a RIMBORSARE la quota se la risposta
        # viene dal WEB (non è una domanda del banco) — vedi _rimborsa_trial in genera_orch.
        trial_info = {"trial_attivo": True, "chat_usate": n_usate, "limite": 3, "periodo": "giorno",
                      "chat_rimaste": max(0, 3 - n_usate), "notifica": n_usate == 2, "ultimo": n_usate >= 3,
                      "trial_row_id": _trial_row_id, "piano": "free"}
        cur_t.close(); _release_conn(conn_t)
        return None, 200, trial_info
    except Exception as _te:
        print(f"[TRIAL-GATE] {_te}", flush=True)
        try:
            if cur_t: cur_t.close()
        except Exception: pass
        try:
            if conn_t: _release_conn(conn_t)
        except Exception: pass
        return ({"errore": "trial_non_verificabile",
                 "messaggio": "Servizio momentaneamente non disponibile, riprova tra poco."}, 503, {})


def _rimborsa_trial(row_id):
    """Rimborsa (cancella) la riga di quota inserita dal gate, quando la domanda NON era
    del banco ma ha avuto risposta dal WEB: le 3 gratis sono del banco, il web non le consuma.
    Dalla PR onesta-utente anche quando NON è arrivata nessuna risposta vera (servizio AI giù).
    Best-effort: un rimborso fallito non deve rompere lo stream. Ritorna True se la riga è stata
    cancellata (o non c'era niente da rimborsare), False se il rimborso non è riuscito."""
    if not row_id or not DATABASE_URL:
        return True
    _c = None
    try:
        _c = _get_conn(); _cu = _c.cursor()
        _cu.execute("DELETE FROM trial_chat WHERE id=%s", (row_id,))
        _c.commit(); _cu.close()
        return True
    except Exception as _re:
        print(f"[TRIAL-RIMBORSO] {_re}", flush=True)
        return False
    finally:
        try:
            if _c: _release_conn(_c)
        except Exception:
            pass


# PR onesta-utente (audit FE-04, 27/12): se il servizio AI non risponde, prima usciva una frase
# di cortesia troncata sui due punti («Intanto, ecco da dove partire:» e poi niente), nessun
# errore, e la domanda scalava comunque dalla quota gratuita. Ora: errore chiaro, nessun testo
# inventato, e la riga di quota di QUESTA richiesta si rimborsa.
_AI_NON_DISPONIBILE = {
    "it": "Il servizio di risposta non è disponibile in questo momento: non è arrivata nessuna "
          "risposta. Riprova tra poco.",
    "en": "The answering service is not available right now: no answer arrived. Try again shortly.",
    "es": "El servicio de respuesta no está disponible en este momento: no ha llegado ninguna "
          "respuesta. Inténtalo de nuevo en un rato.",
}
_QUOTA_NON_SCALATA = {
    "it": "La domanda non è stata conteggiata tra quelle gratuite di oggi.",
    "en": "The question was not counted against today's free questions.",
    "es": "La pregunta no se ha contado entre las gratuitas de hoy.",
}


def _errore_ai_non_disponibile(trial_info, lang):
    """Rimborsa la quota della richiesta e prepara il corpo dell'errore. La frase «non è stata
    conteggiata» si dice solo se c'era una riga di quota e il rimborso è riuscito."""
    lang = lang if lang in _AI_NON_DISPONIBILE else "it"
    row_id = (trial_info or {}).get("trial_row_id")
    rimborsata = _rimborsa_trial(row_id) if row_id else False
    msg = _AI_NON_DISPONIBILE[lang]
    if rimborsata:
        msg += " " + _QUOTA_NON_SCALATA[lang]
    return {"errore": "ai_non_disponibile", "codice": "ai_non_disponibile", "messaggio": msg,
            "quota_rimborsata": bool(rimborsata)}


# Collaudo C1 del 29/12, correzione 2: su una domanda innocua il modello ha restituito solo «<reasoning>»
# (stop_reason «refusal») e la chat lo mostrava come risposta. Ora una risposta senza contenuto (vuota,
# solo marcatori, rifiuto: ai_gateway.testo_senza_contenuto) non si mostra mai: si riprova UNA volta e,
# se resta senza contenuto, si dice cosa è successo, con un codice di riferimento (il dettaglio va solo
# nel log protetto, senza la domanda), e la quota di questa richiesta si rimborsa (come la #870).
_RISPOSTA_VUOTA = {
    "it": "Non è arrivata una risposta utilizzabile a questa domanda, nemmeno al secondo tentativo. "
          "Riprova o riformula la domanda.",
    "en": "No usable answer arrived for this question, not even on the second attempt. "
          "Try again or rephrase the question.",
    "es": "No ha llegado una respuesta utilizable a esta pregunta, ni siquiera en el segundo intento. "
          "Inténtalo de nuevo o reformula la pregunta.",
}
_CODICE_DI_RIFERIMENTO = {"it": "Codice di riferimento: ", "en": "Reference code: ",
                          "es": "Código de referencia: "}
# PR chat-mai-vuote (collaudo C1 bis, Sonnet D5): la continuazione dopo uno strumento è tornata senza testo
# due volte. Il risultato dello strumento (calcolatore, file, anteprima, food cost) resta sulla pagina, ma
# non è una risposta: lo si dice, con lo stesso codice di riferimento e lo stesso rimborso.
_RISPOSTA_VUOTA_DOPO_STRUMENTO = {
    "it": "Il risultato dello strumento è qui sopra, ma la spiegazione non è arrivata, nemmeno al secondo "
          "tentativo: non usarlo da solo come risposta. Riprova o riformula la domanda.",
    "en": "The tool result is above, but the explanation did not arrive, not even on the second attempt: "
          "do not rely on it alone as an answer. Try again or rephrase the question.",
    "es": "El resultado de la herramienta está arriba, pero la explicación no ha llegado, ni siquiera en el "
          "segundo intento: no lo uses solo como respuesta. Inténtalo de nuevo o reformula la pregunta.",
}


# Lettere o cifre vere (marcatori esclusi) che il testo dello streaming deve avere prima di cominciare a
# scorrere: sotto questa soglia una risposta «<reasoning>» o vuota non arriva mai alla pagina. Il valore è
# quello unico di ai_gateway (giro_mai_vuoto), qui solo come riferimento per i test.
_CARATTERI_PRIMA_DI_MOSTRARE = GW.CARATTERI_PRIMA_DI_MOSTRARE


def _rif_dell_episodio(stato, dettaglio, contesto):
    """PR chat-seguito-877 (P2-6 della verifica finale #877: due eventi Sentry per lo stesso episodio dello stream,
    l'avviso al titolare e poi l'eccezione vera). Codice di riferimento UNICO per episodio: se giro_mai_vuoto ha già
    registrato l'avviso (stato["rif_avviso"], l'unico evento Sentry), qui si scrive solo una riga di log con lo
    stesso codice (testo, mai un'eccezione: niente secondo evento, niente variabili locali dei frame); il nome
    dell'eccezione resta nella riga. Senza avviso (l'orchestratore che chiude il giro da sé) un solo evento."""
    from errori_interni import nuovo_rif, registra
    stato = stato or {}
    err = stato.get("errore")
    nome = f" eccezione={type(err).__name__}" if isinstance(err, BaseException) else ""
    rif = stato.get("rif_avviso")
    if rif:
        registra(dettaglio + nome, rif, contesto)
        return rif
    rif = nuovo_rif()
    registra(err if isinstance(err, BaseException) else dettaglio, rif, contesto + ": " + dettaglio)
    return rif


def _errore_risposta_vuota(trial_info, lang, dettaglio, dopo_strumento=False, rif=None):
    """Corpo dell'errore per una risposta rimasta senza contenuto dopo il secondo tentativo: messaggio
    onesto con codice di riferimento, quota della richiesta rimborsata. `dettaglio` (motivo tecnico,
    mai la domanda né dati dell'utente) va nel log con lo stesso codice. `dopo_strumento`: la risposta
    mancante è la continuazione dopo uno strumento, il cui risultato è già sulla pagina. `rif`: il codice
    dell'episodio già registrato (_rif_dell_episodio); None = codice nuovo con la sua riga di log."""
    from errori_interni import nuovo_rif, registra
    lang = lang if lang in _RISPOSTA_VUOTA else "it"
    row_id = (trial_info or {}).get("trial_row_id")
    rimborsata = _rimborsa_trial(row_id) if row_id else False
    if rif is None:
        rif = nuovo_rif()
        registra(dettaglio, rif, "chat: risposta senza contenuto dopo due tentativi")
    testo = (_RISPOSTA_VUOTA_DOPO_STRUMENTO if dopo_strumento else _RISPOSTA_VUOTA)[lang]
    msg = testo + " " + _CODICE_DI_RIFERIMENTO[lang] + rif
    if rimborsata:
        msg += " " + _QUOTA_NON_SCALATA[lang]
    return {"errore": "risposta_vuota", "codice": "risposta_vuota", "messaggio": msg, "rif": rif,
            "quota_rimborsata": bool(rimborsata)}


# Revisione interna #875 (P2): rifiuto arrivato DOPO che il testo aveva già cominciato a scorrere (oltre
# la soglia qui sotto). Il testo mostrato resta a metà: lo stream lo dice con un evento finale «avviso»
# (codice risposta_interrotta, codice di riferimento, quota rimborsata) invece di chiudersi muto.
_RISPOSTA_INTERROTTA = {
    "it": "Risposta interrotta: il testo qui sopra è incompleto, non usarlo. Riprova.",
    "en": "Answer interrupted: the text above is incomplete, do not rely on it. Try again.",
    "es": "Respuesta interrumpida: el texto de arriba está incompleto, no lo uses. Inténtalo de nuevo.",
}


def _avviso_risposta_interrotta(trial_info, lang, dettaglio):
    """Corpo dell'avviso finale per una risposta troncata da un rifiuto dopo i primi token."""
    from errori_interni import nuovo_rif, registra
    lang = lang if lang in _RISPOSTA_INTERROTTA else "it"
    row_id = (trial_info or {}).get("trial_row_id")
    rimborsata = _rimborsa_trial(row_id) if row_id else False
    rif = nuovo_rif()
    registra(dettaglio, rif, "chat: risposta interrotta da un rifiuto dopo i primi token")
    msg = _RISPOSTA_INTERROTTA[lang] + " " + _CODICE_DI_RIFERIMENTO[lang] + rif
    if rimborsata:
        msg += " " + _QUOTA_NON_SCALATA[lang]
    return {"codice": "risposta_interrotta", "messaggio": msg, "rif": rif, "quota_rimborsata": bool(rimborsata)}


# Revisione interna #877 (P2-2, PROPOSTA DELLO SVILUPPO in attesa del sì del titolare): dopo un file, un'anteprima
# della carta o un food cost GIÀ MOSTRATI, la spiegazione che non arriva (due giri senza testo, o un errore
# di rete) non trasforma il risultato in un errore: il risultato è la risposta e resta valido. Riga onesta
# sotto il risultato, nessun «Riprova» che rigenera (e farebbe pagare di nuovo il primo giro), nessun
# rimborso e nessun secondo addebito: la domanda conta una volta sola. Per «calcola» (calcolatore senza
# spiegazione, caso D5) resta l'errore onesto con rimborso. Chiave = widget che lo strumento ha mostrato.
_STRUMENTO_CON_RISULTATO = {"genera_file": "download", "componi_menu": "menu_anteprima", "costo_voce": "costo_voce"}
_SPIEGAZIONE_MANCANTE = {
    "download": {"it": "La spiegazione non è arrivata: il file qui sopra è valido.",
                 "en": "The explanation did not arrive: the file above is valid.",
                 "es": "La explicación no ha llegado: el archivo de arriba es válido."},
    "menu_anteprima": {"it": "La spiegazione non è arrivata: il menu qui sopra è valido.",
                       "en": "The explanation did not arrive: the menu above is valid.",
                       "es": "La explicación no ha llegado: la carta de arriba es válida."},
    "costo_voce": {"it": "La spiegazione non è arrivata: il calcolo dei costi qui sopra è valido.",
                   "en": "The explanation did not arrive: the cost calculation above is valid.",
                   "es": "La explicación no ha llegado: el cálculo de costes de arriba es válido."},
}


def _fine_giro_chat(stato, quale, strumento, widget_mostrato, testo_gia_mostrato, trial_info, lang, dettaglio):
    """Decisione UNICA sulla fine di un giro della chat in streaming (pagina /chiedi/stream e orchestratore,
    adattatori.flusso_scienza). `stato`: quello di ai_gateway.giro_mai_vuoto. `quale`: "primo" o
    "continuazione". `strumento`: nome dello strumento chiesto nel primo giro (o None). `widget_mostrato`: il
    widget di risultato già mandato alla pagina ("download", "menu_anteprima", "costo_voce" o None).
    `testo_gia_mostrato`: la pagina ha già del testo di questa risposta (prima dello strumento).
    Ritorna None se il giro è a posto, altrimenti (esito, evento SSE):
    - giro senza testo dopo un file, un'anteprima o un food cost mostrati → «nota_risultato» (risultato
      valido, nessun rimborso, nessun Riprova);
    - giro senza testo negli altri casi → errore onesto «risposta_vuota» (codice, quota rimborsata), come
      «avviso» se la pagina ha già del testo a metà (così non lo salva come risposta completa);
    - testo interrotto da un rifiuto → «avviso» «risposta_interrotta»."""
    if stato.get("vuoto"):
        w = _STRUMENTO_CON_RISULTATO.get(strumento) if quale == "continuazione" else None
        if w and w == widget_mostrato:
            rif = _rif_dell_episodio(stato, dettaglio, "chat: spiegazione mancante dopo un risultato valido")
            lingua = lang if lang in _RISPOSTA_VUOTA else "it"
            return "spiegazione_mancante", {"tipo": "nota_risultato", "codice": "spiegazione_mancante",
                                            "messaggio": _SPIEGAZIONE_MANCANTE[w][lingua], "rif": rif,
                                            "quota_rimborsata": False}
        if stato.get("tutti_errori") and quale == "primo":
            # decisione del titolare (29/12 14:40): nessun modello Anthropic raggiungibile (rete, timeout, 5xx
            # anche sull'altro modello) = «servizio non disponibile», col codice di riferimento e il rimborso
            lingua = lang if lang in _AI_NON_DISPONIBILE else "it"
            row_id = (trial_info or {}).get("trial_row_id")
            rimborsata = _rimborsa_trial(row_id) if row_id else False
            rif = _rif_dell_episodio(stato, dettaglio, "chat: nessun modello Anthropic raggiungibile")
            msg = _AI_NON_DISPONIBILE[lingua] + " " + _CODICE_DI_RIFERIMENTO[lingua] + rif
            if rimborsata:
                msg += " " + _QUOTA_NON_SCALATA[lingua]
            return "ai_non_disponibile", {"tipo": "avviso" if testo_gia_mostrato else "error",
                                          "codice": "ai_non_disponibile", "messaggio": msg, "rif": rif,
                                          "quota_rimborsata": bool(rimborsata)}
        d = _errore_risposta_vuota(trial_info, lang, dettaglio,
                                   dopo_strumento=bool(strumento) and quale == "continuazione",
                                   rif=_rif_dell_episodio(stato, dettaglio,
                                                          "chat: risposta senza contenuto dopo due tentativi"))
        return "risposta_vuota", {"tipo": "avviso" if testo_gia_mostrato else "error", "codice": d["codice"],
                                  "messaggio": d["messaggio"], "rif": d["rif"],
                                  "quota_rimborsata": d["quota_rimborsata"]}
    if stato.get("interrotto"):
        d = _avviso_risposta_interrotta(trial_info, lang, dettaglio)
        return "risposta_interrotta", {"tipo": "avviso", "codice": d["codice"], "messaggio": d["messaggio"],
                                       "rif": d["rif"], "quota_rimborsata": d["quota_rimborsata"]}
    return None


def con_battito(gen, battito, intervallo=None):
    """Revisione interna #879 (P2-5): inoltra gli elementi di `gen` (lo stream della chat) e, se per `intervallo`
    secondi (GW.KEEPALIVE_STREAM) non ne arriva nessuno, manda `battito()` (un evento «attesa»). Prima, mentre il
    modello pensava o una chiamata aspettava la rete, la connessione restava muta fino a 90 s e la pagina, dopo
    75 s di silenzio, ripiegava su /chiedi: seconda domanda, doppio costo e forse doppia quota.
    Il generatore gira in un thread con una copia del contesto della richiesta; un'eccezione del generatore
    risale qui com'era; se il client chiude, il generatore si chiude alla prima occasione (niente lavoro nuovo)."""
    import queue
    import threading
    from flask import copy_current_request_context, has_request_context
    intervallo = GW.KEEPALIVE_STREAM if intervallo is None else intervallo
    coda = queue.Queue()
    fermo = threading.Event()
    _FINE = object()

    def _pompa():
        try:
            for x in gen:
                coda.put((None, x))
                if fermo.is_set():
                    break
        except BaseException as e:      # noqa: BLE001 - l'eccezione risale nel thread della richiesta
            coda.put((e, None))
        finally:
            try:
                gen.close()
            except Exception:
                pass
            coda.put((None, _FINE))

    t = threading.Thread(target=copy_current_request_context(_pompa) if has_request_context() else _pompa,
                         daemon=True, name="stream-chat")
    t.start()
    try:
        while True:
            try:
                err, x = coda.get(timeout=intervallo)
            except queue.Empty:
                yield battito()
                continue
            if err is not None:
                raise err
            if x is _FINE:
                return
            yield x
    finally:
        fermo.set()


def messaggio_onesto_senza_risposta(esito, lang, dettaglio):
    """Revisione interna #877 (P2-7): errore onesto UNICO per i percorsi dell'AI fuori dalla chat (/nodo,
    /v1/chat-multimodale, analisi della foto) quando il modello non dà una risposta: «risposta_vuota» se il
    modello ha risposto senza contenuto (esito["senza_contenuto"]), altrimenti «ai_non_disponibile»; sempre
    col codice di riferimento (dettaglio solo nel log protetto). Questi percorsi non hanno una quota di prova
    da rimborsare. Ritorna {"codice", "messaggio", "rif"}.
    PR chat-seguito-877: se il gateway ha già registrato l'avviso al titolare (esito["rif_avviso"]), il codice
    mostrato all'utente è quello dell'avviso: un solo codice per episodio in log, Sentry e messaggio."""
    from errori_interni import nuovo_rif, registra
    lingua = lang if lang in _RISPOSTA_VUOTA else "it"
    vuota = isinstance(esito, dict) and bool(esito.get("senza_contenuto"))
    rif = (esito.get("rif_avviso") if isinstance(esito, dict) else None) or nuovo_rif()
    registra(dettaglio, rif, "AI senza risposta" + (" (senza contenuto)" if vuota else ""))
    testo = (_RISPOSTA_VUOTA if vuota else _AI_NON_DISPONIBILE)[lingua]
    return {"codice": "risposta_vuota" if vuota else "ai_non_disponibile",
            "messaggio": testo + " " + _CODICE_DI_RIFERIMENTO[lingua] + rif, "rif": rif}


# PR chat-seguito-877 (P2-8 della verifica finale #877): stato della pagina quando l'orchestratore riconosce una
# domanda «web» ma la ricerca web è spenta (adattatori.RICERCA_WEB_SPENTA): niente «Cerco sul web…».
_WEB_NON_ATTIVO = {
    "it": "La ricerca sul web non è attiva: rispondo dai riferimenti di Matter…",
    "en": "Web search is not active: answering from Matter's references…",
    "es": "La búsqueda web no está activa: respondo con las referencias de Matter…",
}

# Revisione interna #877 (P2-4): testo dello stato che la pagina vede prima del secondo tentativo.
_STATO_RIPROVA = {"it": "Ancora un momento…", "en": "One more moment…", "es": "Un momento más…"}


def _contesto_vuoto():
    """Contesto vuoto ma valido quando il grafo non trova fenomeni (cerca_contesto -> None).
    Uno solo per /chiedi e /chiedi/stream: costruisci_prompt lo regge (for su lista vuota)."""
    return {"fenomeni": [], "errori": [], "prodotti_fisici": []}


# Revisione interna #877 (P2-6): la cornice della ricetta aperta dice se la ricetta è salvata dall'utente
# (il client manda salvata_dall_utente=true per una ricetta del suo account, cioè con _ricetta_id), così la
# regola «nei riferimenti di Matter» non trasforma in «di Matter» una ricetta sua. Solo il vero esplicito
# vale «sua»; senza il campo la cornice dice di non chiamarla «la tua ricetta» (lettura prudente).
_PROPRIETA_RICETTA = {
    True: {"it": " È una ricetta salvata nel suo account: «la tua ricetta» è corretto.",
           "en": " It is a recipe saved in their account: «your recipe» is correct.",
           "es": " Es una receta guardada en su cuenta: «tu receta» es correcto."},
    False: {"it": " Non risulta salvata nel suo account: non chiamarla «la tua ricetta».",
            "en": " It is not saved in their account: do not call it «your recipe».",
            "es": " No consta guardada en su cuenta: no la llames «tu receta»."},
}


def _testo_contesto_scheda(contesto_scheda, lang="it"):
    """Testo che /chiedi mette davanti alla domanda quando arriva da una scheda aperta (fenomeno,
    ricetta, ingrediente, Planner). Se ce n'è più d'uno, le cornici si sommano in ordine (quinto giro).
    Funzione pura (revisione #786, secondo giro, 28/12): la usa anche l'impronta del collaudo esteso.
    Terzo giro (28/12): ogni CAMPO-VALORE che arriva dal client (stringa, numero, dizionario o lista
    annidata, per esempio i «numeri» che chiediSuRicetta di matter.js manda come dizionario) passa per la
    funzione unica ai.separa_sicurezza_valore: i valori di sicurezza escono nel blocco BLOCCANTE, il resto
    come testo, mai come rappresentazione Python. Stato neutro nella lingua della chat (ai.con_stato).
    Quarto giro (28/12, P1 della verifica giro 4): gli IDENTIFICATORI (nome della ricetta, dell'ingrediente,
    del fenomeno, degli ingredienti e dei piatti) non si separano MAI: restano interi al loro posto, e se
    contengono un valore di sicurezza ne va una copia nel blocco (ai.righe_identificatore). Prima «Salmone
    sous vide 50°C» diventava "", la condizione sul nome saltava e cadeva TUTTA la scheda, punto critico e
    blocco BLOCCANTE compresi. Ora nessuna condizione su un campo fa cadere gli altri: una scheda esce se
    ha QUALUNQUE contenuto (senza nome: «senza nome»), e le righe di sicurezza di TUTTE le schede presenti
    vanno nel blocco, anche quando la cornice è quella di un'altra scheda.
    Quinto giro (28/12, P1 della verifica giro 5): con più schede nello stesso contesto le cornici si
    SOMMANO in ordine, invece di sostituirsi («l'ultima vince»): una seconda scheda senza nome non può più
    cancellare la cornice della prima con i suoi valori. Il client manda una scheda alla volta, quindi
    l'uso normale non cambia.
    Ritorna "" se non c'è contesto."""
    if not (contesto_scheda and isinstance(contesto_scheda, dict)):
        return ""
    sic = []                    # righe del blocco di sicurezza di tutte le schede presenti
    cornici = []                # una cornice per scheda presente, in ordine

    def _val(origine, valore):
        """Campo-valore: separato (valori di sicurezza nel blocco), il resto come testo."""
        v, righe = _separa_sicurezza_valore(origine, valore)
        sic.extend(righe)
        return (v or "").strip()

    def _ident(origine, valore):
        """Identificatore: mai separato; copia nel blocco se contiene un valore di sicurezza."""
        t = _testo_semplice(valore).strip() if valore is not None else ""
        sic.extend(_righe_identificatore(origine, t))
        return t

    # FENOMENO
    fen = _ident("fenomeno della scheda", contesto_scheda.get("fenomeno"))
    tgt = _val(f"{fen or 'fenomeno della scheda'} (bersaglio)", contesto_scheda.get("target"))
    if fen or tgt or sic:
        _ctx_txt = (f"[L'utente sta studiando la scheda del fenomeno '{fen}'" if fen
                    else "[L'utente sta studiando la scheda di un fenomeno senza nome")
        if tgt:
            _ctx_txt += f" ({_con_stato(STATO_SCHEDA_FENOMENO, lang)}: {tgt})"
        _ctx_txt += ". Rispondi restando su questo fenomeno, applicandolo al suo caso specifico.] "
        cornici.append(_ctx_txt)
    # CONTESTO RICETTA: se l'utente ha aperto/creato una ricetta e clicca "chiedi",
    # la chat deve GIÀ sapere di quella ricetta (non partire vuota).
    ric = contesto_scheda.get("ricetta")
    if ric and isinstance(ric, dict):
        _n0 = len(sic)
        _nome_r = _ident("ricetta aperta", ric.get("nome"))
        _orig = _nome_r or "ricetta aperta"
        _ings = ric.get("ingredienti") or []
        _nomi = []
        if isinstance(_ings, list):
            for _i in _ings[:12]:
                _n = _i.get("nome") if isinstance(_i, dict) else _i
                _n = _ident(f"{_orig} (ingrediente)", _n)
                if _n: _nomi.append(_n)
        _ing_txt = (" Ingredienti: " + ", ".join(_nomi) + ".") if _nomi else ""
        _pc = _val(f"{_orig} (punto critico)", ric.get("punto_critico"))
        _num = _val(f"{_orig} (numero bersaglio)", ric.get("numeri") or ric.get("target") or "")
        if _nome_r or _ing_txt or _pc or _num or len(sic) > _n0:
            _chi = f"la ricetta '{_nome_r}'" if _nome_r else "una ricetta senza nome"
            cornici.append(f"[L'utente ha appena aperto {_chi} ({_con_stato(STATO_RICETTA, lang)}).{_ing_txt}"
                       + (f" Punto critico: {_pc}." if _pc else "")
                       + (f" Numero bersaglio: {_num}." if _num else "")
                       + _PROPRIETA_RICETTA[ric.get("salvata_dall_utente") is True].get(
                           lang, _PROPRIETA_RICETTA[ric.get("salvata_dall_utente") is True]["it"])
                       + " Rispondi restando su QUESTA ricetta, senza chiedere di ripeterla: la conosci già.] ")
    # CONTESTO INGREDIENTE (dal Laboratorio/Grafo): se l'utente esplora un ingrediente e clicca
    # "chiedi su questo", la chat sa gia' proprieta', uso, fenomeni, con cosa dialoga.
    ing_ctx = contesto_scheda.get("ingrediente")
    if ing_ctx and isinstance(ing_ctx, dict):
        _n0 = len(sic)
        _nome_i = _ident("ingrediente aperto", ing_ctx.get("nome"))
        _orig = _nome_i or "ingrediente aperto"
        _car = _val(f"{_orig} (caratteristica)", ing_ctx.get("caratteristica"))
        _uso = _val(f"{_orig} (uso tipico)", ing_ctx.get("uso_tipico"))
        _dial = ing_ctx.get("dialoga_con") or []
        _fen_i = ing_ctx.get("fenomeni") or []
        _dial = _val(f"{_orig} (dialoga con)", _dial[:6] if isinstance(_dial, list) else _dial)
        _fen_i = _val(f"{_orig} (fenomeni)", _fen_i[:4] if isinstance(_fen_i, list) else _fen_i)
        if _nome_i or _car or _uso or _dial or _fen_i or len(sic) > _n0:
            _chi = f"l'ingrediente '{_nome_i}'" if _nome_i else "un ingrediente senza nome"
            cornici.append(f"[L'utente sta esplorando {_chi} nel Laboratorio "
                       f"({_con_stato(STATO_SCHEDA_INGREDIENTE, lang)})."
                       + (f" {_car}." if _car else "")
                       + (f" Uso tipico: {_uso}." if _uso else "")
                       + ((" Dialoga con: " + _dial + ".") if _dial else "")
                       + ((" Fenomeni collegati: " + _fen_i + ".") if _fen_i else "")
                       + " Rispondi su QUESTO ingrediente, applicando la scienza al caso.] ")
    # CONTESTO PLANNER: elenco dei piatti, se un client lo manda. Nessun food cost dal client (vedi
    # STATO_SCHEDA_* in testa al file): il ramo «food_cost_giorno» è stato tolto il 28/12.
    plan_ctx = contesto_scheda.get("planner")
    if plan_ctx and isinstance(plan_ctx, dict):
        _ric_p = plan_ctx.get("ricette") or []
        if _ric_p and not isinstance(_ric_p, list):
            _ric_p = [_ric_p]
        if _ric_p:
            _n_piatti = len(_ric_p)
            _piatti = []
            for _p in _ric_p[:15]:
                # un piatto come stringa è il suo nome (identificatore); come dizionario, il nome resta e
                # gli altri campi sono valori
                _t = (_ident("menu del Planner (piatto)", _p) if not isinstance(_p, (dict, list, tuple))
                      else _val("menu del Planner", _p))
                if _t: _piatti.append(_t)
            _elenco = ", ".join(_piatti)
            if _n_piatti > 15: _elenco += f" (e altri {_n_piatti-15})"
            cornici.append(f"[L'utente ha pianificato un menu di {_n_piatti} piatti nel Planner: {_elenco}."
                       + " Rispondi su QUESTO menu concreto (food cost, varieta', bilanciamento,"
                       + " preparazioni condivise), senza chiedere di elencare di nuovo i piatti: li conosci.] ")
    cornice = "".join(cornici)
    if not cornice:
        return ""               # ogni ramo che aggiunge righe di sicurezza scrive anche la sua cornice
    return cornice + (_blocco_sicurezza(sic).lstrip("\n") + "\n" if sic else "")


@bp.route("/chiedi", methods=["POST"])
def chiedi():
    # IN4: rate limiting per IP. IP solo dal proxy fidato (utils.ip_client), mai il primo
    # elemento di X-Forwarded-For che scrive il client (revisore 19/12)
    ip = ip_client()
    # device-id stabile dal frontend (localStorage UUID): più affidabile dell'IP per il trial.
    # Due baristi sullo stesso wifi hanno IP uguale ma device-id diversi → non si bruciano le chat a vicenda.
    device_id = device_id_valido(request.headers.get("X-Device-Id"), max_len=80)
    if not _check_rate_limit(ip):
        return jsonify({"errore":"Troppe richieste. Aspetta un minuto e riprova."}), 429
    # rate limit AI severo: /chiedi chiama l'AI, protegge il credito da loop
    if not _check_rate_limit_ai(_chiave_rate()):
        return jsonify({"errore":"rate_limit","messaggio":"Troppe domande in poco tempo. Attendi un minuto."}), 429
    domanda = (request.json or {}).get("domanda","").strip()
    lang = (request.json or {}).get("lang", "it")
    history = (request.json or {}).get("history", [])
    contesto_scheda = (request.json or {}).get("contesto") or None
    token_sess = (request.json or {}).get("token","") or request.headers.get("X-Token","")
    if not domanda:
        return jsonify({"errore":"domanda vuota"}), 400

    # NB: il riconoscimento "crea ricetta" NON si fa qui dentro /chiedi:
    # genera_ricetta fa una chiamata AI lenta (8-12s) che sommata al resto di /chiedi
    # rischia il timeout del worker (500/502). Il frontend riconosce l'intento "ricetta"
    # e chiama direttamente POST /v1/genera-ricetta, che è fatto apposta ed è più veloce.

    # ── DOMANDE SULL'APP: risposta fissa operativa prima del grafo ──────
    _dl = domanda.lower()

    # ── INTENTO "CREA RICETTA": la chat NON crea ricette (regola: la chat risponde, il Lab crea).
    # Se l'utente chiede un piatto ("fammi una ricetta con X", "voglio un piatto con Y"),
    # non rispondo con la scienza: restituisco un SEGNALE che il frontend usa per mostrare
    # il pulsante [GENERA RICETTA] che porta al Lab. NON chiamo l'AI qui (veloce, no timeout).
    import re as _re_ric
    _vuole_creare = _re_ric.search(
        r"\b(fa(?:mmi|cciamo|i)?|cre(?:a|ami|iamo)|prepar(?:a|ami|iamo)|gener(?:a|ami)|"
        r"invent(?:a|ami)|propon(?:i|imi)|dammi|voglio|vorrei|mi\s+serve)\b"
        r".{0,30}\b(ricett\w*|piatt\w*|dolce|dessert|cocktail|drink|impast\w*|pane|pizza|menu)\b", _dl)
    # escludo le domande-guida ("come creo una ricetta") che vanno alla guida, non alla creazione
    _e_guida = any(k in _dl for k in ["come ", "dove ", "come si"])
    if _vuole_creare and not _e_guida:
        # pulisco la richiesta per passarla al generatore (tolgo il verbo di comando)
        _richiesta_pulita = _re_ric.sub(
            r"^\s*(fa(?:mmi|cciamo|i)?|cre(?:a|ami|iamo)|prepar(?:a|ami|iamo)|gener(?:a|ami)|"
            r"invent(?:a|ami)|propon(?:i|imi)|dammi|voglio|vorrei|mi\s+serve)\s+"
            r"(una\s+|un\s+|il\s+|lo\s+)?(ricett\w*\s+(con|di|a\s+base\s+di)\s+)?",
            "", _dl).strip()
        return jsonify({
            "risposta": "Posso crearti una scheda ricetta completa — con numeri, produzione e food cost.",
            "_azione": "crea_ricetta",
            "_richiesta": _richiesta_pulita or domanda,
            "trovato": ["Crea ricetta"],
            "connessi": [], "trial": {}
        })

    # ── DOMANDE "COME SI FA X NELL'APP": guida operativa (helper condiviso con /chiedi/stream) ──
    # Se l'utente chiede come usare una funzione dell'app, do istruzioni operative, NON la
    # scienza. La rilevazione è in _guida_risposta (stesso codice usato dallo streaming, così
    # i due percorsi non divergono). Trigger solo parole-app: la scienza cade sul grafo.
    _guida_txt, _guida_tit = _guida_risposta(domanda, lang)
    if _guida_txt:
        return jsonify({"risposta": _guida_txt, "trovato": [_guida_tit],
                        "connessi": [], "trial": {}, "_tipo": "guida"})

    # router meta: scatta SOLO per domande generiche sull'app, NON se citano un argomento specifico.
    # "come funziona?" → meta. "come funziona il fat washing?" → scienza (ha un target dopo).
    _kw_meta_pure = ["cosa sai fare","cosa puoi fare","cosa fai","cosa sai","chi sei","cosa sei",
                     "a cosa servi","a cosa serve","come ti uso","da dove inizio","da dove comincio",
                     "help","aiutami a capire","spiegami l'app","cosa offri","che strumenti hai",
                     "che funzioni","cosa contiene l'app","cosa fa l'app","cosa fa questa app",
                     "cosa posso fare qui","come si usa l'app","come funziona l'app"]
    _dl_strip = _dl.strip().rstrip("?!.").strip()
    # match esatto o quasi-esatto (la domanda È una di queste, non le contiene solo)
    _e_meta = _dl_strip in _kw_meta_pure or any(
        _dl_strip == k or _dl_strip.startswith(k) and len(_dl_strip) < len(k) + 8
        for k in _kw_meta_pure)
    if _e_meta:
        _st = _stats_grafo()
        _nf, _nt, _nr = _st["fenomeni"], _st["tecniche"], _st["ricette"]
        _risp = {
            "it": ("PROBLEMA: Vuoi sapere cosa puoi fare qui.\n"
                   "PERCHÉ: Matter Lab è uno strumento scientifico per chi lavora nel food & beverage — non un ricettario, ma il perché fisico e chimico dietro ogni gesto del mestiere.\n"
                   f"NUMERO: {_nf} fenomeni · {_nt} tecniche · {_nr} ricette, tutti con numeri da controllare al banco.\n"
                   "MISURA: Fammi una domanda tecnica reale — 'perché il mio sour cambia ogni volta', 'il lievito madre non sale', 'la maionese impazzisce' — e ti do la spiegazione con i numeri.\n"
                   "AZIONE: Puoi anche fotografare ingredienti o bottiglie per scoprire abbinamenti e fenomeni, o esplorare la Mappa per disciplina."),
            "en": ("PROBLEM: You want to know what you can do here.\n"
                   "WHY: Matter Lab is a scientific tool for food & beverage professionals — not a recipe book, but the physics and chemistry behind every move of the craft.\n"
                   f"NUMBER: {_nf} phenomena · {_nt} techniques · {_nr} recipes, all with numbers to control at the bench.\n"
                   "MEASURE: Ask me a real technical question — 'why does my sour change every time', 'my sourdough won't rise' — and I'll explain with the numbers.\n"
                   "ACTION: You can also photograph ingredients or bottles to discover pairings and phenomena, or explore the Map by discipline."),
            "es": ("PROBLEMA: Quieres saber qué puedes hacer aquí.\n"
                   "POR QUÉ: Matter Lab es una herramienta científica para profesionales del food & beverage — no un recetario, sino la física y química detrás de cada gesto del oficio.\n"
                   f"NÚMERO: {_nf} fenómenos · {_nt} técnicas · {_nr} recetas, todos con números para controlar en la barra.\n"
                   "MEDIDA: Hazme una pregunta técnica real — 'por qué mi sour cambia cada vez', 'mi masa madre no sube' — y te lo explico con los números.\n"
                   "ACCIÓN: También puedes fotografiar ingredientes o botellas para descubrir maridajes y fenómenos, o explorar el Mapa por disciplina."),
        }.get(lang, None)
        if _risp is None:
            _risp = {"it":"","en":"","es":""}.get("it")
        if not _risp:
            _risp = ("PROBLEMA: Vuoi sapere cosa puoi fare qui.\n"
                     "PERCHÉ: Matter Lab spiega la scienza del mestiere F&B.\n"
                     "AZIONE: Fammi una domanda tecnica reale del tuo lavoro.")
        return jsonify({
            "risposta": _risp,
            "trovato": ["Matter Lab"],
            "connessi": [],
            "trial": {}
        })
    # ── FINE DOMANDE APP ────────────────────────────────────────────────


    # ── TRIAL / PAYWALL ─────────────────────────────────────────────────
    # Gate UNICO (3 chat/giorno), la stessa funzione usata da /chiedi/stream.
    # Prima qui c'era una COPIA inline della logica (5 totali) che divergeva:
    # ora una sola fonte di verità, così le due route non si contraddicono.
    _blocco_g, _status_g, trial_info = _gate_trial_chat(token_sess, device_id, ip)
    if _blocco_g is not None:
        return jsonify(_paywall_nella_lingua(_blocco_g, lang)), _status_g
    # ── FINE TRIAL ──────────────────────────────────────────────────────


    db = carica_grafo()
    # AGGANCIO DIRETTO: se la domanda cita chiaramente il nome di un fenomeno (anche avanzato),
    # lo aggancio subito. Risolve i fenomeni avanzati che il ranking scartava (es. fat washing).
    _match_diretto = None
    try:
        _dl2 = " " + domanda.lower() + " "
        # cerco fenomeni il cui nome (o parte significativa) compare nella domanda
        _cand = db.execute(
            "SELECT id, name FROM nodes WHERE type='Fenomeno'").fetchall()
        _best = None; _best_len = 0
        for _c in _cand:
            _nm = (_c["name"] or "").lower()
            # provo il nome intero e le parole chiave significative del nome
            _chiavi = [_nm]
            # parole del nome lunghe >4 (es. "washing", "nixtamalizzazione")
            import re as _re2
            for _w in _re2.findall(r"[a-zàèéìòù]{5,}", _nm):
                _chiavi.append(_w)
            for _k in _chiavi:
                if _k and (" "+_k+" " in _dl2 or _dl2.strip().endswith(" "+_k) or _k in _dl2) and len(_k) > _best_len:
                    # match: preferisco il più lungo (più specifico)
                    if len(_k) >= 5:
                        _best = _c; _best_len = len(_k)
        if _best:
            _match_diretto = _best["id"]
    except Exception:
        _match_diretto = None
    # RETRIEVAL RANKED (candidate generation + scoring + dominio): sceglie i fenomeni migliori.
    # Poi cerca_contesto costruisce il contesto ricco (collegamenti, errori, target) sui fenomeni scelti.
    contesto = None
    try:
        from retrieval import retrieval_ranked
        # CONTESTO CONVERSAZIONE: se questa è una domanda di follow-up (breve, o con pronomi/
        # riferimenti tipo "e come", "e quindi", "la recupero"), il retrieval da sola sbaglierebbe
        # (cerca da zero e trova un fenomeno a caso). Recupero il soggetto dalla domanda precedente.
        _domanda_retrieval = domanda
        _dl_r = domanda.lower()
        _e_followup = (len(domanda) < 40 or _dl_r.startswith(("e ", "e come", "e quindi", "e se", "quindi", "come mai", "perché no", "e allora"))
                       or any(p in _dl_r for p in [" lo ", " la ", " li ", " le ", " ne ", "questo", "quello", "recuper"]))
        if _e_followup and history:
            # prendo l'ultima domanda utente dalla history e la antepongo per dare soggetto al retrieval
            _ultima_user = ""
            for _h in reversed(history):
                if _h.get("role") == "user" and _h.get("content"):
                    _ultima_user = _h["content"]; break
            if _ultima_user:
                _domanda_retrieval = _ultima_user + " " + domanda
        termini_mistral = estrai_entita(_domanda_retrieval)
        ranked = retrieval_ranked(db, _domanda_retrieval, termini_extra=termini_mistral, topk=5)
        fen_ids = [f["id"] for f in ranked.get("fenomeni", [])]
        if _match_diretto:
            fen_ids = [_match_diretto] + [x for x in fen_ids if x != _match_diretto]
        if fen_ids:
            # costruisco il contesto ricco cercando per il PRIMO fenomeno (nome), poi il contesto
            # include i suoi collegamenti; per robustezza uso cerca_contesto sul nome del top.
            for fid in fen_ids:
                nome = db.execute("SELECT name FROM nodes WHERE id=?", (fid,)).fetchone()
                if nome:
                    contesto = cerca_contesto(db, nome["name"], domanda)
                    if contesto and contesto.get("fenomeni"): break
    except Exception as _re:
        print(f"[RANKED] errore, fallback vecchia logica: {_re}", flush=True)
        contesto = None

    # FALLBACK alla vecchia logica se il ranker non ha prodotto contesto
    if not contesto or not contesto.get("fenomeni"):
        termini = estrai_entita(domanda) + sorted(
            [p.strip(".,?!").lower() for p in domanda.split() if len(p) > 4],
            key=len, reverse=True)
        for t in termini:
            contesto = cerca_contesto(db, t, domanda)
            if contesto and contesto.get("fenomeni"): break

    # LIVELLO 2 — niente match esatto: provo per somiglianza sull'intera domanda
    if not contesto or not contesto.get("fenomeni"):
        contesto = cerca_fuzzy(db, domanda)

    # LIVELLO 3 — nessun aggancio nel grafo: invece di lasciare l'utente a un
    # vicolo cieco, faccio rispondere l'AI con la sua conoscenza scientifica
    # (taglio Matter), e allego i fenomeni suggeriti come spunto di approfondimento.
    fallback_suggeriti = None
    if not contesto or not contesto.get("fenomeni"):
        suggeriti = fenomeni_suggeriti(db)
        log_evento("fallback", domanda, esito="nessun_nodo_ai_generale")
        # contesto vuoto ma valido: costruisci_prompt lo regge (for su lista vuota)
        contesto = _contesto_vuoto()
        fallback_suggeriti = [{"id": f["id"], "nome": f["nome"], "dominio": f["dominio"],
                               "target": f["target"]} for f in suggeriti]

    # se la domanda arriva da una scheda (fenomeno, ricetta, ingrediente, Planner), inietto il contesto
    # così la chat risponde già informata (testo in _testo_contesto_scheda)
    domanda_arricchita = _testo_contesto_scheda(contesto_scheda, lang) + domanda

    prompt = costruisci_prompt(domanda_arricchita, contesto, lang=lang)
    # GROUNDING BAR/BAKERY nella CHAT: se la domanda riguarda un cocktail/pane/piatto coperto,
    # inietto i parametri VERI (IBA, Hamelman, Dave Arnold) così la chat diagnostica NON sbaglia
    # (es. Negroni sbagliato = spumante, segale = 75-90%). Il fossato n.1 deve avere i dati giusti.
    try:
        from grounding_bar_bakery import grounding_per_richiesta
        _gnd = grounding_per_richiesta(domanda, "")
        if _gnd:
            prompt = prompt + blocco_grounding(_gnd)
    except Exception:
        pass
    # SPRINT 1 — retrieval allargato: aggiungo al prompt le ricette e gli abbinamenti pertinenti,
    # così la chat non sa solo di fenomeni ma sa rispondere anche su piatti e abbinamenti (specialista).
    try:
        _extra = _contesto_ricette_abbinamenti(db, domanda, lang)
        if _extra:
            prompt = prompt + _extra
    except Exception:
        pass
    # SPRINT 1 — memoria utente: aggiungo le misure recenti del suo Quaderno al contesto
    try:
        _mem = _contesto_memoria_utente(device_id)
        if _mem:
            prompt = prompt + _mem
    except Exception:
        pass
    # SPRINT 1 — knowledge module: aggiungo le linee guida approfondite del dominio pertinente
    try:
        _km = _contesto_knowledge_module(domanda, contesto, lang)
        if _km:
            prompt = prompt + _km
    except Exception:
        pass
    # MANIFEST: se l'utente chiede le funzioni/strumenti dell'app, la chat sa cosa offre
    try:
        _man = _contesto_manifest(domanda)
        if _man:
            prompt = prompt + _man
    except Exception:
        pass
    # history strutturata: passa i turni precedenti come messages[], non come testo
    history_msgs = []
    if history:
        for h in history[-3:]:
            if h.get('q') and h.get('r'):
                history_msgs.append({"role": "user", "content": h['q']})
                history_msgs.append({"role": "assistant", "content": h['r']})
    # Modello del PIANO (PR chiedi-token), come /chiedi/stream: Pro → Sonnet, tutti gli altri
    # (gratuito, anonimo, piano non verificabile) → Haiku. Prima questo percorso (il ripiego
    # della pagina Chiedi quando lo streaming non parte) usava Sonnet per chiunque.
    import ai_gateway as _GWc
    _mod_chiedi = _GWc._MODEL_SONNET if (trial_info or {}).get("piano") == "pro" else _GWc._MODEL_HAIKU
    _esito_m = {}
    risposta = chiedi_mistral(prompt, history=history_msgs, modello=_mod_chiedi, esito=_esito_m,
                              lingua=lang)
    # Decisione del titolare (29/12 14:40): il gateway (route_chat) fa già l'ordine unico della chat — modello
    # del piano, poi l'altro modello Anthropic collaudato, e dopo uno strumento la catena della continuazione —
    # e non chiama MAI GPT. Qui nessun'altra chiamata: risposta senza contenuto (rifiuto, vuota, solo marcatori)
    # → errore onesto «risposta_vuota» con codice e quota rimborsata; nessun modello raggiungibile → errore
    # «ai_non_disponibile» (sotto), anch'esso con rimborso. L'avviso al titolare l'ha già registrato il gateway.
    _senza = bool(risposta) and _GWc.testo_senza_contenuto(risposta) or (
        not risposta and _esito_m.get("senza_contenuto"))
    if _senza:
        log_evento("risposta", domanda, fenomeni=[f["name"] for f in contesto["fenomeni"]],
                   esito="risposta_vuota")
        _cont = bool(_esito_m.get("continuazione"))
        return jsonify(_errore_risposta_vuota(
            trial_info, lang, (f"/chiedi: continuazione dopo lo strumento senza contenuto, modello={_mod_chiedi}, "
                               f"stop_reason=" + "/".join(str(x) for x in _esito_m.get("stop_continuazione") or []))
            if _cont else f"/chiedi: risposta senza contenuto dal modello del piano e dall'altro modello, "
                          f"modelli={'/'.join(_esito_m.get('modelli_effettivi') or [])}")), 503
    # log_evento ritorna l'id della riga inserita (RETURNING id) — fix log_id bug
    log_id = log_evento("risposta", domanda,
               fenomeni=[f["name"] for f in contesto["fenomeni"]],
               esito="ok" if risposta else "errore_modello")
    # PR onesta-utente: nessuna risposta dal modello = errore chiaro (503), quota rimborsata.
    # Mai una frase di ripiego al posto della risposta (la «frase-guida» qui sotto resta solo
    # per una risposta vera ma troppo corta).
    if not risposta or (isinstance(risposta, str) and not risposta.strip()):
        return jsonify(_errore_ai_non_disponibile(trial_info, lang)), 503
    # nodi navigabili: i prodotti/discipline collegati ai fenomeni trovati (per l'esploratore)
    connessi = []
    visti = set()
    for f in contesto["fenomeni"]:
        for c in f["collegamenti"]:
            if c["relazione"] == "si_manifesta_in" and c["id"] not in visti:
                visti.add(c["id"])
                connessi.append({"id": c["id"], "nome": c["verso"],
                                 "dominio": c["dominio"],
                                 "target": c["data"].get("target","")})

    # sanitizza la risposta: rimuove caratteri di controllo che rompono il JSON
    # \x00-\x1f = tutti i control chars eccetto \x09 (tab) \x0a (newline) \x0d (CR)
    # ma dentro un campo JSON anche newline e CR devono essere escaped — jsonify lo fa
    # il problema reale è i caratteri \x00-\x08 \x0b \x0c \x0e-\x1f che non sono mai validi
    import re as _re
    if risposta:
        # collaudo C1: i marcatori del modello («<reasoning>»…) non arrivano mai alla pagina
        risposta = _GWc.togli_marcatori(risposta)
        risposta = _re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', '', risposta)
        # normalizza newline multipli in uno solo
        risposta = _re.sub(r'\n{3,}', '\n\n', risposta).strip()
    # Aggrega numeri bersaglio dai fenomeni trovati
    numeri_bersaglio = []
    for f in contesto["fenomeni"]:
        t = f.get("data", {}).get("target", "") or f.get("target", "")
        if t and t not in numeri_bersaglio:
            numeri_bersaglio.append(t)
    numero_bersaglio_agg = " · ".join(numeri_bersaglio[:2]) if numeri_bersaglio else ""
    # PULIZIA: il numero bersaglio deve essere un NUMERO/intervallo, non una frase.
    # Se contiene simboli discorsivi (→, virgole multiple) o è troppo lungo, lo svuoto.
    def _valida_numero(s):
        if not s: return ""
        s = str(s).strip()
        # deve contenere almeno una cifra
        if not _re.search(r"\d", s): return ""
        # non deve essere una frase: niente frecce, punti elenco, o troppo lunga
        if "→" in s or "·" in s or len(s) > 40: return ""
        # troppe virgole = elenco/frase
        if s.count(",") > 1: return ""
        return s
    numero_bersaglio_agg = _valida_numero(numero_bersaglio_agg)

    # R3: se i fenomeni del grafo non danno un numero, provo a estrarlo dalla riga
    # "NUMERO: ..." della risposta AI (es. "NUMERO: 65-70°C" -> "65-70°C"). Così la chat
    # popola comunque il numero-bersaglio quando la risposta lo contiene.
    if not numero_bersaglio_agg and risposta:
        m = _re.search(r'NUMERO:\s*([^\n]+)', risposta)
        if m:
            cand = m.group(1).strip()
            # prendo solo la parte numerica+unità (fino alla prima virgola o punto finale)
            cand = _re.split(r'[,.]\s', cand)[0].strip().rstrip('.')
            numero_bersaglio_agg = _valida_numero(cand)
    # come spunto, MA la risposta AI c'è comunque (non è più un vicolo cieco)
    if fallback_suggeriti:
        connessi = fallback_suggeriti + connessi
    connessi = _marca_navigabili(connessi)

    # FRASE-GUIDA (revisori): se la domanda era ambigua e non c'è una risposta vera ma solo
    # suggerimenti connessi, aggiungo una frase che guida l'utente invece di dare card "a caso".
    # PR onesta-utente: solo se la pagina può mostrare davvero dei collegamenti (navigabili):
    # altrimenti la frase finiva sui due punti e poi niente. Così resta la risposta vera.
    if len(risposta.strip()) < 20 and any(isinstance(c, dict) and c.get("navigabile") for c in connessi):
        # Primo contatto accogliente: non un muro ("la domanda è generica"), ma accolgo,
        # dichiaro cosa mi serve per essere preciso, e propongo da dove partire (i suggerimenti
        # qui sotto). Il rigore resta: per dare numeri servono una tecnica/un punto esatti.
        risposta = {
            "it": ("Posso aiutarti. Per darti numeri precisi e non a caso, dimmi la tecnica o il "
                   "punto esatto su cui stai lavorando adesso al banco. Intanto, ecco da dove partire:"),
            "en": ("I can help. To give you precise numbers instead of guesses, tell me the exact "
                   "technique or step you're working on at the bench right now. Meanwhile, here's where to start:"),
            "es": ("Puedo ayudarte. Para darte números precisos y no al azar, dime la técnica o el punto "
                   "exacto en el que estás trabajando ahora en la mesa. Mientras tanto, aquí puedes empezar:"),
        }.get(lang, None) or (
            "Posso aiutarti. Per darti numeri precisi e non a caso, dimmi la tecnica o il "
            "punto esatto su cui stai lavorando adesso al banco. Intanto, ecco da dove partire:")

    return jsonify({
        "trovato": [f["name"] for f in contesto["fenomeni"]],
        # Il prompt interno (regole, contesto del grafo, memoria) NON va mai nella risposta
        # pubblica: nessuna pagina lo legge (A-3, collaudo 22/12).
        "risposta": risposta,
        "connessi": connessi,
        "log_id": log_id,
        "trial": trial_info,
        "numero_bersaglio": numero_bersaglio_agg,
        # revisione #877 (titolare 29/12): se la risposta (primo giro o spiegazione dopo lo strumento) è arrivata
        # dall'altro modello Anthropic collaudato, il passaggio si dichiara nei metadati della risposta
        **({"modelli_effettivi": _esito_m["modelli_effettivi"]}
           if len(set(_esito_m.get("modelli_effettivi") or [])) > 1 else {}),
    })

@bp.route("/admin/collaudo-chat")
def admin_collaudo_chat():
    """Pagina del collaudo scientifico (Briefing 3). La pagina in sé non contiene dati: senza la
    chiave admin, inserita dal founder nel proprio browser, /chiedi/stream rifiuta (403)."""
    from flask import render_template
    r = Response(render_template("admin-collaudo-chat.html"))
    r.headers["X-Robots-Tag"] = "noindex, nofollow"
    r.headers["Cache-Control"] = "no-store"
    return r


@bp.route("/chiedi/stream", methods=["POST"])
def chiedi_stream():
    """P8 - STREAMING vero della chat (SSE token-by-token + card + tool-calling).
    Contratto eventi (data: {json}):
      {tipo:'status', testo}      -> "Sto cercando..."
      {tipo:'token', delta}       -> token di testo (scorre)
      {tipo:'widget', widget:'fenomeno'|'calcolatore', id/dati}  -> card (ID dal SERVER)
      {tipo:'done'} / {tipo:'error', messaggio}  -> fine / fallback su /chiedi
    Le card le decide il SERVER (ID reali dal retrieval), MAI il modello -> zero allucinazioni."""
    # ── COLLAUDO SCIENTIFICO (Briefing 3, revisore 12/12). Modalità SOLO ADMIN, controllata per
    # PRIMA (prima della guida e del rate limit): ?collaudo=haiku|sonnet + header X-Admin-Secret.
    # La chiave è accettata SOLO dall'header (mai da ?s=: non deve finire in URL/log). Effetti:
    # modello del piano scelto, niente gate (nessuna quota o riga trial), niente storico dal client,
    # niente memoria misure. Il resto del percorso (retrieval, prompt, tool, modello) è IDENTICO.
    # Senza chiave o con chiave errata: 403. Senza il parametro: nessuna differenza per nessuno.
    _collaudo = (request.args.get("collaudo") or "").strip().lower()
    _coll_id = ""; _coll_n = ""
    if _collaudo:
        import hmac as _hm
        _sec = os.environ.get("ADMIN_SECRET") or ""
        _dato = request.headers.get("X-Admin-Secret", "")
        if (_collaudo not in ("haiku", "sonnet") or not _sec or not _dato
                or not _hm.compare_digest(str(_dato), str(_sec))):
            return jsonify({"errore": "non autorizzato"}), 403
        _coll_id = "".join(c for c in (request.headers.get("X-Collaudo-Id", "") or "") if c.isalnum() or c == "-")[:64]
        _coll_n = "".join(c for c in (request.headers.get("X-Collaudo-N", "") or "") if c.isdigit())[:3]
    payload = request.get_json(force=True, silent=True) or {}
    domanda = (payload.get("domanda") or "").strip()
    _hist = payload.get("history", []) or []   # coppie {q, r} dal client: memoria di conversazione
    if _collaudo:
        _hist = []   # ogni domanda del collaudo parte senza storia, qualunque cosa mandi il client
    device_id = device_id_valido(request.headers.get("X-Device-Id"), max_len=80)
    lang = request.args.get("lang", "it")
    # rate-limit: lo streaming usa Sonnet (costoso). Stesso limite di /chiedi.
    if not _check_rate_limit_ai(_chiave_rate()):
        return jsonify({"errore": "troppe_richieste",
                        "messaggio": "Troppe domande in poco tempo. Aspetta un momento."}), 429
    # ── GUIDA DI NAVIGAZIONE: short-circuit PRIMA del gate trial (come /chiedi: non consuma
    # un assaggio, non chiama Sonnet). Senza questo la guida non scattava mai in UI, perché
    # la chat strema qui e non su /chiedi (bug audit 24/11). Risponde come un unico token.
    _g_txt, _g_tit = _guida_risposta(domanda, lang)
    if _g_txt:
        import json as _jg
        def _g_guida():
            yield "data: " + _jg.dumps({"tipo": "token", "delta": _g_txt}, ensure_ascii=False) + "\n\n"
            yield "data: " + _jg.dumps({"tipo": "done"}, ensure_ascii=False) + "\n\n"
        return Response(stream_with_context(_g_guida()), mimetype="text/event-stream",
                        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
    # GATE TRIAL/PAYWALL: lo stream prima NON lo aveva -> Sonnet gratis illimitato agli anonimi.
    # Stesso gate di /chiedi (5 assaggi per device, fail-closed), prima di aprire lo streaming.
    _ip_s = ip_client()   # IP solo dal proxy fidato, come /chiedi (revisore 19/12)
    _tok_s = (payload.get("token", "") or request.headers.get("X-Token", "")).strip()
    if _collaudo:
        _tinfo = {"piano": "pro" if _collaudo == "sonnet" else "free", "collaudo": True}
    else:
        _blocco, _status, _tinfo = _gate_trial_chat(_tok_s, device_id, _ip_s)
        if _blocco is not None:
            return jsonify(_paywall_nella_lingua(_blocco, lang)), _status
    # Modello per fascia: Pro -> Sonnet (fine), gratis -> Haiku (~10x piu economico; il banco
    # e' groundato sul grafo, quindi il modello spiega e non "sa", e Haiku regge bene). Default
    # prudente = gratis/Haiku (se il gate non ha potuto dire il piano, non spendo da Sonnet).
    _e_pro = (_tinfo or {}).get("piano") == "pro"
    _mod_banco = GW._MODEL_SONNET if _e_pro else GW._MODEL_HAIKU

    # PR onesta-utente: è arrivata una risposta VERA? Se no, niente «done» muto: errore chiaro e quota
    # rimborsata. PR chat-mai-vuote (collaudo C1 bis, Sonnet D5): conta solo il TESTO. Un widget (calcolatore,
    # file, anteprima del menu, food cost) resta visibile ma non è una risposta: prima il widget del
    # calcolatore bastava e una continuazione senza testo si chiudeva muta.
    _risposta = {"vera": False, "widget": None}

    def sse(d):
        import json as _j
        if d.get("tipo") == "token" and (d.get("delta") or "").strip():
            _risposta["vera"] = True
        elif d.get("tipo") == "widget" and d.get("widget") in _STRUMENTO_CON_RISULTATO.values():
            _risposta["widget"] = d.get("widget")     # revisione #877 (P2-2): risultato già sulla pagina
        elif d.get("tipo") == "nota_risultato":
            _risposta["risultato_valido"] = True      # file/carta/food cost = la risposta: niente rimborso
        return "data: " + _j.dumps(d, ensure_ascii=False) + "\n\n"

    def _fine_senza_risposta(e=None):
        """Evento d'errore per una richiesta senza risposta vera (rimborsa la quota). Con
        un'eccezione: dettaglio nel log protetto e codice di riferimento nel messaggio (PR
        errori-generici), mai il testo dell'eccezione."""
        d = _errore_ai_non_disponibile(_tinfo, lang)
        msg = d["messaggio"]
        if e is not None:
            from errori_interni import errore_con_rif
            _rif = errore_con_rif(e, lang, "chiedi/stream senza risposta")[1]
            msg += " " + {"it": "Codice di riferimento: ", "en": "Reference code: ",
                          "es": "Código de referencia: "}.get(lang, "Codice di riferimento: ") + _rif
        return sse({"tipo": "error", "codice": d["codice"], "messaggio": msg,
                    "quota_rimborsata": d["quota_rimborsata"]})

    def genera():
        import json as _j
        try:
            import ai_gateway as GW
            import motore as Motore
            from ai import _TOOLS
            # Ogni chiamata al modello passa di qui. In collaudo raccoglie l'id del modello che ha
            # risposto davvero (una voce per chiamata: principale + eventuale continuazione dopo un
            # tool). Fuori dal collaudo è un passaggio trasparente.
            _modelli_eff = []
            def _gs(*_a, **_k):
                _k["riporta_modello"] = bool(_collaudo)
                for _e in GW._anthropic_stream(*_a, **_k):
                    if _e.get("tipo") == "modello":
                        _modelli_eff.append(_e.get("model", ""))
                        continue
                    yield _e
            def _st(it, en, es):
                return {"it": it, "en": en, "es": es}.get(lang, it)
            def _status_tool(nome):
                m = {
                    "componi_menu": _st("Compongo la carta…", "Composing the menu…", "Componiendo la carta…"),
                    "costo_voce": _st("Calcolo il food cost…", "Calculating food cost…", "Calculando el food cost…"),
                    "genera_file": _st("Preparo il file…", "Preparing the file…", "Preparando el archivo…"),
                    "calcola": _st("Eseguo il calcolo…", "Running the calculation…", "Ejecutando el cálculo…"),
                }
                return m.get(nome, _st("Preparo la risposta…", "Preparing the answer…", "Preparando la respuesta…"))
            yield sse({"tipo": "status", "testo": _st("Cerco nel grafo scientifico…", "Searching the scientific graph…", "Busco en el grafo científico…")})
            db = carica_grafo()
            contesto = None; fen_ids = []
            try:
                from retrieval import retrieval_ranked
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
            if not contesto:   # nessun fenomeno: stesso contesto vuoto di /chiedi
                contesto = _contesto_vuoto()
            prompt = costruisci_prompt(domanda, contesto, lang=lang)
            try:
                from grounding_bar_bakery import grounding_per_richiesta
                _gnd = grounding_per_richiesta(domanda, "")
                if _gnd:
                    prompt = prompt + blocco_grounding(_gnd)
            except Exception:
                pass
            for _fn in (lambda: _contesto_ricette_abbinamenti(db, domanda, lang),
                        lambda: ("" if _collaudo else _contesto_memoria_utente(device_id)),
                        lambda: _contesto_knowledge_module(domanda, contesto, lang),
                        lambda: _contesto_manifest(domanda)):
                try:
                    _ex = _fn()
                    if _ex: prompt += _ex
                except Exception:
                    pass
            # PROMPT CACHING: separo le regole STATICHE (prefisso del prompt, identiche per lingua)
            # dal contesto+domanda VARIABILE. Le regole vanno nel blocco system cacheato (ephemeral,
            # -90% sul loro costo dopo la 1a chiamata); il resto resta nel messaggio utente. Lo split
            # usa il separatore fisso prodotto da costruisci_prompt ("\n\nCONTESTO DAL GRAFO:\n").
            sistema_cache = None
            _sep_ctx = "\n\nCONTESTO DAL GRAFO:\n"
            if _sep_ctx in prompt:
                _pre, _post = prompt.split(_sep_ctx, 1)
                sistema_cache = _pre
                prompt = "CONTESTO DAL GRAFO:\n" + _post
            # MEMORIA DI CONVERSAZIONE: inietto i turni precedenti (coppie {q,r} dal client)
            # come veri turni user/assistant PRIMA del prompt corrente. Senza questo il modello
            # non vedeva i turni passati -> "non vedo una domanda precedente" sui follow-up.
            if _collaudo:
                # Registro del collaudo: commit in esecuzione, modello chiesto, impronte (sha256)
                # delle istruzioni di sistema e del prompt con contesto, nodi del grafo usati.
                import hashlib as _hl
                try:
                    _tools_json = _j.dumps(_TOOLS, ensure_ascii=False, sort_keys=True)
                except Exception:
                    _tools_json = ""
                yield sse({"tipo": "collaudo_meta",
                           "collaudo_id": _coll_id, "domanda_n": _coll_n, "modello_in_prova": _collaudo,
                           "sistema_testo": sistema_cache or "", "prompt_testo": prompt,
                           "strumenti_nomi": [t.get("name") for t in (_TOOLS or []) if isinstance(t, dict)],
                           "strumenti_sha256": _hl.sha256(_tools_json.encode("utf-8")).hexdigest(),
                           "memoria_misure": "disattivata", "storico_client": "ignorato",
                           "commit": (os.environ.get("RAILWAY_GIT_COMMIT_SHA") or "")[:40],
                           "deploy": (os.environ.get("RAILWAY_DEPLOYMENT_ID") or ""),
                           "modello_richiesto": _mod_banco,
                           "sistema_sha256": _hl.sha256((sistema_cache or "").encode("utf-8")).hexdigest(),
                           "prompt_sha256": _hl.sha256(prompt.encode("utf-8")).hexdigest(),
                           "fenomeni_grafo": fen_ids, "lingua": lang,
                           "storico_turni": len(_hist) if isinstance(_hist, list) else 0})
            messages = []
            for _h in (_hist[-4:] if isinstance(_hist, list) else []):
                if not isinstance(_h, dict):
                    continue
                _hq = (_h.get("q") or "").strip()
                _hr = (_h.get("r") or "").strip()
                if _hq and _hr:
                    messages.append({"role": "user", "content": _hq})
                    messages.append({"role": "assistant", "content": _hr})
            messages.append({"role": "user", "content": prompt})
            _min = _mod_banco  # Sonnet (Pro) / Haiku (gratis) — vedi _mod_banco sopra
            # A/B valutazione: override a Opus SOLO con secret admin (Opus non esposto agli utenti).
            # Serve a misurare se Opus sposta davvero la diagnosi vs Sonnet, a parità di contesto.
            try:
                if (not _collaudo) and (request.args.get("modello") or "").strip().lower() == "opus":
                    from routes.admin import _admin_ok as _ok_opus
                    if _ok_opus(request):
                        _min = GW._MODEL_OPUS
            except Exception:
                pass
            tool_da_eseguire = None
            yield sse({"tipo": "status", "testo": _st("Elaboro la risposta…", "Working on the answer…", "Elaboro la respuesta…")})
            # PR chat-mai-vuote (collaudo C1 bis del 29/12): OGNI giro (questo primo e la continuazione dopo
            # qualunque strumento, sotto) passa da una sola funzione, ai_gateway.giro_mai_vuoto: il testo si
            # trattiene finché ha abbastanza lettere o cifre vere (marcatori esclusi), un giro senza contenuto
            # si ripete UNA volta, e se resta senza contenuto _chiusura_senza_testo manda l'errore onesto con
            # codice di riferimento e quota rimborsata (anche in collaudo, che registra l'esito). Il primo giro
            # che chiede uno strumento non si ripete: il testo lo deve dare la continuazione.
            _giro = {}
            _stop_giri = {"primo": [], "continuazione": []}
            _passi_cont = []       # revisione #877: passi della catena della continuazione usati

            _testo_primo = []      # revisione #877: il testo del primo giro torna nel turno dell'assistente

            def _inoltra(eventi, quale):
                """Eventi di giro_mai_vuoto → SSE della pagina (testo e stato degli strumenti)."""
                nonlocal tool_da_eseguire
                for ev in eventi:
                    if ev["tipo"] == "testo":
                        if quale == "primo":
                            _testo_primo.append(ev["delta"] or "")
                        yield sse({"tipo": "token", "delta": ev["delta"]})
                    elif ev["tipo"] == "tool_use" and quale == "primo":
                        tool_da_eseguire = ev
                        if _collaudo:
                            yield sse({"tipo": "collaudo_tool", "name": ev.get("name"), "input": ev.get("input")})
                    elif ev["tipo"] == "tool_inizio" and quale == "primo":
                        yield sse({"tipo": "status", "testo": _status_tool(ev.get("name"))})
                    elif ev["tipo"] == "riprova":
                        yield sse({"tipo": "status", "testo": _STATO_RIPROVA.get(lang, _STATO_RIPROVA["it"])})

            def _chiusura_senza_testo(stato, quale):
                """Il giro è finito senza testo vero (anche dopo il secondo tentativo) o con un rifiuto dopo i
                primi token: evento finale onesto, mai una chiusura muta. Ritorna gli SSE da mandare (vuoto
                se il giro è a posto)."""
                _stop_giri[quale] = list(stato.get("stop_reasons") or [])
                _nome = tool_da_eseguire.get("name") if tool_da_eseguire else None
                # una sola decisione per pagina e orchestratore (_fine_giro_chat): errore onesto, avviso se la
                # pagina ha già un testo a metà (prima dello strumento), nota se il risultato dello strumento
                # (file, anteprima, food cost) è già sulla pagina, avviso per un rifiuto dopo i primi token
                _fine = _fine_giro_chat(
                    stato, quale, _nome, _risposta.get("widget"),
                    quale == "continuazione" and bool(_giro.get("mostrato")), _tinfo, lang,
                    f"/chiedi/stream: {quale} giro senza contenuto o interrotto, modello={_min}, "
                    f"stop_reason={'/'.join(str(x) for x in _stop_giri[quale])}"
                    + (f", strumento={_nome}" if _nome else ""))
                if not _fine:
                    return []
                esito, evento = _fine
                out = []
                if _collaudo:
                    out.append(sse({"tipo": "collaudo_fine", "modello_richiesto": _mod_banco,
                                    "modelli_effettivi": _modelli_eff, "chiamate": len(_modelli_eff),
                                    "stop_reasons": _stop_giri,
                                    "passi_primo_giro": list(_giro.get("passi") or []),
                                    "passi_continuazione": list(_passi_cont), "esito_server": esito}))
                out.append(sse(evento))
                return out

            def _continuazione(messages2, max_tokens):
                """Continuazione dopo uno strumento, SENZA tools (niente ricorsione), con la catena unica di
                ai_gateway (continuazione, istruzione esplicita, altro modello Anthropic collaudato) e uno stato
                alla pagina prima di ogni tentativo. Ritorna True se il giro è chiuso con un errore, un avviso
                o la nota del risultato già mandati."""
                _cont = {}
                yield from _inoltra(GW.giro_mai_vuoto(
                    None, _cont,
                    aperture=GW.aperture_continuazione(
                        lambda _m, _msgs: _gs(_m, _msgs, max_tokens=max_tokens, system=sistema_cache),
                        GW.modello_del_giro(_min, _giro), messages2, lang),
                    riprova_su_eccezione=True, tempo_massimo=GW.TEMPO_MASSIMO_NUOVO_TENTATIVO,
                    inizio=_inizio_giri, continuazione=True), "continuazione")
                _passi_cont[:] = list(_cont.get("passi") or [])
                if "altro_modello" in _passi_cont and _cont.get("mostrato"):
                    # il passaggio all'altro modello Anthropic collaudato si dichiara nei metadati
                    yield sse({"tipo": "meta", "passi_continuazione": list(_passi_cont),
                               "modello_di_riserva": GW.altro_modello_collaudato(GW.modello_del_giro(_min, _giro))})
                _fine = _chiusura_senza_testo(_cont, "continuazione")
                for _x in _fine:
                    yield _x
                return bool(_fine)

            # max_tokens alto: se il modello chiama genera_file deve emettere TUTTA la tabella come JSON del
            # tool-call; con un tetto basso veniva troncato a meta' JSON, il content_block_stop non arrivava e
            # il file non veniva mai generato (output vuoto).
            # Decisione del titolare (29/12 14:40): ordine unico anche nel primo giro — modello del piano, poi
            # l'altro modello Anthropic collaudato (per una risposta senza contenuto o per un errore di rete,
            # timeout o 5xx), poi l'errore onesto con rimborso e l'avviso al titolare. Mai GPT.
            # PR chat-seguito-877 (P2-7 della verifica finale #877): un solo orologio per domanda, dall'inizio del
            # primo giro, per ogni tentativo nuovo (anche l'altro modello del primo giro): caso peggiore dichiarato
            # in ai_gateway.TEMPO_TOTALE_DICHIARATO["stream"]
            _inizio_giri = GW._orologio()
            yield from _inoltra(GW.giro_mai_vuoto(
                None, _giro, aperture=GW.aperture_primo_giro(
                    lambda _m: _gs(_m, messages, max_tokens=8192, tools=_TOOLS, system=sistema_cache), _min),
                riprova_su_eccezione=True, tempo_massimo=GW.TEMPO_MASSIMO_NUOVO_TENTATIVO,
                inizio=_inizio_giri), "primo")
            if "altro_modello" in (_giro.get("passi") or []) and not _giro.get("vuoto"):
                # il passaggio all'altro modello Anthropic collaudato si dichiara nei metadati
                yield sse({"tipo": "meta", "passi_primo_giro": list(_giro.get("passi") or []),
                           "modello_di_riserva": GW.altro_modello_collaudato(_min)})
            _fine_primo = _chiusura_senza_testo(_giro, "primo")
            if _fine_primo:
                for _x in _fine_primo:
                    yield _x
                return
            if tool_da_eseguire:
                _tname = tool_da_eseguire.get("name") or "calcola"
                _inp = tool_da_eseguire.get("input") or {}
                if _tname == "genera_file":
                    # La chat sforna un file scaricabile (PDF/Excel/Word).
                    import generatore_file as GF
                    from routes.genera_file import salva_file_temporaneo, _slug
                    tipo = (_inp.get("tipo") or "pdf").lower()
                    titolo = (str(_inp.get("titolo") or "Documento"))[:120]
                    contenuto = _inp.get("fogli") if tipo in ("excel", "xlsx", "xls") else _inp.get("blocchi")
                    contenuto = contenuto or []
                    try:
                        buf, mime, ext = GF.genera(tipo, titolo, contenuto)
                        fid = salva_file_temporaneo(f"{_slug(titolo)}.{ext}", mime, buf.getvalue())
                        yield sse({"tipo": "widget", "widget": "download", "id": fid,
                                   "nome": f"{_slug(titolo)}.{ext}", "etichetta": titolo, "formato": ext})
                        ris_tool = {"ok": True, "file": f"{titolo}.{ext}", "scaricabile": True}
                    except Exception as _e:
                        ris_tool = {"ok": False, "errore": _testo_errore(_e)}
                    messages2 = GW.messaggi_dopo_strumento(messages, "".join(_testo_primo), tool_da_eseguire,
                                                           ris_tool)
                    # continuazione SENZA tools: niente ricorsione, solo una riga di chiusura
                    if (yield from _continuazione(messages2, 500)):
                        return
                elif _tname == "componi_menu":
                    # La chat propone una carta come ANTEPRIMA editabile (non genera il file).
                    _voci_in = _inp.get("voci") or []
                    voci = []
                    for _v in _voci_in:
                        if not isinstance(_v, dict):
                            continue
                        nm = str(_v.get("nome") or "").strip()
                        if not nm:
                            continue
                        voci.append({
                            "nome": nm,
                            "prezzo": str(_v.get("prezzo") or "").strip(),
                            "descrizione": str(_v.get("descrizione") or "").strip(),
                            "sezione": str(_v.get("sezione") or "").strip(),
                        })
                    _tpl = (_inp.get("template") or "essenziale").strip().lower()
                    if _tpl not in ("essenziale", "osteria"):
                        _tpl = "essenziale"
                    _acc = (str(_inp.get("accent") or "").strip() or "#9e4d1c")
                    # l'accento lo scrive il modello e la pagina lo mette in uno style: solo esadecimale
                    if not _re_miti.fullmatch(r"#?[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?", _acc):
                        _acc = "#9e4d1c"
                    dati_menu = {
                        "titolo": (str(_inp.get("titolo") or "Menu")).strip()[:120],
                        "locale": (str(_inp.get("locale") or "")).strip()[:120],
                        "template": _tpl,
                        "accent": _acc,
                        "voci": voci,
                        "prezzi": "stima",  # i prezzi proposti sono suggerimenti da verificare
                    }
                    yield sse({"tipo": "widget", "widget": "menu_anteprima", "dati": dati_menu})
                    ris_tool = {"ok": True, "voci_n": len(voci),
                                "nota": ("anteprima mostrata all'utente; i prezzi sono suggeriti e da "
                                         "verificare; ora l'utente corregge a parole o approva per generare")}
                    messages2 = GW.messaggi_dopo_strumento(messages, "".join(_testo_primo), tool_da_eseguire,
                                                           ris_tool)
                    if (yield from _continuazione(messages2, 400)):
                        return
                elif _tname == "costo_voce":
                    # FOOD COST REALE: grammature -> peso crudo (calo+scarto) -> prezzi (listino tuo
                    # > grafo > ISMEA) -> costo/porzione + food cost % + margine. Onesto sulla fonte.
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
                        # peso crudo acquistato = impiattato / resa cottura / resa pulizia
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
                    dati_costo = {
                        "nome": (_inp.get("nome") or "").strip(),
                        "ingredienti": righe,
                        "costo_totale": _fc.get("costo_totale"),
                        "food_cost_perc": _fc.get("food_cost_perc"),
                        "margine_lordo": _fc.get("margine_lordo"),
                        "prezzo_vendita": _fc.get("prezzo_vendita"),
                        "n_tuo": n_tuo, "n_stima": n_stima, "n_mancanti": n_manc,
                        "fonte": fonte_txt,
                    }
                    yield sse({"tipo": "widget", "widget": "costo_voce", "dati": dati_costo})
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
                    yield sse({"tipo": "widget", "widget": "calcolatore", "calcolo": calc, "dati": risultato})
                    messages2 = GW.messaggi_dopo_strumento(messages, "".join(_testo_primo), tool_da_eseguire,
                                                           risultato)
                    if (yield from _continuazione(messages2, 1400)):
                        return
            if not _risposta["vera"] and not _collaudo:
                # il modello non ha scritto nulla: niente card di contorno, niente «done» muto
                yield _fine_senza_risposta()
                return
            if fen_ids:
                yield sse({"tipo": "widget", "widget": "fenomeno", "id": fen_ids[0]})
            if _collaudo:
                yield sse({"tipo": "collaudo_fine", "modello_richiesto": _mod_banco,
                           "modelli_effettivi": _modelli_eff, "chiamate": len(_modelli_eff),
                           "stop_reasons": _stop_giri, "passi_primo_giro": list(_giro.get("passi") or []),
                           "passi_continuazione": list(_passi_cont), "esito_server": "ok"})
            yield sse({"tipo": "done"})
        except Exception as e:
            if _collaudo:
                try:
                    yield sse({"tipo": "collaudo_fine", "modello_richiesto": _mod_banco,
                               "modelli_effettivi": _modelli_eff, "chiamate": len(_modelli_eff),
                               "esito_server": "errore", "errore": _testo_errore(e)})
                except Exception:
                    pass
            if not _risposta["vera"] and not _collaudo:
                yield _fine_senza_risposta(e)
                return
            yield sse({"tipo": "error", "messaggio": _testo_errore(e)})

    # ── STEP 2 · PORTA A — orchestratore unificato, dietro FEATURE FLAG (OFF di default).
    # Flag off => gira SOLO genera() qui sopra (percorso attuale, byte-identico). Rollback = env off,
    # nessun deploy. Attivazione: globale MATTER_ORCHESTRATORE_PAGINA=on, oppure solo per un device
    # di test MATTER_ORCHESTRATORE_PAGINA_DEVICE=<device_id> (verifica UI sicura, senza esporre altri).
    # Decisione prodotto (rivista 06/12): UNA CHAT SOLA. Il classificatore (resta dalla Porta A)
    # instrada: scienza/calcolo/file/navigazione -> banco groundato; web/generale -> risposta web
    # INLINE nello stesso stream, con marcatore di provenienza. Niente seconda superficie, niente
    # handoff, niente widget Galileo. Primo giro: solo intento SINGOLO (misto -> percorso attuale).
    def genera_orch():
        # FALLBACK = MACCHINA A STATI: PREPARE (pre-commit) -> fallback integrale UNA volta;
        # STREAM COMMITTED (dopo il primo evento SSE osservabile) -> solo evento `error`, mai rieseguire.
        try:
            import classificatore
            _ris = classificatore.classifica(domanda, lang, usa_llm=True)
            _tipi = [i.get("tipo") for i in (_ris.get("intenti") or [])]
        except Exception:
            yield from genera(); return            # pre-commit: nessun evento emesso -> ripiego pulito
        if len(_tipi) != 1:                          # misto fuori dal primo giro
            yield from genera(); return
        _primo = _tipi[0]
        if _primo in ("scienza", "specialista"):
            # relay dello stream scienza (mirror della pagina, con prompt caching). flusso_scienza
            # committa subito (status) e gestisce i propri errori (yield error): non solleva.
            # Filtro `meta` (stato grounding interno: la pagina non lo consuma).
            import adattatori
            _ctx = {"domanda": domanda, "lingua": lang, "device_id": device_id, "storico": _hist, "pro": _e_pro}
            _committed = False
            try:
                for _ev in adattatori.flusso_scienza(_ctx):
                    if _ev.get("tipo") == "meta" and "modello_di_riserva" not in _ev:
                        continue    # stato del grounding: interno; il passaggio all'altro modello invece passa
                    _committed = True
                    yield sse(_ev)
            except Exception as _e:
                if not _committed:
                    yield from genera(); return      # pre-commit: ancora sicuro ripiegare
                yield sse({"tipo": "error", "messaggio": _testo_errore(_e)})  # post-commit: solo error
            return
        if _primo in ("calcolo", "file", "navigazione"):
            # operativi dentro il banco: per ora serviti dal percorso attuale (pre-commit fallback).
            # Relay dedicato non-scienza = incremento successivo.
            yield from genera(); return
        # web / generale -> RISPOSTA WEB INLINE (decisione prodotto: una chat sola, niente
        # seconda superficie, niente handoff). Il compose lato client rivela il testo in modo fluido
        # anche se arriva in un blocco solo.
        # PR chat-seguito-877 (P2-8 della verifica finale #877): la ricerca web è SPENTA (decisione del titolare,
        # 29/12: niente GPT per l'utente; adattatori.ad_web risponde «ricerca_web_spenta»). Prima la pagina
        # diceva «Cerco sul web…» e poi rispondeva dal banco senza dirlo. Ora, a web spento, lo stato dice che
        # la ricerca web non è attiva e che si risponde dai riferimenti di Matter (IT/EN/ES), poi il banco.
        try:
            import adattatori as _adw
            _rw = _adw.ad_web({"domanda": domanda, "lingua": lang, "device_id": device_id})
        except Exception:
            yield from genera(); return                # pre-commit: ripiego integrale pulito
        if (_rw or {}).get("errore") == _adw.RICERCA_WEB_SPENTA:
            yield sse({"tipo": "status", "testo": _WEB_NON_ATTIVO.get(lang, _WEB_NON_ATTIVO["it"])})
            yield from genera(); return                # status NON committa testo visibile
        _txtw = ((_rw or {}).get("testo") or "").strip()
        if not _txtw:
            # DIAGNOSTICA (solo device di test): invece di ripiegare in silenzio, mostra PERCHÉ
            # ad_web non ha prodotto testo, così si capisce il guasto dal vivo. In produzione
            # (device reale) ripiega come prima, con una risposta onesta via genera().
            _pd = os.environ.get("MATTER_ORCHESTRATORE_PAGINA_DEVICE", "").strip()
            if _pd and device_id == _pd:
                _errw = (_rw or {}).get("errore") or "nessun risultato"
                yield sse({"tipo": "token", "delta": "[diag ad_web] " + _testo_errore(_errw)})
                yield sse({"tipo": "done"}); return
            yield from genera(); return                # web muto/errore: nulla di committato -> ripiego
        # RIMBORSO QUOTA: la risposta viene dal web, non dal banco -> non consuma una delle 3
        # gratis. Cancello la riga trial inserita dal gate per QUESTA richiesta. Best-effort.
        try:
            _rimborsa_trial((_tinfo or {}).get("trial_row_id"))
        except Exception:
            pass
        # provenienza PRIMA dei token: la pagina marca questa bolla "dal web". Il banco NON
        # emette provenienza -> resta groundato di default (i 5 stati valgono lì, non qui).
        yield sse({"tipo": "provenienza", "fonte": "web"})
        yield sse({"tipo": "token", "delta": _txtw})
        yield sse({"tipo": "done"})

    _po_on = os.environ.get("MATTER_ORCHESTRATORE_PAGINA", "off").strip().lower() in ("on", "1", "true")
    _po_dev = os.environ.get("MATTER_ORCHESTRATORE_PAGINA_DEVICE", "").strip()
    _gen_scelto = genera_orch if (_po_on or (_po_dev and device_id == _po_dev)) else genera

    def _con_rimborso():
        # rete di sicurezza (orchestratore, client che chiude prima): se alla fine non è
        # arrivata nessuna risposta vera, la quota di questa richiesta si rimborsa
        try:
            # revisione interna #879 (P2-5): un evento «attesa» almeno ogni GW.KEEPALIVE_STREAM secondi mentre
            # si aspetta il modello, così il timer di silenzio della pagina (75 s) non scatta a stream vivo
            yield from con_battito(_gen_scelto(), lambda: sse({"tipo": "attesa"}))
        finally:
            if not _risposta["vera"] and not _risposta.get("risultato_valido") and not _collaudo:
                _rimborsa_trial((_tinfo or {}).get("trial_row_id"))
    return Response(stream_with_context(_con_rimborso()), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# Lingue della scheda di un nodo (revisore 19/12 notte). La risposta AI è salvata nel nodo con la
# chiave risposta_cache_<lang>: con lang libero, un ?lang= sempre diverso era sempre «senza cache»
# (una chiamata AI e una scrittura nel nodo a ogni richiesta). Ora solo it, en, es; il resto vale it.
_LINGUE_NODO = ("it", "en", "es")


def _lang_nodo():
    lang = (request.args.get("lang") or "").strip().lower()
    return lang if lang in _LINGUE_NODO else "it"


@bp.route("/nodo", methods=["POST"])
def nodo():
    """Click su un nodo dalla scheda: interroga il grafo PER ID (non per testo).
    È il follow-up dell'esploratore — robusto, niente estrazione di entità."""
    nid = (request.json or {}).get("id","").strip()
    if not nid:
        return jsonify({"errore":"id vuoto"}), 400
    db = carica_grafo()
    n = db.execute("SELECT * FROM nodes WHERE id=?", (nid,)).fetchone()
    if not n:
        # Il nodo non esiste nel grafo: 404 SENZA chiamare l'AI. Prima qui c'era un ripiego che
        # chiamava l'AI per qualsiasi id, anche inventato (spesa senza freno, spec tetto AI §2.2).
        # "risposta": None + "nota": il frontend (renderRisp → renderNota) mostra la nota.
        _msg = "Questo elemento non è nel grafo di Matter. Puoi chiederlo nella chat."
        return jsonify({"errore": "nodo_non_trovato", "risposta": None,
                        "nota": _msg, "messaggio": _msg}), 404
    # uso il nome del nodo come termine: ricostruisce il contesto profondo attorno ad esso
    contesto = cerca_contesto(db, n["name"].split()[0])
    if not contesto or not contesto.get("fenomeni"):
        return jsonify({"risposta": None, "nota": "Nessun fenomeno collegato."})
    lang = _lang_nodo()
    domanda = f"Spiegami {n['name']} e i fenomeni che lo governano."
    prompt = costruisci_prompt(domanda, contesto, lang=lang)
    # traccia "studiato" se richiesto (?traccia=1) — feature stato-fenomeno
    _stato_fen = None
    if request.args.get("traccia") == "1":
        try: _stato_fen = segna_studiato(nid)
        except Exception: _stato_fen = None
    # CACHE: la risposta AI di un nodo è deterministica (stesso nodo, stessa lingua).
    # La calcolo una volta e la salvo, poi la servo istantanea (evita 5s di attesa AI a ogni apertura).
    import json as _cjson
    cache_key = f"risposta_cache_{lang}"
    _ndata = n["data"] if isinstance(n["data"],dict) else (_cjson.loads(n["data"]) if n["data"] else {})
    risposta = _ndata.get(cache_key) if isinstance(_ndata,dict) else None
    _nota_nodo = None
    if not risposta:
        # Limitatore AI delle pagine pubbliche (come abbina/quiz/supporto), budget "nodo:".
        # Solo qui, quando l'AI sta per partire: le schede già in cache non consumano nulla.
        from utils import limite_ai_rotta, MSG_TROPPE_RICHIESTE_AI
        _bloccata = limite_ai_rotta("nodo", risposta=None, nota=MSG_TROPPE_RICHIESTE_AI)
        if _bloccata is not None:
            return _bloccata
        _esito_nodo = {}
        risposta = chiedi_mistral(prompt, esito=_esito_nodo)
        if risposta and GW.testo_senza_contenuto(risposta):
            risposta, _esito_nodo["senza_contenuto"] = None, True
        if risposta:
            try:
                if not isinstance(_ndata,dict): _ndata={}
                _ndata[cache_key] = risposta
                db.execute("UPDATE nodes SET data=? WHERE id=?", (_cjson.dumps(_ndata,ensure_ascii=False), nid))
            except Exception:
                pass
        else:
            # revisione #877 (P2-7): la scheda resta (dati del grafo), al posto del testo AI l'errore onesto
            # con codice nella «nota» che il frontend già mostra (renderRisp → renderNota); niente in cache
            _nota_nodo = messaggio_onesto_senza_risposta(_esito_nodo, lang, f"/nodo: nessuna risposta AI per {nid}")
    log_evento("nodo", n["name"],
               fenomeni=[f["name"] for f in contesto["fenomeni"]],
               esito="ok" if risposta else "errore_modello")
    connessi, visti = [], set()
    errori, visti_err = [], set()
    principi, visti_pr = [], set()
    tecniche, visti_tec = [], set()
    strumenti, visti_str = [], set()
    # se il nodo APERTO è uno Strumento, espongo i suoi campi (parametri, errore, scheda)
    strumento_info = None
    try:
        nd = n["data"] if isinstance(n["data"],dict) else __import__("json").loads(n["data"] or "{}")
        if n["type"] == "Strumento":
            strumento_info = {"parametri": nd.get("parametri",""), "errore_tipico": nd.get("errore_tipico",""), "scheda": nd.get("scheda","")}
    except Exception:
        pass
    for f in contesto["fenomeni"]:
        for c in f["collegamenti"]:
            if c["relazione"] == "si_manifesta_in" and c["id"] not in visti:
                visti.add(c["id"])
                connessi.append({"id": c["id"], "nome": c["verso"],
                                 "dominio": c["dominio"],
                                 "target": c["data"].get("target","")})
            # PRINCIPIO: il perche fisico profondo (il tetto della Bibbia)
            elif c["relazione"] == "governato_da" and c["id"] not in visti_pr:
                visti_pr.add(c["id"])
                principi.append({"id": c["id"], "nome": c["verso"]})
            # TECNICHE: come si governa il fenomeno
            elif c["relazione"] in ("realizzato_da","controllato_con") and c["id"] not in visti_tec:
                visti_tec.add(c["id"])
                tecniche.append({"id": c["id"], "nome": c["verso"]})
                # STRUMENTI che abilitano questa tecnica (relazione abilita inversa)
                try:
                    for s in db.execute("SELECT n.id, n.name FROM edges e JOIN nodes n ON n.id=e.from_id WHERE e.to_id=? AND e.relation='abilita'", (c["id"],)).fetchall():
                        if s["id"] not in visti_str:
                            visti_str.add(s["id"])
                            strumenti.append({"id": s["id"], "nome": s["name"], "per_tecnica": c["verso"]})
                except Exception:
                    pass
            # ERRORI: sintomo osservabile al banco -> causa (il valore "bibbia")
            elif c["relazione"] == "fallisce_come" and c["id"] not in visti_err:
                visti_err.add(c["id"])
                sintomo = c["data"].get("sintomo","") if isinstance(c.get("data"),dict) else ""
                # recupero la causa dal nodo errore
                causa = ""
                try:
                    er = db.execute("SELECT data FROM nodes WHERE id=?", (c["id"],)).fetchone()
                    if er:
                        ed = er["data"] if isinstance(er["data"],dict) else __import__("json").loads(er["data"] or "{}")
                        causa = ed.get("causa","")
                except Exception:
                    pass
                errori.append({"id": c["id"], "nome": c["verso"],
                               "sintomo": sintomo, "causa": causa})
    # ── DATI PER IL FORM DI MISURA (richiesta frontend) ──
    # id del fenomeno principale aperto + target strutturato per il confronto misura.
    _fen_id = None; _target = None; _target_num = None; _unita = None; _grandezza = None
    try:
        # il fenomeno principale è il primo del contesto; il suo id è quello del nodo se è un Fenomeno,
        # altrimenti prendo il primo fenomeno collegato
        if n["type"] == "Fenomeno":
            _fen_id = nid
            _fd = n["data"] if isinstance(n["data"],dict) else __import__("json").loads(n["data"] or "{}")
        else:
            _primo = contesto["fenomeni"][0] if contesto.get("fenomeni") else None
            if _primo:
                _fen_id = _primo.get("id")
                _fd = _primo.get("data") if isinstance(_primo.get("data"),dict) else {}
            else:
                _fd = {}
        _target = _fd.get("target") or _fd.get("numero_bersaglio")
        _unita = _fd.get("unita") or _fd.get("unità")
        _grandezza = _fd.get("grandezza") or _fd.get("grandezza_principale")
        # provo a estrarre un numero dal target testuale (quando c'è un bersaglio secco)
        if _target:
            import re as _re
            m = _re.search(r"(\d+[.,]?\d*)\s*[-–a]\s*(\d+[.,]?\d*)", str(_target))  # range
            if m:
                _target_num = f"{m.group(1)}-{m.group(2)}"
            else:
                m2 = _re.search(r"(\d+[.,]?\d*)\s*(%|°C|°|pH|g|ml|bar)?", str(_target))
                if m2 and m2.group(1):
                    _target_num = m2.group(1)
                    if not _unita and m2.group(2):
                        _unita = m2.group(2)
    except Exception:
        pass
    # NUOVA NARRAZIONE: classifico il fenomeno per il Mirino adattivo.
    # 'misurabile' = ha un numero vero (mostra range numerico); 'osservabile' = qualitativo
    # (il target è uno stato/descrizione, mostra checklist di stato invece del numero).
    # Il frontend usa questo per renderizzare il Mirino nel modo giusto senza indovinare.
    # NUOVA NARRAZIONE: i principi_diretti sono SOLO i governato_da del fenomeno aperto
    # (non del contesto largo). Servono alla nuova scheda per mostrare in cima il principio
    # VERO del fenomeno, non l'aggregato del contesto. Il campo 'principi' resta per la chat.
    principi_diretti = []
    if _fen_id:
        try:
            for e in db.execute(
                "SELECT n.id, n.name FROM edges ed JOIN nodes n ON n.id=ed.to_id "
                "WHERE ed.from_id=? AND ed.relation='governato_da'", (_fen_id,)).fetchall():
                principi_diretti.append({"id": e["id"], "nome": e["name"]})
        except Exception:
            principi_diretti = []
    _tipo_fenomeno = "misurabile" if _target_num else "osservabile"
    # punto 3 frontend: il target non deve MAI essere vuoto (il Mirino sembra rotto).
    # misurabile → target_numero valorizzato; osservabile → almeno lo stato testuale.
    if _tipo_fenomeno == "osservabile" and not _target:
        # fallback: uso il target testuale del fenomeno o uno stato generico dal tipo
        _target = (_fd.get("stato") or _fd.get("descrizione_stato")
                   or "Controlla lo stato al banco (vista, tatto, olfatto)") if isinstance(_fd, dict) else \
                  "Controlla lo stato al banco (vista, tatto, olfatto)"
    # pro_locked: stesso criterio di /lezione — si basa sul piano dell'utente (dal token).
    # Free → pro_locked=true (il frontend sfoca solo numero+errori, la scienza resta visibile).
    _pro_locked = True
    try:
        _tok = (request.json or {}).get("token", "") or request.headers.get("X-Token", "")
        if _tok:
            _uid = _utente_da_token(_tok)
            if _uid and DATABASE_URL:
                _cn = _get_conn(); _cr = _cn.cursor()
                _cr.execute("SELECT piano FROM utenti WHERE id=%s", (_uid,))
                _rp = _cr.fetchone()
                _cr.close(); _release_conn(_cn)
                _pro_locked = (( _rp[0] if _rp else "free") != "pro")
    except Exception:
        _pro_locked = True  # in dubbio, sfoco (sicuro per i costi)
    connessi = _marca_navigabili(connessi)
    return jsonify({
        "titolo": n["name"],
        "pro_locked": _pro_locked,
        "trovato": [f["name"] for f in contesto["fenomeni"]],
        # niente prompt interno nella risposta pubblica (A-3, collaudo 22/12)
        "risposta": risposta,
        **({"nota": _nota_nodo["messaggio"], "codice": _nota_nodo["codice"]} if _nota_nodo else {}),
        "connessi": connessi,
        "errori": errori,
        "principi": principi,
        "tecniche": tecniche,
        "strumenti": strumenti,
        "strumento_info": strumento_info,
        "stato_fenomeno": _stato_fen,
        # dati per il form di misura:
        "id": _fen_id,
        "target": _target,
        "target_numero": _target_num,
        "unita": _unita,
        "grandezza": _grandezza,
        # nuova narrazione: tipo di fenomeno per il Mirino adattivo
        "tipo_fenomeno": _tipo_fenomeno,
        # principi SOLO del fenomeno aperto (per la nuova scheda: il principio in cima)
        "principi_diretti": principi_diretti
    })

@bp.route("/calcola", methods=["POST"])
def calcola():
    """Endpoint del motore di calcolo deterministico.
    Riceve {calcolo: str, parametri: dict, lang}, restituisce il risultato.
    Nessuna AI: il conto lo fa una formula; ogni regola dichiara da dove viene (fonte, modello o stima
    di mestiere) in regole_uniche.py (CAL18: niente più «formule verificate» come etichetta generica).
    I testi escono nella lingua chiesta dal motore stesso (tabella fissa, niente AI); la traduzione dal
    vivo resta solo come riserva per un risultato che non dichiara la sua lingua."""
    body = request.json or {}
    nome = body.get("calcolo", "").strip()
    parametri = body.get("parametri", {})
    lang = (body.get("lang") or request.args.get("lang") or "it").strip().lower()
    if not nome:
        return jsonify({"errore": "campo 'calcolo' obbligatorio"}), 400
    if lang not in ("it", "en", "es"):
        lang = "it"
    with Motore.con_lingua(lang):
        risultato = Motore.esegui(nome, parametri)
    # logging strutturato se il calcolo fallisce (osservabilità produzione)
    if isinstance(risultato, dict) and "errore" in risultato:
        try:
            from ai import log_errore_strutturato
            log_errore_strutturato("/calcola", risultato.get("errore"),
                                    {"calcolo": nome, "parametri": list(parametri.keys()) if isinstance(parametri, dict) else parametri})
        except Exception:
            pass
    # trilingue: traduco i campi utente-facing (i numeri restano invariati).
    # Chiusura bypass B4: si traduce il modello di frase senza i numeri dell'utente, dalla cache
    # quando c'è, e le traduzioni nuove passano dal limitatore (traduzioni.traduci_dict_dal_vivo).
    if (lang in ("en", "es") and isinstance(risultato, dict) and "errore" not in risultato
            and risultato.get("lingua") != lang):
        try:
            from traduzioni import traduci_dict_dal_vivo
            risultato = traduci_dict_dal_vivo(risultato, lang, campi=["interpretazione", "leva_azione", "spiegazione"])
        except Exception:
            pass
    log_evento("calcolo", nome, esito="ok" if "errore" not in risultato else "errore")
    return jsonify(risultato)
