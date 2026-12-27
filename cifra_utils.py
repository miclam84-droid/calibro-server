# ============================================================
# cifra_utils.py — helper per l'integrazione Matter→Cifra:
# autenticazione service key, costo categoria, profilo sicurezza.
# ============================================================
import os, json, hmac
from flask import request, jsonify
from db import _get_conn, _release_conn
from auth import _utente_da_token
from config import DATABASE_URL


def _stima_costo_categoria(categoria, nome=None):
    """Stima orientativa del costo per categoria merceologica (€/kg o €/L).
    `nome` è accettato per compatibilità ma non usato: il ramo «prezzi ISMEA per nome» usava un
    dizionario _PREZZI_ISMEA che non esiste più nel codice (NameError). Nessun chiamante passa `nome`
    (controllo del 16/12), quindi il comportamento reale non cambia."""
    COSTI = {
        "distillati": 35.0, "liquori": 20.0, "vino": 8.0, "birra": 3.5,
        "succhi": 4.0, "sciroppi": 5.0, "frutta fresca": 3.5,
        "verdure": 2.0, "carni": 12.0, "salumi": 18.0, "pesce": 15.0,
        "latticini": 4.0, "formaggi": 14.0, "uova": 3.0,
        "farine": 1.5, "zuccheri": 1.2, "grassi": 6.0,
        "spezie": 25.0, "erbe aromatiche": 8.0,
        "cioccolato": 12.0, "cacao": 8.0,
        "caffè": 18.0, "tè": 12.0,
        "frutta secca": 20.0, "paste frutta secca": 35.0,
        "luppoli": 30.0, "malti": 2.5, "lieviti": 5.0,
        "uve": 2.0, "gelatine": 20.0, "addensanti": 15.0,
    }
    cat_low = categoria.lower() if categoria else ""
    for k, v in COSTI.items():
        if k in cat_low or cat_low in k:
            return v
    return 5.0  # default generico


def bearer_da_richiesta():
    """Valore della credenziale dall'intestazione Authorization (mai dall'indirizzo).
    «Bearer <valore>» (prefisso senza distinzione di maiuscole) oppure il valore nudo, come
    accettava il codice di prima (.replace("Bearer ", ""))."""
    v = (request.headers.get("Authorization") or "").strip()
    if v[:7].lower() == "bearer ":
        v = v[7:]
    return v.strip()


# ── Rotazione della chiave di servizio (D0 M3, D0 v2 §3 «Rotazione di MATTER_SERVICE_KEY») ──
# Due chiavi ammesse durante la rotazione, come il segreto client di M2 (addendum 4):
#   MATTER_SERVICE_KEY                     la corrente;
#   MATTER_SERVICE_KEY_PRECEDENTE          la vecchia, ammessa SOLO fino a
#   MATTER_SERVICE_KEY_PRECEDENTE_FINO_AL  (data/ora ISO, UTC se senza fuso), al massimo
#                                          MAX_GIORNI_CHIAVE_PRECEDENTE da adesso.
# Data assente, illeggibile, passata o troppo lontana: la precedente è rifiutata (fail-closed).
# Procedura: 1) la chiave nuova diventa MATTER_SERVICE_KEY, la vecchia va in _PRECEDENTE con la
# data; 2) Cifra passa alla nuova; 3) si tolgono _PRECEDENTE e _PRECEDENTE_FINO_AL.
MAX_GIORNI_CHIAVE_PRECEDENTE = 7       # provvisorio, come il segreto client (addendum 4)


def _fino_al_chiave_precedente():
    """Istante (UTC) fino a cui vale la chiave precedente, oppure None (fail-closed)."""
    import datetime
    grezzo = (os.environ.get("MATTER_SERVICE_KEY_PRECEDENTE_FINO_AL") or "").strip()
    if not grezzo:
        return None
    try:
        t = datetime.datetime.fromisoformat(grezzo.replace("Z", "+00:00"))
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=datetime.timezone.utc)
    adesso = datetime.datetime.now(datetime.timezone.utc)
    if t <= adesso or t > adesso + datetime.timedelta(days=MAX_GIORNI_CHIAVE_PRECEDENTE):
        return None
    return t


