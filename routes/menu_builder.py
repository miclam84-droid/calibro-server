"""
Menu Builder V1 — persistenza + QR.
Il "cervello" (proposte dal Flavor Network) è già in routes/api.py (/v1/menu/proposte).
Qui: salvare un menu creato dall'utente, recuperarlo, generarne il QR.
V2 (analisi equilibrio del menu-insieme) arriverà come endpoint separato.
"""
from errori_interni import testo_errore as _testo_errore  # PR errori-generici: errori interni mai al client
import os, json, io, uuid, time, hmac, hashlib, logging, threading
from html import escape as _html_esc
from flask import Blueprint, request, jsonify, send_file

bp_menu = Blueprint("menu_builder", __name__)
_log = logging.getLogger(__name__)


def _conn():
    from db import _get_conn
    return _get_conn()

def _release(c):
    from db import _release_conn
    _release_conn(c)


def _ensure_menu_table():
    """Crea la tabella menu se non esiste. Idempotente."""
    c = _conn(); cur = c.cursor()
    try:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS menu (
                id TEXT PRIMARY KEY,
                titolo TEXT,
                locale TEXT,
                lingua TEXT DEFAULT 'it',
                voci JSONB DEFAULT '[]'::jsonb,
                note TEXT,
                creato_il TIMESTAMP DEFAULT NOW(),
                aggiornato_il TIMESTAMP DEFAULT NOW()
            )
        """)
        # campi nuovi (retrocompatibili): tipo di documento e filo conduttore/filosofia
        cur.execute("ALTER TABLE menu ADD COLUMN IF NOT EXISTS tipo_menu TEXT DEFAULT 'food'")
        cur.execute("ALTER TABLE menu ADD COLUMN IF NOT EXISTS filosofia TEXT")
        cur.execute("ALTER TABLE menu ADD COLUMN IF NOT EXISTS tema_grafico TEXT DEFAULT 'gastro-bistrot'")
        c.commit()
    finally:
        _release(c)


# ── G1: PROPRIETA' DEI MENU (approvato dal revisore 16-17/12, correzioni del 17/12) ──
# Ogni menu ha un proprietario: 'u:<id utente>' se il chiamante ha un token valido,
# altrimenti 'd:<uuid dispositivo>' da X-Device-Id. NULL = menu orfano (creato prima
# di G1): la carta resta pubblica, nessuno lo modifica. La colonna NON la crea il
# codice: la aggiunge il comando sql/G1_menu_proprietario.sql, da eseguire PRIMA di
# unire questa modifica.
#
# Regole d'identità (solo per le rotte dei menu; routes.stato._chiave_utente, usata
# da Quaderno, stato-fenomeni, lezioni, protocollo, ecc., NON è toccata):
#  - token presente (X-Token o "token" nel corpo JSON) e valido -> 'u:<id>';
#  - token presente ma non valido o scaduto -> 401 "sessione scaduta", MAI il ripiego
#    silenzioso sul dispositivo;
#  - nessun token -> X-Device-Id, accettato solo se è un UUID vero in forma canonica
#    8-4-4-4-12 (normalizzato in minuscolo); qualunque altro valore = nessuna identità.
#  - Nessuna fusione automatica: i menu 'd:<uuid>' creati da anonimo NON passano
#    all'account quando poi si fa l'accesso (e viceversa).

_MSG_COLONNA_MANCANTE = ("proprietà dei menu non ancora attiva: manca la colonna "
                         "menu.proprietario (eseguire prima sql/G1_menu_proprietario.sql)")
_SESSIONE_SCADUTA = {"errore": "sessione scaduta: rifai l'accesso", "codice": "sessione_scaduta"}
_IDENTITA_MANCANTE = {"errore": "identità mancante: serve X-Token o X-Device-Id valido"}


def _uuid_dispositivo(valore):
    """UUID del dispositivo in forma canonica minuscola, oppure None se non è un UUID
    vero scritto 8-4-4-4-12 (niente graffe, 'urn:', forma senza trattini, ecc.)."""
    from utils import device_id_valido
    v = device_id_valido(valore, uuid=True)   # mai il token di sessione
    if len(v) != 36:
        return None
    try:
        canonico = str(uuid.UUID(v))
    except (ValueError, AttributeError, TypeError):
        return None
    return canonico if canonico == v.lower() else None


def _identita_menu():
    """(proprietario, None) con proprietario 'u:<id>' | 'd:<uuid>' | None (anonimo
    senza UUID valido); oppure (None, risposta 401) se il token c'è ma non vale."""
    token = (request.headers.get("X-Token") or "").strip()
    if not token and request.is_json:
        corpo = request.get_json(silent=True)
        if isinstance(corpo, dict):
            token = str(corpo.get("token") or "").strip()
    if token:
        try:
            from routes import stato as _stato
            uid = _stato._utente_da_token(token)
        except Exception:
            _log.warning("menu: verifica del token non riuscita", exc_info=True)
            uid = None
        if uid:
            return "u:" + str(uid), None
        return None, (jsonify(_SESSIONE_SCADUTA), 401)
    dev = _uuid_dispositivo(request.headers.get("X-Device-Id"))
    return ("d:" + dev if dev else None), None


def _colonna_mancante(exc):
    """True se l'errore del db è 'colonna proprietario inesistente' (Postgres 42703)."""
    if getattr(exc, "pgcode", None) == "42703":
        return True
    t = str(exc).lower()
    return "proprietario" in t and "does not exist" in t


def _risposta_503():
    return jsonify({"errore": _MSG_COLONNA_MANCANTE}), 503


def _nega_se_non_proprietario(mid, chi):
    """None se `chi` è il proprietario del menu; altrimenti la risposta da dare:
    404 (non si rivela se il menu esiste) oppure 503 se manca la colonna."""
    if not chi:
        return jsonify({"errore": "menu non trovato"}), 404
    c = _conn(); cur = c.cursor()
    try:
        cur.execute("SELECT 1 FROM menu WHERE id=%s AND proprietario=%s", (mid, chi))
        trovato = cur.fetchone() is not None
    except Exception as e:
        try:
            c.rollback()
        except Exception:
            pass
        if _colonna_mancante(e):
            _log.error("menu: colonna proprietario mancante (G1 non applicato)")
            return _risposta_503()
        raise
    finally:
        _release(c)
    if not trovato:
        return jsonify({"errore": "menu non trovato"}), 404
    return None


@bp_menu.route("/v1/menu/filosofia", methods=["POST"])
def menu_filosofia():
    """P7 — Genera il FILO CONDUTTORE (filosofia) di un menu dal brief del locale.
    Body: {vibe, territorio, filo_conduttore, tipo_menu, stagione, fascia_prezzo}.
    Restituisce JSON strutturato: filosofia_riassunto, regola_di_coerenza, macro_ingredienti_target.
    Questo NON è testo libero: è una matrice logica che guiderà la generazione coerente del menu."""
    body = request.get_json(force=True, silent=True) or {}
    vibe = (body.get("vibe") or "").strip()
    territorio = (body.get("territorio") or "").strip()
    filo = (body.get("filo_conduttore") or "").strip()
    tipo_menu = (body.get("tipo_menu") or "food").strip()
    stagione = (body.get("stagione") or "").strip()
    fascia = (body.get("fascia_prezzo") or "").strip()
    if not (vibe or territorio or filo):
        return jsonify({"errore": "servono almeno vibe, territorio o filo conduttore"}), 400
    # Limitatore AI delle pagine pubbliche (come abbina/quiz/supporto), budget "filosofia:"
    from utils import limite_ai_rotta
    _bloccata = limite_ai_rotta("filosofia")
    if _bloccata is not None:
        return _bloccata
    # per le carte vini, la logica di classificazione cambia (vitigno/acidità, non portate)
    _extra = ("Questo è un menu di tipo VINO: organizza per vitigno o per assi di "
              "acidità/struttura, non per portate.") if tipo_menu == "wine" else ""
    prompt = (
        f"Sei un consulente F&B TECNICO. Definisci la filosofia di un menu in modo ASCIUTTO.\n"
        f"Brief: vibe='{vibe}', territorio='{territorio}', filo conduttore='{filo}', "
        f"stagione='{stagione}', fascia prezzo='{fascia}'. {_extra}\n"
        f"VIETATO usare aggettivi lirici/poetici ('armonioso','racconta','viaggio','sinfonia','abbraccio'). "
        f"Solo linguaggio tecnico da scheda operativa, in 3 punti concreti.\n"
        f"Rispondi SOLO con JSON valido, senza testo attorno:\n"
        f'{{"filosofia_riassunto":"profilo organolettico target, asciutto e tecnico (max 20 parole)",'
        f'"regola_di_coerenza":"il vincolo di food cost e organolettico che ogni piatto deve rispettare",'
        f'"macro_ingredienti_target":["i 3-4 ingredienti-ponte molecolari obbligatori"]}}'
    )
    try:
        from ai_gateway import route_quality
        import re as _re
        raw = (route_quality(prompt, max_tokens=500) or "").strip()
        raw = _re.sub(r"```json|```", "", raw).strip()
        m = _re.search(r"\{.*\}", raw, _re.DOTALL)
        if m:
            raw = m.group(0)
        data = json.loads(raw)
        return jsonify({
            "ok": True,
            "filosofia_riassunto": data.get("filosofia_riassunto", ""),
            "regola_di_coerenza": data.get("regola_di_coerenza", ""),
            "macro_ingredienti_target": data.get("macro_ingredienti_target", []),
        })
    except Exception as e:
        return jsonify({"errore": "generazione filosofia fallita", "dettaglio": _testo_errore(e)}), 200


def _righe_da_verificare(voci, lingua="it"):
    """Allergeni POSSIBILI delle voci (`allergeni_da_verificare`, salvati da /crea) per la sezione
    separata «da verificare» di carta e PDF: [(nome piatto, [nomi allergeni])]. Un id che il
    ristoratore ha messo tra gli allergeni del piatto (certi) non si ripete qui."""
    from routes.allergeni import ALLERGENI_UE
    _m = {a["id"]: a for a in ALLERGENI_UE}
    lingua = lingua if lingua in ("it", "en", "es") else "it"
    righe = []
    for v in voci or []:
        if not isinstance(v, dict):
            continue
        certi = set(v.get("allergeni") or [])
        ids = sorted({p.get("id") for p in (v.get("allergeni_da_verificare") or [])
                      if isinstance(p, dict) and p.get("id") in _m and p.get("id") not in certi})
        if ids:
            righe.append((v.get("nome", ""), [_m[i][lingua] for i in ids]))
    return righe


def _allergeni_manuali(voci):
    """True se qualche voce ha gli allergeni inseriti a mano dal ristoratore (nessuna deduzione,
    quindi nessun «da verificare» calcolato per quel piatto)."""
    return any(isinstance(v, dict) and v.get("allergeni_fonte") == "ristoratore" for v in voci or [])


# MENU PREESISTENTI (revisore 19/12, terzo giro): la sezione «Da verificare» esiste solo per le
# voci create da questa versione in poi (/crea segna ogni voce con `allergeni_fonte`). Un menu
# salvato prima non è stato ricalcolato: va detto al ristoratore, non deve sembrare aggiornato.
AVVISO_MENU_PREESISTENTE = {
    "it": "Questo menu è stato creato prima dell'aggiornamento allergeni del 19/12: la sezione "
          "«Da verificare» (allergeni possibili) non è stata calcolata per tutti i piatti e non "
          "compare sulla carta né sul PDF. Per averla, ricrea il menu.",
    "en": "This menu was created before the 19/12 allergen update: the «To be checked» section "
          "(possible allergens) was not calculated for all dishes and does not appear on the menu "
          "or the PDF. To get it, create the menu again.",
    "es": "Este menú se creó antes de la actualización de alérgenos del 19/12: la sección «Por "
          "verificar» (alérgenos posibles) no se calculó para todos los platos y no aparece en la "
          "carta ni en el PDF. Para tenerla, vuelve a crear el menú.",
}
_HEADER_AVVISO = "X-Matter-Avviso-Allergeni"


def _menu_preesistente(voci):
    """True se almeno una voce non è passata dall'analisi di questa versione (manca
    `allergeni_fonte`): il suo «da verificare» non è stato calcolato."""
    return any(isinstance(v, dict) and "allergeni_fonte" not in v for v in voci or [])


def _menu_di_prima(voci):
    """True se qualche voce viene davvero da un menu salvato prima del 19/12: niente
    `allergeni_fonte` e niente `allergeni_stato`. Una voce che QUESTA versione ha segnato «non
    analizzata» (solo nome, dati insufficienti, analisi fallita) ha lo stato: al ristoratore non
    si dice «menu creato prima dell'aggiornamento» per un menu appena creato (revisore 19/12 notte)."""
    return any(isinstance(v, dict) and "allergeni_fonte" not in v and "allergeni_stato" not in v
               for v in voci or [])


# VOCI NON ANALIZZATE (revisore 19/12, quarto giro): una voce senza `allergeni_fonte` (da un
# menu di prima; oggi, dopo il ricalcolo in /salva, una voce senza dati, col solo nome che non
# permette una deduzione attendibile, con zero allergeni trovati e informazioni insufficienti,
# o la cui analisi è fallita: `allergeni_stato` = «non_analizzata») non è solo «preesistente»:
# va resa riconoscibile. Carta e PDF la segnano «allergeni non analizzati» (menu_grafica); al
# ristoratore lo dicono /salva, /crea e GET con l'elenco delle voci.
AVVISO_VOCI_NON_ANALIZZATE = {
    "it": "Queste voci non sono state analizzate: {nomi}. Sulla carta e sul PDF compaiono come "
          "«allergeni non analizzati», con un avviso ai clienti. Per analizzarle, scrivi "
          "ingredienti o descrizione e salva di nuovo il menu.",
    "en": "These items have not been analysed: {nomi}. On the menu and the PDF they appear as "
          "«allergens not analysed», with a notice for customers. To analyse them, add "
          "ingredients or a description and save the menu again.",
    "es": "Estos elementos no se han analizado: {nomi}. En la carta y en el PDF aparecen como "
          "«alérgenos no analizados», con un aviso para los clientes. Para analizarlos, escribe "
          "ingredientes o una descripción y vuelve a guardar el menú.",
}


