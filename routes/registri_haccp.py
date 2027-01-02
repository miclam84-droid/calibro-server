# -*- coding: utf-8 -*-
# ============================================================
# routes/registri_haccp.py — HACCP T2: registri base (direzione HACCP v2, §2 righe 1, 3-7, 14, 15, 25;
# §6 tappa T2). Prima fetta usabile: punti di controllo del locale con la soglia e la sua fonte,
# registrazioni (temperatura, sanificazione, merce in entrata, olio di frittura, abbattimento), non
# conformità con azione correttiva e chiusura, controfirma del giorno, schermata «Oggi», PDF e CSV
# per periodo.
#
# Stessa cornice della T1 (routes/persone_locale.py), riusata e non copiata: sessione Matter
# (Authorization: Bearer), POST solo JSON dello stesso sito con X-CSRF-Token (HACCP_LOCALE_CHIAVE),
# account disattivato = 401, chi non è membro attivo del locale = 404 identico a «locale
# inesistente» (A8), membro senza il ruolo = 403, GET senza scritture (SEC-5), limiti in Postgres
# (SEC-9), nessun errore interno nelle risposte (SEC-11), senza tabelle → 503.
#
# Permessi (matrice unica qui sotto; i trigger in DB ripetono gli stessi insiemi come seconda difesa):
#   registra (e corregge con una riga nuova): titolare_osa, responsabile_haccp, operatore;
#   configura punti e soglie: titolare_osa, responsabile_haccp;
#   chiude una non conformità: titolare_osa, responsabile_haccp, operatore — ma la decisione
#     «rilasciato dopo valutazione» solo titolare o responsabile;
#   controfirma un giorno: verificatore, titolare_osa;
#   verifica la chiusura di una non conformità: verificatore, titolare_osa — mai la PERSONA che l'ha
#     chiusa, neanche con un'altra riga di appartenenza (cambio di ruolo, nuovo invito), anche nel DB;
#   legge ed esporta (PDF/CSV): ogni ruolo attivo, consulente compreso (sola lettura). Dopo la
#     chiusura del locale chi ne era titolare o responsabile HACCP in quel momento può ancora
#     ESPORTARE (solo PDF/CSV, nessuna scrittura) per 5 anni (M8) — decisione del titolare, 29/12.
#     Limite degli export: 10/ora per persona; 30/ora per locale contati solo sui ruoli senza quota
#     riservata (titolare e responsabile HACCP non ne sono mai bloccati).
#
# Regole: registro solo in aggiunta (trigger in DB, anche contro l'SQL diretto: A6, R12); una
# correzione è una riga nuova con corregge_id e motivo; ogni fuori limite apre una non conformità
# nel DB stesso (A5); doppio invio = una riga (chiave di idempotenza, A7); NaN, infinito, fuori scala,
# più di un decimale, stringhe al posto di numeri → 400 (A7, DATI-9: niente correzioni silenziose);
# ora in UTC nel DB, giorno di calendario e ore mostrate in Europe/Rome (colonna generata in DB);
# nessuna soglia senza fonte: voce della libreria T0 (haccp_libreria.py) che si applica al tipo di
# attività del locale, con le sue condizioni di validità (che cosa si misura, su quale alimento, chi è
# obbligato); un riferimento che non si applica da solo solo come scelta dell'OSA con la motivazione;
# scelta dell'OSA dichiarata con la motivazione e con che cosa si misura; altrimenti «da stabilire
# dall'OSA, con convalida» ed esito «non valutabile». Una correzione si giudica con la soglia della
# riga che corregge.
# Testi: «entro il limite del piano» / «fuori limite» / «non valutabile» (mai le parole vietate da V3).
#
# T3a (progetto T3 v2.1, §1.3 — PR-A): punto «cottura» (temperatura al CUORE, con tempo minimo facoltativo),
# temperatura di PARTENZA del raffreddamento nel limite dell'abbattitore (con la partenza la temperatura
# d'ingresso è obbligatoria e una partenza sotto la soglia dà «non valutabile», mai verde), versione del
# piano su punto e registrazione (assegnata dal DB). Due interruttori:
#  - t3a_schema(): le 7 colonne della T3a e haccp_esito2 sono nel DB (controllo ogni 5 minuti, per database).
#    Senza, la PR-A è spenta e il codice si comporta come la T2 (una POST con le funzioni nuove → 409).
#    Con, il codice LEGGE, ESPORTA e SCRIVE sempre le colonne nuove (il registro resta leggibile).
#  - HACCP_T3A_SPENTO=1 (variabile d'ambiente, giro di correzione 1 #883): con lo schema presente nasconde le
#    funzioni nuove da CONFIGURARE (niente punti cottura nuovi, niente tempo minimo o partenza da fissare,
#    niente avviso «senza partenza»), ma i registri già scritti si leggono ed esportano come prima e le
#    registrazioni sui punti già configurati seguono il limite scritto nel punto (il trigger del DB lo impone).
#    È lo «spegnimento» senza rompere il registro: dopo il primo uso il ritorno è solo in avanti (R5).
# ============================================================
import csv
import datetime as dt
import hashlib
import html
import io
import json
import math
import os
import re
import threading
import time
from decimal import Decimal, InvalidOperation

from flask import Blueprint, make_response, render_template, request

import haccp_libreria as LIB
import routes.persone_locale as PL
from errori_interni import lingua_richiesta

bp_registri_haccp = Blueprint("registri_haccp", __name__)

RUOLI = PL.RUOLI
PUO_REGISTRARE = frozenset({"titolare_osa", "responsabile_haccp", "operatore"})
PUO_CONFIGURARE = frozenset({"titolare_osa", "responsabile_haccp"})
PUO_CHIUDERE_NC = frozenset({"titolare_osa", "responsabile_haccp", "operatore"})
PUO_RILASCIARE = frozenset({"titolare_osa", "responsabile_haccp"})
PUO_CONTROFIRMARE = frozenset({"titolare_osa", "verificatore"})
PUO_VERIFICARE_NC = frozenset({"titolare_osa", "verificatore"})
# M8 (decisione del titolare, 29/12): dopo la chiusura del locale, chi aveva uno di questi ruoli al
# momento della chiusura esporta ancora i registri (sola lettura) per ANNI_EXPORT_DOPO_CHIUSURA anni
EX_CHE_ESPORTANO = frozenset({"titolare_osa", "responsabile_haccp"})
# limite degli export (secondo giro #876, P2): 10/ora per persona per tutti; in più 30/ora per locale
# contati SOLO sui ruoli fuori da questo insieme. Titolare e responsabile HACCP hanno quindi una quota
# riservata (la loro personale) che nessun altro membro può consumare.
QUOTA_RISERVATA_EXPORT = frozenset({"titolare_osa", "responsabile_haccp"})
ANNI_EXPORT_DOPO_CHIUSURA = 5

FREQUENZE = ("ogni_giorno", "al_bisogno")
FREQUENZA_PREDEFINITA = {"abbattitore": "al_bisogno", "ricevimento_merci": "al_bisogno", "cottura": "al_bisogno"}
DECISIONI = ("nessun_prodotto", "bloccato", "smaltito", "rilavorato", "reso_al_fornitore",
             "rilasciato_dopo_valutazione")
ESITI = ("entro_limite", "fuori_limite", "non_valutabile")
# scala ammessa per i valori (fuori → 400): temperature in °C, olio in % di composti polari
SCALA = {"temperatura": (-50, 150), "abbattimento": (-50, 150), "merce": (-50, 150), "olio": (0, 100),
         "cottura": (-50, 150)}
DURATA_MAX_MIN = 1440
MAX_PERIODO_GIORNI = 366
MAX_RIGHE_PERIODO = 20000
# tetto dichiarato dei file (P2-6 #876): un PDF di 3.000 registrazioni si genera in pochi secondi
# (misura nella PR); oltre, si chiede un periodo più breve. Il CSV è leggero: resta il tetto generale.
MAX_RIGHE_PDF = 3000
MAX_RIGHE_CSV = MAX_RIGHE_PERIODO
MAX_NC_APERTE = 200
_RE_CHIAVE = re.compile(r"[A-Za-z0-9_-]{16,64}")
_RE_DATA = re.compile(r"\d{4}-\d{2}-\d{2}")
_RE_IMPRONTA = re.compile(r"[0-9a-f]{64}")
FUSO = "Europe/Rome"

AVVERTENZA = ("Registro di autocontrollo generato da Matter con i dati inseriti dalle persone del locale. "
              "Matter non giudica la regolarità del locale: la responsabilità dell'autocontrollo resta "
              "dell'operatore del settore alimentare (OSA). Ogni soglia riporta la sua origine: voce della "
              "libreria con etichetta e fonte, scelta dichiarata dall'OSA (da convalidare) oppure «da stabilire "
              "dall'OSA, con convalida». Ore in Europe/Rome.")

_STATI_T2 = {"punto_disattivato": 409, "soglia_senza_fonte": 400, "gia_corretta": 409, "nc_gia_chiusa": 409,
             "chiave_usata": 409, "controfirma_cambiata": 409, "registro_vuoto": 409, "periodo_non_valido": 400,
             "riferimento_non_applicabile": 400, "misura_mancante": 400, "nc_non_chiusa": 409,
             "nc_gia_verificata": 409, "verifica_stessa_persona": 409, "periodo_troppo_grande": 400,
             # T3a (PR-A)
             "funzione_non_attiva": 409, "punto_del_piano": 409, "partenza_mancante": 400, "durata_mancante": 400}
_TESTI_T2 = {
    "punto_disattivato": {"it": "Questo punto di controllo è disattivato.", "en": "This control point is deactivated.",
                          "es": "Este punto de control está desactivado."},
    "soglia_senza_fonte": {"it": "Soglia senza fonte: scegli una voce della libreria adatta a questo punto oppure "
                                 "dichiara la scelta dell'OSA con la motivazione.",
                           "en": "Threshold without a source: pick a library entry suited to this point or declare "
                                 "the food business operator's choice with its reason.",
                           "es": "Umbral sin fuente: elige una entrada de la biblioteca adecuada para este punto o "
                                 "declara la elección del operador con su motivo."},
    "gia_corretta": {"it": "Questa registrazione è già stata corretta: correggi l'ultima correzione.",
                     "en": "This record has already been corrected: correct the latest correction.",
                     "es": "Este registro ya se corrigió: corrige la última corrección."},
    "nc_gia_chiusa": {"it": "Questa non conformità è già chiusa.", "en": "This non-conformity is already closed.",
                      "es": "Esta no conformidad ya está cerrada."},
    "chiave_usata": {"it": "Invio già usato per un'altra registrazione: ricarica la pagina.",
                     "en": "Submission already used for another record: reload the page.",
                     "es": "Envío ya usado para otro registro: recarga la página."},
    "controfirma_cambiata": {"it": "Il registro del giorno è cambiato mentre lo guardavi: ricarica e controlla di nuovo.",
                             "en": "The day's record changed while you were looking at it: reload and check again.",
                             "es": "El registro del día cambió mientras lo mirabas: recarga y revisa de nuevo."},
    "registro_vuoto": {"it": "In questo giorno non c'è nessuna registrazione da controfirmare.",
                       "en": "There is no record to countersign on this day.",
                       "es": "Este día no hay ningún registro que refrendar."},
    "periodo_non_valido": {"it": "Periodo non valido: date AAAA-MM-GG, dal ≤ al, al massimo 366 giorni, mai nel futuro.",
                           "en": "Invalid period: dates YYYY-MM-DD, from ≤ to, at most 366 days, never in the future.",
                           "es": "Periodo no válido: fechas AAAA-MM-DD, desde ≤ hasta, como máximo 366 días, nunca en el futuro."},
    "riferimento_non_applicabile": {
        "it": "Questa voce della libreria non si applica da sola al tuo tipo di attività (per esempio è un obbligo del "
              "produttore): è un riferimento. Se vuoi usarla, adottala come scelta dell'OSA, con la motivazione.",
        "en": "This library entry does not apply on its own to your type of business (for example it is a producer's "
              "obligation): it is a reference. To use it, adopt it as the operator's choice, with the reason.",
        "es": "Esta entrada de la biblioteca no se aplica sola a tu tipo de actividad (por ejemplo es una obligación del "
              "productor): es una referencia. Si quieres usarla, adóptala como elección del operador, con el motivo."},
    "misura_mancante": {"it": "Dì che cosa si misura: il prodotto con la sonda, il cuore del prodotto o l'aria "
                              "dell'apparecchio.",
                        "en": "Say what is measured: the product with the probe, the core of the product or the air "
                              "of the appliance.",
                        "es": "Indica qué se mide: el producto con la sonda, el centro del producto o el aire del "
                              "aparato."},
    "nc_non_chiusa": {"it": "Questa non conformità non è ancora chiusa: si verifica dopo la chiusura.",
                      "en": "This non-conformity is not closed yet: it is verified after closing.",
                      "es": "Esta no conformidad aún no está cerrada: se verifica después del cierre."},
    "nc_gia_verificata": {"it": "La chiusura di questa non conformità è già stata verificata.",
                          "en": "The closing of this non-conformity has already been verified.",
                          "es": "El cierre de esta no conformidad ya se ha verificado."},
    "verifica_stessa_persona": {"it": "Hai chiuso tu questa non conformità: la verifica la fa un'altra persona.",
                                "en": "You closed this non-conformity: someone else verifies it.",
                                "es": "Cerraste tú esta no conformidad: la verifica otra persona."},
    "periodo_troppo_grande": {"it": "Troppe registrazioni per un solo file (al massimo 3.000 nel PDF e 20.000 nel CSV): "
                                    "scegli un periodo più breve.",
                              "en": "Too many records for one file (at most 3,000 in the PDF and 20,000 in the CSV): "
                                    "choose a shorter period.",
                              "es": "Demasiados registros para un solo archivo (como máximo 3.000 en el PDF y 20.000 en "
                                    "el CSV): elige un periodo más corto."},
    # T3a (PR-A)
    "funzione_non_attiva": {"it": "Questa funzione non è attiva nel registro del locale.",
                            "en": "This feature is not active in the business's records.",
                            "es": "Esta función no está activa en el registro del local."},
    "punto_del_piano": {"it": "Questo punto è scritto nel piano firmato: la soglia si cambia con una nuova versione "
                              "del piano.",
                        "en": "This point is written in the signed plan: the threshold is changed with a new version "
                              "of the plan.",
                        "es": "Este punto está escrito en el plan firmado: el umbral se cambia con una nueva versión "
                              "del plan."},
    "partenza_mancante": {"it": "Scrivi anche la temperatura al cuore quando la preparazione entra nell'abbattitore: "
                                "il limite parte da lì.",
                          "en": "Also write the core temperature when the preparation goes into the blast chiller: "
                                "the limit starts from there.",
                          "es": "Escribe también la temperatura en el centro cuando la preparación entra en el "
                                "abatidor: el límite empieza ahí."},
    "durata_mancante": {"it": "Scrivi anche per quanti minuti il cuore è rimasto almeno alla temperatura minima: il "
                              "limite chiede un tempo minimo.",
                        "en": "Also write for how many minutes the core stayed at least at the minimum temperature: "
                              "the limit requires a minimum time.",
                        "es": "Escribe también cuántos minutos el centro se mantuvo al menos a la temperatura mínima: "
                              "el límite pide un tiempo mínimo."},
}