def chiavi_servizio_configurate():
    """Le chiavi di servizio presenti nell'ambiente (corrente e precedente, anche scaduta): solo
    per RICONOSCERLE dove non devono stare (filtro WSGI, scrubber di Sentry), mai per autenticare."""
    return [k for k in (os.environ.get("MATTER_SERVICE_KEY", ""),
                        os.environ.get("MATTER_SERVICE_KEY_PRECEDENTE", "")) if k and len(k) >= 8]


def chiave_servizio_ok(valore=None):
    """Aiutante UNICO per la chiave di servizio di Cifra (D0 M0): confronto a tempo costante
    (hmac.compare_digest), mai «==». Chiave non configurata o valore vuoto = rifiuto.
    `valore` None = la credenziale della richiesta in corso (intestazione Authorization).
    D0 M3: due chiavi durante la rotazione. Il confronto si fa SEMPRE contro tutte e due (una
    mancante è sostituita da un valore casuale), così il tempo non rivela quale combacia."""
    import secrets
    chiave = os.environ.get("MATTER_SERVICE_KEY", "")
    precedente = os.environ.get("MATTER_SERVICE_KEY_PRECEDENTE", "")
    if valore is None:
        valore = bearer_da_richiesta()
    v = (valore if isinstance(valore, str) else "").encode("utf-8")
    finto = secrets.token_hex(32)
    ok_c = hmac.compare_digest(v, (chiave or finto).encode("utf-8"))
    ok_p = hmac.compare_digest(v, (precedente or finto).encode("utf-8"))
    p_ammessa = bool(precedente) and _fino_al_chiave_precedente() is not None
    return bool(v) and ((ok_c and bool(chiave)) or (ok_p and p_ammessa))


_TESTI_RIFIUTO = {
    "autenticazione_richiesta": {"it": "Autenticazione richiesta.", "en": "Authentication required.",
                                 "es": "Autenticación requerida."},
    "non_autorizzato": {"it": "Accesso non consentito a questa risorsa.",
                        "en": "Access to this resource is not allowed.",
                        "es": "Acceso no permitido a este recurso."},
}


def rifiuto_servizio():
    """Per le rotte riservate al SERVIZIO Cifra (chiave di servizio). None = chiave giusta.
    Altrimenti la risposta di rifiuto, senza ripetere niente della richiesta:
      - 401 autenticazione_richiesta: nessuna credenziale o credenziale sconosciuta;
      - 403 non_autorizzato: credenziale valida di un UTENTE Matter, che non è il servizio.
    In M1 la chiave di servizio lascia il posto all'ambito del collegamento (Q5 del revisore)."""
    if chiave_servizio_ok():
        return None
    tok = bearer_da_richiesta()
    codice, stato = "autenticazione_richiesta", 401
    if tok:
        try:
            if _utente_da_token(tok):
                codice, stato = "non_autorizzato", 403
        except Exception:
            pass
    lang = (request.args.get("lang") or (request.headers.get("Accept-Language") or "")[:2]
            or "it").strip().lower()[:2]
    if lang not in ("it", "en", "es"):
        lang = "it"
    r = jsonify({"errore": _TESTI_RIFIUTO[codice][lang], "codice": codice})
    r.status_code = stato
    return r


