# ============================================================
# cifra_utils.py — helper per l'integrazione Matter→Cifra:
# autenticazione service key, costo categoria, profilo sicurezza.
# ============================================================
import os, json
from flask import request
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


def _auth_cifra():
    """Risolve l'identità utente per le API Cifra.
    Accetta due modalità:
    - Token utente Matter: Authorization: Bearer {token}
    - Integrazione Cifra: Authorization: Bearer {MATTER_SERVICE_KEY}
                          X-User-Email: {email_utente}
    Restituisce user_id (str) o None se non autenticato.
    """
    auth = request.headers.get("Authorization","").replace("Bearer ","").strip()
    service_key = os.environ.get("MATTER_SERVICE_KEY","")

    # Modalità Cifra: service key + email
    if service_key and auth == service_key:
        email = request.headers.get("X-User-Email","").strip().lower()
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
SICUREZZA_MOTIVO = (
    "Matter non calcola la sicurezza né la durata di conservazione: "
    "non esiste una base documentale per stimarle da pH, Aw o temperatura."
)
SICUREZZA_AVVERTENZA = (
    "Durata e modalità di conservazione le stabilisce il titolare (OSA) con il proprio "
    "piano HACCP, prove o dati del produttore. Nessun valore qui è una garanzia di sicurezza."
)
SICUREZZA_DISCLAIMER = (
    "Valori orientativi basati su modelli scientifici. "
    "Non sostituiscono test microbiologici né la consulenza "
    "di un professionista HACCP abilitato."
)


def _calcola_profilo_sicurezza(ph=None, brix=None, aw=None, idratazione=None,
                               temperatura=None, nome=None, disciplina=None,
                               aw_fonte="assente", ph_fonte="assente",
                               trattamento="ignoto", confezionato="ignoto", categoria="ignoto"):
    """Helper condiviso per il profilo sicurezza (endpoint Cifra e quaderno).
    CONTENIMENTO: non restituisce piu' durata, rischio o metodi di conservazione.
    Riporta solo i dati ricevuti (pH, Aw o la sua stima, temperatura) e il confronto
    della temperatura con la fascia 4-60 °C. Un valore mancante resta None: la
    temperatura assente NON diventa 4 °C e lo 0 °C resta 0.
    """
    # ── Aw: quella inviata, o la stima di prima (vedi limiti nella PR) ──
    aw_stimata = aw
    if aw_stimata is None:
        if brix is not None:
            aw_stimata = round(1.0 - float(brix) * 0.0023, 3)
        elif idratazione is not None:
            aw_stimata = round(0.95 + float(idratazione) * 0.0004, 3)
            aw_stimata = min(aw_stimata, 0.99)

    t_cons = float(temperatura) if temperatura is not None else None
    ph_val = float(ph) if ph else None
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