def _voci_non_analizzate(voci):
    """Nomi delle voci senza `allergeni_fonte` (non passate dall'analisi di questa versione)."""
    from routes.menu_grafica import voce_non_analizzata
    return [str(v.get("nome") or "") for v in voci or [] if voce_non_analizzata(v)]


# DEDOTTE DAL NOME (revisore 19/12 notte): il nome consente una deduzione circoscritta (es.
# «Pizza margherita» → glutine, latte), non una certificazione. Il ristoratore deve poterle
# distinguere dalle voci analizzate sugli ingredienti. Sulla carta e sul PDF sono segnate
# «allergeni dedotti dal nome», con un avviso ai clienti (menu_grafica, revisore 19/12 notte).
AVVISO_VOCI_DEDOTTE_DAL_NOME = {
    "it": "Allergeni dedotti dal solo nome per queste voci: {nomi}. È una deduzione limitata, "
          "non una verifica: la ricetta reale può contenere altri allergeni. Sulla carta e sul "
          "PDF compaiono segnate «allergeni dedotti dal nome», con un avviso ai clienti. Per "
          "un'analisi completa, scrivi gli ingredienti e salva di nuovo il menu.",
    "en": "Allergens deduced from the name only for these items: {nomi}. It is a limited "
          "deduction, not a check: the actual recipe may contain other allergens. On the menu "
          "and the PDF they appear marked «allergens inferred from the name», with a notice "
          "for customers. For a complete analysis, add the ingredients and save the menu again.",
    "es": "Alérgenos deducidos solo del nombre para estos elementos: {nomi}. Es una deducción "
          "limitada, no una verificación: la receta real puede contener otros alérgenos. En la "
          "carta y en el PDF aparecen marcados «alérgenos deducidos del nombre», con un aviso "
          "para los clientes. Para un análisis completo, escribe los ingredientes y vuelve a "
          "guardar el menú.",
}


def _info_non_analizzate(voci, lingua):
    """{voci_non_analizzate: [...], avviso_voci_non_analizzate?: testo,
    voci_dedotte_dal_nome: [...], avviso_voci_dedotte_dal_nome?: testo} per le risposte JSON."""
    lingua = lingua if lingua in ("it", "en", "es") else "it"
    nomi = _voci_non_analizzate(voci)
    out = {"voci_non_analizzate": nomi}
    if nomi:
        out["avviso_voci_non_analizzate"] = AVVISO_VOCI_NON_ANALIZZATE[lingua].format(
            nomi=", ".join(nomi))
    dal_nome = [str(v.get("nome") or "") for v in voci or []
                if isinstance(v, dict) and v.get("allergeni_stato") == "dedotta_dal_nome"]
    out["voci_dedotte_dal_nome"] = dal_nome
    if dal_nome:
        out["avviso_voci_dedotte_dal_nome"] = AVVISO_VOCI_DEDOTTE_DAL_NOME[lingua].format(
            nomi=", ".join(dal_nome))
    return out


# ── ANALISI ALLERGENI DELLE VOCI: una sola funzione per /crea e /salva (revisore 19/12) ──
# Difetto: il builder a form crea con /crea solo la prima volta, poi usa /salva con voci SENZA
# campi allergeni, e /salva le scriveva così: dal secondo salvataggio il menu perdeva tutti gli
# allergeni. Decisione del revisore: ricalcolo LATO SERVER, «il server deve essere responsabile
# della coerenza dei dati salvati». Regole (uguali a /crea e /salva):
#  1. i campi dell'analisi li scrive solo il server: quelli che arrivano dal client si buttano;
#  2. allergeni scritti nella richiesta = dichiarati a mano dal ristoratore (come /crea da
#     sempre), tranne l'eco di un'analisi: fonte «dedotti», o voce di un menu vecchio rimandata
#     identica (stessa impronta, stessi allergeni, nessuna fonte);
#  3. voce senza il campo «allergeni» (il builder): se nel menu salvato c'è una dichiarazione a
#     mano per lo STESSO piatto (stessa impronta) si riporta; se gli ingredienti sono cambiati no:
#     si ricalcola e si avvisa il ristoratore di riconfermare;
#  4. tutto il resto si RICALCOLA sempre dagli ingredienti di adesso (nessun risultato vecchio
#     conservato): la funzione è deterministica e veloce, e così vale la mappa di oggi;
#  5. voce senza nome, descrizione né ingredienti: «non analizzata», mai «senza allergeni»;
#  6. se l'analisi fallisce, la voce resta «non analizzata» (nessuna fonte).
# TRE STATI (revisore 19/12 notte), scritti in `allergeni_stato`:
#  - «analizzata»: ingredienti o descrizione sufficienti; allergeni certi e/o possibili;
#  - «dedotta_dal_nome»: SOLO il nome (né ingredienti né descrizione) e il nome fa trovare almeno
#    un allergene certo o possibile (stessa mappa di sempre: «pizza», «vongole», «tiramisù»...):
#    deduzione circoscritta, non certificazione;
#  - «non_analizzata»: nessun dato, oppure ZERO certi e ZERO possibili con informazioni
#    insufficienti (solo nome che non dice nulla, «Insalata della casa»; ingrediente non
#    riconosciuto). Niente lista «allergeni», niente fonte: «zero» non deve sembrare «nessuno».
#    Il sistema segnala l'incertezza, non la riempie con allergeni inventati.
#  (+ «dichiarata» per gli allergeni scritti a mano dal ristoratore.)
#  7. DIETA (revisore 19/12 notte, punto 2): la scrive SOLO il server, sempre ricalcolata;
#     quella del client si butta (come i campi dell'analisi). Voce col solo nome o non analizzata:
#     nessun bollino (dal nome si deduce cosa c'è, non cosa manca). Un allergene della voce
#     (anche dichiarato a mano) spegne il bollino che lo contraddice.
_CAMPI_ANALISI = ("allergeni_nomi", "allergeni_warning", "allergeni_da_verificare",
                  "allergeni_fonte", "allergeni_impronta", "allergeni_stato", "dieta",
                  "allergeni_conferma")   # la conferma la scrive solo la rotta di conferma
_DIETA_NESSUNA = {"vegano": False, "vegetariano": False, "senza_glutine": False,
                  "senza_lattosio": False}
_ALLERGENI_ANIMALI = {2, 3, 4, 7, 14}     # crostacei, uova, pesce, latte, molluschi


def _testo_norm(x):
    return " ".join(str(x or "").lower().split())


def _nomi_ingredienti_voce(v):
    ingr = v.get("ingredienti")
    if not isinstance(ingr, list):
        ingr = [ingr] if ingr else []
    nomi = []
    for x in ingr:
        n = _testo_norm(x.get("nome") if isinstance(x, dict) else x)
        if n:
            nomi.append(n)
    return nomi


def _procedimento_voce(v):
    """Procedimento della voce, se il client lo manda (lista di testi o {testo}, oppure un testo): va
    all'analisi allergeni come in /v1/allergeni/deduci (PR allergeni-procedimento). Altrimenti None.
    Lunghezza: il motore ne legge al più 20.000 caratteri e 300 frasi e, se taglia, lo segnala tra le
    informazioni insufficienti della voce (revisione interna #871, A2: prima nessun limite qui)."""
    p = v.get("procedimento")
    if isinstance(p, str):
        return p if p.strip() else None
    if isinstance(p, list):
        return p or None
    return None