def _auth_cifra():
    """Risolve l'identità utente per le API Cifra.
    Accetta due modalità:
    - Token utente Matter: Authorization: Bearer {token}
    - Integrazione Cifra: Authorization: Bearer {MATTER_SERVICE_KEY}
                          X-User-Email: {email_utente}
    Restituisce user_id (str) o None se non autenticato.
    D0 M0: la chiave si confronta a tempo costante (chiave_servizio_ok), mai con «==».
    """
    auth = bearer_da_richiesta()

    # Modalità Cifra: service key + email
    if chiave_servizio_ok(auth):
        email = request.headers.get("X-User-Email","").strip().lower()
        # PONTE EMAIL CHIUSO (25/12): Cifra non verifica le email dei suoi utenti, quindi
        # X-User-Email vale SOLO per le email in MATTER_CIFRA_EMAIL_CONSENTITE (fail-closed).
        # Fuori elenco: 403 PRIMA di guardare il database, risposta identica per account
        # esistente o inesistente. Finisce con D0 (token del titolare, M1-M3).
        if email and email not in _email_cifra_consentite():
            from flask import abort
            abort(_rifiuto_collegamento_non_autorizzato(email))
        if not email or not DATABASE_URL:
            return None
        try:
            import psycopg2
            conn = _get_conn()
            cur = conn.cursor()
            cur.execute("SELECT id FROM utenti WHERE lower(email)=%s AND attivo=TRUE", (email,))
            row = cur.fetchone()
            cur.close(); _release_conn(conn)
            return str(row[0]) if row else None
        except Exception:
            return None

    # Modalità utente diretto: token sessione Matter
    return _utente_da_token(auth)


# ── Ponte X-User-Email chiuso (contenimento 25/12) ───────────────────────────────────────
# Elenco esplicito dal titolare (variabile d'ambiente su Railway, mai nel repo). Variabile
# assente o vuota = nessuna email accettata. Nessuna email nella risposta né nei log.
_MSG_COLLEGAMENTO_NON_AUTORIZZATO = {
    "it": "Collegamento Matter non ancora autorizzato: in attesa del nuovo collegamento sicuro",
    "en": "Matter connection not yet authorized: waiting for the new secure connection",
    "es": "Conexión con Matter aún no autorizada: a la espera de la nueva conexión segura",
}


def _email_cifra_consentite():
    """Insieme delle email (trim + minuscole) da MATTER_CIFRA_EMAIL_CONSENTITE, separate da
    virgole; voci vuote ignorate. Letta a ogni richiesta: nessuna cache."""
    grezzo = os.environ.get("MATTER_CIFRA_EMAIL_CONSENTITE", "") or ""
    return {v.strip().lower() for v in grezzo.split(",") if v.strip()}


def _rifiuto_collegamento_non_autorizzato(email):
    """403 «collegamento_non_autorizzato», forma del contratto matter-cifra/v0 (#794):
    {errore, codice, rif, contratto} + intestazione X-Matter-Contratto. Nel log solo esito,
    rif e 8 caratteri dello sha256 dell'email (mai l'email)."""
    import hashlib, logging, secrets
    from flask import jsonify
    lang = "it"
    for v in (request.args.get("lang"), request.args.get("lingua"),
              (request.headers.get("Accept-Language") or "")[:2]):
        v = (v or "").strip().lower()[:2]
        if v in _MSG_COLLEGAMENTO_NON_AUTORIZZATO:
            lang = v
            break
    rif = secrets.token_hex(4).upper()
    logging.getLogger("matter.cifra").warning(
        "esito=collegamento_non_autorizzato rif=%s email_h=%s", rif,
        hashlib.sha256(email.encode("utf-8")).hexdigest()[:8])
    r = jsonify({"errore": _MSG_COLLEGAMENTO_NON_AUTORIZZATO[lang],
                 "codice": "collegamento_non_autorizzato", "rif": rif,
                 "contratto": CONTRATTO_VERSIONE})
    r.status_code = 403
    r.headers["X-Matter-Contratto"] = CONTRATTO_VERSIONE
    return r


# ── CLASSIFICAZIONE TCS (modello definitivo zona_pericolo) — ADDITIVA, gated da flag ──
# Pura: nessun I/O, nessun effetto collaterale. Implementa la SPEC-FINALE (tabelle FDA Food
# Code 2022 §1-201.10(B) A/B, pre-check TCS per definizione, due campi separati, qualita' delle
# misure). NON tocca zona_pericolo/shelf_life: usata solo se MATTER_TCS_CLASSIFICAZIONE e' ON.