# Avvisi sempre visibili della T3a (pagina, JSON, PDF). Nessun codice della libreria nel testo.
AVVISI = {
    # R7 / B6: limite di raffreddamento senza temperatura di partenza
    "senza_partenza": {"it": "Questo limite non ha una temperatura di partenza: se una gastronorm resta fuori prima "
                             "di entrare nell'abbattitore, il registro non lo vede e può segnare «entro il limite». "
                             "Chiedi al tecnico da quale temperatura parte il limite. Per fissarla, nella soglia del "
                             "punto scegli «Scelta dell'OSA, dichiarata qui»: se oggi la soglia viene da un "
                             "riferimento della libreria, quel riferimento non resta collegato e i numeri li scrivi "
                             "tu, con la motivazione.",
                       "en": "This limit has no starting temperature: if a gastronorm pan stays out before going into "
                             "the blast chiller, the record does not see it and may show «within the limit». Ask the "
                             "food safety adviser which temperature the limit starts from. To set it, choose «Food "
                             "business operator's choice, declared here» in the point's threshold: if the threshold "
                             "now comes from a library reference, that reference is no longer linked and you write "
                             "the numbers yourself, with the reason.",
                       "es": "Este límite no tiene temperatura de partida: si una gastronorm se queda fuera antes de "
                             "entrar en el abatidor, el registro no lo ve y puede marcar «dentro del límite». Pregunta "
                             "al técnico desde qué temperatura empieza el límite. Para fijarla, en el umbral del "
                             "punto elige «Elección del operador, declarada aquí»: si hoy el umbral viene de una "
                             "referencia de la biblioteca, esa referencia deja de estar vinculada y los números los "
                             "escribes tú, con la motivación."},
    # P1-6: la misura parte sotto la soglia di partenza → «non valutabile», mai verde
    "partenza_bassa": {"it": "La misura non parte dal punto fissato nel limite: il prodotto è rimasto fuori prima "
                             "dell'abbattitore per un tempo che il registro non conosce. Esito «non valutabile».",
                       "en": "The measurement does not start from the point set in the limit: the product stayed out "
                             "before the blast chiller for a time the record does not know. Result «cannot be "
                             "assessed».",
                       "es": "La medición no parte del punto fijado en el límite: el producto se quedó fuera antes "
                             "del abatidor durante un tiempo que el registro no conoce. Resultado «no evaluable»."},
}


def avviso(codice, lang="it"):
    t = AVVISI[codice]
    return {"codice": codice, "testo": t.get(lang) or t["it"]}
PL.registra_codici(_STATI_T2, _TESTI_T2)

R = PL._Rifiuto


# ── esito rispetto alla soglia: LA regola (uguale a haccp_esito() in sql/haccp_t2_registri.sql) ──

def esito(tipo, valore, durata, eseguito, smin, smax, tempo_max, tempo_min=None, inizio=None, soglia_inizio=None):
    """entro_limite / fuori_limite / non_valutabile. Bordi compresi (valore = soglia → entro).
    Un dato o una soglia mancante non dà mai «entro» (V9). La stessa regola è installata in DB
    (haccp_esito; con la T3a haccp_esito2, che aggiunge tempo minimo della cottura e partenza del
    raffreddamento) e un vincolo CHECK rifiuta un esito diverso: la parità è provata dai test.
    Ordine: una soglia superata vince sempre (apre la non conformità); poi i dati che mancano; poi la
    partenza sotto la soglia fissata nel limite (P1-6: mai verde)."""
    if tipo == "sanificazione":
        return "entro_limite" if eseguito is True else ("fuori_limite" if eseguito is False else "non_valutabile")
    if valore is None:
        return "non_valutabile"
    if (smin is not None and valore < smin) or (smax is not None and valore > smax) or \
            (tipo == "abbattimento" and tempo_max is not None and (durata is None or durata > tempo_max)) or \
            (tipo == "cottura" and tempo_min is not None and durata is not None and durata < tempo_min):
        return "fuori_limite"
    if tipo == "abbattimento" and (smax is None or tempo_max is None or durata is None):
        return "non_valutabile"
    if tipo == "abbattimento" and soglia_inizio is not None and (inizio is None or inizio < soglia_inizio):
        return "non_valutabile"
    if tipo == "cottura" and (smin is None or (tempo_min is not None and durata is None)):
        return "non_valutabile"
    if smin is None and smax is None:
        return "non_valutabile"
    return "entro_limite"


# ── interruttore della T3a: attiva solo se il DB ha le sue colonne e haccp_esito2 ──────────────────
T3A_COLONNE = (("haccp_punto", "tempo_min_min"), ("haccp_punto", "soglia_inizio"), ("haccp_punto", "piano_versione_id"),
               ("haccp_registrazione", "valore_inizio"), ("haccp_registrazione", "soglia_inizio"),
               ("haccp_registrazione", "tempo_min_min"), ("haccp_registrazione", "piano_versione_id"))
T3A_CONTROLLO_S = 300          # scelta di progetto (v2.1 §1.3): ricontrollo ogni 5 minuti
_T3A = {}                      # dsn del database → (attiva, quando)
_T3A_LOCK = threading.Lock()


T3A_VAR_SPENTO = "HACCP_T3A_SPENTO"


def t3a_spenta():
    """Interruttore di configurazione: HACCP_T3A_SPENTO=1 (anche true/si/yes/on) nasconde le funzioni nuove."""
    return os.environ.get(T3A_VAR_SPENTO, "").strip().lower() in ("1", "true", "si", "sì", "yes", "on")


def t3a_attiva(cur):
    """Funzioni nuove della T3a da CONFIGURARE (cottura, tempo minimo, partenza, avviso «senza partenza»):
    schema T3a nel DB e HACCP_T3A_SPENTO non acceso."""
    return t3a_schema(cur) and not t3a_spenta()


def t3a_schema(cur):
    """True se la migrazione T3a è nel database (le 7 colonne e haccp_esito2). Cache per database di
    T3A_CONTROLLO_S secondi. Con lo schema il codice legge, esporta e scrive sempre le colonne nuove (anche
    con HACCP_T3A_SPENTO=1); senza, query come in T2. Ordine di ritorno (R5): prima del primo uso si ritira
    il deploy PRIMA di annullare la T3a; dopo il primo uso solo in avanti (DRY-RUN, riga «uso_t3a»)."""
    chiave = getattr(cur.connection, "dsn", "")
    ora = time.monotonic()
    with _T3A_LOCK:
        c = _T3A.get(chiave)
        if c is not None and ora - c[1] < T3A_CONTROLLO_S:
            return c[0]
    cur.execute("SELECT count(*) FROM information_schema.columns WHERE table_schema = 'public' "
                "AND (table_name, column_name) IN (" + ", ".join(["(%s, %s)"] * len(T3A_COLONNE)) + ")",
                tuple(x for c in T3A_COLONNE for x in c))
    n_col = cur.fetchone()[0]
    cur.execute("SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
                "WHERE n.nspname = 'public' AND p.proname = 'haccp_esito2'")
    attiva = n_col == len(T3A_COLONNE) and cur.fetchone()[0] == 1
    with _T3A_LOCK:
        _T3A[chiave] = (attiva, ora)
    return attiva


def t3a_azzera():
    """Dimentica il controllo (test; e dopo una migrazione lanciata a mano, se serve subito)."""
    with _T3A_LOCK:
        _T3A.clear()


# ── validazione ─────────────────────────────────────────────────────────────────────────