def _impronta_voce(v):
    """Impronta di ciò da cui si deducono gli allergeni della voce: nome, descrizione e nomi
    degli ingredienti (minuscolo, spazi compattati, ingredienti in ordine alfabetico; grammature
    escluse, non cambiano gli allergeni). «sha256:<hex>», salvata nel JSON della voce."""
    dati = {"nome": _testo_norm(v.get("nome")), "descrizione": _testo_norm(v.get("descrizione")),
            "ingredienti": sorted(_nomi_ingredienti_voce(v))}
    # PR allergeni-procedimento: il procedimento entra nell'impronta SOLO se la voce lo ha (le voci di
    # prima, senza, mantengono la stessa impronta)
    if _procedimento_voce(v):
        dati["procedimento"] = _procedimento_voce(v)
    grezzo = json.dumps(dati, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(grezzo.encode("utf-8")).hexdigest()


def _ids_allergeni(lista):
    try:
        return sorted({int(x) for x in lista or []})
    except (TypeError, ValueError):
        return None


def _segnali_voce(v):
    """Testo dato all'analisi, come /crea da sempre: ingredienti + descrizione + nome (tutti i
    segnali, non solo il primo non vuoto: il nome spesso è il più chiaro, «cozze e vongole»)."""
    out = []
    for _src in (v.get("ingredienti"), v.get("descrizione"), v.get("nome")):
        if isinstance(_src, list):
            # ingrediente-oggetto del builder ({nome, quantita, unita}): all'analisi va il NOME,
            # non il testo dell'oggetto, che sembrerebbe «non riconosciuto» (revisore 19/12 notte:
            # con i tre stati renderebbe «non analizzato» un piatto con ingredienti noti)
            for x in _src:
                x = x.get("nome") if isinstance(x, dict) else x
                if x:
                    out.append(str(x))
        elif _src:
            out.append(str(_src))
    return out


def _analizza_voci_allergeni(voci, lingua, salvate=None):
    """Analizza IN PLACE le voci (dict) per /crea e /salva. `salvate` = voci già nel menu (solo
    /salva). Ritorna i nomi delle voci con allergeni dichiarati a mano non riportati perché il
    piatto è cambiato (da riconfermare)."""
    manuali, vecchie, nomi_manuali, conferme = {}, {}, set(), {}
    for s in salvate or []:
        if not isinstance(s, dict):
            continue
        imp = _impronta_voce(s)     # ricalcolata, non quella scritta: vale anche per i dati di prima
        if conferma_valida(s):      # PR onesta-utente: la conferma resta solo se il piatto è identico
            conferme.setdefault(imp, s["allergeni_conferma"])
        if s.get("allergeni_fonte") == "ristoratore" and s.get("allergeni"):
            manuali.setdefault(imp, list(s["allergeni"]))
            nomi_manuali.add(_testo_norm(s.get("nome")))
        elif "allergeni_fonte" not in s and s.get("allergeni"):
            vecchie.setdefault(imp, _ids_allergeni(s["allergeni"]))
    try:
        from routes.allergeni import analizza_allergeni, deduci_dieta, ALLERGENI_UE
        _map_all = {a["id"]: a for a in ALLERGENI_UE}
    except Exception:
        _log.error("analisi allergeni non disponibile: voci salvate «non analizzate»", exc_info=True)
        analizza_allergeni = deduci_dieta = None
        _map_all = {}
    da_riconfermare = []
    for v in voci:
        if not isinstance(v, dict):
            continue
        imp = _impronta_voce(v)
        dichiarati = v.get("allergeni")
        campo_presente = "allergeni" in v
        fonte_client = v.get("allergeni_fonte")
        for k in _CAMPI_ANALISI:                                                  # regola 1
            v.pop(k, None)
        segnali = _segnali_voce(v)
        solo_nome = not _nomi_ingredienti_voce(v) and not _testo_norm(v.get("descrizione"))
        eco_vecchia = (fonte_client is None and imp in vecchie
                       and vecchie[imp] == _ids_allergeni(dichiarati))
        if dichiarati and fonte_client != "dedotti" and not eco_vecchia:         # regola 2
            v["allergeni_fonte"] = "ristoratore"
            v["allergeni_impronta"] = imp
            v["allergeni_stato"] = "dichiarata"
        elif not campo_presente and imp in manuali:                               # regola 3
            v["allergeni"] = list(manuali[imp])
            v["allergeni_fonte"] = "ristoratore"
            v["allergeni_impronta"] = imp
            v["allergeni_stato"] = "dichiarata"
        else:                                                                     # regola 4
            v.pop("allergeni", None)
            if not campo_presente and _testo_norm(v.get("nome")) in nomi_manuali:
                da_riconfermare.append(str(v.get("nome") or ""))
            v["allergeni_stato"] = "non_analizzata"       # finché l'analisi non dice altro
            if segnali:                                                           # regola 5
                try:
                    if solo_nome:
                        # il nome come nome del piatto, NON come ingrediente: così l'analisi lo
                        # tratta per quello che è («solo il nome del piatto, senza ingredienti»)
                        _r = analizza_allergeni([], nome_piatto=str(v.get("nome") or ""),
                                                lang=lingua)
                    else:
                        # procedimento solo se la voce lo ha: per le altre la chiamata è quella di sempre
                        _kw = {"procedimento": _procedimento_voce(v)} if _procedimento_voce(v) else {}
                        _r = analizza_allergeni(segnali, nome_piatto=v.get("nome", ""), lang=lingua, **_kw)
                    _ids, _warn = _r["allergeni"], _r["warning"]
                    _dv = [{"id": p["id"], "nome": _map_all[p["id"]][lingua], "motivo": p["motivo"]}
                           for p in _r["possibili"] if p["id"] in _map_all]
                except Exception:                                                 # regola 6
                    # LEGALE (Reg. UE 1169/2011): il fallimento NON sparisce in silenzio (Sentry
                    # lo intercetta) e la voce resta «non analizzata»: niente fonte, niente
                    # dati vecchi. Il salvataggio del menu non si blocca.
                    _log.error("analisi allergeni fallita per una voce: salvata «non analizzata»",
                               exc_info=True)
                else:
                    if _warn:
                        v["allergeni_warning"] = _warn
                    if _ids or _dv or not (solo_nome or _r["informazione_insufficiente"]):
                        v["allergeni"] = _ids
                        v["allergeni_nomi"] = [_map_all[i]["it"] for i in _ids if i in _map_all]
                        # POSSIBILI (revisore 19/12 sera): separati dai certi, mai tra i numeri
                        # del piatto; carta e PDF li mostrano in una sezione a parte.
                        if _dv:
                            v["allergeni_da_verificare"] = _dv
                        v["allergeni_impronta"] = imp
                        v["allergeni_stato"] = "dedotta_dal_nome" if solo_nome else "analizzata"
                        # analizzata da questa versione: si segna per ultimo (_menu_preesistente)
                        v["allergeni_fonte"] = "dedotti"
                    # altrimenti NON ANALIZZATA: zero certi e zero possibili con dati
                    # insufficienti non è «nessun allergene». Niente lista, niente fonte; il
                    # motivo resta nel warning (revisore 19/12 notte).
        # DIETA (regola 7): sempre dal server; quella del client è già stata buttata (regola 1)
        if solo_nome or v.get("allergeni_stato") == "non_analizzata":
            v["dieta"] = dict(_DIETA_NESSUNA)
        else:
            try:
                # il nome della voce conta come per gli allergeni (ramo diete-conservative):
                # «Paella» con riso e piselli non è vegana. Il nome va come NOME, non come
                # ingrediente: un nome di fantasia non è un «ingrediente non riconosciuto»
                _kw = {"procedimento": _procedimento_voce(v)} if _procedimento_voce(v) else {}
                d = deduci_dieta(_segnali_voce(dict(v, nome="")) or segnali,
                                 nome_piatto=str(v.get("nome") or ""), **_kw)
            except Exception:
                _log.error("deduzione dieta fallita per una voce: nessun bollino", exc_info=True)
                d = dict(_DIETA_NESSUNA)
            presenti = set(_ids_allergeni(v.get("allergeni")) or [])
            if presenti & _ALLERGENI_ANIMALI:
                d["vegano"] = False
            if 1 in presenti:
                d["senza_glutine"] = False
            if 7 in presenti:
                d["senza_lattosio"] = False
            v["dieta"] = d
        # CONFERMA (PR onesta-utente): si riporta solo se il piatto e il risultato dell'analisi
        # sono identici a quelli confermati; altrimenti il ristoratore deve confermare di nuovo.
        _c = conferme.get(imp)
        if _c is not None:
            v["allergeni_conferma"] = _c
            if not conferma_valida(v):
                v.pop("allergeni_conferma", None)
    return da_riconfermare


# ── CONFERMA DEL RISTORATORE (PR onesta-utente, audit FE-02/FE-03, 27/12) ──────────────────
# Gli allergeni e i bollini dedotti dall'app sono PROPOSTE (ALL-1). Sulla carta pubblica (e sul
# PDF) compaiono come dichiarati solo dopo che il ristoratore ha confermato quel piatto, con il
# pulsante «Confermo» nell'editor (POST /v1/menu/<mid>/allergeni/conferma). La responsabilità
# dell'informazione è dell'operatore (D.Lgs 231/2017, art. 19).
# La conferma sta DENTRO la voce (colonna voci, JSONB già esistente): nessuna colonna nuova,
# nessuna migrazione. Registra chi (il proprietario del menu), quando (UTC) e la FIRMA di ciò che
# è stato confermato: impronta del piatto, stato, allergeni certi, possibili e bollini.
# Fail-safe: conferma assente, malformata o diversa dal piatto di adesso = nessuna dichiarazione,
# e la carta dice «allergeni in verifica: chiedere al personale», senza bollini.
_STATI_CONFERMABILI = ("analizzata", "dedotta_dal_nome", "dichiarata")


def _ids_possibili(v):
    try:
        return sorted({int(p["id"]) for p in v.get("allergeni_da_verificare") or []
                       if isinstance(p, dict) and p.get("id") is not None})
    except (TypeError, ValueError, KeyError):
        return None


def _firma_allergeni(v):
    """Ciò che il ristoratore conferma. Se cambia anche una sola parte, la conferma decade."""
    dieta = v.get("dieta") if isinstance(v.get("dieta"), dict) else {}
    return {"impronta": _impronta_voce(v), "stato": v.get("allergeni_stato"),
            "allergeni": _ids_allergeni(v.get("allergeni")),
            "possibili": _ids_possibili(v),
            "dieta": {k: bool(dieta.get(k)) for k in sorted(_DIETA_NESSUNA)}}


def voce_confermabile(v):
    """Si conferma solo un piatto che l'analisi ha davvero esaminato (o con allergeni scritti a
    mano). Una voce «non analizzata» no: zero allergeni trovati non è «nessun allergene» (ALL-2);
    per lei servono ingredienti o allergeni scritti a mano."""
    return (isinstance(v, dict) and v.get("allergeni_stato") in _STATI_CONFERMABILI
            and v.get("allergeni_fonte") in ("dedotti", "ristoratore")
            and _ids_allergeni(v.get("allergeni")) is not None
            and _ids_possibili(v) is not None)


def conferma_valida(v):
    """True solo se il ristoratore ha confermato QUESTO piatto così com'è adesso."""
    try:
        c = v.get("allergeni_conferma") if isinstance(v, dict) else None
        if not isinstance(c, dict) or not c.get("da") or not c.get("il"):
            return False
        return voce_confermabile(v) and c.get("firma") == _firma_allergeni(v)
    except Exception:
        _log.warning("conferma allergeni illeggibile: trattata come assente", exc_info=True)
        return False


# campi che sulla carta pubblica valgono come dichiarazione: senza conferma non escono
_CAMPI_DICHIARAZIONE = ("allergeni", "allergeni_nomi", "allergeni_da_verificare", "dieta",
                        "allergeni_warning")


def voci_per_il_pubblico(voci):
    """Le voci come le vede il CLIENTE (carta /carta/<mid>, /render, PDF). Unico punto di
    passaggio: una voce senza conferma valida perde allergeni, possibili e bollini. Se era stata
    analizzata (o scritta a mano) prende `allergeni_in_verifica` («allergeni in verifica: chiedere
    al personale»); se non era analizzata (menu di prima del 19/12, dati insufficienti) tiene il
    segno già approvato «allergeni non analizzati», che non si può confermare (ALL-2).
    Le voci originali non si modificano."""
    from routes.menu_grafica import voce_non_analizzata
    out = []
    for v in voci or []:
        if not isinstance(v, dict):
            continue
        if conferma_valida(v):
            out.append(v)
            continue
        w = {k: x for k, x in v.items() if k not in _CAMPI_DICHIARAZIONE}
        if not (voce_non_analizzata(v) or v.get("allergeni_stato") == "non_analizzata"):
            w["allergeni_in_verifica"] = True
        out.append(w)
    return out


def _nomi_allergeni(ids, lingua):
    try:
        from routes.allergeni import ALLERGENI_UE
        m = {a["id"]: a for a in ALLERGENI_UE}
    except Exception:
        _log.error("nomi allergeni non disponibili", exc_info=True)
        m = {}
    return [{"id": i, "nome": (m[i][lingua] if i in m else str(i))} for i in ids or []]


def stato_allergeni_voci(voci, lingua):
    """Per l'editor del ristoratore: per ogni voce gli allergeni dedotti (certi, possibili, da
    verificare), i bollini proposti e lo stato della conferma. Non va mai al cliente."""
    lingua = lingua if lingua in ("it", "en", "es") else "it"
    out = []
    for i, v in enumerate(voci or []):
        if not isinstance(v, dict):
            continue
        valida = conferma_valida(v)
        c = v.get("allergeni_conferma") if valida else None
        out.append({
            "indice": i, "nome": str(v.get("nome") or ""),
            "stato": v.get("allergeni_stato") or "non_analizzata",
            "fonte": v.get("allergeni_fonte"),
            "certi": _nomi_allergeni(_ids_allergeni(v.get("allergeni")) or [], lingua),
            "possibili": [{"id": p.get("id"), "nome": p.get("nome"), "motivo": p.get("motivo")}
                          for p in v.get("allergeni_da_verificare") or [] if isinstance(p, dict)],
            "avvertenza": str(v.get("allergeni_warning") or ""),   # testo dell'analisi
            "dieta": {k: bool((v.get("dieta") or {}).get(k)) for k in sorted(_DIETA_NESSUNA)},
            "impronta": v.get("allergeni_impronta") or "",
            "confermabile": voce_confermabile(v),
            "confermata": valida,
            "confermata_il": (c or {}).get("il"),
        })
    return out


AVVISO_MANUALI_DA_RICONFERMARE = {
    "it": "Gli allergeni dichiarati a mano per queste voci non sono stati riportati, perché "
          "ingredienti, descrizione o nome sono cambiati: {nomi}. Ora sono dedotti dagli "
          "ingredienti nuovi; se vuoi, dichiarali di nuovo.",
    "en": "The allergens entered by hand for these items were not kept, because ingredients, "
          "description or name changed: {nomi}. They are now deduced from the new ingredients; "
          "if you wish, enter them again.",
    "es": "Los alérgenos introducidos a mano para estos elementos no se han mantenido, porque "
          "cambiaron los ingredientes, la descripción o el nombre: {nomi}. Ahora se deducen de los "
          "ingredientes nuevos; si quieres, vuelve a introducirlos.",
}


@bp_menu.route("/v1/menu/crea", methods=["POST"])
def menu_crea():
    """Crea un nuovo menu vuoto o con voci iniziali.
    Body: {titolo, locale, lingua, voci:[{nome, prezzo, descrizione, ricetta_id?}]}
    Ritorna l'id del menu creato. Richiede un'identità (X-Token valido o X-Device-Id)."""
    proprietario, errore = _identita_menu()
    if errore:
        return errore
    if not proprietario:
        return jsonify(_IDENTITA_MANCANTE), 401
    _ensure_menu_table()
    body = request.get_json(force=True, silent=True) or {}
    mid = "menu-" + uuid.uuid4().hex[:12]
    titolo = body.get("titolo", "Menu senza titolo")
    locale = body.get("locale", "")
    lingua = body.get("lingua", "it")
    # lingua di motivi e avvertenze salvati nelle voci (revisore 19/12, terzo giro)
    _lingua_all = lingua.strip().lower() if isinstance(lingua, str) else "it"
    if _lingua_all not in ("it", "en", "es"):
        _lingua_all = "it"
    voci = body.get("voci", [])
    tipo_menu = body.get("tipo_menu", "food")   # food | drink | wine | fuso
    filosofia = body.get("filosofia", "")
    tema = body.get("tema_grafico", "gastro-bistrot")  # gastro-bistrot | minimal-blueprint | enoteca-classica
    # ALLERGENI (obbligo di legge UE 1169/2011): deduco gli allergeni per ogni voce dagli
    # ingredienti. Stessa funzione di /salva (_analizza_voci_allergeni).
    if isinstance(voci, list):
        _analizza_voci_allergeni(voci, _lingua_all)
    c = _conn(); cur = c.cursor()
    try:
        # prima istruzione: per un menu d'account, l'account esiste ancora? Se è stato
        # cancellato dopo la verifica del token, nessun menu (corsa con la cancellazione,
        # revisore 19/12 sera).
        if proprietario and proprietario.startswith("u:"):
            from auth import blocca_account
            if not blocca_account(cur, proprietario[2:]):
                c.rollback()
                return jsonify(_SESSIONE_SCADUTA), 401
        cur.execute(
            "INSERT INTO menu (id, titolo, locale, lingua, voci, tipo_menu, filosofia, tema_grafico, proprietario) "
            "VALUES (%s,%s,%s,%s,%s::jsonb,%s,%s,%s,%s)",
            (mid, titolo, locale, lingua, json.dumps(voci, ensure_ascii=False), tipo_menu, filosofia, tema,
             proprietario)
        )
        c.commit()
        out = {"id": mid, "titolo": titolo, "voci": len(voci),
               "tipo_menu": tipo_menu, "tema_grafico": tema}
        out.update(_info_non_analizzate(voci, _lingua_all))
        if isinstance(voci, list):
            out["allergeni_voci"] = stato_allergeni_voci(voci, _lingua_all)   # PR onesta-utente
        return jsonify(out)
    except Exception as e:
        c.rollback()
        if _colonna_mancante(e):
            _log.error("menu_crea: colonna proprietario mancante (G1 non applicato)")
            return _risposta_503()
        return jsonify({"errore": _testo_errore(e)}), 500
    finally:
        _release(c)


@bp_menu.route("/v1/menu/<mid>", methods=["GET"])
def menu_get(mid):
    """Recupera un menu per id (lettura per modifica): solo il proprietario, altrimenti 404."""
    _ensure_menu_table()
    chi, errore = _identita_menu()
    if errore:
        return errore
    negato = _nega_se_non_proprietario(mid, chi)
    if negato is not None:
        return negato
    c = _conn(); cur = c.cursor()
    try:
        cur.execute("SELECT id, titolo, locale, lingua, voci, note, tipo_menu, filosofia, tema_grafico FROM menu WHERE id=%s", (mid,))
        r = cur.fetchone()
        if not r:
            return jsonify({"errore": "menu non trovato"}), 404
        voci = r[4] if isinstance(r[4], list) else (json.loads(r[4]) if r[4] else [])
        out = {"id": r[0], "titolo": r[1], "locale": r[2], "lingua": r[3],
               "voci": voci, "note": r[5],
               "tipo_menu": r[6] or "food", "filosofia": r[7] or "",
               "tema_grafico": r[8] or "gastro-bistrot"}
        if _menu_di_prima(voci):     # non per le voci che questa versione ha segnato «non analizzate»
            out["avviso_allergeni"] = AVVISO_MENU_PREESISTENTE.get(r[3], AVVISO_MENU_PREESISTENTE["it"])
        out.update(_info_non_analizzate(voci, r[3]))
        out["allergeni_voci"] = stato_allergeni_voci(voci, r[3])   # PR onesta-utente
        return jsonify(out)
    finally:
        _release(c)


@bp_menu.route("/v1/menu/<mid>/salva", methods=["POST"])
def menu_salva(mid):
    """Aggiorna un menu esistente (titolo, voci, note). Body come /crea.
    Solo il proprietario; a chiunque altro 404."""
    _ensure_menu_table()
    chi, errore = _identita_menu()
    if errore:
        return errore
    negato = _nega_se_non_proprietario(mid, chi)
    if negato is not None:
        return negato
    body = _corpo_oggetto()
    if body is None:
        return _risposta_corpo_non_valido()
    c = _conn(); cur = c.cursor()
    try:
        da_riconfermare = []
        _lingua_s = body.get("lingua")
        if isinstance(body.get("voci"), list):
            # RICALCOLO LATO SERVER (revisore 19/12): stessa analisi di /crea, sugli ingredienti
            # che arrivano adesso; il menu salvato serve per le dichiarazioni a mano e le conferme.
            # FOR UPDATE (revisione interna #870, P2): la riga resta bloccata fino al commit, così
            # una conferma o una revoca concorrente non si perde (prima: lettura senza lock, e una
            # revoca committata fra questa lettura e l'UPDATE veniva sovrascritta dalla conferma
            # vecchia). Stesso filtro sul proprietario dell'UPDATE.
            cur.execute("SELECT lingua, voci FROM menu WHERE id=%s AND proprietario=%s FOR UPDATE",
                        (mid, chi))
            _rs = cur.fetchone()
            _salvate = (_rs[1] if _rs and isinstance(_rs[1], list)
                        else (json.loads(_rs[1]) if _rs and _rs[1] else []))
            if _lingua_s not in ("it", "en", "es"):
                _lingua_s = _rs[0] if _rs and _rs[0] in ("it", "en", "es") else "it"
            da_riconfermare = _analizza_voci_allergeni(body["voci"], _lingua_s, _salvate)
        campi = []
        valori = []
        if "titolo" in body: campi.append("titolo=%s"); valori.append(body["titolo"])
        if "locale" in body: campi.append("locale=%s"); valori.append(body["locale"])
        if "lingua" in body: campi.append("lingua=%s"); valori.append(body["lingua"])
        if "note" in body: campi.append("note=%s"); valori.append(body["note"])
        if "voci" in body:
            campi.append("voci=%s::jsonb"); valori.append(json.dumps(body["voci"], ensure_ascii=False))
        campi.append("aggiornato_il=NOW()")
        valori.append(mid)
        valori.append(chi)
        # il filtro sul proprietario resta anche nell'UPDATE (difesa in profondità)
        cur.execute(f"UPDATE menu SET {', '.join(campi)} WHERE id=%s AND proprietario=%s", tuple(valori))
        if getattr(cur, "rowcount", 1) == 0:
            c.rollback()
            return jsonify({"errore": "menu non trovato"}), 404
        out = {"ok": True, "id": mid}
        if isinstance(body.get("voci"), list):
            # voci rimaste senza analisi: il ristoratore deve saperlo (revisore 19/12, quarto giro)
            out.update(_info_non_analizzate(body["voci"], _lingua_s))
            out["allergeni_voci"] = stato_allergeni_voci(body["voci"], _lingua_s)   # PR onesta-utente
            out["voci_manuali_da_riconfermare"] = da_riconfermare
            if da_riconfermare:
                out["avviso_voci_manuali_da_riconfermare"] = AVVISO_MANUALI_DA_RICONFERMARE[
                    _lingua_s].format(nomi=", ".join(da_riconfermare))
        c.commit()
        return jsonify(out)
    except Exception as e:
        c.rollback()
        if _colonna_mancante(e):
            return _risposta_503()
        return jsonify({"errore": _testo_errore(e)}), 500
    finally:
        _release(c)


_ERR_CORPO = {"it": "Richiesta non valida: il corpo deve essere un oggetto JSON.",
              "en": "Invalid request: the body must be a JSON object.",
              "es": "Solicitud no válida: el cuerpo debe ser un objeto JSON."}


def _corpo_oggetto():
    """Revisione interna #870 (P2, SEC-11): il corpo JSON delle rotte che scrivono deve essere un
    oggetto. Lista, stringa, numero, null o testo non JSON = None, e la rotta risponde 400 (prima
    `[1,2]` dava 500 per un AttributeError fuori dal try)."""
    body = request.get_json(force=True, silent=True)
    return body if isinstance(body, dict) else None


def _risposta_corpo_non_valido():
    lingua = request.args.get("lang")
    lingua = lingua if lingua in _ERR_CORPO else "it"
    return jsonify({"errore": _ERR_CORPO[lingua], "codice": "dati_non_validi"}), 400


def _impronta_chi(chi):
    """Chi ha confermato, come si salva in `allergeni_conferma.da` (revisione interna #870, P3).
    Per l'anonimo il proprietario è «d:<uuid del dispositivo>», e quell'uuid è la sua credenziale:
    nel JSON della voce va solo un'impronta (SHA-256, 16 cifre esadecimali), che basta a dire che
    la conferma viene da quel dispositivo senza conservarne il valore. L'id dell'account («u:<id>»)
    non è una credenziale e resta com'è."""
    chi = str(chi or "")
    if chi.startswith("d:"):
        return "d:sha256:" + hashlib.sha256(chi.encode("utf-8")).hexdigest()[:16]
    return chi


_CHIAVI_MOSTRATO = ("allergeni", "possibili", "dieta")


def _firma_mostrata(m):
    """Ciò che l'editor ha MOSTRATO al ristoratore per il piatto che conferma (revisione interna
    #870, P1): {allergeni: [id certi], possibili: [id], dieta: {vegano, vegetariano, senza_glutine,
    senza_lattosio: bool}}. Ritorna la forma normalizzata (id ordinati e senza doppioni), oppure
    None se manca o è malformata. Niente coercizioni: «1» non è 1, 1 non è True."""
    if not isinstance(m, dict) or set(m) != set(_CHIAVI_MOSTRATO):
        return None
    out = {}
    for k in ("allergeni", "possibili"):
        lista = m.get(k)
        if not isinstance(lista, list) or len(lista) > 64:
            return None
        if any(isinstance(x, bool) or not isinstance(x, int) or abs(x) > 10**6 for x in lista):
            return None
        out[k] = sorted(set(lista))
    d = m.get("dieta")
    if (not isinstance(d, dict) or set(d) != set(_DIETA_NESSUNA)
            or any(not isinstance(x, bool) for x in d.values())):
        return None
    out["dieta"] = {k: d[k] for k in sorted(_DIETA_NESSUNA)}
    return out


def _parte_mostrabile(firma):
    """Dalla firma del server, le parti che l'editor mostra (stesso formato di _firma_mostrata)."""
    return {k: firma.get(k) for k in _CHIAVI_MOSTRATO}


_ERR_CONFERMA = {
    "dati": {"it": "Richiesta non valida: servono il numero della voce, la sua impronta e, per "
                   "confermare, gli allergeni e i bollini mostrati.",
             "en": "Invalid request: the item number, its fingerprint and, to confirm, the allergens "
                   "and labels shown are needed.",
             "es": "Solicitud no válida: hacen falta el número del elemento, su huella y, para "
                   "confirmar, los alérgenos y distintivos mostrados."},
    "mostrato_diverso": {
        "it": "Gli allergeni o i bollini di questo piatto sono cambiati da quando li hai visti (forse "
              "da un'altra scheda o da un altro dispositivo): la conferma NON è stata salvata. Qui "
              "sotto trovi lo stato aggiornato: ricontrollalo e conferma di nuovo.",
        "en": "This dish's allergens or labels changed since you saw them (perhaps from another tab "
              "or device): the confirmation was NOT saved. The updated state is shown below: check "
              "it and confirm again.",
        "es": "Los alérgenos o los distintivos de este plato han cambiado desde que los viste (quizá "
              "desde otra pestaña u otro dispositivo): la confirmación NO se ha guardado. Abajo "
              "tienes el estado actualizado: revísalo y vuelve a confirmar."},
    "cambiata": {"it": "Questo piatto è cambiato dopo l'ultimo salvataggio: salva di nuovo la carta e "
                       "ricontrolla gli allergeni prima di confermare.",
                 "en": "This dish changed after the last save: save the menu again and check the "
                       "allergens again before confirming.",
                 "es": "Este plato ha cambiado desde el último guardado: vuelve a guardar la carta y "
                       "revisa los alérgenos antes de confirmar."},
    "non_confermabile": {"it": "Gli allergeni di questo piatto non sono stati analizzati: scrivi gli "
                               "ingredienti (o gli allergeni a mano) e salva di nuovo. Non si può "
                               "confermare «nessun allergene» per un piatto non analizzato.",
                         "en": "The allergens of this dish have not been analysed: add the ingredients "
                               "(or the allergens by hand) and save again. You cannot confirm «no "
                               "allergens» for a dish that has not been analysed.",
                         "es": "Los alérgenos de este plato no se han analizado: escribe los "
                               "ingredientes (o los alérgenos a mano) y vuelve a guardar. No se puede "
                               "confirmar «ningún alérgeno» para un plato no analizado."},
}


@bp_menu.route("/v1/menu/<mid>/allergeni/conferma", methods=["POST"])
def menu_conferma_allergeni(mid):
    """Il ristoratore conferma (o ritira la conferma de) gli allergeni e i bollini di UN piatto.
    Body: {indice: int, impronta: "sha256:…", conferma: true|false, lingua?}. Solo il proprietario
    (a chiunque altro 404). Si salva chi (proprietario del menu) e quando (UTC), con la firma di
    ciò che è stato confermato. 409 se il piatto è cambiato o non è stato analizzato."""
    _ensure_menu_table()
    chi, errore = _identita_menu()
    if errore:
        return errore
    negato = _nega_se_non_proprietario(mid, chi)
    if negato is not None:
        return negato
    body = _corpo_oggetto()
    if body is None:
        return _risposta_corpo_non_valido()
    lingua = body.get("lingua") if body.get("lingua") in ("it", "en", "es") else "it"
    indice, impronta = body.get("indice"), body.get("impronta")
    conferma = body.get("conferma", True)
    # P1 (revisione interna #870): per confermare il client manda ciò che l'editor ha MOSTRATO
    # (allergeni certi, possibili, bollini). Il ritiro non lo richiede: togliere una conferma è
    # sempre il lato prudente.
    mostrato = _firma_mostrata(body.get("mostrato")) if conferma is True else None
    if (isinstance(indice, bool) or not isinstance(indice, int) or indice < 0
            or not isinstance(impronta, str) or not impronta or not isinstance(conferma, bool)
            or (conferma and mostrato is None)):
        return jsonify({"errore": _ERR_CONFERMA["dati"][lingua], "codice": "dati_non_validi"}), 400
    c = _conn(); cur = c.cursor()
    try:
        # riga bloccata fino al commit: due conferme insieme non si sovrascrivono a vicenda
        cur.execute("SELECT lingua, voci FROM menu WHERE id=%s AND proprietario=%s FOR UPDATE",
                    (mid, chi))
        r = cur.fetchone()
        if not r:
            c.rollback()
            return jsonify({"errore": "menu non trovato"}), 404
        voci = r[1] if isinstance(r[1], list) else (json.loads(r[1]) if r[1] else [])
        if indice >= len(voci) or not isinstance(voci[indice], dict):
            c.rollback()
            return jsonify({"errore": _ERR_CONFERMA["dati"][lingua], "codice": "dati_non_validi"}), 400
        v = voci[indice]
        if conferma and not voce_confermabile(v):
            c.rollback()
            return jsonify({"errore": _ERR_CONFERMA["non_confermabile"][lingua],
                            "codice": "non_confermabile"}), 409
        if v.get("allergeni_impronta") != impronta or _impronta_voce(v) != impronta:
            c.rollback()
            return jsonify({"errore": _ERR_CONFERMA["cambiata"][lingua],
                            "codice": "piatto_cambiato"}), 409
        firma = _firma_allergeni(v)          # ricalcolata qui, sulla riga bloccata
        if conferma and _parte_mostrabile(firma) != mostrato:
            # stesso piatto, ma allergeni o bollini diversi da quelli che il ristoratore ha visto
            # (allergeni a mano cambiati da un'altra scheda, motore diete cambiato): non si
            # conferma alla cieca, niente si salva (ALL-1, UI-5)
            c.rollback()
            return jsonify({"errore": _ERR_CONFERMA["mostrato_diverso"][lingua],
                            "codice": "allergeni_cambiati"}), 409
        if conferma:
            from datetime import datetime, timezone
            v["allergeni_conferma"] = {
                "da": _impronta_chi(chi),
                "il": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
                "firma": firma,
            }
        else:
            v.pop("allergeni_conferma", None)
        cur.execute("UPDATE menu SET voci=%s::jsonb, aggiornato_il=NOW() WHERE id=%s AND proprietario=%s",
                    (json.dumps(voci, ensure_ascii=False), mid, chi))
        if getattr(cur, "rowcount", 1) == 0:
            c.rollback()
            return jsonify({"errore": "menu non trovato"}), 404
        c.commit()
        return jsonify({"ok": True, "id": mid,
                        "allergeni_voci": stato_allergeni_voci(voci, lingua)})
    except Exception as e:
        c.rollback()
        if _colonna_mancante(e):
            return _risposta_503()
        _log.error("conferma allergeni non salvata", exc_info=True)
        return jsonify({"errore": _testo_errore(e)}), 500
    finally:
        _release(c)


@bp_menu.route("/v1/menu/<mid>/qr", methods=["GET"])
def menu_qr(mid):
    """Genera il QR code del menu (PNG). Punta all'URL pubblico del menu digitale."""
    try:
        import qrcode
    except ImportError:
        return jsonify({"errore": "qrcode non installato"}), 500
    # Il QR deve puntare all'URL pubblico REALE del menu. Se PUBLIC_BASE_URL manca,
    # fail-loud: un QR verso un host fisso errato manderebbe i clienti su un menu
    # sbagliato/morto, in silenzio. Meglio un errore chiaro che un QR inservibile.
    # 1) PUBLIC_BASE_URL se configurata (sorgente autoritativa). 2) altrimenti l'host
    # REALE da cui arriva la richiesta, ricostruito dagli header del proxy (Railway
    # mette X-Forwarded-Proto/Host): e' l'host pubblico vero su cui gira l'app, non un
    # host fisso indovinato. 3) fallback a request.host_url. Cosi' il QR funziona
    # senza env var, ma resta corretto.
    base = (os.environ.get("PUBLIC_BASE_URL") or "").strip()
    if not base:
        proto = (request.headers.get("X-Forwarded-Proto") or request.scheme or "https").split(",")[0].strip()
        host = (request.headers.get("X-Forwarded-Host") or request.headers.get("Host") or request.host or "").split(",")[0].strip()
        if host:
            base = f"{proto}://{host}"
    if not base:
        base = (request.host_url or "").strip()
    if not base:
        _log.error("Host pubblico non ricavabile per il QR del menu %s.", mid)
        return jsonify({"errore": "configurazione server incompleta: host pubblico non ricavabile"}), 503
    # punta alla carta pubblica REALE (/carta/<mid> = la stessa resa HTML del render),
    # non a /menu/<mid> che non esiste.
    url = f"{base.rstrip('/')}/carta/{mid}"
    img = qrcode.make(url)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return send_file(buf, mimetype="image/png", download_name=f"menu-{mid}-qr.png")


@bp_menu.route("/v1/menu/lista", methods=["GET"])
def menu_lista():
    """Lista dei menu del CHIAMANTE (id, titolo, n voci). Senza identità: lista vuota."""
    chi, errore = _identita_menu()
    if errore:
        return errore
    if not chi:
        return jsonify({"menu": [], "totale": 0})
    _ensure_menu_table()
    c = _conn(); cur = c.cursor()
    try:
        try:
            cur.execute("SELECT id, titolo, locale, lingua, jsonb_array_length(voci) FROM menu "
                        "WHERE proprietario=%s ORDER BY aggiornato_il DESC LIMIT 100", (chi,))
            righe = cur.fetchall()
        except Exception as e:
            c.rollback()
            if _colonna_mancante(e):
                return _risposta_503()
            raise
        out = [{"id": r[0], "titolo": r[1], "locale": r[2], "lingua": r[3], "voci": r[4]} for r in righe]
        return jsonify({"menu": out, "totale": len(out)})
    finally:
        _release(c)


# ============================================================
# MENU BUILDER V2 — Analisi EQUILIBRIO SENSORIALE del menu-insieme.
# Direzione decisa (Gemini + OpenAI concordi): partire dall'ASSE DEI GUSTI
# (acido/dolce/amaro/salato/umami + texture), NON dall'aromatico (falsi positivi).
# Output: "il menu vira al 65% sull'asse acido, rischio saturazione". Feature Pro.
# ============================================================

_ASSI = ["acido", "dolce", "amaro", "salato", "umami"]

def _stima_profilo_voce(nome, descrizione=""):
    """L'AI stima il profilo gusto di UNA voce di menu su scala 0-10 per ogni asse.
    Ritorna dict {acido,dolce,amaro,salato,umami, texture} o None se fallisce."""
    from ai import _haiku_raw
    import json as _json, re as _re
    ctx = f"{nome}. {descrizione}".strip()
    prompt = (
        "Sei un tecnico del gusto. Per questo piatto/drink stima l'intensità di ogni gusto su scala 0-10 "
        "(0=assente, 10=dominante) e la texture prevalente. Rispondi SOLO con JSON, nessun'altra parola:\n"
        '{"acido":N,"dolce":N,"amaro":N,"salato":N,"umami":N,"texture":"una parola"}\n\n'
        f"Piatto/drink: {ctx}"
    )
    out = _haiku_raw(prompt, max_tokens=120) or ""
    m = _re.search(r'\{.*\}', out, _re.DOTALL)
    if not m:
        return None
    try:
        d = _json.loads(m.group(0))
        prof = {}
        for a in _ASSI:
            v = d.get(a, 0)
            try: prof[a] = max(0, min(10, float(v)))
            except (TypeError, ValueError): prof[a] = 0.0
        prof["texture"] = str(d.get("texture", "")).strip()[:20]
        return prof
    except Exception:
        return None


# Chiusura bypass AI (B2): prima ogni apertura di /equilibrio rifaceva fino a 15 chiamate AI.
# Ora: (1) il profilo di una voce si calcola UNA volta e si tiene in cache (stesso nome e stessa
# descrizione = stesso profilo); (2) nome e descrizione mandati all'AI hanno una lunghezza massima;
# (3) se serve almeno una chiamata AI vale il limitatore al minuto delle pagine pubbliche
# (budget «equilibrio:»). LIMITE DICHIARATO: la cache sta nella memoria del processo (si svuota
# a ogni riavvio, ogni processo gunicorn ha la sua); è un primo passo, non un tetto di spesa.
_EQ_MAX_NOME = 120
_EQ_MAX_DESCRIZIONE = 300
_EQ_CACHE_MAX = 2000
_eq_cache = {}                 # chiave sha256(nome|descrizione) -> profilo (solo risultati validi)
_eq_lock = threading.Lock()


def _eq_chiave(nome, descrizione):
    return hashlib.sha256(f"{nome}\x1f{descrizione}".encode("utf-8")).hexdigest()


def _eq_cache_get(chiave):
    with _eq_lock:
        p = _eq_cache.get(chiave)
        return dict(p) if p else None


def _eq_cache_set(chiave, profilo):
    with _eq_lock:
        if len(_eq_cache) >= _EQ_CACHE_MAX:
            _eq_cache.pop(next(iter(_eq_cache)))   # la voce più vecchia
        _eq_cache[chiave] = dict(profilo)


# Revisore 22/12: (a) il limitatore conta le SINGOLE chiamate AI, non la richiesta HTTP;
# (b) due richieste simultanee sulla stessa voce non devono fare due chiamate AI.
# Per ogni chiave c'è al massimo UNA stima in corso nel processo: chi arriva dopo aspetta
# il risultato di chi la sta già facendo (fino a _EQ_ATTESA_MAX secondi) invece di chiamare l'AI.
_EQ_ATTESA_MAX = 30
_eq_in_corso = {}              # chiave -> threading.Event della stima in corso


def _eq_profilo(nome_ai, descr_ai, chiave, consenti):
    """(profilo, esito). esito: 'cache' (nessuna chiamata), 'chiamata' (una chiamata AI fatta da
    questa richiesta), 'atteso' (ha aspettato la stima di un'altra richiesta: nessuna chiamata),
    'bloccata' (il limitatore ha negato la chiamata: nessuna chiamata).
    consenti(): il limitatore, chiamato una volta subito prima di ogni singola chiamata AI."""
    with _eq_lock:
        p = _eq_cache.get(chiave)
        if p:
            return dict(p), "cache"
        ev = _eq_in_corso.get(chiave)
        mia = ev is None
        if mia:
            ev = threading.Event()
            _eq_in_corso[chiave] = ev
    if not mia:
        ev.wait(timeout=_EQ_ATTESA_MAX)
        p = _eq_cache_get(chiave)
        return p, "atteso"
    try:
        if not consenti():
            return None, "bloccata"
        p = _stima_profilo_voce(nome_ai, descr_ai)
        if p:
            _eq_cache_set(chiave, p)
        return p, "chiamata"
    finally:
        with _eq_lock:
            _eq_in_corso.pop(chiave, None)
        ev.set()


@bp_menu.route("/v1/menu/<mid>/equilibrio", methods=["GET"])
def menu_equilibrio(mid):
    """V2: analizza l'equilibrio sensoriale del menu salvato. Ritorna il profilo medio sugli assi del gusto
    + eventuali avvisi di squilibrio ('vira sull'acido'). Il valore che giustifica il Pro.
    Solo il proprietario; a chiunque altro 404."""
    _ensure_menu_table()
    chi, errore = _identita_menu()
    if errore:
        return errore
    negato = _nega_se_non_proprietario(mid, chi)
    if negato is not None:
        return negato
    c = _conn(); cur = c.cursor()
    try:
        cur.execute("SELECT titolo, voci FROM menu WHERE id=%s", (mid,))
        r = cur.fetchone()
        if not r:
            return jsonify({"errore": "menu non trovato"}), 404
        titolo = r[0]
        voci = r[1] if isinstance(r[1], list) else (json.loads(r[1]) if r[1] else [])
    finally:
        _release(c)
    if len(voci) < 2:
        return jsonify({"errore": "servono almeno 2 voci per analizzare l'equilibrio"}), 400

    # stimo il profilo di ogni voce (max 15 voci per non esagerare coi tempi)
    profili = []
    texture_count = {}
    # B2: prima la cache; ogni SINGOLA chiamata AI passa dal limitatore (budget «equilibrio:»).
    # Una voce già in cache, o già stimata da un'altra richiesta in corso, non costa niente.
    # Quando il limitatore dice no, non si fanno altre chiamate in questa richiesta: si risponde
    # con le voci già stimate e il numero di quelle rimaste fuori (voci_non_stimate).
    from utils import entro_limite_ai_pubblico, MSG_TROPPE_RICHIESTE_AI
    bloccato = False
    voci_non_stimate = 0
    for v in voci[:15]:
        nome = v.get("nome", "")
        if not nome:
            continue
        nome_ai = str(nome).strip()[:_EQ_MAX_NOME]
        descr_ai = str(v.get("descrizione", "") or "").strip()[:_EQ_MAX_DESCRIZIONE]
        chiave = _eq_chiave(nome_ai, descr_ai)
        if bloccato:
            p = _eq_cache_get(chiave)
        else:
            p, esito = _eq_profilo(nome_ai, descr_ai, chiave,
                                   consenti=lambda: entro_limite_ai_pubblico("equilibrio:"))
            if esito == "bloccata":
                bloccato = True
        # Revisore 22/12 (terzo giro): OGNI voce senza profilo conta come non stimata, qualunque sia
        # il motivo: limitatore, attesa di un'altra richiesta finita senza risultato (stima fallita
        # o più lunga di _EQ_ATTESA_MAX), stima fallita in questa richiesta. Nessuna nuova chiamata AI.
        if not p:
            voci_non_stimate += 1
        if p:
            profili.append({"nome": nome, **p})
            tx = p.get("texture", "")
            if tx:
                texture_count[tx] = texture_count.get(tx, 0) + 1

    if not profili and bloccato:
        return jsonify({"errore": "troppe_richieste", "messaggio": MSG_TROPPE_RICHIESTE_AI}), 429
    if not profili:
        return jsonify({"errore": "non è stato possibile analizzare le voci"}), 500

    n = len(profili)
    # media per asse
    medie = {a: round(sum(p[a] for p in profili) / n, 1) for a in _ASSI}
    somma_totale = sum(medie.values()) or 1
    # percentuale di ogni asse sul totale (per l'avviso "vira al X% sull'asse Y")
    percentuali = {a: round(100 * medie[a] / somma_totale) for a in _ASSI}

    avvisi = []
    # 1) asse dominante: se un gusto supera il 40% del totale
    asse_dom = max(percentuali, key=percentuali.get)
    if percentuali[asse_dom] >= 40:
        avvisi.append(f"Il menu vira al {percentuali[asse_dom]}% sull'asse {asse_dom.upper()}. Rischio di saturazione del palato.")
    # 2) asse assente: un gusto sotto 1.5/10 di media
    for a in _ASSI:
        if medie[a] < 1.5:
            avvisi.append(f"L'asse {a.upper()} è quasi assente (media {medie[a]}/10): il menu manca di contrasto su questo gusto.")
    # 3) texture monotona: se >60% delle voci condivide la stessa texture
    if texture_count:
        tx_dom, tx_n = max(texture_count.items(), key=lambda x: x[1])
        if tx_n / n > 0.6 and tx_n >= 3:
            avvisi.append(f"Texture ripetitiva: {tx_n} voci su {n} sono '{tx_dom}'. Varia la consistenza.")

    if not avvisi:
        avvisi.append("Menu equilibrato: nessun asse domina, buon contrasto tra i gusti.")
    if voci_non_stimate:
        # analisi parziale: lo si dice per primo, così il giudizio non sembra riferito a tutto il menu
        motivo = "per il limite al minuto" if bloccato else "perché la stima non è riuscita"
        avvisi.insert(0, f"Analisi parziale: {n} voci analizzate, {voci_non_stimate} non ancora stimate "
                         f"{motivo}. Riapri tra un minuto per completarla.")

    return jsonify({
        "menu": titolo,
        "voci_analizzate": n,
        "profilo_medio": medie,       # {acido:5, dolce:8, ...} scala 0-10
        "percentuali": percentuali,   # {acido:22%, dolce:35%, ...}
        "texture_dominante": max(texture_count, key=texture_count.get) if texture_count else None,
        "avvisi": avvisi,
        "dettaglio_voci": profili,
        # voci rimaste fuori perché il limite al minuto è stato raggiunto (0 = analisi completa);
        # riaprendo tra un minuto si completano, e le voci già stimate non costano più niente
        "voci_non_stimate": voci_non_stimate,
    })


# ============================================================
# MENU BUILDER V3 — GRAFICA: render del menu come HTML stampabile (PDF via browser).
# 3 template professionali. Palette Matter. Il frontend lo mostra e lo fa stampare/scaricare.
# ============================================================

_TEMPLATE_MENU = {
    "elegante": {
        "font": "Georgia, 'Times New Roman', serif",
        "bg": "#faf6ee", "ink": "#1a1a1a", "accent": "#245979", "linea": "#c77b3f",
    },
    "minimal": {
        "font": "'Helvetica Neue', Arial, sans-serif",
        "bg": "#ffffff", "ink": "#222222", "accent": "#12545d", "linea": "#dddddd",
    },
    "scuro": {
        "font": "'Helvetica Neue', Arial, sans-serif",
        "bg": "#1a2530", "ink": "#f0f0f0", "accent": "#c77b3f", "linea": "#3a4a58",
    },
    # ── 3 temi per le CARTE DEI VINI (identità Matter Bench) ──
    "minimal-blueprint": {
        "font": "'IBM Plex Mono', 'Courier New', monospace",
        "bg": "#ECEBE5", "ink": "#141D22", "accent": "#12545D", "linea": "#12545D",
    },
    "gastro-bistrot": {
        "font": "'Space Grotesk', 'Helvetica Neue', Arial, sans-serif",
        "bg": "#FFFFFF", "ink": "#141D22", "accent": "#245979", "linea": "#245979",
    },
    "enoteca-classica": {
        "font": "Georgia, 'Times New Roman', serif",
        "bg": "#F7F3EA", "ink": "#2A2018", "accent": "#7A2E2E", "linea": "#C77B3F",
    },
    # ── Palette congelata di Matter (verde) — opzionale via ?template=matter-verde ──
    "matter-verde": {
        "font": "'Space Grotesk', 'Helvetica Neue', Arial, sans-serif",
        "bg": "#F3F5EF", "ink": "#1D2A22", "accent": "#1E593C", "linea": "#1E593C",
    },
}

@bp_menu.route("/carta/<mid>", methods=["GET"])
@bp_menu.route("/v1/menu/<mid>/render", methods=["GET"])
def menu_render(mid):
    """Genera il menu come HTML (stampabile PDF, o da mettere su un sito). FLESSIBILE:
    ?template=elegante|minimal|scuro  ?foto=1 (mostra le foto dei piatti)  ?sezioni=1 (raggruppa per sezione)
    Le voci possono avere: nome, prezzo, descrizione, immagine, sezione. La struttura la decide l'utente
    (frontend): il backend rende quello che riceve. Niente template fisso imposto."""
    _ensure_menu_table()
    c = _conn(); cur = c.cursor()
    try:
        cur.execute("SELECT titolo, locale, voci, note FROM menu WHERE id=%s", (mid,))
        r = cur.fetchone()
        if not r:
            return "<h1>Menu non trovato</h1>", 404
        titolo, locale, voci_raw, note = r[0], r[1], r[2], r[3]
        voci_salvate = voci_raw if isinstance(voci_raw, list) else (json.loads(voci_raw) if voci_raw else [])
    finally:
        _release(c)
    # CARTA PUBBLICA (PR onesta-utente): il cliente vede come dichiarati solo gli allergeni e i
    # bollini dei piatti confermati dal ristoratore; gli altri piatti «allergeni in verifica».
    voci = voci_per_il_pubblico(voci_salvate)

    _tema_richiesto = request.args.get("template", "").strip()
    if not _tema_richiesto:
        try:
            _c2 = _conn(); _cur2 = _c2.cursor()
            _cur2.execute("SELECT tema_grafico FROM menu WHERE id=%s", (mid,))
            _tr = _cur2.fetchone(); _cur2.close(); _release(_c2)
            _tema_richiesto = (_tr[0] if _tr and _tr[0] else "gastro-bistrot")
        except Exception:
            _tema_richiesto = "elegante"
    tpl = dict(_TEMPLATE_MENU.get(_tema_richiesto, _TEMPLATE_MENU["gastro-bistrot"]))
    mostra_foto = request.args.get("foto", "0") != "0"
    usa_sezioni = request.args.get("sezioni", "1") != "0"  # default: raggruppa per sezione se presente

    # ── PERSONALIZZAZIONE DEL RISTORATORE (logo, colore, footer) ──
    # ?logo=<url> ?accent=<hex senza #> ?footer=<testo> ?font=<serif|sans>
    logo_url = request.args.get("logo", "").strip()
    accent_custom = request.args.get("accent", "").strip()
    if accent_custom:
        # accetto sia "245979" sia "%23245979"; metto io il #
        accent_custom = accent_custom.lstrip("#")
        if len(accent_custom) in (3, 6) and all(ch in "0123456789abcdefABCDEF" for ch in accent_custom):
            tpl["accent"] = "#" + accent_custom
            tpl["linea"] = "#" + accent_custom  # la linea segue l'accento scelto
    footer_custom = request.args.get("footer", "").strip()
    font_scelta = request.args.get("font", "").strip()
    if font_scelta == "serif":
        tpl["font"] = "Georgia, 'Times New Roman', serif"
    elif font_scelta == "sans":
        tpl["font"] = "'Helvetica Neue', Arial, sans-serif"
    # token tema identità del locale: chiaro (default) | scuro — lo legge render_carta
    variante = request.args.get("variante", "").strip()

    def esc(s):
        # anche le virgolette: esc finisce in src="…" e alt="…" (revisione #880)
        return _html_esc(str(s or ""), quote=True)

    def render_voce(v):
        nome = esc(v.get("nome", ""))
        prezzo = esc(v.get("prezzo", ""))
        desc = esc(v.get("descrizione", ""))
        img = v.get("immagine", "")
        foto_html = ""
        if mostra_foto and img:
            foto_html = f'<div class="voce-foto"><img src="{esc(img)}" alt="{nome}" loading="lazy"></div>'
        # allergeni (numeri UE) accanto al nome - obbligo di legge anche sul menu digitale
        _all = v.get("allergeni") or []
        all_html = ""
        if _all:
            all_html = ' <span class="voce-allergeni">(' + ", ".join(str(a) for a in sorted(_all)) + ')</span>'
        # badge dietetici (vegano/senza glutine) - filtri come One2One
        _dieta = v.get("dieta") or {}
        badge = []
        if _dieta.get("vegano"): badge.append('<span class="badge-dieta veg">🌱 Vegano</span>')
        elif _dieta.get("vegetariano"): badge.append('<span class="badge-dieta veg">Vegetariano</span>')
        if _dieta.get("senza_glutine"): badge.append('<span class="badge-dieta gf">Senza glutine</span>')
        if _dieta.get("senza_lattosio"): badge.append('<span class="badge-dieta gf">Senza lattosio</span>')
        badge_html = ('<div class="voce-badge">' + " ".join(badge) + '</div>') if badge else ''
        return f'''
        <div class="voce{' voce-con-foto' if (mostra_foto and img) else ''}">
          {foto_html}
          <div class="voce-testo">
            <div class="voce-riga">
              <span class="voce-nome">{nome}{all_html}</span>
              <span class="voce-punti"></span>
              <span class="voce-prezzo">{prezzo}</span>
            </div>
            {f'<div class="voce-desc">{desc}</div>' if desc else ''}
            {badge_html}
          </div>
        </div>'''

    # raggruppo per sezione preservando l'ordine (per il renderer grafico deterministico)
    sezioni_ord = []
    if usa_sezioni and any(v.get("sezione") for v in voci):
        _idx = {}
        for v in voci:
            sez = (v.get("sezione") or "").strip()
            if sez not in _idx:
                _idx[sez] = len(sezioni_ord); sezioni_ord.append((sez, []))
            sezioni_ord[_idx[sez]][1].append(v)
    else:
        sezioni_ord = [("", list(voci))]

    # lingua del menu per legenda e «da verificare» (come il PDF di riserva); fallback it
    _lingua_carta = "it"
    try:
        _c3 = _conn(); _cur3 = _c3.cursor()
        _cur3.execute("SELECT lingua FROM menu WHERE id=%s", (mid,))
        _lr3 = _cur3.fetchone(); _cur3.close(); _release(_c3)
        _lingua_carta = (_lr3[0] if _lr3 and _lr3[0] in ("it", "en", "es") else "it")
    except Exception:
        _log.debug("menu %s: lingua non determinata, fallback 'it'", mid, exc_info=True)

    # legenda allergeni (obbligo UE 1169/2011) dagli allergeni effettivamente usati
    _all_usati = set()
    for _vv in voci:
        for _aa in (_vv.get('allergeni') or []):
            _all_usati.add(_aa)
    legenda = []
    if _all_usati:
        try:
            from routes.allergeni import ALLERGENI_UE as _AU
            _ml = {a['id']: a for a in _AU}
            legenda = [(x, _ml[x][_lingua_carta]) for x in sorted(_all_usati) if x in _ml]
        except Exception:
            # LEGALE (Reg. UE 1169/2011): la legenda è obbligatoria anche sul menu digitale.
            # Si logga (Sentry) invece di ingoiare, ma non si blocca la pagina.
            _log.error("menu %s: legenda allergeni non costruita (obbligo UE 1169/2011)",
                       mid, exc_info=True)
            legenda = []

    # GRAFICA DETERMINISTICA: layout disegnati a mano (routes/menu_grafica), non temi ricolorati.
    from routes.menu_grafica import (casi_avviso_allergeni, render_carta, valore_header_avviso,
                                     voce_in_verifica)
    # avvisi al cliente: calcolati sui piatti confermati (gli altri hanno già «in verifica»)
    _casi = casi_avviso_allergeni([v for v in voci if not voce_in_verifica(v)])
    dati = {
        "titolo": titolo, "locale": locale, "note": note,
        "logo": logo_url, "footer": footer_custom,
        "accent": accent_custom,          # hex grezzo; render_carta lo valida
        "variante": variante,             # chiaro|scuro (token tema)
        "font": font_scelta,              # classica|grazia|moderna|espressiva ("" = default impianto)
        "sezioni": sezioni_ord, "legenda": legenda,
        "da_verificare": _righe_da_verificare(voci, _lingua_carta),   # possibili: sezione separata
        "lingua": _lingua_carta,
        "allergeni_manuali": _allergeni_manuali(voci),
        # revisore 19/12, quarto giro: avviso al cliente in alto + voci segnate «non analizzate»;
        # revisore 19/12 notte: preesistente / informazioni insufficienti / dedotte dal nome
        "avviso_preesistente": _casi["preesistente"],
        "avviso_informazioni_insufficienti": _casi["insufficienti"],
        "avviso_dedotte_dal_nome": _casi["dedotte"],
        "avviso_in_verifica": any(voce_in_verifica(v) for v in voci),
        "segna_non_analizzate": True,
        "segna_dedotte_dal_nome": True,
    }
    html = render_carta(_tema_richiesto, dati)
    from flask import Response
    resp = Response(html, mimetype="text/html")
    # header per le pagine del ristoratore: come prima, su tutte le voci salvate
    _valore_avviso = valore_header_avviso(casi_avviso_allergeni(voci_salvate))
    if _valore_avviso:
        resp.headers[_HEADER_AVVISO] = _valore_avviso
    return resp

@bp_menu.route("/v1/menu/templates", methods=["GET"])
def menu_templates():
    """Elenca i template grafici disponibili per il menu (grafiche deterministiche)."""
    from routes.menu_grafica import TEMPLATES
    return jsonify({"templates": TEMPLATES})


# ── UPLOAD LOGO su Cloudinary (per la personalizzazione del menu) ──
_MAX_BYTE_LOGO = 3 * 1024 * 1024


@bp_menu.route("/v1/menu/upload-logo", methods=["POST"])
def menu_upload_logo():
    """Riceve un file immagine (logo del ristoratore), lo carica su Cloudinary, torna {url}.
    Il frontend poi passa quell'url a /v1/menu/render come ?logo=<url>.
    Accetta multipart/form-data con campo 'file'. Richiede un'identità (X-Token o X-Device-Id)."""
    # Revisione interna #879, secondo giro (P1, classe «risorse illimitate da un input dell'utente»): il corpo si
    # controlla dall'intestazione PRIMA di leggerlo e il file si legge al massimo fino al tetto di 3 MB (+1 byte per
    # sapere che è oltre): prima si leggeva intero in memoria e solo dopo si controllava il peso.
    from preparazione_foto import corpo_troppo_grande
    if corpo_troppo_grande(_MAX_BYTE_LOGO + 1024 * 1024):
        return jsonify({"errore": "logo troppo grande (max 3MB)"}), 413
    chi, errore = _identita_menu()
    if errore:
        return errore
    if not chi:
        return jsonify(_IDENTITA_MANCANTE), 401
    f = request.files.get("file")
    if not f:
        return jsonify({"errore": "nessun file (campo 'file' mancante)"}), 400
    img_bytes = f.read(_MAX_BYTE_LOGO + 1)
    if not img_bytes:
        return jsonify({"errore": "file vuoto"}), 400
    if len(img_bytes) > _MAX_BYTE_LOGO:
        return jsonify({"errore": "logo troppo grande (max 3MB)"}), 400
    try:
        from pixabay_riempi import _carica_cloudinary
        import time as _t
        public_id = f"logo-menu-{int(_t.time())}"
        url = _carica_cloudinary(img_bytes, public_id)
        if url:
            return jsonify({"url": url, "public_id": public_id})
        return jsonify({"errore": "upload fallito (Cloudinary non configurato o errore)"}), 500
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)}), 500