# Categorie TCS per definizione (FDA §1-201.10(B)(2)(a)) — documentazione del pre-check.
# La classificazione effettiva usa il flag di input `categoria` (si|no|ignoto): Matter non
# deduce la categoria dal nome. Elenco: alimenti animali crudi/trattati; vegetali trattati
# termicamente; germogli di semi crudi; meloni tagliati; ortaggi a foglia tagliati; pomodori
# tagliati/miscele; aglio-in-olio e MISCELE DI ERBE FRESCHE IN OLIO (salvo modifica che
# impedisca la crescita dei patogeni o la formazione di tossine).
_TCS_CATEGORIE_PER_DEFINIZIONE = (
    "animale_crudo_o_trattato", "vegetale_trattato_termicamente", "germogli_semi_crudi",
    "meloni_tagliati", "ortaggi_foglia_tagliati", "pomodori_tagliati",
    "aglio_in_olio", "erbe_fresche_in_olio",
)

_NOTE_MICRO_TCS = [
    "muffe/lieviti possono crescere sotto le soglie batteriche",
    "micotossine non valutabili da aw/pH/T",
    "sopravvivenza di spore non valutata",
    "PA = trattare come TCS finché uno studio/evidenza accettabile non dimostri il contrario",
    "non-TCS tabellare non e' un verdetto sul prodotto se la categoria TCS per definizione non e' nota",
    "orientamento tecnico (modello FDA Food Code): non e' una classificazione normativa UE/IT "
    "e non sostituisce il piano HACCP (Reg. CE 852/2004) ne' i criteri del Reg. CE 2073/2005",
]


def _cella_tabella_A(aw, ph):
    # chiamata con aw>0.92 e ph>4.6 (le soglie singole aw-sola/pH-sola sono gia' gestite a monte)
    if aw <= 0.95:
        return "non_tcs" if ph <= 5.6 else "pa"
    return "pa"


def _cella_tabella_B(aw, ph):
    # chiamata con aw>=0.88 e ph>=4.2
    if aw <= 0.90:
        return "non_tcs" if ph <= 5.0 else "pa"
    if aw <= 0.92:
        return "non_tcs" if ph <= 4.6 else "pa"
    return "pa"


def _esito_parametri(tab, aw_u, ph_u):
    """(esito, nota). tab in {'A','B'}. aw_u/ph_u = valori USABILI (misurato_documentato) o None.
    A usa disuguaglianze inclusive (<=), B esclusive (<)."""
    incl = (tab == "A")
    aw_th = 0.92 if incl else 0.88
    ph_th = 4.6 if incl else 4.2
    seg = "<=" if incl else "<"

    def below(x, th):
        return (x <= th) if incl else (x < th)

    if aw_u is not None and below(aw_u, aw_th):
        return "non_tcs", "aw-sola %s%s" % (seg, aw_th)
    if ph_u is not None and below(ph_u, ph_th):
        return "non_tcs", "pH-sola %s%s" % (seg, ph_th)
    if aw_u is None or ph_u is None:
        return "non_valutabile", "un solo valore e nessun ostacolo singolo: cella non calcolabile"
    c = (_cella_tabella_A if tab == "A" else _cella_tabella_B)(aw_u, ph_u)
    return c, "cella (aw %s, pH %s)" % (aw_u, ph_u)


