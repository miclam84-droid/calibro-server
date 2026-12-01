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
    Usa prezzi ISMEA se disponibili per nome specifico."""
    # Prima cerca per nome specifico nei prezzi ISMEA
    if nome:
        nome_low = nome.lower()
        for k, v in _PREZZI_ISMEA.items():
            if k in nome_low or nome_low in k:
                return v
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


def _calcola_profilo_sicurezza(ph=None, brix=None, aw=None, idratazione=None,
                               temperatura=4.0, nome=None, disciplina=None,
                               aw_fonte="assente", ph_fonte="assente",
                               trattamento="ignoto", confezionato="ignoto", categoria="ignoto"):
    """Helper condiviso per il calcolo del profilo sicurezza alimentare.
    Usato sia dall'endpoint con ricetta salvata che dall'endpoint stateless Cifra.
    Tutti i parametri sono opzionali — i valori mancanti restano None.
    """
    # ── Stima Aw ────────────────────────────────────────────
    aw_stimata = aw  # se Cifra la manda direttamente, usiamo quella
    if aw_stimata is None:
        if brix is not None:
            aw_stimata = round(1.0 - float(brix) * 0.0023, 3)
        elif idratazione is not None:
            aw_stimata = round(0.95 + float(idratazione) * 0.0004, 3)
            aw_stimata = min(aw_stimata, 0.99)

    t_cons = float(temperatura) if temperatura else 4.0
    ph_val = float(ph) if ph else None
    zona_pericolo = (t_cons > 4.0 and t_cons < 60.0)

    # ── Score Hurdle Technology ──────────────────────────────
    score = 0
    if aw_stimata is not None:
        if aw_stimata < 0.60: score += 4
        elif aw_stimata < 0.85: score += 3
        elif aw_stimata < 0.93: score += 2
        elif aw_stimata < 0.97: score += 1
    if ph_val is not None:
        if ph_val < 3.5: score += 4
        elif ph_val < 4.0: score += 3
        elif ph_val < 4.6: score += 2
        elif ph_val < 5.5: score += 1
    if t_cons <= 4: score += 2
    elif t_cons <= 8: score += 1

    giorni_map = [1, 2, 4, 7, 14, 30, 90, 180]
    shelf_life = giorni_map[min(score, 7)]

    # ── Flag rischio ─────────────────────────────────────────
    metodo_conservazione = []
    if zona_pericolo:
        flag_rischio = "conservare fuori dalla zona di pericolo (4°C–60°C)"
        metodo_conservazione = ["refrigerazione"]
    elif t_cons <= 4:
        flag_rischio = "conservare sotto 4°C — shelf life limitata" if shelf_life <= 3 else None
        metodo_conservazione = ["refrigerazione"]
    else:
        flag_rischio = "verificare temperatura di conservazione"
        metodo_conservazione = ["refrigerazione"]

    if aw_stimata and aw_stimata < 0.85:
        metodo_conservazione.append("conservazione a temperatura ambiente")
    if ph_val and ph_val < 4.6:
        metodo_conservazione.append("acidificazione")

    note = (f"shelf life orientativa {shelf_life} giorni a {t_cons}°C"
            + (f" · pH {ph_val}" if ph_val else "")
            + (f" · Aw {aw_stimata}" if aw_stimata else ""))

    profilo = {
        "aw_stimata": aw_stimata,
        "ph_stimato": ph_val,
        "temperatura_conservazione_max_c": t_cons,
        "shelf_life_giorni": shelf_life,
        "zona_pericolo": zona_pericolo,
        "flag_rischio": flag_rischio,
        "metodo_conservazione": metodo_conservazione,
        "note_sicurezza": note,
        "disclaimer": (
            "Valori orientativi basati su modelli scientifici. "
            "Non sostituiscono test microbiologici né la consulenza "
            "di un professionista HACCP abilitato."
        )
    }

    # ── Campi additivi TCS (zona_pericolo modello definitivo) — SOLO dietro flag. ──
    # Flag OFF (default) => profilo IDENTICO a prima: Cifra non vede nulla di nuovo.
    # Non tocca zona_pericolo/shelf_life/flag_rischio: aggiunge solo 5 chiavi nuove.
    if os.environ.get("MATTER_TCS_CLASSIFICAZIONE", "off").lower() in ("on", "1", "true"):
        profilo.update(classifica_tcs(
            aw=aw, aw_fonte=aw_fonte, ph=ph, ph_fonte=ph_fonte,
            trattamento=trattamento, confezionato=confezionato, categoria=categoria,
        ))

    return profilo