def numero(v, lo, hi):
    """Numero JSON finito, dentro [lo, hi], con al massimo un decimale → Decimal. Altrimenti 400.
    Una stringa, un booleano, NaN o infinito non sono numeri; 4.05 non si arrotonda (DATI-9)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise R("dati_non_validi")
    if isinstance(v, float) and not math.isfinite(v):
        raise R("dati_non_validi")
    try:
        d = Decimal(repr(v)) if isinstance(v, float) else Decimal(v)
    except (InvalidOperation, ValueError):
        raise R("dati_non_validi")
    if not d.is_finite() or d < lo or d > hi or d != d.quantize(Decimal("0.1")):
        raise R("dati_non_validi")
    return d.quantize(Decimal("0.1"))


def intero(v, lo, hi):
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise R("dati_non_validi")
    return v


def testo(v, massimo, minimo=1, facoltativo=False):
    t = PL._testo(v, massimo, facoltativo=facoltativo)
    if t is not None and len(t) < minimo:
        raise R("dati_non_validi")
    return t


def data_iso(v):
    if not isinstance(v, str) or not _RE_DATA.fullmatch(v):
        raise R("periodo_non_valido")
    try:
        return dt.date.fromisoformat(v)
    except ValueError:
        raise R("periodo_non_valido")


def _oggi_roma(cur):
    cur.execute("SELECT (now() AT TIME ZONE %s)::date", (FUSO,))
    return cur.fetchone()[0]


# ── membro, punto, soglia ───────────────────────────────────────────────────────────────

def _mie_appartenenze(cur, locale_id, uid):
    """Tutte le righe di appartenenza (attuali e passate) della PERSONA in questo locale: un cambio di
    ruolo o un nuovo invito fanno una riga nuova, ma è sempre lei (secondo giro #876, P2)."""
    cur.execute("SELECT id FROM locale_membro WHERE locale_id = %s AND user_id = %s", (int(locale_id), int(uid)))
    return {r[0] for r in cur.fetchall()}


def _membro(cur, locale_id, uid):
    """(membro_id, ruolo) dell'account nel locale; altrimenti 404 identico a «locale inesistente».
    Il filtro su locale_id È l'isolamento fra locali (A8)."""
    cur.execute("SELECT id, ruolo FROM locale_membro WHERE locale_id = %s AND user_id = %s AND stato = 'attivo'",
                (int(locale_id), int(uid)))
    r = cur.fetchone()
    if r is None:
        raise R("non_trovato")
    return r[0], r[1]


def _soglia(tipo, s, membro_id, tipo_attivita, t3a=False):
    """Colonne della soglia di un punto dal corpo della richiesta. V1: libreria (voce adottabile per
    questo tipo che si applica al tipo di attività del locale, con la sua fonte e le sue condizioni di
    validità), riferimento della libreria adottato dall'OSA (voce che NON si applica da sola: con la
    motivazione), scelta dell'OSA con motivazione e con che cosa si misura; «da stabilire» senza numeri.
    T3a (R2): restituisce SEMPRE anche tempo_min_min e soglia_inizio (NULL quando non servono), così
    cambiare origine o tipo le azzera. Cottura: solo scelta dell'OSA con la temperatura minima al cuore
    («min») e il tempo minimo facoltativo; abbattitore: partenza («inizio») facoltativa, solo scelta
    dell'OSA, al cuore, sopra la temperatura finale (R4). Senza la T3a nel DB → 409."""
    vuota = {"soglia_origine": "da_stabilire", "soglia_min": None, "soglia_max": None, "tempo_max_min": None,
             "libreria_voce": None, "fonte_testo": None, "motivazione_osa": None, "soglia_da": None,
             "misura": None, "contesto_testo": None, "tempo_min_min": None, "soglia_inizio": None}
    if tipo in LIB.TIPI_T3A and not t3a:
        raise R("funzione_non_attiva")
    if isinstance(s, dict) and (s.get("tempo_min_min") is not None or s.get("inizio") is not None):
        if not t3a:
            raise R("funzione_non_attiva")
        if s.get("origine") != "scelta_osa":
            raise R("dati_non_validi")         # tempo minimo e partenza: solo scelta dell'OSA (V1)
    if tipo == "sanificazione":
        if s not in (None, {}) and not (isinstance(s, dict) and s.get("origine") == "non_applicabile"):
            raise R("dati_non_validi")
        return dict(vuota, soglia_origine="non_applicabile")
    if s is None:
        return vuota
    if not isinstance(s, dict):
        raise R("dati_non_validi")
    origine = s.get("origine")
    if origine == "da_stabilire":
        return vuota
    if origine in ("libreria", "riferimento_osa"):
        voce = s.get("voce")
        try:
            trovata = LIB.soglia_da_voce(tipo, voce, tipo_attivita=tipo_attivita) if isinstance(voce, str) else None
        except LIB.LibreriaNonValida:
            raise R("servizio_non_disponibile")
        if trovata is None:
            raise R("soglia_senza_fonte")
        mot = None
        if origine == "libreria":
            if not trovata["applicabile"]:
                raise R("riferimento_non_applicabile")     # P1 #876: mai «LEGGE» fuori dal suo ambito
        else:
            if trovata["applicabile"]:
                raise R("dati_non_validi")                 # si applica da sola: è una voce, non un riferimento
            mot = s.get("motivazione")
            if not isinstance(mot, str) or len(mot.strip()) < 3:
                raise R("soglia_senza_fonte")
            mot = testo(mot, 300, minimo=3)
        return dict(vuota, soglia_origine=origine, soglia_min=_dec(trovata["min"]), soglia_max=_dec(trovata["max"]),
                    libreria_voce=voce, fonte_testo=trovata["fonte"], motivazione_osa=mot, soglia_da=membro_id,
                    misura=trovata["misura"], contesto_testo=trovata["contesto"])
    if origine == "scelta_osa":
        mot = s.get("motivazione")
        if not isinstance(mot, str) or len(mot.strip()) < 3:
            raise R("soglia_senza_fonte")
        mot = testo(mot, 300, minimo=3)
        ammesse = LIB.MISURE_PER_TIPO[tipo]
        misura = s.get("misura", ammesse[0] if len(ammesse) == 1 else None)
        if misura not in ammesse:
            raise R("misura_mancante")
        lo, hi = SCALA[LIB.TIPI_PUNTO[tipo]["registrazione"]]
        smin = numero(s["min"], lo, hi) if s.get("min") is not None else None
        smax = numero(s["max"], lo, hi) if s.get("max") is not None else None
        tmax = intero(s["tempo_max_min"], 1, DURATA_MAX_MIN) if s.get("tempo_max_min") is not None else None
        tmin = intero(s["tempo_min_min"], 1, DURATA_MAX_MIN) if s.get("tempo_min_min") is not None else None
        inizio = numero(s["inizio"], lo, hi) if s.get("inizio") is not None else None
        if tmax is not None and tipo != "abbattitore":
            raise R("dati_non_validi")
        if tmin is not None and tipo != "cottura":
            raise R("dati_non_validi")
        if inizio is not None and (tipo != "abbattitore" or misura != "cuore"):
            raise R("dati_non_validi")           # R4: la partenza è una temperatura al cuore dell'abbattitore
        if tipo == "abbattitore" and (smax is None or tmax is None or smin is not None):
            raise R("soglia_senza_fonte")   # serve la temperatura finale massima E il tempo massimo
        if inizio is not None and inizio <= smax:
            raise R("dati_non_validi")           # la partenza sta sopra la temperatura finale
        if tipo == "cottura" and (smin is None or smax is not None):
            raise R("soglia_senza_fonte")   # la cottura ha una temperatura MINIMA al cuore
        if tipo != "abbattitore" and smin is None and smax is None:
            raise R("soglia_senza_fonte")
        if smin is not None and smax is not None and smin > smax:
            raise R("dati_non_validi")
        return dict(vuota, soglia_origine="scelta_osa", soglia_min=smin, soglia_max=smax, tempo_max_min=tmax,
                    motivazione_osa=mot, soglia_da=membro_id, misura=misura, tempo_min_min=tmin, soglia_inizio=inizio)
    raise R("dati_non_validi")


def _utc(t):
    """Istante in UTC esplicito nel JSON (il DB conserva timestamptz; la vista usa Europe/Rome)."""
    return t.astimezone(dt.timezone.utc).isoformat() if t else None


def _dec(v):
    return None if v is None else Decimal(str(v)).quantize(Decimal("0.1"))


def _num(v):
    """Decimal → float per il JSON (un decimale), None resta None."""
    return None if v is None else float(v)


_COL_PUNTO = ("id, tipo, nome, frequenza, soglia_origine, soglia_min, soglia_max, tempo_max_min, libreria_voce, "
              "fonte_testo, motivazione_osa, soglia_il, creato_il, disattivato_il, misura, contesto_testo")
# T3a: tre colonne in coda (16 tempo minimo, 17 partenza, 18 versione del piano); senza la T3a, NULL
_COL_PUNTO_T3A = ", tempo_min_min, soglia_inizio, piano_versione_id"
_COL_PUNTO_SENZA = ", NULL::integer, NULL::numeric, NULL::bigint"


def _col_punto(t3a):
    return _COL_PUNTO + (_COL_PUNTO_T3A if t3a else _COL_PUNTO_SENZA)


def _soglia_di(r):
    """La soglia di una riga di punto, nell'ordine delle colonne di haccp_registrazione: origine, min, max,
    tempo, voce, fonte, motivazione, misura, contesto, tempo minimo, partenza (le ultime due: T3a)."""
    return (r[4], r[5], r[6], r[7], r[8], r[9], r[10], r[14], r[15], r[16], r[17])


def _testo_misura(misura, lang="it"):
    return LIB.testo_misura(misura, lang) if misura else None


def _rif(voce, tipo_attivita, lang):
    """Il riferimento della voce di una soglia, dall'UNICA funzione che lo rende (LIB.riferimento):
    valore, natura, vigenza, alimento, misura, obbligato, ambito e fonte. None senza voce."""
    if not voce:
        return None
    try:
        return LIB.riferimento(voce, tipo_attivita, lang)
    except LIB.LibreriaNonValida:
        raise R("servizio_non_disponibile")


def _avvisi_punto(r, t3a, lang):
    """R7 / B6: un limite di raffreddamento (abbattitore con una soglia) senza partenza → avviso sempre
    visibile. Solo con la T3a attiva (senza, la partenza non si può fissare)."""
    if t3a and r[1] == "abbattitore" and r[4] not in ("da_stabilire", "non_applicabile") and r[17] is None:
        return [avviso("senza_partenza", lang)]
    return []


def _punto_json(r, tipo_attivita=None, lang="it", t3a=False):
    tipo = r[1]
    conf = LIB.TIPI_PUNTO[tipo]
    origine = r[4]
    # difesa in lettura: una voce «libreria» fuori dal suo ambito (possibile solo con SQL diretto) non si
    # mostra mai come «LEGGE»: si segnala come riferimento non applicabile
    applicabile = None
    if origine in ("libreria", "riferimento_osa"):
        applicabile = origine == "libreria" and LIB.applicabile(r[8], tipo_attivita)
    return {"id": r[0], "tipo": tipo, "nome": r[2], "frequenza": r[3], "registrazione": conf["registrazione"],
            "attivo": r[13] is None,
            "soglia": {"origine": origine, "min": _num(r[5]), "max": _num(r[6]), "tempo_max_min": r[7],
                       "unita": conf["unita"], "voce": r[8], "motivazione": r[10],
                       "misura": r[14], "testo_misura": _testo_misura(r[14], lang),
                       "riferimento": _rif(r[8], tipo_attivita, lang), "applicabile": applicabile,
                       "scelta_il": _utc(r[11]), "da_stabilire": origine == "da_stabilire",
                       "testo_da_stabilire": LIB.DA_STABILIRE if origine == "da_stabilire" else None,
                       "tempo_min_min": r[16], "inizio": _num(r[17])},
            "piano_versione_id": r[18], "avvisi": _avvisi_punto(r, t3a, lang)}


def _punto(cur, locale_id, punto_id, blocca=None):
    cur.execute("SELECT " + _col_punto(t3a_schema(cur)) + " FROM haccp_punto WHERE id = %s AND locale_id = %s"
                + {"update": " FOR UPDATE", "share": " FOR SHARE"}.get(blocca, ""), (int(punto_id), int(locale_id)))
    r = cur.fetchone()
    if r is None:
        raise R("non_trovato")                 # punto di un altro locale: come inesistente
    return r


# ── chi ha fatto cosa (mai l'email intera) ──────────────────────────────────────────────

def _chi(ruolo, email):
    return {"ruolo": ruolo, "email_mascherata": PL.maschera_email(email) if email else None,
            "account_cancellato": email is None}


# ── il registro di un periodo: UNA funzione per pagina, JSON, PDF e CSV (A9) ─────────────

_SQL_REG = """
    SELECT r.id, r.punto_id, p.nome, p.tipo, r.tipo, r.registrata_il, r.giorno,
           to_char(r.registrata_il AT TIME ZONE 'Europe/Rome', 'YYYY-MM-DD HH24:MI'),
           r.valore, r.durata_min, r.eseguito, r.merce_esito, r.olio_azione, r.prodotto, r.fornitore, r.lotto,
           r.nota, r.soglia_origine, r.soglia_min, r.soglia_max, r.tempo_max_min, r.libreria_voce, r.fonte_testo,
           r.motivazione_osa, r.esito, r.corregge_id, r.motivo_correzione, r.membro_id, m.ruolo, u.email,
           (SELECT c.id FROM haccp_registrazione c WHERE c.corregge_id = r.id), n.id, r.misura, r.contesto_testo{t3a}
      FROM haccp_registrazione r
      JOIN haccp_punto p ON p.id = r.punto_id
      JOIN locale_membro m ON m.id = r.membro_id
      LEFT JOIN utenti u ON u.id = m.user_id
      LEFT JOIN haccp_nc n ON n.registrazione_id = r.id
     WHERE r.locale_id = %s AND {filtro}
     ORDER BY r.registrata_il, r.id
     LIMIT %s"""

_SQL_NC = """
    SELECT n.id, n.registrazione_id, n.aperta_il, to_char(n.aperta_il AT TIME ZONE 'Europe/Rome', 'YYYY-MM-DD HH24:MI'),
           c.chiusa_il, to_char(c.chiusa_il AT TIME ZONE 'Europe/Rome', 'YYYY-MM-DD HH24:MI'),
           c.azione_correttiva, c.decisione_prodotto, c.quantita, c.membro_id, cm.ruolo, cu.email,
           p.nome, r.tipo, r.valore, r.durata_min, r.eseguito, r.merce_esito, r.prodotto, r.fornitore,
           r.soglia_min, r.soglia_max, r.tempo_max_min, r.soglia_origine, r.giorno, r.esito, p.tipo,
           v.verificata_il, to_char(v.verificata_il AT TIME ZONE 'Europe/Rome', 'YYYY-MM-DD HH24:MI'), v.nota,
           v.membro_id, vm.ruolo, vu.email, r.misura{t3a}
      FROM haccp_nc n
      JOIN haccp_registrazione r ON r.id = n.registrazione_id
      JOIN haccp_punto p ON p.id = r.punto_id
      LEFT JOIN haccp_nc_chiusura c ON c.nc_id = n.id
      LEFT JOIN locale_membro cm ON cm.id = c.membro_id
      LEFT JOIN utenti cu ON cu.id = cm.user_id
      LEFT JOIN haccp_nc_verifica v ON v.nc_id = n.id
      LEFT JOIN locale_membro vm ON vm.id = v.membro_id
      LEFT JOIN utenti vu ON vu.id = vm.user_id
     WHERE n.locale_id = %s AND {filtro}
     ORDER BY n.id {ordine}
     LIMIT %s"""


# T3a: colonne in coda alla registrazione (34 partenza misurata, 35 partenza del limite, 36 tempo minimo,
# 37 versione del piano) e alla non conformità (34 partenza misurata, 35 partenza del limite, 36 tempo minimo)
_REG_T3A = ", r.valore_inizio, r.soglia_inizio, r.tempo_min_min, r.piano_versione_id"
_REG_SENZA = ", NULL::numeric, NULL::numeric, NULL::integer, NULL::bigint"
_NC_T3A = ", r.valore_inizio, r.soglia_inizio, r.tempo_min_min"
_NC_SENZA = ", NULL::numeric, NULL::numeric, NULL::integer"


def _sql_reg(cur, filtro):
    return _SQL_REG.format(filtro=filtro, t3a=_REG_T3A if t3a_schema(cur) else _REG_SENZA)


def _sql_nc(cur, filtro, ordine):
    return _SQL_NC.format(filtro=filtro, ordine=ordine, t3a=_NC_T3A if t3a_schema(cur) else _NC_SENZA)


def _avvisi_reg(tipo, esito_r, inizio, soglia_inizio, lang):
    """P1-6: una misura che parte sotto la soglia di partenza è «non valutabile», con il suo avviso."""
    if tipo == "abbattimento" and esito_r == "non_valutabile" and soglia_inizio is not None and \
            (inizio is None or inizio < soglia_inizio):
        return [avviso("partenza_bassa", lang)]
    return []


def _reg_json(r, tipo_attivita=None, lang="it"):
    tipo_punto = r[3]
    return {"id": r[0], "punto_id": r[1], "punto": r[2], "tipo_punto": tipo_punto, "tipo": r[4],
            "registrata_il": _utc(r[5]), "giorno": r[6].isoformat(), "ora_locale": r[7],
            "valore": _num(r[8]), "unita": LIB.TIPI_PUNTO[tipo_punto]["unita"], "durata_min": r[9],
            "eseguito": r[10], "merce_esito": r[11], "olio_azione": r[12], "prodotto": r[13], "fornitore": r[14],
            "lotto": r[15], "nota": r[16],
            "soglia": {"origine": r[17], "min": _num(r[18]), "max": _num(r[19]), "tempo_max_min": r[20],
                       "voce": r[21], "motivazione": r[23], "misura": r[32],
                       "testo_misura": _testo_misura(r[32], lang), "riferimento": _rif(r[21], tipo_attivita, lang),
                       "tempo_min_min": r[36], "inizio": _num(r[35])},
            "esito": r[24], "corregge_id": r[25], "motivo_correzione": r[26], "membro_id": r[27],
            "chi": _chi(r[28], r[29]), "corretta_da": r[30], "nc_id": r[31],
            "valore_inizio": _num(r[34]), "piano_versione_id": r[37],
            "avvisi": _avvisi_reg(r[4], r[24], r[34], r[35], lang)}


def _nc_json(r):
    chiusa = r[4] is not None
    return {"id": r[0], "registrazione_id": r[1], "aperta_il": _utc(r[2]), "aperta_ora_locale": r[3],
            "stato": "chiusa" if chiusa else "aperta", "chiusa_il": _utc(r[4]), "chiusa_ora_locale": r[5],
            "azione_correttiva": r[6], "decisione_prodotto": r[7], "quantita": r[8],
            "chiusa_da_membro": r[9], "chiusa_da": _chi(r[10], r[11]) if chiusa else None,
            "punto": r[12], "tipo": r[13], "valore": _num(r[14]), "durata_min": r[15], "eseguito": r[16],
            "merce_esito": r[17], "prodotto": r[18], "fornitore": r[19],
            "soglia": {"min": _num(r[20]), "max": _num(r[21]), "tempo_max_min": r[22], "origine": r[23],
                       "misura": r[33], "inizio": _num(r[35]), "tempo_min_min": r[36]},
            "valore_inizio": _num(r[34]),
            "giorno": r[24].isoformat(), "esito": r[25], "unita": LIB.TIPI_PUNTO[r[26]]["unita"],
            # verifica della chiusura (HACCP-7): chi, quando; mai chi ha chiuso
            "verificata": r[27] is not None, "verificata_il": _utc(r[27]), "verificata_ora_locale": r[28],
            "verifica_nota": r[29], "verificata_da_membro": r[30],
            "verificata_da": _chi(r[31], r[32]) if r[27] is not None else None}


def _canonico(v):
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, (dt.datetime, dt.date)):
        return v.isoformat()
    return v