def classifica_tcs(aw=None, aw_fonte="assente", ph=None, ph_fonte="assente",
                   trattamento="ignoto", confezionato="ignoto", categoria="ignoto"):
    """Modello definitivo zona_pericolo. Ritorna i 5 campi additivi. Pura, nessun I/O.
    fonte in {misurato_documentato, dichiarato, stimato, assente}: SOLO misurato_documentato
    entra nelle tabelle. categoria in {si, no, ignoto} (TCS per definizione)."""
    aw_u = aw if (aw_fonte == "misurato_documentato" and aw is not None) else None
    ph_u = ph if (ph_fonte == "misurato_documentato" and ph is not None) else None
    regola = []
    esito = "non_valutabile"
    if aw_u is None and ph_u is None:
        regola.append("nessuna misura documentata")
    else:
        prudenziale = False
        if trattamento == "distrugge_cellule_vegetative" and confezionato == "anti_ricontaminazione":
            tab = "A"; regola.append("Tab A")
        elif trattamento in ("altro_trattamento", "nessuno") or confezionato == "altro":
            tab = "B"; regola.append("Tab B")
        else:
            tab = "B"; prudenziale = True
            regola.append("Tab B prudenziale (trattamento/confezionamento ignoti)")
        esito, nota = _esito_parametri(tab, aw_u, ph_u)
        regola.append(nota)
        if prudenziale and esito == "pa":
            regola.append("inconclusiva senza trattamento/confezionamento: serve documentazione/Product Assessment")

    # collegamento categoria -> classificazione COMPLESSIVA (separata dall'esito parametri)
    if categoria == "si":
        classe = "tcs"; regola.append("TCS per definizione (regola interna prudenziale di Matter)")
    elif categoria == "no":
        classe = esito
    else:
        classe = "non_valutabile"
        regola.append("categoria TCS per definizione non verificata: esito riferito ai soli ostacoli aw/pH")

    return {
        "esito_parametri_aw_ph": esito,
        "classificazione_tcs": classe,
        "regola_applicata": " | ".join(regola),
        "fattori": {
            "aw": {"valore": aw, "fonte": aw_fonte},
            "ph": {"valore": ph, "fonte": ph_fonte},
            "trattamento": trattamento,
            "confezionato": confezionato,
            "categoria_tcs_per_definizione": categoria,
        },
        "note_microbiologiche": list(_NOTE_MICRO_TCS),
    }


# ── Contenimento sicurezza (decisione del revisore 19/12 notte) ──────────────
# Matter NON valuta la sicurezza ne' la durata di conservazione di un prodotto: non c'e'
# una base documentale per farlo. I campi del contratto con Cifra restano presenti ma
# senza valori rassicuranti: shelf_life_giorni e metodo_conservazione = null,
# flag_rischio = "non_valutabile" (prima null voleva dire "nessun avviso"), valutabile = false.
SICUREZZA_FLAG_NON_VALUTABILE = "non_valutabile"
# Contratto matter-cifra/v0, parte A (bozza 25/12, Δ2/Δ6): motivo e avvertenza come Testo3
# {it, en, es}, come shelf_life_motivo della #838; il disclaimer non parla piu' di «valori».
CONTRATTO_VERSIONE = "matter-cifra/v0"
SICUREZZA_MOTIVO = {
    "it": "Matter non calcola la sicurezza né la durata di conservazione: "
          "non esiste una base documentale per stimarle da pH, Aw o temperatura.",
    "en": "Matter does not assess safety or shelf life: there is no documented basis "
          "for estimating them from pH, water activity or temperature.",
    "es": "Matter no evalúa la seguridad ni la vida útil: no existe una base documental "
          "para estimarlas a partir del pH, la actividad de agua o la temperatura.",
}
SICUREZZA_AVVERTENZA = {
    "it": "Durata e modalità di conservazione le stabilisce il titolare (OSA) con il proprio "
          "piano HACCP, prove o dati del produttore. Nessun valore qui è una garanzia di sicurezza.",
    "en": "Shelf life and storage are set by the food business operator with their own HACCP "
          "plan, tests or manufacturer data. No value here is a guarantee of safety.",
    "es": "La vida útil y la conservación las establece el operador (OEA) con su propio plan "
          "APPCC, pruebas o datos del fabricante. Ningún valor aquí es una garantía de seguridad.",
}
SICUREZZA_DISCLAIMER = (
    "Matter non calcola valori di sicurezza né durate: pH, Aw e temperatura riportati sono "
    "solo quelli ricevuti. Durata e conservazione le decide il titolare (OSA) con il proprio "
    "piano HACCP."
)

# ── Ingressi delle rotte di sicurezza (Δ4): testo, NaN, infinito, bool, liste -> 400 ──
# Limiti SOLO per definizione (nessuna fonte necessaria): Aw tra 0 e 1, Brix e una
# percentuale (0-100), idratazione non negativa, temperatura non sotto lo zero assoluto
# (-273,15 °C). Il pH non ha un limite qui: fuori da 0-14 e insolito ma non impossibile.
_CAMPI_NUMERICI_SICUREZZA = ("ph", "brix", "aw", "idratazione",
                             "temperatura_conservazione_c", "temperatura")