# ── RENDER MENU DA BODY (per menu in localStorage senza id server-side) ──
@bp_menu.route("/v1/menu/render", methods=["POST"])
def menu_render_body():
    """Come /v1/menu/<id>/render ma riceve il menu NEL BODY (non serve id server-side).
    Per i menu salvati solo in localStorage sul frontend.
    Body: {titolo, locale, voci:[{nome,prezzo,descrizione,sezione,immagine}], note,
           template?, logo?, accent?, footer?, font?}"""
    body = request.json or {}
    titolo = body.get("titolo", "Menu")
    locale = body.get("locale", "")
    note = body.get("note", "")
    voci = body.get("voci", []) or []

    tpl = dict(_TEMPLATE_MENU.get(body.get("template", "elegante"), _TEMPLATE_MENU["elegante"]))
    mostra_foto = bool(body.get("foto", False))
    usa_sezioni = body.get("sezioni", True)
    logo_url = (body.get("logo") or "").strip()
    accent_custom = (body.get("accent") or "").strip().lstrip("#")
    if accent_custom and len(accent_custom) in (3, 6) and all(c in "0123456789abcdefABCDEF" for c in accent_custom):
        tpl["accent"] = "#" + accent_custom
        tpl["linea"] = "#" + accent_custom
    footer_custom = (body.get("footer") or "").strip()
    font_scelta = (body.get("font") or "").strip()
    if font_scelta == "serif": tpl["font"] = "Georgia, 'Times New Roman', serif"
    elif font_scelta == "sans": tpl["font"] = "'Helvetica Neue', Arial, sans-serif"

    def esc(s):
        # anche le virgolette: esc finisce in src="…" e alt="…" (revisione #880)
        return _html_esc(str(s or ""), quote=True)

    def render_voce(v):
        nome = esc(v.get("nome", "")); prezzo = esc(v.get("prezzo", "")); desc = esc(v.get("descrizione", ""))
        img = v.get("immagine", ""); foto_html = ""
        if mostra_foto and img:
            foto_html = f'<div class="voce-foto"><img src="{esc(img)}" alt="{nome}" loading="lazy"></div>'
        return f'''<div class="voce{' voce-con-foto' if (mostra_foto and img) else ''}">{foto_html}
          <div class="voce-testo"><div class="voce-riga"><span class="voce-nome">{nome}</span>
          <span class="voce-punti"></span><span class="voce-prezzo">{prezzo}</span></div>
          {f'<div class="voce-desc">{desc}</div>' if desc else ''}</div></div>'''

    corpo = ""
    if usa_sezioni and any(v.get("sezione") for v in voci):
        sezioni = {}; ordine = []
        for v in voci:
            sez = v.get("sezione", "") or "\u200b"
            if sez not in sezioni: sezioni[sez] = []; ordine.append(sez)
            sezioni[sez].append(v)
        for sez in ordine:
            titolo_sez = f'<h2 class="menu-sezione">{esc(sez)}</h2>' if sez.strip() else ''
            corpo += f'<div class="sezione-blocco">{titolo_sez}{"".join(render_voce(v) for v in sezioni[sez])}</div>'
    else:
        corpo = ''.join(render_voce(v) for v in voci)

    html = f'''<!DOCTYPE html><html lang="it"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{esc(titolo)}</title>
<style>@page {{ size:A4; margin:18mm; }} *{{box-sizing:border-box;}}
body{{font-family:{tpl["font"]};background:{tpl["bg"]};color:{tpl["ink"]};margin:0 auto;padding:40px;max-width:820px;}}
.menu-head{{text-align:center;border-bottom:2px solid {tpl["linea"]};padding-bottom:20px;margin-bottom:28px;}}
.menu-logo{{max-width:140px;max-height:90px;margin:0 auto 12px;display:block;object-fit:contain;}}
.menu-titolo{{font-size:34px;letter-spacing:2px;margin:0 0 6px;color:{tpl["accent"]};}}
.menu-locale{{font-size:14px;opacity:.7;letter-spacing:1px;text-transform:uppercase;}}
.menu-sezione{{font-size:20px;color:{tpl["accent"]};letter-spacing:1px;text-transform:uppercase;border-bottom:1px solid {tpl["linea"]};padding-bottom:6px;margin:28px 0 16px;}}
.voce{{margin-bottom:18px;}} .voce-con-foto{{display:flex;gap:14px;align-items:flex-start;}}
.voce-foto img{{width:84px;height:84px;object-fit:cover;border-radius:8px;}} .voce-testo{{flex:1;}}
.voce-riga{{display:flex;align-items:baseline;}} .voce-nome{{font-size:18px;font-weight:600;}}
.voce-punti{{flex:1;border-bottom:1px dotted {tpl["linea"]};margin:0 8px;transform:translateY(-4px);}}
.voce-prezzo{{font-size:17px;color:{tpl["accent"]};font-weight:600;white-space:nowrap;}}
.voce-desc{{font-size:13px;opacity:.78;margin-top:3px;font-style:italic;}}
.menu-note{{margin-top:30px;font-size:12px;opacity:.6;text-align:center;}}
.menu-foot{{text-align:center;margin-top:36px;font-size:11px;opacity:.45;}}
@media print{{body{{padding:0;}}}}</style></head><body>
<div class="menu-head">{f'<img class="menu-logo" src="{esc(logo_url)}" alt="logo">' if logo_url else ''}
<h1 class="menu-titolo">{esc(titolo)}</h1>{f'<div class="menu-locale">{esc(locale)}</div>' if locale else ''}</div>
<div class="menu-corpo">{corpo}</div>{f'<div class="menu-note">{esc(note)}</div>' if note else ''}
<div class="menu-foot">{esc(footer_custom) if footer_custom else 'Creato con Matter'}</div></body></html>'''
    from flask import Response
    return Response(html, mimetype="text/html")