def impronta(locale_id, dal, al, righe_reg, righe_nc):
    """SHA-256 della forma canonica del registro del periodo (righe di DB, non testi tradotti né
    email: la cancellazione di un account non cambia l'impronta). Uguale in pagina, JSON, PDF e CSV.
    Come le controfirme, le verifiche delle chiusure NON entrano nell'impronta: sono firme SUL
    registro (una verifica non rende «vecchia» la controfirma del giorno)."""
    # T3a: le colonne nuove entrano SOLO quando non sono tutte NULL, così l'impronta dei giorni già
    # controfirmati non cambia (una riga T2 ha la stessa forma canonica di prima)
    reg = [[_canonico(x) for x in (r[0], r[1], r[4], r[5].astimezone(dt.timezone.utc), r[6], r[8], r[9], r[10], r[11],
                                   r[12], r[13], r[14], r[15], r[16], r[17], r[18], r[19], r[20], r[21], r[22], r[23],
                                   r[24], r[25], r[26], r[27], r[32], r[33])]
           + ([{"t3a": [_canonico(x) for x in r[34:38]]}] if any(x is not None for x in r[34:38]) else [])
           for r in righe_reg]
    nc = [[_canonico(x) for x in (r[0], r[1], r[2].astimezone(dt.timezone.utc),
                                  r[4].astimezone(dt.timezone.utc) if r[4] else None, r[6], r[7], r[8], r[9])]
          for r in righe_nc]
    corpo = json.dumps({"versione": "registro-haccp-t2/v2", "locale": int(locale_id), "dal": dal.isoformat(),
                        "al": al.isoformat(), "registrazioni": reg, "non_conformita": nc},
                       sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(corpo.encode("utf-8")).hexdigest()


def registro(cur, locale_id, dal, al, massimo=MAX_RIGHE_PERIODO, lang=None):
    """Registrazioni, non conformità e controfirme del periodo [dal, al] (giorni di Europe/Rome).
    Più di `massimo` registrazioni → 400 «periodo_troppo_grande» (tetto dichiarato). I riferimenti
    della libreria nella lingua `lang` (quella della richiesta, se non indicata)."""
    lang = lang or lingua_richiesta()
    att = _locale_attivita(cur, locale_id)
    cur.execute(_sql_reg(cur, "r.giorno BETWEEN %s AND %s"), (int(locale_id), dal, al, massimo + 1))
    righe = cur.fetchall()
    if len(righe) > massimo:
        raise R("periodo_troppo_grande")
    cur.execute(_sql_nc(cur, "r.giorno BETWEEN %s AND %s", "ASC"),
                (int(locale_id), dal, al, MAX_RIGHE_PERIODO + 1))
    nc = cur.fetchall()
    cur.execute("SELECT f.giorno, f.firmata_il, to_char(f.firmata_il AT TIME ZONE 'Europe/Rome', 'YYYY-MM-DD HH24:MI'), "
                "f.impronta, f.n_registrazioni, f.n_nc, f.membro_id, m.ruolo, u.email FROM haccp_controfirma f "
                "JOIN locale_membro m ON m.id = f.membro_id LEFT JOIN utenti u ON u.id = m.user_id "
                "WHERE f.locale_id = %s AND f.giorno BETWEEN %s AND %s ORDER BY f.giorno, f.id",
                (int(locale_id), dal, al))
    firme = [{"giorno": f[0].isoformat(), "firmata_il": _utc(f[1]), "ora_locale": f[2], "impronta": f[3],
              "n_registrazioni": f[4], "n_nc": f[5], "membro_id": f[6], "chi": _chi(f[7], f[8])}
             for f in cur.fetchall()]
    return {"dal": dal.isoformat(), "al": al.isoformat(), "impronta": impronta(locale_id, dal, al, righe, nc),
            "registrazioni": [_reg_json(r, att, lang) for r in righe], "non_conformita": [_nc_json(r) for r in nc],
            "controfirme": firme}


def _impronta_giorno(firme_giorno, imp):
    for f in firme_giorno:
        f["copre_il_registro_attuale"] = f["impronta"] == imp
    return firme_giorno


def _periodo():
    dal, al = data_iso(request.args.get("dal")), data_iso(request.args.get("al"))
    if al < dal or (al - dal).days > MAX_PERIODO_GIORNI - 1:
        raise R("periodo_non_valido")
    return dal, al


def _locale_attivita(cur, locale_id):
    cur.execute("SELECT tipo_attivita FROM locale WHERE id = %s", (int(locale_id),))
    r = cur.fetchone()
    return r[0] if r else None


def _locale(cur, locale_id):
    cur.execute("SELECT id, nome, indirizzo, tipo_attivita FROM locale WHERE id = %s", (int(locale_id),))
    l = cur.fetchone()
    if l is None:
        raise R("non_trovato")
    return {"id": l[0], "nome": l[1], "indirizzo": l[2], "tipo_attivita": l[3]}


def permessi_di(ruolo):
    return {"registra": ruolo in PUO_REGISTRARE, "configura": ruolo in PUO_CONFIGURARE,
            "chiude_nc": ruolo in PUO_CHIUDERE_NC, "rilascia": ruolo in PUO_RILASCIARE,
            "controfirma": ruolo in PUO_CONTROFIRMARE, "verifica_nc": ruolo in PUO_VERIFICARE_NC,
            "esporta": ruolo in RUOLI}


# ── GET ────────────────────────────────────────────────────────────────────────────────

def _oggi(cur, uid, sessione, locale_id):
    mid, ruolo = _membro(cur, locale_id, uid)
    oggi = _oggi_roma(cur)
    giorno = data_iso(request.args["giorno"]) if request.args.get("giorno") else oggi
    if giorno > oggi:
        raise R("periodo_non_valido")
    loc = _locale(cur, locale_id)
    t3a = t3a_attiva(cur)
    cur.execute("SELECT " + _col_punto(t3a_schema(cur)) + " FROM haccp_punto WHERE locale_id = %s AND disattivato_il IS NULL "
                "ORDER BY id LIMIT 500", (int(locale_id),))
    punti = [_punto_json(r, loc["tipo_attivita"], lingua_richiesta(), t3a) for r in cur.fetchall()]
    dati = registro(cur, locale_id, giorno, giorno)
    per_punto = {}
    for r in dati["registrazioni"]:
        per_punto.setdefault(r["punto_id"], []).append(r)
    for p in punti:
        p["registrazioni"] = per_punto.get(p["id"], [])
        p["stato"] = "fatto" if p["registrazioni"] else ("da_fare" if p["frequenza"] == "ogni_giorno" else "al_bisogno")
    cur.execute(_sql_nc(cur, "NOT EXISTS (SELECT 1 FROM haccp_nc_chiusura x WHERE x.nc_id = n.id)", "DESC"),
                (int(locale_id), MAX_NC_APERTE))
    aperte = [_nc_json(r) for r in cur.fetchall()]
    da_verificare = []
    if ruolo in PUO_VERIFICARE_NC:
        cur.execute(_sql_nc(cur, "c.id IS NOT NULL AND v.id IS NULL", "DESC"),
                    (int(locale_id), MAX_NC_APERTE))
        da_verificare = [_nc_json(r) for r in cur.fetchall()]
    mie = _mie_appartenenze(cur, locale_id, uid)
    for n in da_verificare:
        n["chiusa_da_te"] = n["chiusa_da_membro"] in mie          # la persona, anche con un altro ruolo
    firme = _impronta_giorno(dati["controfirme"], dati["impronta"])
    for f in firme:
        f["mia"] = f["membro_id"] in mie
    return {"locale": loc, "ruolo": ruolo, "mio_membro_id": mid, "permessi": permessi_di(ruolo),
            "attivita": list(LIB.attivita_del_locale(loc["tipo_attivita"])), "nc_da_verificare": da_verificare,
            "giorno": giorno.isoformat(), "oggi": giorno == oggi, "fuso": FUSO, "punti": punti,
            "da_fare": sum(1 for p in punti if p["stato"] == "da_fare"),
            "registrazioni_del_giorno": len(dati["registrazioni"]), "impronta_giorno": dati["impronta"],
            "nc_del_giorno": len(dati["non_conformita"]), "nc_aperte": aperte,
            "controfirme": firme, "csrf": PL.csrf_per(uid, sessione), "avvertenza": AVVERTENZA,
            "t3a": t3a, "tipi_attivi": _tipi_attivi(t3a)}


@bp_registri_haccp.route("/v1/locali/<int:locale_id>/haccp/oggi", methods=["GET"])
def oggi(locale_id):
    """Schermata «Oggi»: punti attivi con la soglia e la sua fonte, cosa è da fare oggi (Europe/Rome),
    registrazioni del giorno, non conformità aperte, controfirme. ?giorno=AAAA-MM-GG per un giorno passato."""
    return PL._lettura(_oggi, locale_id)


def _tipi_attivi(t3a):
    """Tipi di punto che si possono creare: senza la T3a nel DB, niente cottura (interruttore)."""
    return [t for t in LIB.TIPI_PUNTO if t3a or t not in LIB.TIPI_T3A]


def _libreria(cur, uid, sessione, locale_id):
    _membro(cur, locale_id, uid)
    try:
        out = LIB.opzioni(tipo_attivita=_locale_attivita(cur, locale_id), lang=lingua_richiesta())
    except LIB.LibreriaNonValida:
        raise R("servizio_non_disponibile")
    # interruttore della T3a: la pagina offre solo i tipi attivi, e la partenza del raffreddamento solo con la T3a
    t3a = t3a_attiva(cur)
    attivi = _tipi_attivi(t3a)
    for t, conf in out["tipi"].items():
        conf["attivo"] = t in attivi
    out["t3a"] = t3a
    out["tipi_attivi"] = attivi
    return out


@bp_registri_haccp.route("/v1/locali/<int:locale_id>/haccp/libreria", methods=["GET"])
def libreria(locale_id):
    """Voci della libreria T0 adottabili come soglia per tipo di punto (con le condizioni di validità e se
    si applicano al tipo di attività del locale), e voci di riferimento."""
    return PL._lettura(_libreria, locale_id)


def _registro_get(cur, uid, sessione, locale_id):
    _membro(cur, locale_id, uid)
    dal, al = _periodo()
    out = registro(cur, locale_id, dal, al)
    out["locale"] = _locale(cur, locale_id)
    out["avvertenza"] = AVVERTENZA
    return out


@bp_registri_haccp.route("/v1/locali/<int:locale_id>/haccp/registro", methods=["GET"])
def registro_periodo(locale_id):
    """Registro del periodo ?dal=&al= (giorni di Europe/Rome, ≤ 366) in JSON, con l'impronta."""
    return PL._lettura(_registro_get, locale_id)


def _ex_che_esporta(cur, locale_id, uid):
    """M8 — decisione del titolare, 29/12 (raccomandazione della revisione interna #876, P2-7).
    Locale CHIUSO da meno di 5 anni e l'account ne era titolare o responsabile HACCP al momento della
    chiusura (appartenenza chiusa con stato 'locale_chiuso'): può ancora esportare i registri (PDF/CSV,
    sola lettura). Nessun'altra rotta lo ammette: niente lettura in pagina, niente scritture.
    (membro_id, ruolo) oppure 404 identico a «locale inesistente»."""
    cur.execute("SELECT m.id, m.ruolo FROM locale_membro m JOIN locale l ON l.id = m.locale_id "
                "WHERE m.locale_id = %s AND m.user_id = %s AND m.stato = 'locale_chiuso' "
                "AND m.ruolo = ANY(%s) AND l.chiuso_il IS NOT NULL "
                "AND l.chiuso_il > now() - make_interval(years => %s) ORDER BY m.id DESC LIMIT 1",
                (int(locale_id), int(uid), sorted(EX_CHE_ESPORTANO), ANNI_EXPORT_DOPO_CHIUSURA))
    r = cur.fetchone()
    if r is None:
        raise R("non_trovato")
    return r[0], r[1]


def _chi_esporta(cur, locale_id, uid):
    """Membro attivo (ogni ruolo) oppure ex titolare/responsabile di un locale chiuso (M8)."""
    try:
        return _membro(cur, locale_id, uid)
    except PL._Rifiuto as r:
        if r.codice != "non_trovato":
            raise
    return _ex_che_esporta(cur, locale_id, uid)


def _consuma_export(cur, locale_id, uid, ruolo):
    """Limite di frequenza degli export (SEC-9; P2-6 #876 e secondo giro): prima il tetto della PERSONA
    («espersona», per account), poi, solo per i ruoli senza quota riservata, il tetto del LOCALE
    («esporta»). Lo stesso UPSERT atomico dei limiti della T1 (locale_limiti, limite dentro l'UPSERT;
    oltre → 429 senza incremento), sempre nello stesso ordine (niente stallo fra richieste). Se il
    secondo rifiuta, la transazione si annulla e nemmeno il primo conta (db.connessione fa rollback).
    È l'unica scrittura di questi GET, confermata in una transazione propria prima di leggere il
    registro: i registri non si toccano."""
    cur.execute("SET LOCAL lock_timeout = '5s'")
    PL._consuma(cur, "espersona", int(uid))
    if ruolo not in QUOTA_RISERVATA_EXPORT:
        PL._consuma(cur, "esporta", int(locale_id))
    cur.connection.commit()


def _esporta(formato):
    def corpo(cur, uid, sessione, locale_id):
        _mid, ruolo = _chi_esporta(cur, locale_id, uid)
        dal, al = _periodo()
        _consuma_export(cur, locale_id, uid, ruolo)
        dati = registro(cur, locale_id, dal, al, MAX_RIGHE_PDF if formato == "pdf" else MAX_RIGHE_CSV, lang="it")
        loc = _locale(cur, locale_id)
        t3a = t3a_attiva(cur)
        cur.execute("SELECT " + _col_punto(t3a_schema(cur)) + " FROM haccp_punto WHERE locale_id = %s ORDER BY id LIMIT 500",
                    (int(locale_id),))
        punti = [_punto_json(r, loc["tipo_attivita"], "it", t3a) for r in cur.fetchall()]
        cur.execute("SELECT to_char(now() AT TIME ZONE 'Europe/Rome', 'YYYY-MM-DD HH24:MI')")
        generato = cur.fetchone()[0]
        nome = "registro-haccp-%d-%s-%s.%s" % (int(locale_id), dal.isoformat(), al.isoformat(), formato)
        if formato == "pdf":
            r = make_response(pdf(loc, dati, punti, generato))
            r.headers["Content-Type"] = "application/pdf"
        else:
            r = make_response(csv_registro(loc, dati, generato))
            r.headers["Content-Type"] = "text/csv; charset=utf-8"
        r.headers["Content-Disposition"] = 'attachment; filename="%s"' % nome
        r.headers["X-Registro-Impronta"] = dati["impronta"]
        r.headers["X-Content-Type-Options"] = "nosniff"
        return r
    return corpo


@bp_registri_haccp.route("/v1/locali/<int:locale_id>/haccp/export.pdf", methods=["GET"])
def esporta_pdf(locale_id):
    """PDF del registro del periodo: avvertenza e impronta su ogni pagina, fonte e condizioni di validità
    di ogni soglia. Al massimo MAX_RIGHE_PDF registrazioni; limite di frequenza per locale."""
    return PL._lettura(_esporta("pdf"), locale_id)


@bp_registri_haccp.route("/v1/locali/<int:locale_id>/haccp/export.csv", methods=["GET"])
def esporta_csv(locale_id):
    """CSV del registro del periodo (= + - @ neutralizzati nei testi, HACCP-7)."""
    return PL._lettura(_esporta("csv"), locale_id)


def _locali_chiusi(cur, uid, sessione):
    """M8 — decisione del titolare, 29/12: locali chiusi di cui l'account era titolare o responsabile
    HACCP alla chiusura, con la data fino a cui può esportarne i registri."""
    cur.execute("SELECT DISTINCT ON (l.id) l.id, l.nome, l.chiuso_il, m.ruolo, "
                "to_char((l.chiuso_il + make_interval(years => %s)) AT TIME ZONE 'Europe/Rome', 'YYYY-MM-DD') "
                "FROM locale_membro m JOIN locale l ON l.id = m.locale_id "
                "WHERE m.user_id = %s AND m.stato = 'locale_chiuso' AND m.ruolo = ANY(%s) "
                "AND l.chiuso_il IS NOT NULL AND l.chiuso_il > now() - make_interval(years => %s) "
                "ORDER BY l.id, m.id DESC LIMIT 100",
                (ANNI_EXPORT_DOPO_CHIUSURA, int(uid), sorted(EX_CHE_ESPORTANO), ANNI_EXPORT_DOPO_CHIUSURA))
    return {"locali_chiusi": [{"id": r[0], "nome": r[1], "chiuso_il": _utc(r[2]), "ruolo": r[3],
                               "esportabile_fino_al": r[4]} for r in cur.fetchall()],
            "anni_dopo_la_chiusura": ANNI_EXPORT_DOPO_CHIUSURA}


@bp_registri_haccp.route("/v1/haccp/locali-chiusi", methods=["GET"])
def locali_chiusi():
    """Locali chiusi i cui registri l'account può ancora esportare (M8, sola lettura)."""
    return PL._lettura(_locali_chiusi)


# ── POST: punti ────────────────────────────────────────────────────────────────────────

def _crea_punto(cur, uid, d, locale_id):
    mid, ruolo = _membro(cur, locale_id, uid)
    if ruolo not in PUO_CONFIGURARE:
        raise R("ruolo_insufficiente")
    tipo = d.get("tipo")
    if tipo not in LIB.TIPI_PUNTO:
        raise R("dati_non_validi")
    nome = testo(d.get("nome"), 80)
    freq = d.get("frequenza", FREQUENZA_PREDEFINITA.get(tipo, "ogni_giorno"))
    if freq not in FREQUENZE:
        raise R("dati_non_validi")
    attivita = _locale_attivita(cur, locale_id)
    t3a, schema = t3a_attiva(cur), t3a_schema(cur)
    s = _soglia(tipo, d.get("soglia"), mid, attivita, t3a)
    # T3a (R2): con lo schema T3a le due colonne nuove si scrivono sempre (NULL quando non servono)
    extra_col, extra_val = (", tempo_min_min, soglia_inizio", ", %s, %s") if schema else ("", "")
    cur.execute("INSERT INTO haccp_punto (locale_id, tipo, nome, frequenza, soglia_origine, soglia_min, soglia_max, "
                "tempo_max_min, libreria_voce, fonte_testo, motivazione_osa, misura, contesto_testo, soglia_da, "
                "soglia_il, creato_da" + extra_col + ") "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, "
                "CASE WHEN %s IS NULL THEN NULL ELSE now() END, %s" + extra_val + ") "
                "RETURNING id", (int(locale_id), tipo, nome, freq, s["soglia_origine"], s["soglia_min"], s["soglia_max"],
                                 s["tempo_max_min"], s["libreria_voce"], s["fonte_testo"], s["motivazione_osa"],
                                 s["misura"], s["contesto_testo"], s["soglia_da"], s["soglia_da"], mid)
                + ((s["tempo_min_min"], s["soglia_inizio"]) if schema else ()))
    pid = cur.fetchone()[0]
    return {"_stato": 201, "punto": _punto_json(_punto(cur, locale_id, pid), attivita, lingua_richiesta(), t3a)}


@bp_registri_haccp.route("/v1/locali/<int:locale_id>/haccp/punti", methods=["POST"])
def crea_punto(locale_id):
    """Nuovo punto di controllo (titolare o responsabile HACCP) con la soglia e la sua origine."""
    return PL._scrittura(_crea_punto, locale_id)


def _cambia_soglia(cur, uid, d, locale_id, punto_id):
    mid, ruolo = _membro(cur, locale_id, uid)
    if ruolo not in PUO_CONFIGURARE:
        raise R("ruolo_insufficiente")
    p = _punto(cur, locale_id, punto_id, blocca="update")
    if p[13] is not None:
        raise R("punto_disattivato")
    # R6 (progetto T3 v2.1): un punto scritto nel piano firmato non si cambia a mano; la soglia si cambia con
    # una nuova versione del piano (o il titolare stacca il punto dal piano, PR-B). Nel DB: trigger della T3b.
    if p[18] is not None:
        raise R("punto_del_piano")
    attivita = _locale_attivita(cur, locale_id)
    t3a, schema = t3a_attiva(cur), t3a_schema(cur)
    # HACCP_T3A_SPENTO: un punto già configurato con tempo minimo o partenza non si cambia a interruttore
    # spento (la pagina non mostra quei campi: salvando li perderebbe in silenzio)
    if not t3a and (p[16] is not None or p[17] is not None):
        raise R("funzione_non_attiva")
    s = _soglia(p[1], d.get("soglia"), mid, attivita, t3a)
    # T3a (R2): tempo minimo e partenza si scrivono SEMPRE: cambiando origine o soglia tornano NULL
    extra, extra_val = (", tempo_min_min = %s, soglia_inizio = %s", (s["tempo_min_min"], s["soglia_inizio"])) \
        if schema else ("", ())
    cur.execute("UPDATE haccp_punto SET soglia_origine = %s, soglia_min = %s, soglia_max = %s, tempo_max_min = %s, "
                "libreria_voce = %s, fonte_testo = %s, motivazione_osa = %s, misura = %s, contesto_testo = %s, "
                "soglia_da = %s, soglia_il = CASE WHEN %s IS NULL THEN NULL ELSE now() END" + extra + " "
                "WHERE id = %s AND locale_id = %s",
                (s["soglia_origine"], s["soglia_min"], s["soglia_max"], s["tempo_max_min"], s["libreria_voce"],
                 s["fonte_testo"], s["motivazione_osa"], s["misura"], s["contesto_testo"], s["soglia_da"],
                 s["soglia_da"]) + extra_val + (int(punto_id), int(locale_id)))
    return {"punto": _punto_json(_punto(cur, locale_id, punto_id), attivita, lingua_richiesta(), t3a)}


@bp_registri_haccp.route("/v1/locali/<int:locale_id>/haccp/punti/<int:punto_id>/soglia", methods=["POST"])
def cambia_soglia(locale_id, punto_id):
    """Cambia la soglia di un punto (titolare o responsabile). Le registrazioni già fatte tengono la
    soglia di quel momento (copia congelata)."""
    return PL._scrittura(_cambia_soglia, locale_id, punto_id)


def _disattiva_punto(cur, uid, d, locale_id, punto_id):
    mid, ruolo = _membro(cur, locale_id, uid)
    if ruolo not in PUO_CONFIGURARE:
        raise R("ruolo_insufficiente")
    p = _punto(cur, locale_id, punto_id, blocca="update")
    if p[13] is not None:
        raise R("punto_disattivato")
    if p[18] is not None:
        raise R("punto_del_piano")             # R6: nemmeno la disattivazione a mano di un punto del piano
    cur.execute("UPDATE haccp_punto SET disattivato_il = now(), disattivato_da = %s WHERE id = %s AND locale_id = %s",
                (mid, int(punto_id), int(locale_id)))
    return {"ok": True}


@bp_registri_haccp.route("/v1/locali/<int:locale_id>/haccp/punti/<int:punto_id>/disattiva", methods=["POST"])
def disattiva_punto(locale_id, punto_id):
    """Disattiva un punto (non si cancella: le sue registrazioni restano)."""
    return PL._scrittura(_disattiva_punto, locale_id, punto_id)


# ── POST: registrazioni ────────────────────────────────────────────────────────────────

def _campi(tipo, d, soglia=None, t3a=False):
    """Campi di una registrazione validati per tipo. Ogni campo non previsto dal tipo deve mancare.
    T3a: `soglia` (vedi _soglia_di) decide due obblighi: con la partenza nel limite dell'abbattitore la
    temperatura d'ingresso («valore_inizio»); con il tempo minimo della cottura i minuti (R3)."""
    c = {"valore": None, "durata_min": None, "eseguito": None, "merce_esito": None, "olio_azione": None,
         "prodotto": None, "fornitore": None, "lotto": None, "valore_inizio": None}
    if (tipo == "cottura" or d.get("valore_inizio") is not None) and not t3a:
        raise R("funzione_non_attiva")
    tempo_min, soglia_inizio = (soglia[9], soglia[10]) if soglia else (None, None)
    previsti = {"temperatura": ("valore",), "sanificazione": ("eseguito",),
                "merce": ("valore", "merce_esito", "prodotto", "fornitore", "lotto"),
                "olio": ("valore", "olio_azione"),
                "abbattimento": ("valore", "durata_min", "prodotto") + (("valore_inizio",) if soglia_inizio is not None
                                                                          else ()),
                "cottura": ("valore", "prodotto", "lotto") + (("durata_min",) if tempo_min is not None else ())}[tipo]
    for k in c:
        if k not in previsti and d.get(k) is not None:
            raise R("dati_non_validi")
    lo, hi = SCALA.get(tipo, (0, 0))
    if tipo in ("temperatura", "abbattimento", "cottura"):
        c["valore"] = numero(d.get("valore"), lo, hi)
    elif tipo in ("merce", "olio") and d.get("valore") is not None:
        c["valore"] = numero(d.get("valore"), lo, hi)
    if tipo == "sanificazione":
        if not isinstance(d.get("eseguito"), bool):
            raise R("dati_non_validi")
        c["eseguito"] = d["eseguito"]
    if tipo == "abbattimento":
        c["durata_min"] = intero(d.get("durata_min"), 1, DURATA_MAX_MIN)
        c["prodotto"] = testo(d.get("prodotto"), 120)
        if soglia_inizio is not None:
            if d.get("valore_inizio") is None:
                raise R("partenza_mancante")
            c["valore_inizio"] = numero(d.get("valore_inizio"), lo, hi)
    if tipo == "cottura":
        c["prodotto"] = testo(d.get("prodotto"), 120)
        c["lotto"] = testo(d.get("lotto"), 60, facoltativo=True)
        if tempo_min is not None:
            if d.get("durata_min") is None:
                raise R("durata_mancante")        # R3: con un tempo minimo i minuti sono obbligatori
            c["durata_min"] = intero(d.get("durata_min"), 1, DURATA_MAX_MIN)
    if tipo == "merce":
        if d.get("merce_esito") not in ("accettato", "respinto"):
            raise R("dati_non_validi")
        c["merce_esito"] = d["merce_esito"]
        c["prodotto"] = testo(d.get("prodotto"), 120)
        c["fornitore"] = testo(d.get("fornitore"), 120)
        c["lotto"] = testo(d.get("lotto"), 60, facoltativo=True)
    if tipo == "olio":
        if d.get("olio_azione") not in ("controllo", "sostituzione"):
            raise R("dati_non_validi")
        c["olio_azione"] = d["olio_azione"]
    c["nota"] = testo(d.get("nota"), 500, facoltativo=True)
    return c


def _una(cur, locale_id, rid):
    cur.execute(_sql_reg(cur, "r.id = %s"), (int(locale_id), int(rid), 1))
    return _reg_json(cur.fetchone(), _locale_attivita(cur, locale_id), lingua_richiesta())


def _nc_di(cur, locale_id, rid):
    cur.execute(_sql_nc(cur, "n.registrazione_id = %s", "ASC"), (int(locale_id), int(rid), 1))
    r = cur.fetchone()
    return _nc_json(r) if r else None


def _inserisci(cur, locale_id, mid, punto, campi, chiave, corregge_id=None, motivo=None, soglia=None):
    """INSERT idempotente. (id, nuova) oppure _Rifiuto «chiave_usata» se la chiave è di un'altra
    registrazione (altra persona o altro punto). `soglia` (vedi _soglia_di): quella del punto, oppure,
    per una correzione, quella della riga corretta (P2-3 #876; il trigger in DB lo controlla)."""
    tipo = LIB.TIPI_PUNTO[punto[1]]["registrazione"]
    so = soglia or _soglia_di(punto)
    inizio = campi.get("valore_inizio")
    es = esito(tipo, campi["valore"], campi["durata_min"], campi["eseguito"], so[1], so[2], so[3], so[9], inizio, so[10])
    # T3a: tempo minimo, partenza del limite e partenza misurata (la versione del piano la assegna il DB)
    # (con lo schema T3a sempre, anche con HACCP_T3A_SPENTO: il trigger confronta la soglia con il punto)
    schema = t3a_schema(cur)
    extra_col, extra_val, extra = (", tempo_min_min, soglia_inizio, valore_inizio", ", %s, %s, %s",
                                   (so[9], so[10], inizio)) if schema else ("", "", ())
    cur.execute("INSERT INTO haccp_registrazione (locale_id, punto_id, membro_id, tipo, valore, durata_min, eseguito, "
                "merce_esito, olio_azione, prodotto, fornitore, lotto, nota, soglia_origine, soglia_min, soglia_max, "
                "tempo_max_min, libreria_voce, fonte_testo, motivazione_osa, misura, contesto_testo, esito, "
                "corregge_id, motivo_correzione, chiave" + extra_col + ") VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, "
                "%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s" + extra_val + ") "
                "ON CONFLICT (locale_id, chiave) DO NOTHING RETURNING id",
                (int(locale_id), punto[0], mid, tipo, campi["valore"], campi["durata_min"], campi["eseguito"],
                 campi["merce_esito"], campi["olio_azione"], campi["prodotto"], campi["fornitore"], campi["lotto"],
                 campi["nota"]) + tuple(so[:9]) + (es, corregge_id, motivo, chiave) + extra)
    r = cur.fetchone()
    if r is not None:
        return r[0], True
    cur.execute("SELECT id, membro_id, punto_id FROM haccp_registrazione WHERE locale_id = %s AND chiave = %s",
                (int(locale_id), chiave))
    e = cur.fetchone()
    if e is None or e[1] != mid or e[2] != punto[0]:
        raise R("chiave_usata")
    return e[0], False


def _registra(cur, uid, d, locale_id):
    mid, ruolo = _membro(cur, locale_id, uid)
    if ruolo not in PUO_REGISTRARE:
        raise R("ruolo_insufficiente")
    pid = PL._intero_id(d.get("punto_id"))
    chiave = d.get("chiave")
    if not isinstance(chiave, str) or not _RE_CHIAVE.fullmatch(chiave):
        raise R("dati_non_validi")
    # A7: doppio invio = una riga. Prima di tutto (anche se nel frattempo il punto è cambiato).
    cur.execute("SELECT id, membro_id, punto_id FROM haccp_registrazione WHERE locale_id = %s AND chiave = %s",
                (int(locale_id), chiave))
    e = cur.fetchone()
    if e is not None:
        if e[1] != mid or e[2] != pid:
            raise R("chiave_usata")
        return {"_stato": 200, "duplicato": True, "registrazione": _una(cur, locale_id, e[0]),
                "nc": _nc_di(cur, locale_id, e[0])}
    p = _punto(cur, locale_id, pid, blocca="share")
    if p[13] is not None:
        raise R("punto_disattivato")
    # i campi obbligatori seguono il limite scritto nel DB: schema T3a (anche con HACCP_T3A_SPENTO)
    t3a = t3a_schema(cur)
    corregge, motivo, soglia = d.get("corregge_id"), None, None
    if corregge is not None:
        corregge = PL._intero_id(corregge)
        motivo = testo(d.get("motivo_correzione"), 300, minimo=3)
        # lucchetto di riga (non è un UPDATE: il trigger «solo in aggiunta» non scatta) e controllo;
        # la correzione si giudica con la soglia della riga corretta, non con quella attuale del punto
        cur.execute("SELECT punto_id, soglia_origine, soglia_min, soglia_max, tempo_max_min, libreria_voce, "
                    "fonte_testo, motivazione_osa, misura, contesto_testo, "
                    + ("tempo_min_min, soglia_inizio" if t3a else "NULL::integer, NULL::numeric")
                    + " FROM haccp_registrazione WHERE id = %s AND locale_id = %s FOR UPDATE", (corregge, int(locale_id)))
        c = cur.fetchone()
        if c is None:
            raise R("non_trovato")
        if c[0] != pid:
            raise R("dati_non_validi")
        soglia = tuple(c[1:])
        cur.execute("SELECT 1 FROM haccp_registrazione WHERE corregge_id = %s", (corregge,))
        if cur.fetchone():
            raise R("gia_corretta")
    elif d.get("motivo_correzione") not in (None, ""):
        raise R("dati_non_validi")
    # i campi obbligatori dipendono dalla soglia con cui la riga si giudica (del punto o della riga corretta)
    campi = _campi(LIB.TIPI_PUNTO[p[1]]["registrazione"], d, soglia or _soglia_di(p), t3a)
    rid, nuova = _inserisci(cur, locale_id, mid, p, campi, chiave, corregge, motivo, soglia)
    return {"_stato": 201 if nuova else 200, "duplicato": not nuova, "registrazione": _una(cur, locale_id, rid),
            "nc": _nc_di(cur, locale_id, rid)}


@bp_registri_haccp.route("/v1/locali/<int:locale_id>/haccp/registrazioni", methods=["POST"])
def registra(locale_id):
    """Nuova registrazione (o correzione: corregge_id + motivo_correzione). Esito calcolato dal server
    rispetto alla soglia del punto (per una correzione: quella della riga corretta); fuori limite → non
    conformità aperta (nella risposta: «nc»). La non conformità della riga corretta resta aperta finché
    qualcuno la chiude (traccia: per esempio «errore di battitura, corretto con la n. …»)."""
    return PL._scrittura(_registra, locale_id)


def _sanificazioni_fatte(cur, uid, d, locale_id):
    """A2: tutte le sanificazioni giornaliere ancora da fare oggi, fatte, in un tocco più la conferma.
    Solo i punti «ogni giorno»: quelli «quando serve» non si toccano."""
    mid, ruolo = _membro(cur, locale_id, uid)
    if ruolo not in PUO_REGISTRARE:
        raise R("ruolo_insufficiente")
    chiave = d.get("chiave")
    if not isinstance(chiave, str) or not _RE_CHIAVE.fullmatch(chiave) or len(chiave) > 48:
        raise R("dati_non_validi")
    oggi = _oggi_roma(cur)
    # P2-2 #876: due persone che premono insieme. Lucchetto esclusivo sui punti di sanificazione del
    # locale PRIMA di leggere che cosa manca: la seconda richiesta aspetta la prima e poi, con una
    # lettura nuova (READ COMMITTED: ogni istruzione vede i COMMIT già fatti), non trova più niente
    # da fare. (FOR SHARE da solo non bastava: due letture condivise vedevano entrambe «da fare».)
    cur.execute("SELECT id FROM haccp_punto WHERE locale_id = %s AND tipo = 'sanificazione' "
                "AND disattivato_il IS NULL ORDER BY id FOR UPDATE", (int(locale_id),))
    cur.fetchall()
    cur.execute("SELECT " + _col_punto(t3a_schema(cur)) + " FROM haccp_punto p WHERE p.locale_id = %s AND p.tipo = 'sanificazione' "
                "AND p.frequenza = 'ogni_giorno' AND p.disattivato_il IS NULL AND NOT EXISTS (SELECT 1 FROM "
                "haccp_registrazione r WHERE r.punto_id = p.id AND r.giorno = %s) "
                "ORDER BY p.id FOR SHARE OF p", (int(locale_id), oggi))
    fatte = []
    for p in cur.fetchall():
        campi = {"valore": None, "durata_min": None, "eseguito": True, "merce_esito": None, "olio_azione": None,
                 "prodotto": None, "fornitore": None, "lotto": None, "nota": None, "valore_inizio": None}
        rid, _nuova = _inserisci(cur, locale_id, mid, p, campi, "%s-%d" % (chiave, p[0]))
        fatte.append(rid)
    return {"_stato": 200, "registrate": len(fatte), "registrazioni": fatte}


@bp_registri_haccp.route("/v1/locali/<int:locale_id>/haccp/sanificazioni-fatte", methods=["POST"])
def sanificazioni_fatte(locale_id):
    return PL._scrittura(_sanificazioni_fatte, locale_id)


# ── POST: non conformità e controfirma ─────────────────────────────────────────────────

def _chiudi_nc(cur, uid, d, locale_id, nc_id):
    mid, ruolo = _membro(cur, locale_id, uid)
    if ruolo not in PUO_CHIUDERE_NC:
        raise R("ruolo_insufficiente")
    azione = testo(d.get("azione_correttiva"), 500, minimo=3)
    decisione = d.get("decisione_prodotto")
    if decisione not in DECISIONI:
        raise R("dati_non_validi")
    if decisione == "nessun_prodotto":
        if d.get("quantita") not in (None, ""):
            raise R("dati_non_validi")
        quantita = None
    else:
        quantita = testo(d.get("quantita"), 60)
    if decisione == "rilasciato_dopo_valutazione" and ruolo not in PUO_RILASCIARE:
        raise R("ruolo_insufficiente")
    cur.execute("SELECT id FROM haccp_nc WHERE id = %s AND locale_id = %s FOR UPDATE", (int(nc_id), int(locale_id)))
    if cur.fetchone() is None:
        raise R("non_trovato")
    cur.execute("SELECT 1 FROM haccp_nc_chiusura WHERE nc_id = %s", (int(nc_id),))
    if cur.fetchone():
        raise R("nc_gia_chiusa")
    cur.execute("INSERT INTO haccp_nc_chiusura (locale_id, nc_id, membro_id, azione_correttiva, decisione_prodotto, "
                "quantita) VALUES (%s, %s, %s, %s, %s, %s)", (int(locale_id), int(nc_id), mid, azione, decisione, quantita))
    cur.execute(_sql_nc(cur, "n.id = %s", "ASC"), (int(locale_id), int(nc_id), 1))
    return {"nc": _nc_json(cur.fetchone())}


@bp_registri_haccp.route("/v1/locali/<int:locale_id>/haccp/nc/<int:nc_id>/chiudi", methods=["POST"])
def chiudi_nc(locale_id, nc_id):
    """Chiude una non conformità: azione correttiva + decisione sul prodotto (+ quantità) obbligatorie (A5)."""
    return PL._scrittura(_chiudi_nc, locale_id, nc_id)


def _verifica_nc(cur, uid, d, locale_id, nc_id):
    mid, ruolo = _membro(cur, locale_id, uid)
    if ruolo not in PUO_VERIFICARE_NC:
        raise R("ruolo_insufficiente")
    nota = testo(d.get("nota"), 300, facoltativo=True)
    cur.execute("SELECT id FROM haccp_nc WHERE id = %s AND locale_id = %s FOR UPDATE", (int(nc_id), int(locale_id)))
    if cur.fetchone() is None:
        raise R("non_trovato")
    cur.execute("SELECT membro_id FROM haccp_nc_chiusura WHERE nc_id = %s", (int(nc_id),))
    c = cur.fetchone()
    if c is None:
        raise R("nc_non_chiusa")
    # «mai chi ha chiuso» si controlla sulla PERSONA (secondo giro #876, P2): un cambio di ruolo o un
    # nuovo invito creano una riga di appartenenza nuova, ma la persona resta la stessa
    if c[0] in _mie_appartenenze(cur, locale_id, uid):
        raise R("verifica_stessa_persona")
    cur.execute("SELECT 1 FROM haccp_nc_verifica WHERE nc_id = %s", (int(nc_id),))
    if cur.fetchone():
        raise R("nc_gia_verificata")
    cur.execute("INSERT INTO haccp_nc_verifica (locale_id, nc_id, membro_id, nota) VALUES (%s, %s, %s, %s)",
                (int(locale_id), int(nc_id), mid, nota))
    cur.execute(_sql_nc(cur, "n.id = %s", "ASC"), (int(locale_id), int(nc_id), 1))
    return {"_stato": 201, "nc": _nc_json(cur.fetchone())}


@bp_registri_haccp.route("/v1/locali/<int:locale_id>/haccp/nc/<int:nc_id>/verifica", methods=["POST"])
def verifica_nc(locale_id, nc_id):
    """Verifica della chiusura di una non conformità (HACCP-7): verificatore o titolare, mai chi l'ha
    chiusa; una sola per caso; chi e quando restano nel registro (PDF/CSV)."""
    return PL._scrittura(_verifica_nc, locale_id, nc_id)


def _controfirma(cur, uid, d, locale_id):
    mid, ruolo = _membro(cur, locale_id, uid)
    if ruolo not in PUO_CONTROFIRMARE:
        raise R("ruolo_insufficiente")
    giorno = data_iso(d.get("giorno"))
    imp = d.get("impronta")
    if not isinstance(imp, str) or not _RE_IMPRONTA.fullmatch(imp) or giorno > _oggi_roma(cur):
        raise R("dati_non_validi")
    cur.execute("SELECT id FROM locale WHERE id = %s FOR SHARE", (int(locale_id),))
    dati = registro(cur, locale_id, giorno, giorno)
    if not dati["registrazioni"]:
        raise R("registro_vuoto")
    if dati["impronta"] != imp:
        raise R("controfirma_cambiata")
    mie = _mie_appartenenze(cur, locale_id, uid)
    proprie = sum(1 for r in dati["registrazioni"] if r["membro_id"] in mie)    # la persona, non la riga
    if any(f["membro_id"] in mie and f["impronta"] == imp for f in dati["controfirme"]):
        # la stessa persona ha già firmato questa versione del giorno (anche con un altro ruolo)
        return {"_stato": 200, "giorno": giorno.isoformat(), "impronta": imp, "gia_presente": True,
                "n_registrazioni": len(dati["registrazioni"]), "avviso_registrate_da_te": proprie}
    cur.execute("INSERT INTO haccp_controfirma (locale_id, giorno, membro_id, impronta, n_registrazioni, n_nc) "
                "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (locale_id, giorno, membro_id, impronta) DO NOTHING "
                "RETURNING id", (int(locale_id), giorno, mid, imp, len(dati["registrazioni"]), len(dati["non_conformita"])))
    nuova = cur.fetchone() is not None
    return {"_stato": 201 if nuova else 200, "giorno": giorno.isoformat(), "impronta": imp, "gia_presente": not nuova,
            "n_registrazioni": len(dati["registrazioni"]),
            # avviso (direzione v2, riga 16): chi verifica ha anche registrato una parte di quel giorno
            "avviso_registrate_da_te": proprie}


@bp_registri_haccp.route("/v1/locali/<int:locale_id>/haccp/controfirma", methods=["POST"])
def controfirma(locale_id):
    """Controfirma del registro di un giorno (verificatore o titolare), legata all'impronta vista."""
    return PL._scrittura(_controfirma, locale_id)


# ── testi per PDF e CSV ────────────────────────────────────────────────────────────────

TIPI_PUNTO_IT = {"frigo": "Frigo", "freezer": "Freezer", "abbattitore": "Abbattitore", "banco_caldo": "Banco caldo",
                 "friggitrice": "Friggitrice", "sanificazione": "Sanificazione", "ricevimento_merci": "Merci in entrata",
                 "cottura": "Cottura (al cuore)"}
RUOLI_IT = {"titolare_osa": "Titolare (OSA)", "responsabile_haccp": "Responsabile HACCP", "operatore": "Operatore",
            "verificatore": "Verificatore", "consulente_lettura": "Consulente"}
ESITI_IT = {"entro_limite": "entro il limite del piano", "fuori_limite": "fuori limite",
            "non_valutabile": "non valutabile"}
DECISIONI_IT = {"nessun_prodotto": "nessun prodotto coinvolto", "bloccato": "prodotto bloccato",
                "smaltito": "prodotto smaltito", "rilavorato": "prodotto rilavorato",
                "reso_al_fornitore": "reso al fornitore", "rilasciato_dopo_valutazione": "rilasciato dopo valutazione dell'OSA"}


def _n(v):
    """Numero con la virgola decimale («-18,0»)."""
    return "" if v is None else ("%.1f" % v).replace(".", ",")


MISURA_BREVE = {"prodotto": "prodotto, con sonda", "cuore": "cuore del prodotto, con sonda",
                "aria": "aria dell'apparecchio", "bagno": "bagno d'olio"}


def testo_soglia(s, unita, rinvio=None):
    """«max 4,0 °C (prodotto, con sonda) · voce della libreria» / «… · riferimento della libreria come
    scelta dell'OSA, da convalidare» / «min 65,0 °C (cuore del prodotto, con sonda) · scelta dell'OSA» /
    «da stabilire …». Mai il codice della voce da solo: la voce si stampa solo con testo_fonte()
    (LIB.riferimento, con tutte le sue condizioni); `rinvio` = numero della fonte nell'elenco del PDF."""
    o = s.get("origine")
    if o == "non_applicabile":
        return "soglia non applicabile (fatto / non fatto)"
    if o == "da_stabilire":
        return LIB.DA_STABILIRE
    parti = []
    if s.get("min") is not None:
        parti.append("min %s %s" % (_n(s["min"]), unita or ""))
    if s.get("max") is not None:
        parti.append("max %s %s" % (_n(s["max"]), unita or ""))
    if s.get("tempo_max_min") is not None:
        parti.append("entro %d min" % s["tempo_max_min"])
    if s.get("tempo_min_min") is not None:
        parti.append("per almeno %d min" % s["tempo_min_min"])
    if s.get("inizio") is not None:
        parti.append("partenza da %s %s" % (_n(s["inizio"]), unita or ""))
    misura = (" (%s)" % MISURA_BREVE[s["misura"]]) if s.get("misura") in MISURA_BREVE else ""
    origine = {"libreria": "voce della libreria",
               "riferimento_osa": "riferimento della libreria come scelta dell'OSA, da convalidare"}.get(
        o, "scelta dell'OSA, da convalidare")
    return "%s%s · %s%s" % (", ".join(p.strip() for p in parti), misura, origine,
                            (" (fonte [%d])" % rinvio) if rinvio else "")


def testo_fonte(s, tipo_attivita):
    """Fonte della soglia per PDF e CSV (in italiano). Una voce della libreria esce SOLO dalla funzione
    unica LIB.riferimento: valore, natura (mai l'etichetta della T0 da sola), vigenza, alimento, misura,
    obbligato, se vale per il tipo di attività del locale, fonte (P1 #876, secondo giro)."""
    o = s.get("origine")
    if o == "libreria":
        return "Voce della libreria " + _rif(s.get("voce"), tipo_attivita, "it")["testo"]
    if o == "riferimento_osa":
        return "Riferimento adottato come scelta dell'OSA (da convalidare): %s — %s" % (
            s.get("motivazione") or "", _rif(s.get("voce"), tipo_attivita, "it")["testo"])
    if o == "scelta_osa":
        mis = LIB.testo_misura(s.get("misura"), "it")
        return "Scelta dell'OSA (da convalidare): %s%s" % (s.get("motivazione") or "",
                                                          (" · Si misura: %s" % mis) if mis else "")
    if o == "da_stabilire":
        return "Nessuna fonte: " + LIB.DA_STABILIRE
    return "—"


def testo_valore(r):
    t = r["tipo"]
    if t == "sanificazione":
        return "fatta" if r["eseguito"] else "NON fatta"
    pezzi = []
    if t == "merce":
        pezzi.append("%s da %s%s: %s" % (r["prodotto"], r["fornitore"], (" lotto " + r["lotto"]) if r["lotto"] else "",
                                         "accettata" if r["merce_esito"] == "accettato" else "RESPINTA"))
    if t == "olio":
        pezzi.append("olio sostituito" if r["olio_azione"] == "sostituzione" else "controllo olio")
    if t in ("abbattimento", "cottura"):
        pezzi.append(r["prodotto"])
    if r.get("valore_inizio") is not None:
        pezzi.append("da %s %s" % (_n(r["valore_inizio"]), r["unita"] or ""))
    if r["valore"] is not None:
        pezzi.append("%s%s %s" % ("a " if r.get("valore_inizio") is not None else "", _n(r["valore"]), r["unita"] or ""))
    if t == "abbattimento":
        pezzi.append("in %d min" % r["durata_min"])
    if t == "cottura" and r["durata_min"] is not None:
        pezzi.append("per %d min" % r["durata_min"])
    return " · ".join(p.strip() for p in pezzi if p)


def testo_chi(c):
    if not c:
        return ""
    return "%s · %s" % (RUOLI_IT.get(c["ruolo"], c["ruolo"]), c["email_mascherata"] or "account cancellato")


def _note(r):
    pezzi = []
    if r["corregge_id"]:
        pezzi.append("corregge la n. %d: %s" % (r["corregge_id"], r["motivo_correzione"]))
    if r["corretta_da"]:
        pezzi.append("corretta dalla n. %d" % r["corretta_da"])
    if r["nc_id"]:
        pezzi.append("non conformità n. %d" % r["nc_id"])
    if r["nota"]:
        pezzi.append(r["nota"])
    for a in r.get("avvisi") or []:
        pezzi.append(AVVISI[a["codice"]]["it"])
    return " · ".join(pezzi)


# ── CSV (HACCP-7: = + - @ neutralizzati) ───────────────────────────────────────────────

_RE_NUMERO_CSV = re.compile(r"-?\d+(,\d)?")


def cella_csv(v):
    """Testo dell'utente in una cella: se comincia con = + - @ (o tab / a capo) si antepone «'», così
    un foglio di calcolo non lo esegue come formula. I numeri scritti dal server («-18,0») restano."""
    s = "" if v is None else str(v)
    if s and s[0] in "=+-@\t\r\n" and not _RE_NUMERO_CSV.fullmatch(s):
        return "'" + s
    return s


def csv_registro(loc, dati, generato):
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    w.writerow([cella_csv("# Registro di autocontrollo — " + loc["nome"]), "dal " + dati["dal"], "al " + dati["al"],
                "generato " + generato + " (Europe/Rome)"])
    w.writerow(["# impronta SHA-256", dati["impronta"]])
    w.writerow(["# " + AVVERTENZA])
    w.writerow(["n", "data e ora (Europe/Rome)", "giorno", "punto", "tipo", "valore", "unita", "durata_min",
                "eseguita", "prodotto", "fornitore", "lotto", "merce", "olio", "soglia_min", "soglia_max",
                "tempo_max_min", "misura", "origine_soglia", "fonte_e_condizioni_soglia", "esito", "chi",
                "corregge_n", "motivo_correzione", "corretta_da_n", "nota", "nc_n", "nc_stato", "azione_correttiva",
                "decisione_prodotto", "quantita", "nc_chiusa_il", "nc_chiusa_da", "nc_verificata_il",
                "nc_verificata_da", "partenza_misurata", "partenza_limite", "tempo_min_min", "versione_piano"])
    nc = {n["registrazione_id"]: n for n in dati["non_conformita"]}
    for r in dati["registrazioni"]:
        n = nc.get(r["id"]) or {}
        s = r["soglia"]
        w.writerow([cella_csv(x) for x in (
            r["id"], r["ora_locale"], r["giorno"], r["punto"], r["tipo"], _n(r["valore"]), r["unita"],
            r["durata_min"], "" if r["eseguito"] is None else ("si" if r["eseguito"] else "no"), r["prodotto"],
            r["fornitore"], r["lotto"], r["merce_esito"], r["olio_azione"], _n(s["min"]), _n(s["max"]),
            s["tempo_max_min"], s.get("testo_misura"), s["origine"], testo_fonte(s, loc["tipo_attivita"]), r["esito"],
            testo_chi(r["chi"]),
            r["corregge_id"], r["motivo_correzione"], r["corretta_da"], r["nota"], n.get("id"), n.get("stato"),
            n.get("azione_correttiva"), n.get("decisione_prodotto"), n.get("quantita"), n.get("chiusa_ora_locale"),
            testo_chi(n.get("chiusa_da")), n.get("verificata_ora_locale"), testo_chi(n.get("verificata_da")),
            _n(r.get("valore_inizio")), _n(s.get("inizio")), s.get("tempo_min_min"), r.get("piano_versione_id"))])
    for f in dati["controfirme"]:
        w.writerow([cella_csv(x) for x in ("# controfirma", f["giorno"], f["ora_locale"], testo_chi(f["chi"]),
                                           f["impronta"], f["n_registrazioni"])])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


# ── PDF (reportlab; avvertenza e impronta su ogni pagina) ──────────────────────────────

_SOSTITUZIONI_PDF = {"≤": "<=", "≥": ">=", "−": "-", "≈": "~", "→": "->", "’": "'", "‘": "'", "“": '"', "”": '"'}


def _pdf_piano(v):
    """Testo per i font standard (cp1252), SENZA escape: per canvas.drawString, che scrive i caratteri
    così come sono (un «&amp;» uscirebbe alla lettera: P2-10 #876)."""
    s = "" if v is None else str(v)
    s = "".join(_SOSTITUZIONI_PDF.get(ch, ch) for ch in s)
    return s.encode("cp1252", "replace").decode("cp1252")


def _pdf_testo(v):
    """Testo sicuro per i Paragraph di reportlab (mini-HTML: escape, SEC-26)."""
    return html.escape(_pdf_piano(v), quote=False)


def pdf(loc, dati, punti, generato):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    buf = io.BytesIO()
    pagina = landscape(A4)
    doc = SimpleDocTemplate(buf, pagesize=pagina, leftMargin=12 * mm, rightMargin=12 * mm, topMargin=14 * mm,
                            bottomMargin=24 * mm, title="Registro di autocontrollo", author="Matter",
                            pageCompression=0)
    st = ParagraphStyle("c", fontName="Helvetica", fontSize=7.5, leading=9)
    st_b = ParagraphStyle("b", parent=st, fontName="Helvetica-Bold")
    st_t = ParagraphStyle("t", fontName="Helvetica-Bold", fontSize=14, leading=17, spaceAfter=4)
    st_h = ParagraphStyle("h", fontName="Helvetica-Bold", fontSize=10.5, leading=13, spaceBefore=8, spaceAfter=4)
    st_p = ParagraphStyle("p", fontName="Helvetica", fontSize=8.5, leading=11)

    def P(t, s=st):
        return Paragraph(_pdf_testo(t), s)

    def tabella(righe, larghezze):
        t = Table(righe, colWidths=[w * mm for w in larghezze], repeatRows=1)
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#999999")),
                               ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E6EFED")),
                               ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        return t

    imp = dati["impronta"]

    def piede(canvas, _doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 6.8)
        testo_av = _pdf_piano(AVVERTENZA)
        y = 17 * mm
        riga = ""
        for parola in testo_av.split(" "):
            prova = (riga + " " + parola).strip()
            if canvas.stringWidth(prova, "Helvetica", 6.8) > pagina[0] - 24 * mm:
                canvas.drawString(12 * mm, y, riga)
                y -= 8
                riga = parola
            else:
                riga = prova
        canvas.drawString(12 * mm, y, riga)
        canvas.drawString(12 * mm, 6 * mm, "Impronta SHA-256 del registro: %s  ·  %s  ·  pagina %d"
                          % (imp, _pdf_piano(loc["nome"]), canvas.getPageNumber()))
        canvas.restoreState()

    el = [P("Registro di autocontrollo — " + loc["nome"], st_t),
          P("Periodo: dal %s al %s (giorni di calendario Europe/Rome) · generato il %s (Europe/Rome) · %d registrazioni, "
            "%d non conformità" % (dati["dal"], dati["al"], generato, len(dati["registrazioni"]),
                                   len(dati["non_conformita"])), st_p),
          P("Impronta SHA-256: " + imp, st_p)]

    el.append(P("Punti di controllo e soglie (stato attuale; ogni registrazione riporta la soglia applicata in quel momento)", st_h))
    righe = [[P("Punto", st_b), P("Tipo", st_b), P("Soglia (che cosa si misura)", st_b),
              P("Origine, fonte e condizioni di validità della soglia", st_b), P("Stato", st_b)]]
    for p in punti:
        avvisi = " ".join(AVVISI[a["codice"]]["it"] for a in p.get("avvisi") or [])
        righe.append([P(p["nome"]), P(TIPI_PUNTO_IT.get(p["tipo"], p["tipo"])), P(testo_soglia(p["soglia"], p["soglia"]["unita"])),
                      P(testo_fonte(p["soglia"], loc["tipo_attivita"]) + ((" · AVVISO: " + avvisi) if avvisi else "")),
                      P("attivo" if p["attivo"] else "disattivato")])
    if len(righe) == 1:
        righe.append([P("nessun punto configurato"), P(""), P(""), P(""), P("")])
    el.append(tabella(righe, [45, 28, 55, 125, 20]))

    # fonti delle soglie applicate nel periodo, numerate: la riga rinvia al numero, il testo completo
    # (LIB.riferimento, con le condizioni) sta nell'elenco
    fonti = []
    for r in dati["registrazioni"]:
        f = testo_fonte(r["soglia"], loc["tipo_attivita"])
        if f not in fonti:
            fonti.append(f)
        r["_fonte_n"] = fonti.index(f) + 1
    el.append(P("Registrazioni", st_h))
    righe = [[P(x, st_b) for x in ("N.", "Data e ora", "Punto", "Valore", "Soglia applicata", "Esito", "Chi",
                                   "Correzioni, note, NC")]]
    for r in dati["registrazioni"]:
        righe.append([P(str(r["id"])), P(r["ora_locale"]), P(r["punto"]), P(testo_valore(r)),
                      P(testo_soglia(r["soglia"], r["unita"], r["_fonte_n"])), P(ESITI_IT[r["esito"]]),
                      P(testo_chi(r["chi"])),
                      P(_note(r))])
    if len(righe) == 1:
        righe.append([P("—"), P("nessuna registrazione nel periodo")] + [P("")] * 6)
    el.append(tabella(righe, [11, 24, 34, 50, 42, 24, 40, 48]))

    el.append(P("Fonti e condizioni di validità delle soglie applicate nel periodo", st_h))
    for i, f in enumerate(fonti, 1):
        el.append(P("[%d] %s" % (i, f), st_p))
    if not fonti:
        el.append(P("nessuna registrazione nel periodo", st_p))

    el.append(P("Non conformità", st_h))
    righe = [[P(x, st_b) for x in ("N.", "Aperta", "Punto e rilevazione", "Azione correttiva", "Decisione sul prodotto",
                                   "Quantità", "Chiusa da / il", "Verifica della chiusura")]]
    for n in dati["non_conformita"]:
        ril = "registrazione n. %d · %s" % (n["registrazione_id"], ESITI_IT.get(n["esito"], n["esito"]))
        righe.append([P(str(n["id"])), P(n["aperta_ora_locale"]), P("%s · %s" % (n["punto"], ril)),
                      P(n["azione_correttiva"] or "APERTA: nessuna azione registrata"),
                      P(DECISIONI_IT.get(n["decisione_prodotto"], "da decidere")), P(n["quantita"] or ""),
                      P(("%s · %s" % (testo_chi(n["chiusa_da"]), n["chiusa_ora_locale"])) if n["stato"] == "chiusa" else "aperta"),
                      P(("%s · %s%s" % (testo_chi(n["verificata_da"]), n["verificata_ora_locale"],
                                        (" · " + n["verifica_nota"]) if n["verifica_nota"] else ""))
                        if n["verificata"] else ("non verificata" if n["stato"] == "chiusa" else "—"))])
    if len(righe) == 1:
        righe.append([P("—"), P("nessuna non conformità nel periodo")] + [P("")] * 6)
    el.append(tabella(righe, [11, 22, 48, 58, 34, 20, 40, 40]))

    el.append(P("Controfirme", st_h))
    if dati["controfirme"]:
        for f in dati["controfirme"]:
            el.append(P("%s: controfirmato da %s il %s (%d registrazioni; impronta del giorno %s)"
                        % (f["giorno"], testo_chi(f["chi"]), f["ora_locale"], f["n_registrazioni"], f["impronta"]), st_p))
    else:
        el.append(P("nessuna controfirma nel periodo", st_p))
    el.append(Spacer(1, 6))
    doc.build(el, onFirstPage=piede, onLaterPages=piede)
    return buf.getvalue()


# ── pagina ─────────────────────────────────────────────────────────────────────────────

@bp_registri_haccp.route("/haccp/oggi", methods=["GET"])
def pagina_oggi():
    """Schermata «Oggi»: guscio senza dati (i dati arrivano da /v1/locali/<id>/haccp/oggi con la
    sessione). Nessun collegamento pubblico verso questa pagina (UI-2)."""
    r = make_response(render_template("haccp-oggi.html"))
    r.headers["Cache-Control"] = "no-store"
    r.headers["Referrer-Policy"] = "no-referrer"
    r.headers["X-Frame-Options"] = "DENY"
    r.headers["Content-Security-Policy"] = "frame-ancestors 'none'"
    r.headers["X-Robots-Tag"] = "noindex"
    return r