_NOMI_CAMPI_SICUREZZA = {
    "ph": {"it": "pH", "en": "pH", "es": "pH"},
    "brix": {"it": "Brix", "en": "Brix", "es": "Brix"},
    "aw": {"it": "Aw", "en": "Water activity", "es": "Actividad de agua"},
    "idratazione": {"it": "Idratazione", "en": "Hydration", "es": "Hidratación"},
    "temperatura_conservazione_c": {"it": "Temperatura", "en": "Temperature", "es": "Temperatura"},
    "temperatura": {"it": "Temperatura", "en": "Temperature", "es": "Temperatura"},
    "nome": {"it": "Nome", "en": "Name", "es": "Nombre"},
    "disciplina": {"it": "Disciplina", "en": "Discipline", "es": "Disciplina"},
    "articoli": {"it": "articoli", "en": "articoli", "es": "articoli"},
    "nomi": {"it": "nomi", "en": "nomi", "es": "nomi"},
}
_TESTI_INGRESSI = {
    "non_numero": {"it": "«{campo}» non è un numero.", "en": "«{campo}» is not a number.",
                   "es": "«{campo}» no es un número."},
    "non_finito": {"it": "«{campo}» deve essere un numero finito (niente NaN o infinito).",
                   "en": "«{campo}» must be a finite number (no NaN or infinity).",
                   "es": "«{campo}» debe ser un número finito (nada de NaN ni infinito)."},
    "aw": {"it": "«{campo}» per definizione sta tra 0 e 1.",
           "en": "«{campo}» is between 0 and 1 by definition.",
           "es": "«{campo}» por definición está entre 0 y 1."},
    "percentuale": {"it": "«{campo}» è una percentuale: per definizione sta tra 0 e 100.",
                    "en": "«{campo}» is a percentage: by definition it is between 0 and 100.",
                    "es": "«{campo}» es un porcentaje: por definición está entre 0 y 100."},
    "non_negativo": {"it": "«{campo}» non può essere negativo.", "en": "«{campo}» can't be negative.",
                     "es": "«{campo}» no puede ser negativo."},
    "zero_assoluto": {"it": "«{campo}» sotto lo zero assoluto (-273,15 °C) non è possibile.",
                      "en": "«{campo}» below absolute zero (-273.15 °C) is not possible.",
                      "es": "«{campo}» por debajo del cero absoluto (-273,15 °C) no es posible."},
    "non_testo": {"it": "«{campo}» deve essere un testo.", "en": "«{campo}» must be text.",
                  "es": "«{campo}» debe ser un texto."},
    "corpo": {"it": "Il corpo della richiesta deve essere un oggetto JSON.",
              "en": "The request body must be a JSON object.",
              "es": "El cuerpo de la solicitud debe ser un objeto JSON."},
    "lista": {"it": "«{campo}» deve essere una lista.", "en": "«{campo}» must be a list.",
              "es": "«{campo}» debe ser una lista."},
    "articolo": {"it": "Ogni articolo deve essere un oggetto o un nome.",
                 "en": "Each item must be an object or a name.",
                 "es": "Cada artículo debe ser un objeto o un nombre."},
}


def testo_ingresso(chiave, lang="it", campo=None):
    t = _TESTI_INGRESSI[chiave]
    lang = lang if lang in ("it", "en", "es") else "it"
    nome = _NOMI_CAMPI_SICUREZZA.get(campo, {}).get(lang, campo) if campo else ""
    return t[lang].format(campo=nome)