def _pdf_via_pdfshift(source, timeout=35):
    """HTML->PDF via PDFShift (motore Chrome): il PDF è IDENTICO alla carta web.
    'source' = URL pubblico della carta (o stringa HTML). Ritorna i bytes del PDF, oppure
    None se la chiave manca o l'API non risponde (il chiamante ripiega su reportlab).
    Deterministico: nessuna grafica generata, solo rendering fedele dell'HTML fatto a mano."""
    import os as _os, json as _j, urllib.request as _u
    key = _os.environ.get("PDFSHIFT_API_KEY")
    if not key:
        return None
    payload = {"source": source, "format": "A4", "sandbox": False, "delay": 600}
    body = _j.dumps(payload).encode("utf-8")
    req = _u.Request("https://api.pdfshift.io/v3/convert/pdf", data=body,
                     headers={"X-API-Key": key, "Content-Type": "application/json"}, method="POST")
    try:
        with _u.urlopen(req, timeout=timeout) as resp:
            data = resp.read()
        return data if (data and data[:4] == b"%PDF") else None
    except Exception:
        _log.warning("PDFShift: conversione fallita, ripiego su reportlab", exc_info=True)
        return None


@bp_menu.route("/v1/menu/<mid>/pdf", methods=["GET"])
def menu_pdf(mid):
    """Genera il menu come PDF VERO scaricabile (non 'stampa dal browser').
    Stessi parametri di /render: ?template= ?accent= ?footer= ?logo= (url immagine).
    PDF ad alta fedeltà via PDFShift (= carta web); fallback reportlab se la chiave manca
    o l'API non risponde. Pronto per la stampa A4. Solo il proprietario; a chiunque altro 404."""
    _ensure_menu_table()
    chi, errore = _identita_menu()
    if errore:
        return errore
    negato = _nega_se_non_proprietario(mid, chi)
    if negato is not None:
        return negato

    # STRADA VERA: rendo la stessa /carta via PDFShift (HTML->PDF, Chrome) -> PDF = web.
    try:
        import os as _os
        if _os.environ.get("PDFSHIFT_API_KEY"):
            # Passiamo a PDFShift l'HTML GIA' renderizzato come 'source', NON l'URL della
            # carta: il Chrome di PDFShift blocca la navigazione verso il nostro dominio
            # (net::ERR_BLOCKED_BY_CLIENT) e ogni conversione falliva, ripiegando su reportlab.
            # Con l'HTML non c'e' alcuna pagina da caricare: rende direttamente il markup
            # (deterministico, con Google Fonts + CSS inline). menu_render legge template/accent
            # da request.args, gli stessi di questa richiesta.
            _resp_html = menu_render(mid)
            _html = (_resp_html.get_data(as_text=True) if hasattr(_resp_html, "get_data")
                     else (_resp_html if isinstance(_resp_html, str) else None))
            _pdf_bytes = _pdf_via_pdfshift(_html) if (_html and _html.strip()) else None
            if _pdf_bytes:
                from flask import Response as _Resp
                _h = {"Content-Disposition": 'attachment; filename="menu.pdf"'}
                # menu preesistente: l'avviso al ristoratore viaggia con il PDF (vedi menu_render)
                _avv = getattr(_resp_html, "headers", {}).get(_HEADER_AVVISO)
                if _avv:
                    _h[_HEADER_AVVISO] = _avv
                return _Resp(_pdf_bytes, mimetype="application/pdf", headers=_h)
    except Exception:
        _log.warning("menu %s: PDFShift non disponibile, uso reportlab", mid, exc_info=True)
    c = _conn(); cur = c.cursor()
    try:
        cur.execute("SELECT titolo, locale, voci, note FROM menu WHERE id=%s", (mid,))
        r = cur.fetchone()
        if not r:
            return jsonify({"errore": "menu non trovato"}), 404
        titolo, locale, voci_raw, note = r[0], r[1], r[2], r[3]
        voci_salvate = voci_raw if isinstance(voci_raw, list) else (json.loads(voci_raw) if voci_raw else [])
    finally:
        _release(c)
    # il PDF va ai clienti come la carta: stesse regole (PR onesta-utente)
    voci = voci_per_il_pubblico(voci_salvate)

    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.units import mm
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.colors import HexColor
        from reportlab.platypus import (SimpleDocTemplate, Paragraph, Spacer, Table,
                                        TableStyle, Image as RLImage, HRFlowable)
    except Exception:
        return jsonify({"errore": "generatore PDF non disponibile"}), 500

    # template/colori (come /render)
    _tema_richiesto = request.args.get("template", "").strip()
    if not _tema_richiesto:
        try:
            _c2 = _conn(); _cur2 = _c2.cursor()
            _cur2.execute("SELECT tema_grafico FROM menu WHERE id=%s", (mid,))
            _tr = _cur2.fetchone(); _cur2.close(); _release(_c2)
            _tema_richiesto = (_tr[0] if _tr and _tr[0] else "gastro-bistrot")
        except Exception:
            _tema_richiesto = "elegante"
    tpl = dict(_TEMPLATE_MENU.get(_tema_richiesto, _TEMPLATE_MENU["gastro-bistrot"]))
    accent_custom = request.args.get("accent", "").strip().lstrip("#")
    if accent_custom and len(accent_custom) in (3, 6) and all(ch in "0123456789abcdefABCDEF" for ch in accent_custom):
        tpl["accent"] = "#" + accent_custom
        tpl["linea"] = "#" + accent_custom
    # personalizzazione LIBERA aggiuntiva: sfondo, testo, linea, font (indipendenti dal template)
    for _par, _key in (("bg", "bg"), ("ink", "ink"), ("linea", "linea")):
        _v = request.args.get(_par, "").strip().lstrip("#")
        if _v and len(_v) in (3, 6) and all(ch in "0123456789abcdefABCDEF" for ch in _v):
            tpl[_key] = "#" + _v
    _font_req = request.args.get("font", "").strip().lower()  # serif | sans | mono
    if _font_req in ("serif", "sans", "mono"):
        tpl["font"] = {"serif": "Georgia, serif", "sans": "Helvetica, sans-serif",
                       "mono": "'IBM Plex Mono', monospace"}[_font_req]
    footer_custom = request.args.get("footer", "").strip()
    logo_url = request.args.get("logo", "").strip()

    ACCENT = HexColor(tpl["accent"]); INK = HexColor(tpl["ink"]); LINEA = HexColor(tpl["linea"])
    _fl = tpl["font"].lower()
    # ATTENZIONE: "sans-serif" contiene "serif" — vanno esclusi i sans. Un font è serif SOLO se
    # ha georgia/times/serif MA NON sans/space grotesk/helvetica/inter/arial.
    _is_sans = any(s in _fl for s in ("sans", "space grotesk", "helvetica", "inter", "arial"))
    is_serif = (not _is_sans) and ("serif" in _fl or "georgia" in _fl or "times" in _fl)
    is_mono = "mono" in _fl or "plex mono" in _fl or "courier" in _fl
    # provo a registrare i font VERI del brand (Space Grotesk / Inter). Se i .ttf non ci sono,
    # fallback su Helvetica (sans, pulito) — MAI Times serif di default (stonava col design system).
    font_titolo = "Helvetica-Bold"; font_body = "Helvetica"
    try:
        import os as _os
        from reportlab.pdfbase import pdfmetrics as _pm
        from reportlab.pdfbase.ttfonts import TTFont as _TTF
        _font_dir = _os.path.join(_os.path.dirname(_os.path.dirname(__file__)), "static", "fonts")
        _sg = _os.path.join(_font_dir, "SpaceGrotesk-Bold.ttf")
        _in = _os.path.join(_font_dir, "Inter-Regular.ttf")
        if _os.path.exists(_sg) and _os.path.exists(_in):
            _pm.registerFont(_TTF("SpaceGrotesk", _sg))
            _pm.registerFont(_TTF("Inter", _in))
            font_titolo = "SpaceGrotesk"; font_body = "Inter"
    except Exception:
        pass
    # solo se l'utente chiede ESPLICITAMENTE serif/mono, uso quelli; altrimenti resta sans/brand
    if is_mono:
        font_titolo = "Courier-Bold"; font_body = "Courier"
    elif is_serif and font_body == "Helvetica":
        # l'utente ha chiesto serif E non ho i font brand -> uso Times solo su richiesta esplicita
        font_titolo = "Times-Bold"; font_body = "Times-Roman"

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, topMargin=20*mm, bottomMargin=18*mm,
                            leftMargin=22*mm, rightMargin=22*mm, title=str(titolo or "Menu"))
    styles = getSampleStyleSheet()
    st_titolo = ParagraphStyle("Tit", parent=styles["Title"], fontName=font_titolo,
                               textColor=ACCENT, fontSize=26, spaceAfter=2, alignment=1)
    st_locale = ParagraphStyle("Loc", parent=styles["Normal"], fontName=font_body,
                               textColor=INK, fontSize=11, alignment=1, spaceAfter=6)
    st_sezione = ParagraphStyle("Sez", parent=styles["Heading2"], fontName=font_titolo,
                                textColor=ACCENT, fontSize=14, spaceBefore=12, spaceAfter=4)
    st_nome = ParagraphStyle("Nome", parent=styles["Normal"], fontName=font_body,
                             textColor=INK, fontSize=11, leading=14)
    st_prezzo = ParagraphStyle("Prz", parent=styles["Normal"], fontName=font_titolo,
                               textColor=ACCENT, fontSize=11, alignment=2)
    st_desc = ParagraphStyle("Desc", parent=styles["Normal"], fontName=font_body,
                             textColor=HexColor("#666666"), fontSize=8.5, leading=11, spaceAfter=3)
    st_footer = ParagraphStyle("Foot", parent=styles["Normal"], fontName=font_body,
                               textColor=HexColor("#888888"), fontSize=8, alignment=1)

    story = []
    def esc(s): return (str(s or "")).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    # logo (se url fornito e scaricabile)
    if logo_url:
        try:
            import urllib.request
            req = urllib.request.Request(logo_url, headers={"User-Agent": "Mozilla/5.0"})
            logo_data = io.BytesIO(urllib.request.urlopen(req, timeout=8).read())
            im = RLImage(logo_data); im._restrictSize(45*mm, 25*mm); im.hAlign = "CENTER"
            story.append(im); story.append(Spacer(1, 6))
        except Exception:
            pass

    story.append(Paragraph(esc(titolo or "Menu"), st_titolo))
    if locale:
        story.append(Paragraph(esc(locale), st_locale))
    story.append(HRFlowable(width="40%", thickness=1.2, color=LINEA, spaceBefore=4, spaceAfter=8, hAlign="CENTER"))

    # MENU NON (DEL TUTTO) ANALIZZATO (revisore 19/12, quarto giro): avviso al cliente in alto,
    # prima dei piatti, come sulla carta web; le voci non analizzate sono segnate una per una.
    from routes.menu_grafica import (AVVISO_CARTA_TESTI, casi_avviso_allergeni,
                                     testo_avviso_allergeni, valore_header_avviso,
                                     voce_dedotta_dal_nome, voce_in_verifica,
                                     voce_non_analizzata)
    _lingua_avv = "it"
    try:
        _cl = _conn(); _clc = _cl.cursor()
        _clc.execute("SELECT lingua FROM menu WHERE id=%s", (mid,))
        _lr = _clc.fetchone(); _clc.close(); _release(_cl)
        _lingua_avv = (_lr[0] if _lr and _lr[0] in ("it", "en", "es") else "it")
    except Exception:
        _log.debug("menu %s: lingua non determinata, fallback 'it'", mid, exc_info=True)
    _t_avv = AVVISO_CARTA_TESTI[_lingua_avv]
    _casi_avv = casi_avviso_allergeni([v for v in voci if not voce_in_verifica(v)])  # come la carta
    _casi_avv["in_verifica"] = any(voce_in_verifica(v) for v in voci)
    _testo_avv = testo_avviso_allergeni(_casi_avv, _lingua_avv)
    if _testo_avv:
        st_avv = ParagraphStyle("Avv", parent=styles["Normal"], fontName=font_body, fontSize=9,
                                textColor=INK, leading=12, borderColor=HexColor("#999999"),
                                borderWidth=0.6, borderPadding=6, spaceBefore=4, spaceAfter=12)
        story.append(Paragraph(esc(_testo_avv), st_avv))

    # raggruppo per sezione
    _allergeni_usati = set()  # raccolgo gli allergeni presenti per la legenda finale
    def riga_voce(v):
        nome = esc(v.get("nome", "")); prezzo = esc(v.get("prezzo", "")); desc = esc(v.get("descrizione", ""))
        # numeri allergeni accanto al nome (obbligo di legge UE 1169/2011)
        _all = v.get("allergeni") or []
        if _all:
            _allergeni_usati.update(_all)
            nome = nome + ' <font size="7" color="#888888">(' + ", ".join(str(a) for a in sorted(_all)) + ')</font>'
        if voce_in_verifica(v):
            nome = nome + ' <font size="7" color="#666666"><i>(' + esc(_t_avv["segno_in_verifica"]) + ')</i></font>'
        elif voce_non_analizzata(v):
            nome = nome + ' <font size="7" color="#666666"><i>(' + esc(_t_avv["segno"]) + ')</i></font>'
        elif voce_dedotta_dal_nome(v):
            nome = nome + ' <font size="7" color="#666666"><i>(' + esc(_t_avv["segno_dedotta"]) + ')</i></font>'
        t = Table([[Paragraph(nome, st_nome), Paragraph(prezzo, st_prezzo)]],
                  colWidths=[125*mm, 35*mm])
        t.setStyle(TableStyle([("VALIGN",(0,0),(-1,-1),"TOP"),("LEFTPADDING",(0,0),(-1,-1),0),
                               ("RIGHTPADDING",(0,0),(-1,-1),0),("TOPPADDING",(0,0),(-1,-1),2),
                               ("BOTTOMPADDING",(0,0),(-1,-1),0)]))
        story.append(t)
        if desc:
            story.append(Paragraph(desc, st_desc))

    sezioni = {}
    ordine_sez = []
    # AUTO-SEZIONI per le carte vini: se tipo_menu=wine e le voci non hanno già una sezione,
    # le classifico per tipologia dal nome (Bollicine/Bianchi/Rosati/Rossi/Dolci).
    _tipo_menu = _tema_richiesto  # riuso: il tema può indicare wine, ma leggo anche dal DB
    try:
        _cc = _conn(); _ccur = _cc.cursor()
        _ccur.execute("SELECT tipo_menu FROM menu WHERE id=%s", (mid,))
        _tr = _ccur.fetchone(); _ccur.close(); _release(_cc)
        _is_wine = (_tr and _tr[0] == "wine")
    except Exception:
        _is_wine = False
    _voci_senza_sez = all(not (v.get("sezione") or "") for v in voci)
    if _is_wine and _voci_senza_sez and voci:
        def _classifica_vino(nome):
            n = (nome or "").lower()
            if any(k in n for k in ("spumante", "champagne", "franciacorta", "prosecco", "bollicin", "brut", "metodo classico", "cava")):
                return "Bollicine"
            if any(k in n for k in ("passito", "moscato", "sauternes", "vin santo", "dolce", "recioto", "dessert")):
                return "Dolci e da Dessert"
            if any(k in n for k in ("rosato", "rosé", "rose", "cerasuolo")):
                return "Rosati"
            if any(k in n for k in ("rosso", "barolo", "chianti", "nebbiolo", "sangiovese", "merlot", "cabernet", "primitivo", "aglianico", "montepulciano", "nero d'avola")):
                return "Rossi"
            if any(k in n for k in ("bianco", "vermentino", "chardonnay", "sauvignon", "riesling", "gewurz", "verdicchio", "fiano", "greco", "falanghina", "pinot grigio")):
                return "Bianchi"
            return "Altri Vini"
        _ordine_wine = ["Bollicine", "Bianchi", "Rosati", "Rossi", "Dolci e da Dessert", "Altri Vini"]
        for v in voci:
            v["sezione"] = _classifica_vino(v.get("nome", ""))
        # riordino le voci secondo l'ordine enologico
        voci = sorted(voci, key=lambda v: _ordine_wine.index(v["sezione"]) if v["sezione"] in _ordine_wine else 99)
    for v in voci:
        s = v.get("sezione") or ""
        if s not in sezioni:
            sezioni[s] = []; ordine_sez.append(s)
        sezioni[s].append(v)

    if len(ordine_sez) == 1 and ordine_sez[0] == "":
        for v in voci: riga_voce(v)
    else:
        for s in ordine_sez:
            if s:
                story.append(Paragraph(esc(s), st_sezione))
            for v in sezioni[s]: riga_voce(v)

    if footer_custom or note:
        story.append(Spacer(1, 14))
        story.append(HRFlowable(width="30%", thickness=0.6, color=LINEA, spaceBefore=2, spaceAfter=6, hAlign="CENTER"))
        story.append(Paragraph(esc(footer_custom or note), st_footer))

    # LEGENDA ALLERGENI (obbligo di legge UE 1169/2011): la lista dei 14 in fondo al menu.
    if _allergeni_usati:
        try:
            from routes.allergeni import ALLERGENI_UE
            _lingua_menu = "it"
            try:
                _cl = _conn(); _clc = _cl.cursor()
                _clc.execute("SELECT lingua FROM menu WHERE id=%s", (mid,))
                _lr = _clc.fetchone(); _clc.close(); _release(_cl)
                _lingua_menu = (_lr[0] if _lr and _lr[0] in ("it","en","es") else "it")
            except Exception:
                # fallback non pericoloso: la lingua ricade su "it". Lo si logga comunque
                # (niente swallow silenzioso), ma non blocca la legenda.
                _log.debug("menu %s: lingua non determinata, fallback 'it'", mid, exc_info=True)
            _map_leg = {a["id"]: a for a in ALLERGENI_UE}
            _voci_leg = ["<b>%d</b> %s" % (i, _map_leg[i][_lingua_menu]) for i in sorted(_allergeni_usati) if i in _map_leg]
            story.append(Spacer(1, 16))
            story.append(HRFlowable(width="100%", thickness=0.5, color=LINEA, spaceBefore=2, spaceAfter=6))
            # «Allergeni presenti» = informazione certa (revisore 19/12, terzo giro)
            from routes.menu_grafica import LEGENDA_TESTI
            _tit_all, _nota_all = LEGENDA_TESTI[_lingua_menu]
            _tit_all = _tit_all.upper()
            st_all_tit = ParagraphStyle("AllTit", parent=styles["Normal"], fontName=font_titolo, fontSize=8,
                                        textColor=ACCENT, spaceAfter=3)
            st_all = ParagraphStyle("All", parent=styles["Normal"], fontName=font_body, fontSize=7,
                                    textColor=HexColor("#555555"), leading=10)
            story.append(Paragraph(_tit_all, st_all_tit))
            story.append(Paragraph(" · ".join(_voci_leg), st_all))
            story.append(Paragraph(esc(_nota_all), st_all))
        except Exception:
            # LEGALE (Reg. UE 1169/2011): la legenda allergeni è obbligatoria. Se la sua
            # costruzione fallisce NON deve sparire in silenzio: un menu senza legenda è un
            # difetto di conformità, non un dettaglio estetico. Qui si LOGGA l'errore (Sentry
            # lo intercetta) invece di ingoiarlo. Scelta conservativa: non si rilancia, per non
            # far fallire l'intero PDF per un intoppo sulla legenda — ma l'errore è ora visibile.
            _log.error("menu %s: impossibile costruire la legenda allergeni (obbligo UE 1169/2011); "
                       "PDF generato SENZA legenda, verificare", mid, exc_info=True)

    # DA VERIFICARE (revisore 19/12 sera): gli allergeni POSSIBILI non stanno tra i numeri del
    # piatto né nella legenda; se ci sono, vanno in una sezione separata, dopo la legenda.
    try:
        _lingua_dv = "it"
        try:
            _cl = _conn(); _clc = _cl.cursor()
            _clc.execute("SELECT lingua FROM menu WHERE id=%s", (mid,))
            _lr = _clc.fetchone(); _clc.close(); _release(_cl)
            _lingua_dv = (_lr[0] if _lr and _lr[0] in ("it", "en", "es") else "it")
        except Exception:
            _log.debug("menu %s: lingua non determinata, fallback 'it'", mid, exc_info=True)
        _righe_dv = _righe_da_verificare(voci, _lingua_dv)
        if _righe_dv:
            # revisore 19/12, terzo giro: NON un secondo elenco come la legenda. Tratteggio sopra
            # e sotto, corsivo (Helvetica-Oblique, sempre disponibile), grigio, niente grassetti,
            # sottotitolo «possibile presenza, non accertata» e spiegazione PRIMA dei piatti.
            from routes.menu_grafica import DA_VERIFICARE_TESTI
            _t = DA_VERIFICARE_TESTI[_lingua_dv]
            st_dv_tit = ParagraphStyle("DvTit", parent=styles["Normal"], fontName="Helvetica",
                                       fontSize=8, textColor=HexColor("#555555"), spaceAfter=1)
            st_dv = ParagraphStyle("Dv", parent=styles["Normal"], fontName="Helvetica-Oblique",
                                   fontSize=7, textColor=HexColor("#555555"), leading=10)
            story.append(Spacer(1, 10))
            story.append(HRFlowable(width="100%", thickness=0.5, color=LINEA, dash=(2, 2),
                                    spaceBefore=2, spaceAfter=6))
            story.append(Paragraph(esc(_t["titolo"].upper()), st_dv_tit))
            story.append(Paragraph(esc(_t["sottotitolo"]), st_dv))
            story.append(Paragraph(esc(_t["spiegazione"]), st_dv))
            for _n, _a in _righe_dv:
                story.append(Paragraph("– %s — %s: %s" % (esc(_n), esc(_t["possibile"]),
                                                          esc(", ".join(_a))), st_dv))
            _coda = _t["non_completa"] + (" " + _t["manuali"] if _allergeni_manuali(voci) else "")
            story.append(Paragraph(esc(_coda), st_dv))
            story.append(HRFlowable(width="100%", thickness=0.5, color=LINEA, dash=(2, 2),
                                    spaceBefore=4, spaceAfter=2))
    except Exception:
        _log.error("menu %s: sezione «da verificare» non costruita; PDF generato senza, "
                   "verificare", mid, exc_info=True)

    # firma d'identità discreta: linea + dicitura Matter Bench (fa capire che è una carta progettata
    # con criteri scientifici, senza invadere il menu).
    story.append(Spacer(1, 18))
    st_firma = ParagraphStyle("Firma", parent=styles["Normal"], fontName="Courier",
                              fontSize=6.5, textColor=HexColor("#9AA5A8"), alignment=1)
    story.append(Paragraph("◎ MATTER BENCH · carta progettata su equilibri misurabili", st_firma))

    doc.build(story)
    buf.seek(0)
    from flask import send_file
    _resp_pdf = send_file(buf, mimetype="application/pdf", as_attachment=True,
                          download_name=f"menu-{esc(titolo or mid)[:30].replace(' ','-')}.pdf")
    _valore_avviso = valore_header_avviso(casi_avviso_allergeni(voci_salvate))   # come /carta
    if _valore_avviso:
        _resp_pdf.headers[_HEADER_AVVISO] = _valore_avviso
    return _resp_pdf