def normalizza_ingressi_sicurezza(d, lang="it"):
    """Da un dict di ingressi a (valori, errore). valori: i campi numerici come float o None
    (assente, null o "" = None; testo numerico «4,5» accettato). errore: None oppure il
    messaggio per l'utente (-> 400 ingresso_non_valido). Non tocca gli altri campi."""
    import math
    out = {}
    for k in _CAMPI_NUMERICI_SICUREZZA:
        v = d.get(k)
        if v is None or (isinstance(v, str) and not v.strip()):
            out[k] = None
            continue
        if isinstance(v, bool) or not isinstance(v, (int, float, str)):
            return None, testo_ingresso("non_numero", lang, k)
        if isinstance(v, str):
            try:
                x = float(v.strip().replace(",", "."))
            except ValueError:
                return None, testo_ingresso("non_numero", lang, k)
        else:
            x = float(v)
        if not math.isfinite(x):
            return None, testo_ingresso("non_finito", lang, k)
        if k == "aw" and not (0.0 <= x <= 1.0):
            return None, testo_ingresso("aw", lang, k)
        if k == "brix" and not (0.0 <= x <= 100.0):
            return None, testo_ingresso("percentuale", lang, k)
        if k == "idratazione" and x < 0:
            return None, testo_ingresso("non_negativo", lang, k)
        if k in ("temperatura", "temperatura_conservazione_c") and x < -273.15:
            return None, testo_ingresso("zero_assoluto", lang, k)
        out[k] = x
    for k in ("nome", "disciplina"):
        v = d.get(k)
        if v is not None and not isinstance(v, str):
            return None, testo_ingresso("non_testo", lang, k)
    return out, None


def _calcola_profilo_sicurezza(ph=None, brix=None, aw=None, idratazione=None,
                               temperatura=None, nome=None, disciplina=None,
                               aw_fonte="assente", ph_fonte="assente",
                               trattamento="ignoto", confezionato="ignoto", categoria="ignoto"):
    """Helper condiviso per il profilo sicurezza (endpoint Cifra e quaderno).
    CONTENIMENTO: non restituisce piu' durata, rischio o metodi di conservazione.
    Riporta solo i dati ricevuti (pH, Aw, temperatura) e il confronto della
    temperatura con la fascia 4-60 °C. Un valore mancante resta None: la
    temperatura assente NON diventa 4 °C e lo 0 °C resta 0.
    brix e idratazione restano accettati (firma invariata) ma non producono piu' un'Aw.
    """
    # ── Aw: SOLO quella inviata dal chiamante (25/12). La stima da Brix (1 - 0,0023·Brix)
    # o da idratazione (0,95 + 0,0004·idr) non aveva una fonte citata e Cifra la mostra
    # in classe «ok» (verde) anche su profili non valutabili: tolta, resta None. ──
    aw_stimata = aw

    t_cons = float(temperatura) if temperatura is not None else None
    ph_val = float(ph) if ph is not None else None   # pH 0 resta 0 (G3)
    zona_pericolo = (4.0 < t_cons < 60.0) if t_cons is not None else None

    note = "Non valutabile: Matter non stima la durata di conservazione."
    if zona_pericolo:
        note += " La temperatura indicata è nella fascia 4-60 °C."

    profilo = {
        "valutabile": False,
        "motivo": SICUREZZA_MOTIVO,
        "avvertenza": SICUREZZA_AVVERTENZA,
        "aw_stimata": aw_stimata,
        "ph_stimato": ph_val,
        "temperatura_conservazione_max_c": t_cons,
        "shelf_life_giorni": None,
        "zona_pericolo": zona_pericolo,
        "flag_rischio": SICUREZZA_FLAG_NON_VALUTABILE,
        "metodo_conservazione": None,
        "note_sicurezza": note,
        "disclaimer": SICUREZZA_DISCLAIMER,
    }

    # ── Campi additivi TCS (zona_pericolo modello definitivo) — SOLO dietro flag. ──
    # Flag OFF (default) => nessuna chiave TCS. Non tocca i campi sopra: aggiunge solo 5 chiavi.
    if os.environ.get("MATTER_TCS_CLASSIFICAZIONE", "off").lower() in ("on", "1", "true"):
        profilo.update(classifica_tcs(
            aw=aw, aw_fonte=aw_fonte, ph=ph, ph_fonte=ph_fonte,
            trattamento=trattamento, confezionato=confezionato, categoria=categoria,
        ))

    return profilo


